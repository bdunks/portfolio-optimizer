import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
import requests

from app.broker.debug_reads import Recorder, SessionName
from app.schemas import OrderLot, OrderReviewResponse
from tests.etrade_read_support import account, accounts, adapter, api_calls, raise_code, response

ACCOUNTS = accounts({**account("bound"), "accountId": "110"})
CLIENT = "A1234567890"
BUY = OrderReviewResponse(
    side="BUY",
    lots=[],
    full_position_exit=False,
    estimated_gain_usd=None,
    run_id="run",
    basket_revision=1,
    leg_id="leg",
    ticker="AAA",
    shares="1.001",
    estimated_unit_price_usd="50",
    estimated_notional_usd="50.05",
    quote_as_of=datetime(2026, 11, 5, 16, tzinfo=UTC),
    quote_status="CLOSING",
    proposed_trade_date=date(2026, 11, 5),
    cash_usd="100",
    settled_buying_power_usd="100",
)
LOTS = [OrderLot(lot_id="9007199254740993", shares="0.001"), OrderLot(lot_id="2", shares="1")]
SELL = BUY.model_copy(update={"side": "SELL", "lots": LOTS})
ALLOCATION = [{"id": 9007199254740993, "size": Decimal("0.001")}, {"id": 2, "size": 1}]


def preview(side: str = "BUY") -> dict[str, Any]:
    return {
        "accountId": "110",
        "orderType": "EQ",
        "PreviewIds": [{"previewId": 234}],
        "previewTime": 1800000000123,
        "totalOrderValue": Decimal("50.05000000000000001") if side == "BUY" else -50,
        "MessageList": {},
        "Disclosure": {"ahDisclosureFlag": False},
        "Order": [
            {
                "allOrNone": False,
                "priceType": "MARKET",
                "marketSession": "REGULAR",
                "orderTerm": "GOOD_FOR_DAY",
                "estimatedTotalAmount": Decimal("50.06") if side == "BUY" else -50,
                "Instrument": [
                    {
                        "Product": {"securityType": "EQ", "symbol": "AAA"},
                        "orderAction": side,
                        "quantityType": "QUANTITY",
                        "quantity": Decimal("1.001"),
                        "estimatedCommission": 0,
                        "estimatedFees": "0.01",
                    }
                ],
            }
        ],
    }


def test_preview_buy_preserves_terms_and_unknowns_and_records_without_auth(tmp_path: Path) -> None:
    data = preview()
    data["Order"][0]["messages"] = {
        "Message": [
            {"type": "WARNING", "code": 9012, "description": f"Check 110 bound {CLIENT} 234"}
        ]
    }
    reader, _, transport, _ = adapter(
        [response(ACCOUNTS), response({"PreviewOrderResponse": data})], configured="bound"
    )
    recorder = reader.recorder = Recorder(tmp_path)
    recorder.start(SessionName(name="preview"))
    preview_id, terms = reader.preview_order(BUY, CLIENT, "bound", reader.preview_session_id())
    assert preview_id == "234"
    assert terms.market_session == "REGULAR"
    assert terms.estimated_order_value_usd == "50.05000000000000001"
    assert terms.estimated_commission_usd == "0"
    assert terms.estimated_fees_usd == "0.01"
    assert terms.estimated_total_usd == "50.06"
    assert terms.preview_time == datetime(2027, 1, 15, 8, 0, 0, 123000, tzinfo=UTC)
    assert terms.messages == ["WARNING 9012: Check [redacted] [redacted] [redacted] [redacted]"]
    assert terms.disclosures == ["ahDisclosureFlag: False"]
    assert any("9012" in blocker for blocker in terms.blockers)
    _, call = api_calls(transport)
    assert call.method == "POST"
    assert call.url == "https://apisb.etrade.com/v1/accounts/bound/orders/preview.json"
    assert call.headers["Authorization"]
    assert isinstance(call.body, bytes)
    assert json.loads(call.body) == {
        "PreviewOrderRequest": {
            "orderType": "EQ",
            "clientOrderId": CLIENT,
            "Order": [
                {
                    "allOrNone": "false",
                    "priceType": "MARKET",
                    "marketSession": "REGULAR",
                    "orderTerm": "GOOD_FOR_DAY",
                    "Instrument": [
                        {
                            "Product": {"securityType": "EQ", "symbol": "AAA"},
                            "orderAction": "BUY",
                            "quantityType": "QUANTITY",
                            "quantity": "1.001",
                        }
                    ],
                }
            ],
        }
    }
    sid = UUID(str(recorder.session_id()))
    recorder.stop(sid)
    entry = recorder.reads(sid)[-1]
    assert entry["request"].startswith("POST /v1/accounts/[account]/orders/preview.json ")
    assert "PreviewOrderRequest" in entry["request"]
    assert "PreviewOrderResponse" in entry["body"]
    assert CLIENT not in str(entry)
    assert "234" not in entry["body"]
    assert "access-token-test" not in str(entry)


