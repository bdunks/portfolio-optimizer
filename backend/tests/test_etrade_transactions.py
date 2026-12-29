from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import override
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import UUID

import pytest
import requests
from fastapi import FastAPI
from fastapi.testclient import TestClient
from requests.adapters import BaseAdapter

from app.broker.debug_reads import Recorder, SessionName
from app.broker.etrade_oauth import EtradeOAuthService
from app.broker.etrade_read import EtradeReadAdapter, EtradeTransactionHistory
from app.domain.allocation import AllocationPolicy
from app.domain.financial_inputs import (
    AccountInput,
    FinancialInputs,
    InputSourceMetadata,
    PolicyInput,
    PolicySettings,
)
from app.domain.financial_inputs import (
    TransactionInput as DomainTransactionInput,
)
from app.domain.wash import ProposedBuy, ProposedLotSale, assess_proposed_buys, assess_wash_sales
from app.routers.orders import debug_router
from app.services.errors import AppError
from tests.etrade_read_support import FakePacingClock

ACCOUNT_KEY = "encoded-account-key"
ACCOUNT_ID = 123456789
TRADE_DATE = date(2026, 11, 13)
NOW = datetime(2026, 11, 13, 16, 0, tzinfo=UTC)
_MISSING = object()


class FixedClock:
    def __call__(self) -> datetime:
        return NOW


class FakeTransport(BaseAdapter):
    def __init__(self, responses: Sequence[requests.Response | Exception]) -> None:
        self.responses = list(responses)
        self.calls: list[requests.PreparedRequest] = []

    @override
    def send(
        self,
        request: requests.PreparedRequest,
        stream: bool = False,
        timeout: float | tuple[float, float] | tuple[float, None] | None = None,
        verify: bool | str = True,
        cert: bytes | str | tuple[bytes | str, bytes | str] | None = None,
        proxies: Mapping[str, str] | None = None,
    ) -> requests.Response:
        self.calls.append(request)
        if not self.responses:
            raise AssertionError("Unexpected HTTP request; fake transport has no live fallback")
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        if request.url is None:
            raise AssertionError("Fake request was missing its URL")
        response.request = request
        response.url = request.url
        return response

    @override
    def close(self) -> None:
        pass


def _json_text(value: object) -> str:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dict):
        fields: list[str] = []
        for key, item in value.items():
            if not isinstance(key, str):
                raise TypeError("Synthetic JSON object keys must be strings")
            fields.append(f"{json.dumps(key)}:{_json_text(item)}")
        return "{" + ",".join(fields) + "}"
    if isinstance(value, list):
        return "[" + ",".join(_json_text(item) for item in value) + "]"
    return json.dumps(value, separators=(",", ":"))


def _response(
    payload: object | None = None,
    *,
    status: int = 200,
    raw_body: str | None = None,
) -> requests.Response:
    response = requests.Response()
    response.status_code = status
    body = raw_body if raw_body is not None else _json_text(payload)
    response._content = body.encode()
    response.encoding = "utf-8"
    response.headers["Content-Type"] = "application/json"
    return response


def _token_response(token: str, secret: str) -> requests.Response:
    response = requests.Response()
    response.status_code = 200
    response._content = (
        f"oauth_token={token}&oauth_token_secret={secret}&oauth_callback_confirmed=true".encode()
    )
    response.encoding = "utf-8"
    response.headers["Content-Type"] = "application/x-www-form-urlencoded"
    return response


def _adapter(
    responses: Sequence[requests.Response | Exception],
    *,
    pacing_clock: FakePacingClock | None = None,
) -> tuple[EtradeReadAdapter, FakeTransport]:
    transport = FakeTransport(
        [
            _token_response("request-token-test", "request-secret-test"),
            _token_response("access-token-test", "access-secret-test"),
            *responses,
        ]
    )
    oauth = EtradeOAuthService(
        "consumer-key-test",
        "consumer-secret-test",
        transport=transport,
        clock=FixedClock(),
    )
    oauth.start()
    oauth.verify("123456")
    fake_pacing = pacing_clock or FakePacingClock()
    return (
        EtradeReadAdapter(
            oauth,
            environment="sandbox",
            configured_account_id_key=ACCOUNT_KEY,
            clock=FixedClock(),
            monotonic_clock=fake_pacing.monotonic,
            sleep=fake_pacing.sleep,
        ),
        transport,
    )


def _account_payload(account_id: object = ACCOUNT_ID) -> dict[str, object]:
    account: dict[str, object] = {
        "accountIdKey": ACCOUNT_KEY,
        "accountName": "Synthetic brokerage",
        "institutionType": "BROKERAGE",
        "accountType": "INDIVIDUAL",
    }
    if account_id is not _MISSING:
        account["accountId"] = account_id
    return {"AccountListResponse": {"Accounts": {"Account": [account]}}}


def _epoch_milliseconds(day: date) -> int:
    timestamp = datetime.combine(day, datetime.min.time(), tzinfo=UTC)
    delta = timestamp - datetime(1970, 1, 1, tzinfo=UTC)
    return delta.days * 86_400_000 + delta.seconds * 1_000 + delta.microseconds // 1_000


def _transaction(
    transaction_id: str,
    *,
    transaction_type: str | None = "Bought",
    trade_date: date = TRADE_DATE,
    amount: str | None = "-10.00",
    quantity: str | None = "1",
    ticker: str | None = "XYZ",
    account_id: object = ACCOUNT_ID,
    security_type: str | None = "EQ",
    security_subtype: str | None = None,
    settlement_currency: str | None = "USD",
    payment_currency: str | None = "USD",
    post_date: object = _MISSING,
    settlement_date: object = _MISSING,
    order_no: object = _MISSING,
    extra: Mapping[str, object] | None = None,
    brokerage_extra: Mapping[str, object] | None = None,
) -> dict[str, object]:
    row: dict[str, object] = {
        "transactionId": transaction_id,
        "accountId": account_id,
        "transactionDate": _epoch_milliseconds(trade_date),
    }
    if transaction_type is not None:
        row["transactionType"] = transaction_type
    if amount is not None:
        row["amount"] = Decimal(amount)
    if post_date is not _MISSING:
        row["postDate"] = post_date

    brokerage: dict[str, object] = {}
    if ticker is not None or security_type is not None or security_subtype is not None:
        product: dict[str, object] = {}
        if ticker is not None:
            product["symbol"] = ticker
        if security_type is not None:
            product["securityType"] = security_type
        if security_subtype is not None:
            product["securitySubType"] = security_subtype
        brokerage["product"] = product
    if quantity is not None:
        brokerage["quantity"] = Decimal(quantity)
    if settlement_currency is not None:
        brokerage["settlementCurrency"] = settlement_currency
    if payment_currency is not None:
        brokerage["paymentCurrency"] = payment_currency
    if settlement_date is not _MISSING:
        brokerage["settlementDate"] = settlement_date
    if order_no is not _MISSING:
        brokerage["orderNo"] = order_no
    if brokerage_extra is not None:
        brokerage.update(brokerage_extra)
    row["brokerage"] = brokerage
    if extra is not None:
        row.update(extra)
    return row


def _page(
    rows: list[dict[str, object]] | dict[str, object],
    *,
    next_url: str | None = None,
    marker: str | None = None,
    page_markers: object = _MISSING,
    more_transactions: bool | object = False,
    transaction_count: int | None = None,
    total_count: int | None = None,
    wrapper: str = "Transaction",
) -> dict[str, object]:
    row_count = len(rows) if isinstance(rows, list) else 1
    response: dict[str, object] = {
        "transactionCount": row_count if transaction_count is None else transaction_count,
        "moreTransactions": more_transactions,
    }
    if total_count is not None:
        response["totalCount"] = total_count
    if wrapper == "Transaction":
        response["Transaction"] = rows
    else:
        response["Transactions"] = {"Transaction": rows}
    if next_url is not None:
        response["next"] = next_url
    if marker is not None:
        response["marker"] = marker
    if page_markers is not _MISSING:
        response["pageMarkers"] = page_markers
    return {"TransactionListResponse": response}


def _next_url(marker: str, *, account_key: str = ACCOUNT_KEY) -> str:
    query = urlencode((("marker", marker),))
    return f"https://apisb.etrade.com/v1/accounts/{account_key}/transactions?{query}"


def _api_calls(transport: FakeTransport) -> list[requests.PreparedRequest]:
    return transport.calls[2:]


def _header_text(value: object) -> str:
    if isinstance(value, bytes):
        return value.decode("ascii")
    if isinstance(value, str):
        return value
    raise AssertionError("Prepared request header was not text or ASCII bytes")


def _raise_code(operation: Callable[[], object], code: str) -> AppError:
    with pytest.raises(AppError) as captured:
        operation()
    assert captured.value.code == code
    return captured.value


def _wash_inputs(history: EtradeTransactionHistory) -> FinancialInputs:
    return FinancialInputs(
        account=AccountInput(
            local_account_id=1,
            account_key_fingerprint="synthetic-account",
            display_name="Synthetic brokerage",
            account_type="BROKERAGE",
            tax_treatment=None,
            source="TEST",
            as_of=NOW,
            cash_usd=Decimal(0),
            settled_buying_power_usd=Decimal(0),
        ),
        source_generation=1,
        proposed_trade_date=history.requested_end_date,
        policy=PolicyInput(
            "synthetic-policy",
            AllocationPolicy((), ()),
            PolicySettings(),
        ),
        securities=(),
        positions=(),
        lots=(),
        quotes=(),
        transactions=tuple(
            DomainTransactionInput(
                broker_transaction_key=transaction.broker_transaction_key,
                ticker=transaction.ticker,
                transaction_kind=transaction.transaction_kind,
                transaction_time=transaction.transaction_time,
                trade_date=transaction.trade_date,
                shares=transaction.shares,
                amount_usd=transaction.amount_usd,
                is_acquisition=transaction.is_acquisition,
                broker_lot_id=transaction.broker_lot_id,
                source=transaction.source,
                realized_pl_usd=transaction.realized_pl_usd,
            )
            for transaction in history.transactions
        ),
        source_metadata=InputSourceMetadata(
            transaction_history_complete=history.coverage.transactions,
            transaction_history_start_date=history.coverage.transaction_history_start_date,
            transaction_history_end_date=history.coverage.transaction_history_end_date,
        ),
    )


def _orders(**detail: object) -> requests.Response:
    return _response(
        {
            "OrdersResponse": {
                "Order": [
                    {
                        "orderId": 123,
                        "orderType": "EQ",
                        "OrderDetail": [
                            {
                                "placedTime": _epoch_milliseconds(TRADE_DATE),
                                "status": "EXECUTED",
                                "Instrument": [
                                    {
                                        "Product": {"symbol": "xyz", "securityType": "eq"},
                                        "orderAction": "buy",
                                        "orderedQuantity": 1,
                                        "filledQuantity": 1,
                                    }
                                ],
                                **detail,
                            }
                        ],
                    },
                    {
                        "orderId": 456,
                        "orderType": "EQ",
                        "OrderDetail": [
                            {
                                "placedTime": _epoch_milliseconds(TRADE_DATE - timedelta(days=2)),
                                "status": "OPEN",
                                "Instrument": [
                                    {
                                        "Product": {"symbol": "XYZ", "securityType": "EQ"},
                                        "orderAction": "SELL",
                                    }
                                ],
                            }
                        ],
                    },
                ]
            }
        }
    )


@pytest.mark.parametrize(
    ("number", "expected"), [(789, "order number"), (456, "ambiguous"), ("00456", "ambiguous")]
)
def test_order_activity_distinguishes_detail_number_from_order_ids(
    number: int | str, expected: str
) -> None:
    adapter, _ = _adapter(
        [
            _response(_account_payload()),
            _orders(orderNumber=number, placedTime=0),
            _response(
                _page(
                    [
                        _transaction(
                            "a", order_no=number, brokerage_extra={"fee": Decimal("0.10")}
                        ),
                        _transaction("b", order_no=123),
                    ]
                )
            ),
            _response(status=204),
        ]
    )
    result = adapter.check_activity("123")
    assert result.start_date == TRADE_DATE - timedelta(days=30)
    row, conflict = result.comparisons
    assert (row.comparison, conflict.comparison) == (expected, "ambiguous")
    assert (row.reported_fee, row.amount_usd, row.ticker, row.transaction_type) == (
        "0.1",
        "-10",
        "XYZ",
        "bought",
    )


def test_order_activity_rejects_excess_combined_shares() -> None:
    adapter, _ = _adapter(
        [
            _response(_account_payload()),
            _orders(),
            _response(
                _page(
                    [
                        _transaction("a", order_no=123),
                        _transaction("b", order_no=123, quantity="0.001"),
                    ]
                )
            ),
            _response(status=204),
        ]
    )
    assert [row.comparison for row in adapter.check_activity("123").comparisons] == [
        "ambiguous",
        "ambiguous",
    ]


def test_order_activity_requires_current_order_before_reading_history() -> None:
    adapter, _ = _adapter([_response(_account_payload()), _orders()])
    assert (
        _raise_code(lambda: adapter.check_activity("999"), "order_not_returned").status_code == 409
    )