@pytest.mark.parametrize(
    ("kind", "description"),
    [("INFO_HOLD", "Review"), ("INFO", "FIFO will be applied to this order.")],
)
def test_preview_blocks_hold_or_explicit_fallback(kind: str, description: str) -> None:
    data = preview("SELL")
    data["Order"][0]["messages"] = {
        "Message": [{"type": kind, "code": 1234, "description": description}]
    }
    reader, *_ = adapter(
        [response(ACCOUNTS), response({"PreviewOrderResponse": data})], configured="bound"
    )
    _, terms = reader.preview_order(SELL, CLIENT, "bound", reader.preview_session_id())
    assert any("1234" in blocker for blocker in terms.blockers)


def test_preview_sell_order_value_uses_credit_sign_without_top_level_total() -> None:
    data = preview("SELL")
    del data["totalOrderValue"]
    data["Order"][0]["orderValue"] = "50.00"
    reader, *_ = adapter(
        [response(ACCOUNTS), response({"PreviewOrderResponse": data})], configured="bound"
    )
    _, terms = reader.preview_order(SELL, CLIENT, "bound", reader.preview_session_id())
    assert terms.estimated_order_value_usd == "-50"


@pytest.mark.parametrize("code", [7086, 7087, 9019])
def test_preview_sends_numeric_lot_sizes_and_blocks_fallback(code: int) -> None:
    data = preview("SELL")
    leg = data["Order"][0]["Instrument"][0]
    leg["messages"] = {"Message": [{"type": "INFO", "code": code, "description": "Review"}]}
    reader, _, transport, _ = adapter(
        [response(ACCOUNTS), response({"PreviewOrderResponse": data})], configured="bound"
    )
    _, terms = reader.preview_order(SELL, CLIENT, "bound", reader.preview_session_id())
    body = api_calls(transport)[-1].body
    assert isinstance(body, bytes)
    ticket = json.loads(body, parse_float=Decimal)["PreviewOrderRequest"]
    assert ticket["Order"][0]["Instrument"][0]["Lots"] == {"Lot": ALLOCATION}
    assert terms.estimated_total_usd == "-50"
    assert any(str(code) in blocker for blocker in terms.blockers)


@pytest.mark.parametrize("rows", [ALLOCATION[:1], [ALLOCATION[1], ALLOCATION[1]]])
def test_preview_blocks_conflicting_allocations(rows: list[dict[str, object]]) -> None:
    data = preview("SELL")
    data["Order"][0]["Instrument"][0]["lots"] = {"lot": rows}
    reader, *_ = adapter(
        [response(ACCOUNTS), response({"PreviewOrderResponse": data})], configured="bound"
    )
    _, terms = reader.preview_order(SELL, CLIENT, "bound", reader.preview_session_id())
    assert any("differ" in b for b in terms.blockers)