def test_compare_order_filters_keeps_split_rows_without_reading_transactions(
    tmp_path: Path,
) -> None:
    def row(quantity: str) -> dict[str, object]:
        return {
            "orderId": 123,
            "OrderDetail": [{"status": "EXECUTED", "Instrument": [{"filledQuantity": quantity}]}],
        }

    adapter, transport = _adapter(
        [
            _response(_account_payload()),
            _response({"OrdersResponse": {"Order": [row("1.125")]}}),
            _response({"OrdersResponse": {"Order": [row("1"), row("0.125")]}}),
        ]
    )
    adapter.recorder = Recorder(tmp_path / "reads")
    app = FastAPI()
    app.include_router(debug_router)
    app.state.runtime = SimpleNamespace(broker=adapter)
    reply = TestClient(app).post("/api/v1/debug/inspect/compare")
    reply.raise_for_status()
    payload = reply.json()
    assert "error" not in payload
    calls = _api_calls(transport)
    assert len(calls) == 3
    assert [urlsplit(call.url or "").query for call in calls[1:]] == [
        "count=100&status=EXECUTED",
        "count=100&status=INDIVIDUAL_FILLS",
    ]
    account, executed, fills = payload["reads"]
    assert account["operation"] == "accounts"
    assert json.loads(executed["body"])["OrdersResponse"]["Order"] == [row("1.125")]
    assert json.loads(fills["body"])["OrdersResponse"]["Order"] == [row("1"), row("0.125")]


@pytest.mark.parametrize("recording", [False, True])
def test_inspect_individual_fills_uses_bound_order_filter(tmp_path: Path, recording: bool) -> None:
    first = {"Order": [{"orderId": 1}, {"orderId": 1}], "marker": "more"}
    adapter, transport = _adapter(
        [_response(_account_payload()), _response({"OrdersResponse": first}), _orders()]
    )
    recorder = Recorder(tmp_path / "reads")
    adapter.recorder = recorder
    if recording:
        recorder.start(SessionName(name="filter"))
    app = FastAPI()
    app.include_router(debug_router)
    app.state.runtime = SimpleNamespace(broker=adapter)
    client = TestClient(app)
    reply = client.post("/api/v1/debug/inspect/fills")
    reply.raise_for_status()
    reads = reply.json()["reads"]
    assert len(_api_calls(transport)) == 3
    assert [row["number"] for row in reads] == [1, 2, 3]
    assert reads[-1]["request"].endswith(
        "/orders?count=100&status=INDIVIDUAL_FILLS&marker=%5Bredacted%5D"
    )
    assert "[account]" in reads[-1]["request"]
    assert '"OrdersResponse"' in reads[-1]["body"]
    if recording:
        sid = UUID(str(recorder.session_id()))
        recorder.stop(sid)
        assert recorder.reads(sid) == reads
    else:
        assert not recorder.root.exists()


@pytest.mark.parametrize("foreign", [False, True])
def test_inspect_transaction_detail_requires_exact_bound_link(
    tmp_path: Path, foreign: bool
) -> None:
    base = "https://apisb.etrade.com/v1/accounts/"
    key = "other" if foreign else ACCOUNT_KEY
    link = f"{base}{key}/transactions/101?storeId=2"
    trade = _transaction("101", extra={"storeId": 2, "detailsURI": link})
    adapter, transport = _adapter(
        [
            _response(_account_payload()),
            _orders(),
            _response(_page([trade])),
            *([] if foreign else [_response(status=204)]),
            _response(status=204),
            _response(_account_payload()),
            _response({}, status=204),
        ]
    )
    recorder = Recorder(tmp_path)
    adapter.recorder = recorder
    adapter.check_activity("123")
    app = FastAPI()
    app.include_router(debug_router)
    app.state.runtime = SimpleNamespace(broker=adapter)
    reply = TestClient(app).post("/api/v1/debug/inspect/transaction?value=101")
    reply.raise_for_status()
    payload = reply.json()
    if foreign:
        assert payload["error"]["code"] == "detail_unavailable"
        assert payload["reads"] == []
        assert len(_api_calls(transport)) == 4
    else:
        assert _api_calls(transport)[-1].url == link
        assert payload["reads"][-1]["request"].endswith("/transactions/101?storeId=2")


def test_order_activity_shows_unlinked_trade_but_rejects_coverage_on_early_rows() -> None:
    adapter, _ = _adapter(
        [
            _response(_account_payload()),
            _orders(),
            _response(
                _page(
                    [
                        _transaction(
                            "early", trade_date=TRADE_DATE - timedelta(days=7), order_no=123
                        ),
                        _transaction("matching", order_no=123),
                        _transaction("drip", transaction_type="Reinvestment"),
                        _transaction("posted", brokerage_extra={"fee": 0, "price": 10}),
                    ]
                )
            ),
            _response(status=204),
        ]
    )
    result = adapter.check_activity("123")
    assert result.excluded_before_start == 1
    assert result.transaction_count == 3
    assert [(item.transaction_id, item.comparison) for item in result.comparisons] == [
        ("matching", "ambiguous")
    ]
    (row,) = result.unlinked_trades
    assert row.order_no is None
    assert row.comparison == "unlinked"
    assert (row.transaction_id, row.reported_fee, row.reported_price) == ("posted", "0", "10")


def test_order_activity_compares_only_explicit_keys_after_overlap() -> None:
    adapter, transport = _adapter(
        [
            _response(_account_payload()),
            _orders(),
            _response(
                _page([_transaction("a", order_no=456)], marker="more", next_url=_next_url("more"))
            ),
            _response(
                _page(
                    [
                        _transaction(
                            "a",
                            order_no=123,
                            settlement_date=_epoch_milliseconds(TRADE_DATE + timedelta(days=1)),
                        ),
                        _transaction("b"),
                        _transaction("c", order_no="123", ticker="ABC"),
                        _transaction("d", order_no=123, trade_date=TRADE_DATE + timedelta(days=1)),
                    ]
                )
            ),
            _response(status=204),
        ]
    )
    result = adapter.check_activity("123")
    assert result.start_date == TRADE_DATE - timedelta(days=3)
    assert result.end_date == TRADE_DATE
    assert result.transaction_count == 3
    assert result.missing_order_numbers == 1
    assert [(r.transaction_id, r.comparison) for r in result.comparisons] == [
        ("a", "order ID only"),
        ("c", "ambiguous"),
    ]
    assert result.comparisons[0].trade_date == TRADE_DATE
    assert result.comparisons[0].settlement_date == TRADE_DATE + timedelta(days=1)
    assert len(_api_calls(transport)) == 5


def _posted_trade() -> dict[str, object]:
    uri = f"https://apisb.etrade.com/v1/accounts/{ACCOUNT_KEY}/transactions/101?storeId=2"
    return _transaction("101", quantity="1.125", extra={"storeId": 2, "detailsURI": uri})


@pytest.mark.parametrize(("portion", "status"), [("0.125", "consistent"), ("0.250", "conflict")])
def test_order_activity_links_detail_independently_of_fill_and_window_discrepancies(
    portion: str,
    status: str,
) -> None:
    product = {"symbol": "XYZ", "securityType": "EQ"}
    leg = {"Product": product, "orderAction": "BUY", "averageExecutionPrice": "10"}
    fills: list[dict[str, object]] = [
        {
            "orderId": 123,
            "orderType": "EQ",
            "OrderDetail": [
                {
                    "executedTime": _epoch_milliseconds(TRADE_DATE),
                    "status": "EXECUTED",
                    "Instrument": [
                        {**leg, "filledQuantity": q, "orderedQuantity": "1.125" if q == "1" else 0}
                    ],
                }
            ],
        }
        for q in ("1", portion)
    ]
    fills.append({"orderId": 456, "OrderDetail": None})
    detail = {
        "transactionId": 101,
        "accountId": str(ACCOUNT_ID),
        "Brokerage": {
            "orderNo": "123",
            "quantity": 1,
            "transactionType": "Bought",
            "paymentCurrency": " usd ",
            "settlementCurrency": None,
            "Product": product,
        },
    }
    adapter, _ = _adapter(
        [
            _response(_account_payload()),
            _orders(Instrument=[{**leg, "orderedQuantity": "1.125", "filledQuantity": "1.125"}]),
            _response(
                _page(
                    [
                        _transaction("early", trade_date=TRADE_DATE - timedelta(days=7)),
                        _posted_trade(),
                    ]
                )
            ),
            _response({"TransactionDetailsResponse": detail}),
            _response({"OrdersResponse": {"Order": fills}}),
        ]
    )
    result = adapter.check_activity("123")
    assert result.excluded_before_start == 1
    assert result.fill_status == status
    assert len(result.fills) == 2
    assert result.linked_shares == result.cumulative_shares == "1.125"
    (row,) = result.comparisons
    assert row.comparison == "verified"
    assert row.shares == "1.125"
    assert row.detail
    assert row.detail.shares == "1"
    assert row.detail.order_no == "123"


@pytest.mark.parametrize(("field", "value"), [("accountId", "other"), ("transactionId", 102)])
def test_order_activity_rejects_foreign_detail(field: str, value: object) -> None:
    detail: dict[str, object] = {
        "transactionId": 101,
        "accountId": str(ACCOUNT_ID),
        "Brokerage": {"orderNo": "123"},
    }
    detail[field] = value
    adapter, _ = _adapter(
        [
            _response(_account_payload()),
            _orders(),
            _response(_page([_posted_trade()])),
            _response({"TransactionDetailsResponse": detail}),
        ]
    )
    with pytest.raises(AppError, match=r"different (account|transaction)"):
        adapter.check_activity("123")


def test_order_activity_rejects_contradictory_detail_fields() -> None:
    detail = {
        "transactionId": 101,
        "accountId": ACCOUNT_ID,
        "transactionType": "Sold",
        "amount": None,
        "transactionDate": None,
        "Brokerage": {
            "quantity": -1,
            "orderNo": "123",
            "fee": "invalid",
            "Product": {"securityType": "OPT"},
        },
    }
    adapter, _ = _adapter(
        [
            _response(_account_payload()),
            _orders(),
            _response(_page([_posted_trade()])),
            _response({"TransactionDetailsResponse": detail}),
            _response(status=204),
        ]
    )
    result = adapter.check_activity("123")
    (row,) = result.comparisons
    assert result.linked_shares is None
    assert row.comparison == "ambiguous"
    assert row.detail
    assert set(row.detail.conflicting_fields) == {
        "quantity",
        "fee",
        "security type",
        "transaction type",
    }


@pytest.mark.parametrize("list_number", [False, True])
def test_order_activity_does_not_use_another_orders_detail(*, list_number: bool) -> None:
    trade = _posted_trade()
    if list_number:
        brokerage = trade["brokerage"]
        assert isinstance(brokerage, dict)
        brokerage["orderNo"] = "123"
    detail = {
        "transactionId": 101,
        "accountId": ACCOUNT_ID,
        "Brokerage": {"orderNo": "456", "Product": None},
    }
    adapter, _ = _adapter(
        [
            _response(_account_payload()),
            _orders(),
            _response(_page([trade])),
            _response({"TransactionDetailsResponse": detail}),
            _response(status=204),
        ]
    )
    result = adapter.check_activity("123")
    assert result.linked_shares is None
    assert not result.unlinked_trades
    assert [r.comparison for r in result.comparisons] == (["ambiguous"] if list_number else [])


def test_order_activity_bounds_optional_detail_reads_without_losing_history() -> None:
    rows = [
        _transaction(
            str(tid),
            extra={
                "storeId": 2,
                "detailsURI": f"https://apisb.etrade.com/v1/accounts/{ACCOUNT_KEY}/transactions/{tid}?storeId=2",
            },
        )
        for tid in range(101, 107)
    ]
    adapter, _ = _adapter(
        [
            _response(_account_payload()),
            _orders(),
            _response(_page(rows)),
            *[_response({}, status=404) for _ in range(5)],
            _response({"OrdersResponse": {"Order": []}}),
        ]
    )
    result = adapter.check_activity("123")
    assert result.transaction_count == len(result.unlinked_trades) == 6
    assert not result.comparisons
    assert result.fill_status == "pending"
    assert any("Limited" in notice for notice in result.evidence_notices)
    assert any("failed" in notice for notice in result.evidence_notices)


def test_order_activity_empty_feed_leaves_execution_unattributed() -> None:
    adapter, _ = _adapter(
        [_response(_account_payload()), _orders(), _response(_page([])), _response(status=204)]
    )
    result = adapter.check_activity("123")
    assert result.comparisons == []
    assert result.transaction_count == 0