@pytest.mark.parametrize(
    ("lot_id", "shares"),
    [("02", "1"), ("1", "0.999"), ("2", "1.0001"), ("9007199254740993", "1"), (str(2**63), "1")],
)
def test_preview_unrepresentable_allocations_do_not_reach_broker(lot_id: str, shares: str) -> None:
    reader, *_ = adapter([], configured="bound")
    bad = SELL.model_copy(update={"lots": [LOTS[0], OrderLot(lot_id=lot_id, shares=shares)]})
    raise_code(
        lambda: reader.preview_order(bad, CLIENT, "bound", reader.preview_session_id()),
        "etrade_preview_ticket",
    )


@pytest.mark.parametrize(
    ("level", "change"),
    [
        ("preview", {"accountId": "111"}),
        ("preview", {"clientOrderId": "other"}),
        ("preview", {"PreviewIds": [{"previewId": 1}, {"previewId": 2}]}),
        ("preview", {"PreviewIds": [{"previewId": True}]}),
        ("preview", {"Order": []}),
        ("order", {"allOrNone": True}),
        ("order", {"priceType": "LIMIT"}),
        ("order", {"marketSession": "EXTENDED"}),
        ("order", {"orderTerm": "GOOD_UNTIL_CANCEL"}),
        ("order", {"Instrument": []}),
        ("order", {"limitPrice": 1}),
        ("order", {"reserveOrder": True}),
        ("order", {"estimatedFees": "1"}),
        ("preview", {"previewTime": True}),
        ("leg", {"quantity": "1"}),
        ("preview", {"previewTime": "0000000000000"}),
        ("preview", {"totalOrderValue": -50}),
        ("order", {"estimatedTotalAmount": "0"}),
        ("order", {"estimatedTotalAmount": "invalid"}),
        ("leg", {"orderValue": "50.05"}),
        ("leg", {"orderAction": "SELL"}),
        ("leg", {"Product": {"securityType": "EQ", "symbol": "BBB"}}),
        ("leg", {"estimatedFees": "NaN"}),
        ("leg", {"accountIdKey": "other"}),
        (
            "leg",
            {"messages": {"Message": [{"type": "ERROR", "code": 9019, "description": "Rejected"}]}},
        ),
        ("order", {"Error": {"code": 1}}),
        ("preview", {"Disclosure": "unreadable"}),
    ],
)
def test_preview_rejects_changed_or_ambiguous_responses(
    level: str, change: dict[str, object]
) -> None:
    data = preview()
    order = data["Order"][0]
    {"preview": data, "order": order, "leg": order["Instrument"][0]}[level].update(change)
    reader, *_ = adapter(
        [response(ACCOUNTS), response({"PreviewOrderResponse": data})], configured="bound"
    )
    raise_code(
        lambda: reader.preview_order(BUY, CLIENT, "bound", reader.preview_session_id()),
        "etrade_preview_invalid",
    )


@pytest.mark.parametrize(
    ("media_type", "body"),
    [
        ("application/xml", "<Error><code>123</code><message>Invalid quantity</message></Error>"),
        ("text/html", "<html><body>Bad request</body></html>"),
        ("text/plain", "Order rejected"),
        ("application/json", "Not actually JSON"),
    ],
)
def test_record_rejected_preview_as_text(tmp_path: Path, media_type: str, body: str) -> None:
    failure = response(
        status=400, content_type=f"{media_type}; charset=utf-8", raw_body=f"{body} {CLIENT} bound"
    )
    failure.headers["Set-Cookie"] = "private-cookie"
    reader, *_ = adapter([response(ACCOUNTS), failure], configured="bound")
    recorder = reader.recorder = Recorder(tmp_path)
    recorder.start(SessionName(name="preview"))
    raise_code(
        lambda: reader.preview_order(SELL, CLIENT, "bound", reader.preview_session_id()),
        "etrade_preview_http",
    )
    sid = UUID(str(recorder.session_id()))
    recorder.stop(sid)
    offline = Recorder(tmp_path)
    entry = offline.reads(sid)[-1]
    assert entry["outcome"] == "HTTP 400"
    assert entry["content_type"] == media_type
    assert entry["body"] == f"{body} [redacted] [redacted]"
    assert "private-cookie" not in str(entry)
    assert not offline.sessions()[0]["incomplete"]