def test_paginated_history_preserves_bounds_and_ignores_changing_total_count() -> None:
    start = date(2026, 10, 1)
    first_rows = [
        _transaction(
            f"page-one-{index}",
            trade_date=start + timedelta(days=index % 5),
            amount="-1.00",
        )
        for index in range(50)
    ]
    final_rows = [
        _transaction(
            f"page-two-{index}",
            transaction_type="Sold",
            trade_date=TRADE_DATE,
            amount="1.00",
        )
        for index in range(17)
    ]
    marker = "opaque+/cursor"
    first_page = _page(
        first_rows,
        next_url="https://apisb.etrade.com/v1/accounts/"
        + ACCOUNT_KEY
        + "/transactions?"
        + urlencode(
            (
                ("marker", marker),
                ("count", "50"),
                ("startDate", "10012026"),
            )
        ),
        marker=marker,
        page_markers="opaque-page-marker-string",
        more_transactions=False,
        total_count=67,
    )
    final_page = _page(
        final_rows, more_transactions=False, total_count=len(final_rows), wrapper="Transactions"
    )
    reader, transport = _adapter(
        [_response(_account_payload()), _response(first_page), _response(final_page)]
    )

    history = reader.fetch_transactions(start, TRADE_DATE)

    assert history.account.account_id == str(ACCOUNT_ID)
    assert history.account.account_id != history.account.account_id_key
    assert history.requested_start_date == start
    assert history.requested_end_date == TRADE_DATE
    assert history.coverage.transactions is True
    assert history.coverage.transaction_history_start_date == start
    assert history.coverage.transaction_history_end_date == TRADE_DATE
    assert history.actual_start_date == start
    assert history.actual_end_date == TRADE_DATE
    assert len(history.records) == 67
    assert len(history.transactions) == 67

    calls = _api_calls(transport)
    assert len(calls) == 3
    assert calls[0].url == "https://apisb.etrade.com/v1/accounts/list"
    first_url = calls[1].url
    second_url = calls[2].url
    assert isinstance(first_url, str)
    assert isinstance(second_url, str)
    first_query = parse_qs(urlsplit(first_url).query)
    second_query = parse_qs(urlsplit(second_url).query)
    expected_query = {"startDate": ["10012026"], "count": ["50"]}
    assert first_query == expected_query
    assert second_query == {**expected_query, "marker": [marker]}
    assert all(call.method == "GET" for call in calls)
    assert all(_header_text(call.headers.get("Accept")) == "application/json" for call in calls)
    assert all(
        _header_text(call.headers.get("Authorization")).startswith("OAuth ") for call in calls
    )
    assert all("access-secret-test" not in str(call.headers) for call in calls)


def test_types_dates_optional_metadata_and_unknown_rows_are_preserved() -> None:
    rows = [
        _transaction(
            "buy-one",
            transaction_type="  Bought ",
            amount="-20.00",
            quantity="2",
            post_date=_epoch_milliseconds(date(2026, 11, 14)),
            settlement_date=_epoch_milliseconds(date(2026, 11, 16)),
            order_no=0,
            extra={
                "lotId": "not-an-authorized-lot-field",
                "realizedPL": Decimal("-99.00"),
                "customField": {"retained": "synthetic-value"},
            },
        ),
        _transaction(
            "sell-one",
            transaction_type=" Sold ",
            amount="30.00",
            quantity="3",
            security_subtype="ETF",
        ),
        _transaction(
            "qualified-dividend",
            transaction_type="Qualified Dividend",
            amount="2.50",
            quantity="0",
        ),
        _transaction(
            "drip-dividend",
            transaction_type="Dividend",
            amount="5.00",
            quantity="0",
        ),
        _transaction(
            "drip-reinvestment",
            transaction_type="Reinvestment",
            amount="-5.00",
            quantity="1",
        ),
        _transaction(
            "drip-alias",
            transaction_type=" Dividend Reinvestment ",
            amount="-2.00",
            quantity="1",
        ),
        _transaction(
            "transferred-position",
            transaction_type="Transfer",
            amount="0.00",
            quantity="4",
        ),
        _transaction(
            "synthetic-unknown",
            transaction_type="  Option Assignment ",
            amount="-100.00",
            quantity="1",
            extra={"description": "synthetic-private-description"},
        ),
        _transaction(
            "cash-deposit",
            transaction_type=" ACH Deposit ",
            amount="100.00",
            quantity="0",
            ticker=None,
            security_type=None,
        ),
    ]
    page = _page(rows, more_transactions=False)
    reader, _ = _adapter([_response(_account_payload()), _response(page)])

    history = reader.fetch_transactions(TRADE_DATE, TRADE_DATE)

    assert history.coverage.transactions is False
    records = {record.transaction_id: record for record in history.records}
    buy_record = records["buy-one"]
    assert buy_record.transaction_type_source == "  Bought "
    assert buy_record.normalized_transaction_type == "bought"
    assert buy_record.transaction_date_source == _epoch_milliseconds(TRADE_DATE)
    assert buy_record.transaction_time == datetime(2026, 11, 13, tzinfo=UTC)
    assert buy_record.trade_date == TRADE_DATE
    assert buy_record.post_date_source == _epoch_milliseconds(date(2026, 11, 14))
    assert buy_record.settlement_date_source == _epoch_milliseconds(date(2026, 11, 16))
    assert buy_record.order_no_source == 0
    assert buy_record.source_fields["customField"] == {"retained": "synthetic-value"}
    assert buy_record.transaction is not None
    assert buy_record.transaction.transaction_kind == "BUY"
    assert buy_record.transaction.shares == Decimal(2)
    assert buy_record.transaction.amount_usd == Decimal("-20.00")
    assert buy_record.transaction.is_acquisition is True
    assert buy_record.transaction.broker_lot_id is None
    assert buy_record.transaction.realized_pl_usd is None

    sell = records["sell-one"].transaction
    assert sell is not None
    assert sell.transaction_kind == "SELL"
    assert sell.shares == Decimal(3)
    assert sell.amount_usd == Decimal("30.00")
    assert sell.is_acquisition is False
    assert records["sell-one"].post_date_source is None
    assert records["sell-one"].settlement_date_source is None

    assert records["qualified-dividend"].transaction is not None
    assert records["qualified-dividend"].transaction.transaction_kind == "DIVIDEND"
    assert records["qualified-dividend"].transaction.is_acquisition is False
    assert records["drip-dividend"].transaction is not None
    assert records["drip-dividend"].transaction.is_acquisition is False
    reinvestment = records["drip-reinvestment"].transaction
    alias = records["drip-alias"].transaction
    assert reinvestment is not None
    assert alias is not None
    assert reinvestment.transaction_kind == alias.transaction_kind == "BUY"
    assert reinvestment.is_acquisition
    assert alias.is_acquisition
    assert (
        reinvestment.broker_transaction_key
        != records["drip-dividend"].transaction.broker_transaction_key
    )
    assert alias.broker_transaction_key == "drip-alias"

    transfer = records["transferred-position"].transaction
    assert transfer is not None
    assert transfer.transaction_kind == "OTHER"
    assert transfer.is_acquisition is False
    assert records["cash-deposit"].transaction is None
    unknown = records["synthetic-unknown"]
    assert unknown.transaction_type_source == "  Option Assignment "
    assert unknown.normalized_transaction_type == "option assignment"
    assert unknown.transaction is None
    assert unknown.wash_relevant is True
    assert unknown.source_fields["description"] == "synthetic-private-description"


def test_nested_transaction_type_is_not_a_fallback_and_unknown_history_fails_closed() -> None:
    row = _transaction(
        "nested-only-type",
        transaction_type=None,
        brokerage_extra={"transactionType": "Bought"},
    )
    page = _page([row], more_transactions=False)
    reader, _ = _adapter([_response(_account_payload()), _response(page)])

    history = reader.fetch_transactions(TRADE_DATE - timedelta(days=30), TRADE_DATE)
    inputs = _wash_inputs(history)
    loss_sale = ProposedLotSale(
        "XYZ", "loss-lot", Decimal(1), Decimal(-5), "loss-group", TRADE_DATE
    )
    proposed_buy = ProposedBuy("XYZ", Decimal(1), "replacement", TRADE_DATE)

    assert history.coverage.transactions is False
    assert history.transactions == ()
    brokerage_source = history.records[0].source_fields["brokerage"]
    assert isinstance(brokerage_source, dict)
    assert brokerage_source["transactionType"] == "Bought"
    assert "incomplete_acquisition_history" in assess_wash_sales(inputs, (loss_sale,))[0].reasons
    assert (
        "incomplete_executed_loss_history"
        in assess_proposed_buys(inputs, (proposed_buy,))[0].reasons
    )


def test_returned_buy_and_loss_sell_keep_unknown_attribution_fail_closed() -> None:
    start = TRADE_DATE - timedelta(days=30)
    rows = [
        _transaction("recent-buy", trade_date=TRADE_DATE - timedelta(days=5), amount="-50.00"),
        _transaction(
            "recent-sell",
            transaction_type="Sold",
            trade_date=TRADE_DATE - timedelta(days=3),
            amount="60.00",
            quantity="2",
        ),
    ]
    reader, _ = _adapter([_response(_account_payload()), _response(_page(rows))])
    history = reader.fetch_transactions(start, TRADE_DATE)
    inputs = _wash_inputs(history)
    loss_sale = ProposedLotSale(
        "XYZ", "current-loss-lot", Decimal(1), Decimal(-5), "loss-group", TRADE_DATE
    )
    proposed_buy = ProposedBuy("XYZ", Decimal(1), "replacement", TRADE_DATE)

    assert history.coverage.transactions is True
    assert inputs.source_metadata.transaction_history_start_date == start
    assert inputs.source_metadata.transaction_history_end_date == TRADE_DATE
    assert history.actual_start_date == TRADE_DATE - timedelta(days=5)
    assert history.actual_end_date == TRADE_DATE - timedelta(days=3)
    acquisition_assessment = assess_wash_sales(inputs, (loss_sale,))[0]
    buy_assessment = assess_proposed_buys(inputs, (proposed_buy,))[0]
    assert "unattributed_recent_acquisition" in acquisition_assessment.reasons
    assert "executed_loss_attribution_unknown" in buy_assessment.reasons
    assert buy_assessment.conflicting_transaction_keys == ("recent-sell",)


def test_complete_empty_and_singleton_wrapped_pages_are_distinct_from_unavailable() -> None:
    empty_page = _page([], more_transactions=False, total_count=0)
    reader, _ = _adapter([_response(_account_payload()), _response(empty_page)])
    empty_history = reader.fetch_transactions(TRADE_DATE, TRADE_DATE)
    assert empty_history.transactions == ()
    assert empty_history.records == ()
    assert empty_history.coverage.transactions is True
    assert empty_history.actual_start_date is None
    assert empty_history.actual_end_date is None

    singleton = _transaction("single-buy", amount="-10.00")
    wrapped_page = _page(singleton, more_transactions=False, total_count=1, wrapper="Transactions")
    wrapped_reader, _ = _adapter([_response(_account_payload()), _response(wrapped_page)])
    wrapped_history = wrapped_reader.fetch_transactions(TRADE_DATE, TRADE_DATE)
    assert len(wrapped_history.records) == 1
    assert wrapped_history.transactions[0].broker_transaction_key == "single-buy"
    assert wrapped_history.coverage.transactions is True

    malformed_json_reader, _ = _adapter([_response(_account_payload()), _response(raw_body="{")])
    _raise_code(
        lambda: malformed_json_reader.fetch_transactions(TRADE_DATE, TRADE_DATE),
        "etrade_read_invalid_json",
    )

    malformed_page_reader, _ = _adapter([_response(_account_payload()), _response([])])
    _raise_code(
        lambda: malformed_page_reader.fetch_transactions(TRADE_DATE, TRADE_DATE),
        "etrade_read_response_malformed",
    )

    unavailable_reader, _ = _adapter([_response(_account_payload()), _response(status=204)])
    _raise_code(
        lambda: unavailable_reader.fetch_transactions(TRADE_DATE, TRADE_DATE),
        "etrade_read_transactions_incomplete",
    )


def test_distinct_account_id_is_required_and_foreign_rows_are_rejected() -> None:
    missing_account_reader, missing_transport = _adapter(
        [_response(_account_payload(account_id=_MISSING))]
    )
    _raise_code(
        lambda: missing_account_reader.fetch_transactions(TRADE_DATE, TRADE_DATE),
        "etrade_read_transaction_account_identity_missing",
    )
    assert len(_api_calls(missing_transport)) == 1

    foreign_row = _transaction("foreign-account", account_id=987654321)
    foreign_reader, _ = _adapter([_response(_account_payload()), _response(_page([foreign_row]))])
    _raise_code(
        lambda: foreign_reader.fetch_transactions(TRADE_DATE, TRADE_DATE),
        "etrade_read_transaction_account_mismatch",
    )

    missing_row_identity = _transaction("missing-account-id")
    del missing_row_identity["accountId"]
    missing_row_reader, _ = _adapter(
        [_response(_account_payload()), _response(_page([missing_row_identity]))]
    )
    _raise_code(
        lambda: missing_row_reader.fetch_transactions(TRADE_DATE, TRADE_DATE),
        "etrade_read_transaction_account_identity_missing",
    )


@pytest.mark.parametrize(
    "next_url",
    [
        "https://apisb.etrade.com/v1/accounts/encoded-account-key/transactions",
        _next_url("synthetic-cursor") + "&marker=second-cursor",
        _next_url("different-cursor"),
        _next_url("synthetic-cursor") + "&count=50&sortOrder=ASC&unknown=private-value",
    ],
)
def test_invalid_continuation_query_is_rejected_without_following(next_url: str) -> None:
    marker = "synthetic-cursor"
    first_page = _page(
        [_transaction("first-page")],
        next_url=_next_url(marker),
        marker=marker,
        more_transactions=False,
    )
    invalid_page = _page(
        [_transaction("second-page")],
        next_url=next_url,
        marker=marker,
        more_transactions=False,
    )
    reader, transport = _adapter(
        [_response(_account_payload()), _response(first_page), _response(invalid_page)]
    )

    error = _raise_code(
        lambda: reader.fetch_transactions(TRADE_DATE, TRADE_DATE),
        "etrade_read_transactions_pagination_invalid",
    )

    assert error.status_code == 422
    assert len(_api_calls(transport)) == 3