@pytest.mark.parametrize(
    "failure", [requests.Timeout(), response(status=503), response(status=307)]
)
def test_preview_never_retries_or_redirects(failure: requests.Response | Exception) -> None:
    if isinstance(failure, requests.Response):
        failure.headers["Location"] = "https://invalid.example/"
    reader, _, transport, _ = adapter([response(ACCOUNTS), failure], configured="bound")
    raise_code(
        lambda: reader.preview_order(BUY, CLIENT, "bound", reader.preview_session_id()),
        "etrade_preview_transport" if isinstance(failure, Exception) else "etrade_preview_http",
    )
    assert [call.method for call in api_calls(transport)] == ["GET", "POST"]


def test_preview_rejects_duplicate_keys_before_interpreting_terms() -> None:
    raw = json.dumps({"PreviewOrderResponse": preview()}, default=str)
    raw = raw.replace('"quantity":', '"quantity":2,"quantity":')
    reader, *_ = adapter([response(ACCOUNTS), response(raw_body=raw)], configured="bound")
    raise_code(
        lambda: reader.preview_order(BUY, CLIENT, "bound", reader.preview_session_id()),
        "etrade_preview_invalid",
    )


def test_preview_preserves_explicit_broker_instant_not_a_trade_date() -> None:
    data = preview()
    data["previewTime"] = "2026-11-05T11:00:00-05:00"
    data["Order"][0]["Instrument"][0]["orderedQuantity"] = None
    reader, _, _, clock = adapter(
        [response(ACCOUNTS), response({"PreviewOrderResponse": data})], configured="bound"
    )
    _, terms = reader.preview_order(BUY, CLIENT, "bound", reader.preview_session_id())
    assert terms.preview_time == clock.now
    assert terms.execution_date is None


def test_preview_requires_bound_account_before_post() -> None:
    reader, *_ = adapter([response(ACCOUNTS)], configured="bound")
    raise_code(
        lambda: reader.preview_order(BUY, CLIENT, "other", reader.preview_session_id()),
        "etrade_preview_account",
    )


def test_preview_login_survives_renewal_not_reconnect_or_disconnect() -> None:
    token = response(raw_body="oauth_token=test&oauth_token_secret=fake")
    reader, oauth, _, clock = adapter(
        [token, response(ACCOUNTS), response({"PreviewOrderResponse": preview()}), token, token],
        configured="bound",
    )
    login = reader.preview_session_id()
    clock.now += timedelta(hours=2)
    preview_id, _ = reader.preview_order(BUY, CLIENT, "bound", login)
    assert preview_id == "234"
    assert reader.preview_session_id() == login
    assert reader.placement_account(login).account_id_key == "bound"
    oauth.start()
    oauth.verify("123456")
    assert reader.preview_session_id() != login
    raise_code(lambda: reader.placement_account(login), "etrade_preview_session")
    raise_code(lambda: reader.preview_order(BUY, CLIENT, "bound", login), "etrade_preview_session")
    oauth.close()
    raise_code(reader.preview_session_id, "etrade_auth_required")


def test_preview_reports_redacted_broker_error_without_approval() -> None:
    failure = response(
        {"Error": {"code": "QTY", "message": f"Check quantity for {CLIENT} on bound."}},
        status=400,
    )
    reader, *_ = adapter([response(ACCOUNTS), failure], configured="bound")
    error = raise_code(
        lambda: reader.preview_order(SELL, CLIENT, "bound", reader.preview_session_id()),
        "etrade_preview_rejected",
    )
    assert (
        error.message == "E*TRADE preview error QTY: Check quantity for [redacted] on [redacted]."
    )
    assert error.details == {
        "Error": {"code": "QTY", "message": "Check quantity for [redacted] on [redacted]."}
    }