@pytest.mark.parametrize(
    "next_url",
    [
        _next_url("synthetic-cursor") + "&startDate=01012000&count=50",
        _next_url("synthetic-cursor") + "&startDate=11132026&startDate=11132026&count=50",
    ],
)
def test_continuation_request_echo_mismatch_or_duplicate_is_not_followed(next_url: str) -> None:
    page = _page(
        [_transaction("first-page")],
        next_url=next_url,
        marker="synthetic-cursor",
        more_transactions=False,
    )
    reader, transport = _adapter([_response(_account_payload()), _response(page)])

    error = _raise_code(
        lambda: reader.fetch_transactions(TRADE_DATE, TRADE_DATE),
        "etrade_read_transactions_pagination_invalid",
    )

    assert error.status_code == 422
    assert len(_api_calls(transport)) == 2


@pytest.mark.parametrize(
    "next_url",
    [
        f"https://evil.example/v1/accounts/{ACCOUNT_KEY}/transactions?marker=opaque-marker",
        _next_url("opaque-marker", account_key="other-account"),
        f"https://apisb.etrade.com/v1/accounts/{ACCOUNT_KEY}/portfolio?marker=opaque-marker",
    ],
    ids=("foreign-host", "foreign-account", "wrong-endpoint"),
)
def test_continuation_must_stay_on_the_bound_transaction_endpoint(next_url: str) -> None:
    page = _page(
        [_transaction("first-page")],
        next_url=next_url,
        marker="opaque-marker",
        more_transactions=False,
    )
    reader, transport = _adapter([_response(_account_payload()), _response(page)])
    _raise_code(
        lambda: reader.fetch_transactions(TRADE_DATE, TRADE_DATE),
        "etrade_read_transactions_pagination_foreign",
    )
    assert len(_api_calls(transport)) == 2


def test_pagination_counts_markers_and_overlapping_ids_keep_last_row() -> None:
    mismatch_reader, _ = _adapter(
        [
            _response(_account_payload()),
            _response(_page([_transaction("count-one")], transaction_count=2)),
        ]
    )
    mismatch = _raise_code(
        lambda: mismatch_reader.fetch_transactions(TRADE_DATE, TRADE_DATE),
        "etrade_read_transactions_count_mismatch",
    )

    assert "page 1" in mismatch.message
    assert "transactionCount=2, rows=1" in mismatch.message

    more_without_next_reader, _ = _adapter(
        [
            _response(_account_payload()),
            _response(_page([_transaction("truncated")], more_transactions=True)),
        ]
    )
    _raise_code(
        lambda: more_without_next_reader.fetch_transactions(TRADE_DATE, TRADE_DATE),
        "etrade_read_transactions_incomplete",
    )

    full_final_reader, _ = _adapter(
        [
            _response(_account_payload()),
            _response(
                _page(
                    [_transaction(f"full-{index}") for index in range(50)],
                    more_transactions=False,
                    total_count=409,
                )
            ),
        ]
    )
    _raise_code(
        lambda: full_final_reader.fetch_transactions(TRADE_DATE, TRADE_DATE),
        "etrade_read_transactions_incomplete",
    )

    repeated_marker_page = _page(
        [_transaction("second-page")],
        next_url=_next_url("same-marker"),
        marker="same-marker",
        more_transactions=False,
    )
    repeated_reader, repeated_transport = _adapter(
        [
            _response(_account_payload()),
            _response(
                _page(
                    [_transaction("first-page")],
                    next_url=_next_url("same-marker"),
                    marker="same-marker",
                    more_transactions=False,
                )
            ),
            _response(repeated_marker_page),
        ]
    )
    _raise_code(
        lambda: repeated_reader.fetch_transactions(TRADE_DATE, TRADE_DATE),
        "etrade_read_transactions_pagination_repeated",
    )
    assert len(_api_calls(repeated_transport)) == 3

    start = date(2026, 10, 1)
    end = date(2026, 10, 31)
    first_overlap = _transaction("overlap", trade_date=start + timedelta(days=1), amount="-10.00")
    first_only = _transaction("first-only", trade_date=start + timedelta(days=7))
    last_overlap = _transaction("overlap", trade_date=start + timedelta(days=20), amount="-25.00")
    first_page = _page(
        [first_overlap, first_only],
        next_url=_next_url("next-marker"),
        marker="next-marker",
        total_count=2,
    )
    last_page = _page([last_overlap], total_count=2)
    reader, _ = _adapter(
        [_response(_account_payload()), _response(first_page), _response(last_page)]
    )

    history = reader.fetch_transactions(start, end)
    retained = {record.transaction_id: record for record in history.records}

    assert history.coverage.transactions is True
    assert history.coverage.transaction_history_start_date == start
    assert history.coverage.transaction_history_end_date == end
    assert len(history.records) == len(history.transactions) == 2
    assert set(retained) == {"overlap", "first-only"}
    assert retained["overlap"].transaction is not None
    assert retained["overlap"].transaction.trade_date == start + timedelta(days=20)
    assert retained["overlap"].transaction.amount_usd == Decimal("-25.00")
    assert history.actual_start_date == start + timedelta(days=7)
    assert history.actual_end_date == start + timedelta(days=20)


def test_failure_after_good_page_returns_no_history() -> None:
    first_page = _page(
        [_transaction("first-good-page")],
        next_url=_next_url("next-marker"),
        marker="next-marker",
    )
    reader, transport = _adapter(
        [
            _response(_account_payload()),
            _response(first_page),
            _response(status=503),
            _response(status=503),
            _response(status=503),
        ]
    )

    _raise_code(
        lambda: reader.fetch_transactions(TRADE_DATE, TRADE_DATE),
        "etrade_read_http_error",
    )
    assert len(_api_calls(transport)) == 5


def test_invalid_query_and_outside_rows_do_not_claim_complete_coverage() -> None:
    reader, transport = _adapter([])
    _raise_code(
        lambda: reader.fetch_transactions(TRADE_DATE, TRADE_DATE - timedelta(days=1)),
        "etrade_read_transactions_query_invalid",
    )
    assert _api_calls(transport) == []

    start = TRADE_DATE - timedelta(days=30)
    outside_date = start - timedelta(days=1)
    outside_row = _transaction("outside-interval", trade_date=outside_date)
    outside_reader, _ = _adapter([_response(_account_payload()), _response(_page([outside_row]))])
    history = outside_reader.fetch_transactions(start, TRADE_DATE)

    assert history.coverage.transactions is False
    assert history.coverage.transaction_history_start_date == start
    assert history.coverage.transaction_history_end_date == TRADE_DATE
    assert history.actual_start_date == outside_date
    assert history.actual_end_date == outside_date
    assert history.transactions[0].trade_date == outside_date


def test_ambiguous_reinvestment_and_cash_sign_conflicts_remain_fail_closed() -> None:
    ambiguous_reinvestment = _transaction(
        "missing-reinvestment-security",
        transaction_type="Reinvestment",
        amount="-5.00",
        quantity="1",
        ticker=None,
        security_type=None,
    )
    contradictory_buy = _transaction(
        "buy-with-inflow",
        transaction_type="Bought",
        amount="5.00",
        quantity="1",
    )
    reader, _ = _adapter(
        [
            _response(_account_payload()),
            _response(_page([ambiguous_reinvestment, contradictory_buy])),
        ]
    )

    history = reader.fetch_transactions(TRADE_DATE, TRADE_DATE)

    assert history.coverage.transactions is False
    assert all(record.transaction is None for record in history.records)
    assert history.records[0].normalized_transaction_type == "reinvestment"
    assert history.records[1].normalized_transaction_type == "bought"


def test_zero_amount_dividend_adjustment_keeps_history_complete() -> None:
    adjustment = _transaction("adjustment", transaction_type="Dividend", amount="0", quantity="0")
    dividend = _transaction(
        "dividend", transaction_type="Qualified Dividend", amount="1.25", quantity="0"
    )
    reader, _ = _adapter([_response(_account_payload()), _response(_page([adjustment, dividend]))])

    history = reader.fetch_transactions(TRADE_DATE, TRADE_DATE)

    assert history.coverage.transactions is True
    assert [row.amount_usd for row in history.transactions] == [Decimal(0), Decimal("1.25")]
    assert all(
        row.transaction_kind == "DIVIDEND" and not row.is_acquisition
        for row in history.transactions
    )


def test_negative_amount_dividend_blocks_wash_history() -> None:
    dividend = _transaction(
        "negative-dividend", transaction_type="Dividend", amount="-1", quantity="0"
    )
    reader, _ = _adapter([_response(_account_payload()), _response(_page([dividend]))])

    history = reader.fetch_transactions(TRADE_DATE, TRADE_DATE)

    assert history.coverage.transactions is False
    assert history.transactions == ()
    assert history.records[0].transaction is None


@pytest.mark.parametrize(
    ("transaction_type", "amount"),
    [
        ("Interest Income", "1.25"),
        ("Deposit", "1.25"),
        ("Funds Received", "1.25"),
        ("Service Fee", "-1.25"),
    ],
)
def test_cash_activity_does_not_block_wash_history(transaction_type: str, amount: str) -> None:
    cash = _transaction(
        "cash-activity", transaction_type=transaction_type, amount=amount, ticker=None
    )
    reader, _ = _adapter([_response(_account_payload()), _response(_page([cash]))])

    history = reader.fetch_transactions(TRADE_DATE, TRADE_DATE)

    assert history.coverage.transactions is True
    assert history.records[0].wash_relevant is False
    assert history.transactions == ()


@pytest.mark.parametrize(
    ("transaction_type", "amount", "quantity"),
    [
        ("Stock Split", "0", "4"),
        ("Exchange Received In", "0", "1"),
        ("Exchange Delivered Out", "1.25", "1"),
        ("Stock Spin-Off", "0", "3"),
        ("Reorganization", "0", "3"),
        ("MISC", "-0.01", "0"),
        ("Security Sold", "4.25", "0"),
    ],
)
def test_non_trade_security_activity_is_not_a_purchase_or_sale(
    transaction_type: str, amount: str, quantity: str
) -> None:
    activity = _transaction(
        "non-trade", transaction_type=transaction_type, amount=amount, quantity=quantity
    )
    reader, _ = _adapter([_response(_account_payload()), _response(_page([activity]))])

    history = reader.fetch_transactions(TRADE_DATE, TRADE_DATE)

    assert history.coverage.transactions is True
    assert history.records[0].wash_relevant is False
    (transaction,) = history.transactions
    assert transaction.transaction_kind == "OTHER"
    assert transaction.is_acquisition is False


@pytest.mark.parametrize(
    ("quantity", "amount", "complete"),
    [("0.25", "4.25", True), ("0", "0", False), ("0.25", "-4.25", False)],
)
def test_security_sold_uses_normal_sale_validation(
    quantity: str, amount: str, complete: bool
) -> None:
    sale = _transaction("sale", transaction_type="Security Sold", amount=amount, quantity=quantity)
    reader, _ = _adapter([_response(_account_payload()), _response(_page([sale]))])

    history = reader.fetch_transactions(TRADE_DATE, TRADE_DATE)

    assert history.coverage.transactions is complete
    assert history.records[0].wash_relevant is True
    if complete:
        (transaction,) = history.transactions
        assert transaction.transaction_kind == "SELL"
        assert transaction.shares == Decimal("0.25")
    else:
        assert history.transactions == ()


def test_unknown_history_coverage_blocks_wash_clearance_but_retains_raw_fields() -> None:
    start = TRADE_DATE - timedelta(days=30)
    unknown_row = _transaction(
        "unsupported-event",
        transaction_type="Synthetic Unsupported Activity",
        extra={"unmodeled": {"token_like": "synthetic-not-a-secret"}},
    )
    reader, _ = _adapter([_response(_account_payload()), _response(_page([unknown_row]))])
    history = reader.fetch_transactions(start, TRADE_DATE)
    inputs = _wash_inputs(history)

    assert history.coverage.transactions is False
    assert history.records[0].source_fields["unmodeled"] == {"token_like": "synthetic-not-a-secret"}
    loss_sale = ProposedLotSale(
        "XYZ", "loss-lot", Decimal(1), Decimal(-5), "loss-group", TRADE_DATE
    )
    proposed_buy = ProposedBuy("XYZ", Decimal(1), "replacement", TRADE_DATE)
    assert "incomplete_acquisition_history" in assess_wash_sales(inputs, (loss_sale,))[0].reasons
    assert (
        "incomplete_executed_loss_history"
        in assess_proposed_buys(inputs, (proposed_buy,))[0].reasons
    )


def test_unsupported_transaction_security_type_keeps_history_incomplete() -> None:
    start = TRADE_DATE - timedelta(days=30)
    row = _transaction("synthetic-unsupported-security", security_type="synthetic-private-type")
    reader, _ = _adapter([_response(_account_payload()), _response(_page([row]))])

    history = reader.fetch_transactions(start, TRADE_DATE)

    assert history.coverage.transactions is False
