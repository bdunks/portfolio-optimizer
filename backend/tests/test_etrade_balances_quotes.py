from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import override
from urllib.parse import parse_qs, urlsplit

import pytest
import requests
from requests.adapters import BaseAdapter
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.broker.etrade_oauth import EtradeOAuthService
from app.broker.etrade_read import EtradeReadAdapter
from app.db.models import Account, Base, CurrentQuote
from app.domain.financial_inputs import QuoteInput
from app.schemas import PositionInput
from app.services.errors import AppError
from tests.etrade_read_support import FakePacingClock

ACCOUNT_KEY = "encoded-account-key"
ACCOUNT_ID = 123456789
NOW = datetime(2026, 11, 13, 16, 0, tzinfo=UTC)
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_NOW_SECONDS = int((NOW - _EPOCH).total_seconds())
_MISSING = object()


class FixedClock:
    def __init__(self, now: datetime = NOW) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


class StubAdapter(BaseAdapter):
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
        result = self.responses.pop(0)
        if isinstance(result, Exception):
            raise result
        if request.url is None:
            raise AssertionError("Fake request was missing its URL")
        result.request = request
        result.url = request.url
        return result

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
                raise TypeError("Synthetic JSON keys must be strings")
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
    configured_account_id_key: str | None = ACCOUNT_KEY,
    pacing_clock: FakePacingClock | None = None,
) -> tuple[EtradeReadAdapter, EtradeOAuthService, StubAdapter]:
    fixed_clock = FixedClock()
    transport = StubAdapter(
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
        clock=fixed_clock,
    )
    oauth.start()
    oauth.verify("123456")
    pacing_clock = pacing_clock or FakePacingClock()
    reader = EtradeReadAdapter(
        oauth,
        environment="sandbox",
        configured_account_id_key=configured_account_id_key,
        clock=fixed_clock,
        monotonic_clock=pacing_clock.monotonic,
        sleep=pacing_clock.sleep,
    )
    return reader, oauth, transport


def _account_payload(account_id: object = ACCOUNT_ID) -> dict[str, object]:
    return {
        "AccountListResponse": {
            "Accounts": {
                "Account": [
                    {
                        "accountIdKey": ACCOUNT_KEY,
                        "accountId": account_id,
                        "accountName": "Synthetic brokerage",
                        "institutionType": "BROKERAGE",
                        "accountType": "INDIVIDUAL",
                    }
                ]
            }
        }
    }


def _balance_payload(
    *,
    account_id: object = ACCOUNT_ID,
    as_of: object = 1_797_912_345_678,
    computed: dict[str, object] | None = None,
) -> dict[str, object]:
    return {
        "BalanceResponse": {
            "accountId": account_id,
            "asOfDate": as_of,
            "Computed": computed
            or {
                "cashBalance": Decimal("1234.567890123456789"),
                "settledCashForInvestment": Decimal("987.654321098765432"),
                "cashAvailableForInvestment": Decimal("7777.77"),
                "marginBalance": Decimal("8888.88"),
                "fundsWithdrawing": Decimal("9999.99"),
            },
        }
    }


def _position(ticker: str) -> PositionInput:
    return PositionInput(
        ticker=ticker,
        asset_type="EQUITY",
        shares=Decimal(1),
        market_value_usd=Decimal(10),
    )


def _candidate(ticker: str) -> str:
    return ticker


def _epoch_seconds(value: datetime) -> int:
    delta = value - _EPOCH
    return delta.days * 86_400 + delta.seconds


def _quote(
    ticker: str,
    *,
    date_time_utc: object = _NOW_SECONDS,
    status: object = "REALTIME",
    last: object = Decimal("10.02"),
) -> dict[str, object]:
    row: dict[str, object] = {
        "Product": {"symbol": ticker},
        "Fundamental": {"lastTrade": last},
        "quoteStatus": status,
    }
    if date_time_utc is not _MISSING:
        row["dateTimeUTC"] = date_time_utc
    return row


def _quote_payload(*rows: dict[str, object]) -> dict[str, object]:
    return {"QuoteResponse": {"QuoteData": list(rows)}}


def _api_calls(transport: StubAdapter) -> list[requests.PreparedRequest]:
    return transport.calls[2:]


def _request_url(request: requests.PreparedRequest) -> str:
    value = request.url
    if isinstance(value, bytes):
        return value.decode("ascii")
    if isinstance(value, str):
        return value
    raise AssertionError("Prepared request was missing its URL")


def _header_text(request: requests.PreparedRequest) -> str:
    value = request.headers["Authorization"]
    return value.decode("ascii") if isinstance(value, bytes) else value


def _raise_code(operation: Callable[[], object], code: str) -> AppError:
    assert callable(operation)
    with pytest.raises(AppError) as captured:
        operation()
    assert captured.value.code == code
    return captured.value


def test_order_funding_reports_holds_without_adjusting_cash_or_promoting_closing_quote() -> None:
    balance = _balance_payload(
        computed={
            "cashAvailableForInvestment": "100.00",
            "settledCashForInvestment": "100.00",
            "fundsWithheldFromPurchasePower": "3.50",
            "fundsWithheldFromWithdrawal": 0,
            "unSettledCashForInvestment": "7.25",
            "OpenCalls": {"cashCall": "-0.00"},
        }
    )
    response = balance["BalanceResponse"]
    assert isinstance(response, dict)
    response["Cash"] = {"fundsForOpenOrdersCash": "10.123456789012345678"}
    prior = NOW - timedelta(days=1)
    quote = _quote("AAA", date_time_utc=_epoch_seconds(prior), status="CLOSING")
    reader, _, _ = _adapter(
        [
            _response(_account_payload()),
            _response(status=204),
            _response(balance),
            _response(_quote_payload(quote)),
        ]
    )
    result = reader.check_funding("AAA")
    assert result.investable_cash_usd == result.settled_buying_power_usd == "100.00"
    assert result.open_order_cash_usd == "10.123456789012345678"
    assert result.withheld_purchase_power_usd == "3.50"
    assert result.withheld_withdrawal_usd == "0"
    assert result.unsettled_cash_usd == "7.25"
    assert result.cash_call_usd == "0.00"
    assert result.quote_status == "CLOSING"
    assert result.quote_as_of == prior


@pytest.mark.parametrize(
    ("field", "value", "code"),
    [
        ("Cash", [], "etrade_read_response_malformed"),
        ("OpenCalls", [], "etrade_read_response_malformed"),
        ("OpenCalls", {"cashCall": "NaN"}, "etrade_read_quantity_invalid"),
    ],
)
def test_order_funding_rejects_malformed_balance_evidence(
    field: str, value: object, code: str
) -> None:
    balance = _balance_payload()
    response = balance["BalanceResponse"]
    assert isinstance(response, dict)
    parent = response if field == "Cash" else response["Computed"]
    parent[field] = value
    reader, _, _ = _adapter(
        [_response(_account_payload()), _response(status=204), _response(balance)]
    )
    _raise_code(lambda: reader.check_funding("AAA"), code)


@pytest.mark.parametrize("missing", [True, False])
def test_order_funding_keeps_quote_gaps_and_source_times_explicit(missing: bool) -> None:
    quotes = (
        _response(status=204)
        if missing
        else _response(_quote_payload(_quote("AAA", date_time_utc=_MISSING, status="DELAYED")))
    )
    reader, _, _ = _adapter(
        [
            _response(_account_payload()),
            _response(status=204),
            _response(_balance_payload()),
            quotes,
        ]
    )
    result = reader.check_funding("AAA")
    assert result.balance_as_of == _EPOCH + timedelta(milliseconds=1_797_912_345_678)
    assert result.balance_observed_at == result.quote_observed_at == NOW
    assert result.quote_as_of is None
    assert result.quote_quality == ("missing" if missing else "unusable")
    assert result.last_trade_usd == (None if missing else "10.02")
    assert result.quote_status == (None if missing else "DELAYED")


def test_order_funding_accepts_null_key_and_preserves_zero_scale_without_blank_status() -> None:
    balance = _balance_payload(
        computed={"cashAvailableForInvestment": "-0.00", "settledCashForInvestment": "-0.000"}
    )
    response = balance["BalanceResponse"]
    assert isinstance(response, dict)
    response["accountIdKey"] = None
    cash: dict[str, object] = {"fundsForOpenOrdersCash": None}
    response["Cash"] = cash
    reader, _, _ = _adapter(
        [
            _response(_account_payload()),
            _response(status=204),
            _response(balance),
            _response(_quote_payload(_quote("AAA", status="  ", last="-0.0000"))),
        ]
    )
    result = reader.check_funding("AAA")
    assert result.investable_cash_usd == "0.00"
    assert result.settled_buying_power_usd == "0.000"
    assert result.open_order_cash_usd is None
    assert result.withheld_purchase_power_usd is None
    assert result.withheld_withdrawal_usd is None
    assert result.unsettled_cash_usd is None
    assert result.cash_call_usd is None
    assert result.last_trade_usd == "0.0000"
    assert result.quote_quality == "unusable"
    assert result.quote_status is None


def test_order_funding_rejects_non_string_quote_status() -> None:
    reader, _, _ = _adapter(
        [
            _response(_account_payload()),
            _response(status=204),
            _response(_balance_payload()),
            _response(_quote_payload(_quote("AAA", status=False))),
        ]
    )
    _raise_code(lambda: reader.check_funding("AAA"), "etrade_read_quotes_malformed")


@pytest.mark.parametrize(
    ("key", "code"),
    [
        ("other", "etrade_read_balance_account_mismatch"),
        ("", "etrade_read_account_id_invalid"),
    ],
)
def test_order_funding_rejects_invalid_balance_key_before_quote(key: str, code: str) -> None:
    balance = _balance_payload()
    response = balance["BalanceResponse"]
    assert isinstance(response, dict)
    response["accountIdKey"] = key
    reader, _, _ = _adapter(
        [_response(_account_payload()), _response(status=204), _response(balance)]
    )
    _raise_code(lambda: reader.check_funding("AAA"), code)


def test_balances_preserve_exact_distinct_values_identity_metadata_and_never_publish() -> None:
    quote_response = _quote_payload(_quote("AAA"))
    reader, _, transport = _adapter(
        [
            _response(_account_payload()),
            _response(_balance_payload()),
            _response(quote_response),
        ]
    )
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    try:
        balances = reader.fetch_balances()
        coverage = reader.get_quotes([_position("AAA")], [])

        assert balances.account.account_id_key == ACCOUNT_KEY
        assert balances.account.account_id == str(ACCOUNT_ID)
        assert balances.cash_usd == Decimal("7777.77")
        assert balances.settled_cash_for_investment_usd == Decimal("987.654321098765432")
        assert balances.cash_usd != balances.settled_cash_for_investment_usd
        assert balances.as_of_source == 1_797_912_345_678
        assert balances.as_of == _EPOCH + timedelta(milliseconds=balances.as_of_source)
        assert balances.received_at == NOW
        computed_source = balances.source_fields["Computed"]
        assert isinstance(computed_source, Mapping)
        assert computed_source["cashAvailableForInvestment"] == balances.cash_usd
        assert computed_source["settledCashForInvestment"] == (
            balances.settled_cash_for_investment_usd
        )
        assert coverage.complete
        assert coverage.as_quote_inputs(1)[0].last_usd == Decimal("10.02")

        calls = _api_calls(transport)
        assert len(calls) == 3
        assert calls[0].url == "https://apisb.etrade.com/v1/accounts/list"
        assert calls[1].url == (
            "https://apisb.etrade.com/v1/accounts/encoded-account-key/balance"
            "?instType=BROKERAGE&realTimeNAV=true"
        )
        assert urlsplit(_request_url(calls[2])).path == "/v1/market/quote/AAA"
        assert parse_qs(urlsplit(_request_url(calls[2])).query) == {
            "detailFlag": ["FUNDAMENTAL"],
            "skipMiniOptionsCheck": ["true"],
            "overrideSymbolCount": ["true"],
        }
        assert all(call.method == "GET" for call in calls)
        assert all(_header_text(call).startswith("OAuth ") for call in calls)
        assert all("access-secret-test" not in str(call.headers) for call in calls)

        with Session(engine) as session:
            assert session.scalars(select(Account)).all() == []
            assert session.scalars(select(CurrentQuote)).all() == []
    finally:
        engine.dispose()


def test_balance_identity_mismatch_and_missing_identity_fail_closed() -> None:
    mismatch, _, mismatch_transport = _adapter(
        [_response(_account_payload()), _response(_balance_payload(account_id=999))]
    )
    _raise_code(mismatch.fetch_balances, "etrade_read_balance_account_mismatch")
    assert len(_api_calls(mismatch_transport)) == 2

    missing_account = dict(_account_payload())
    account_list = missing_account["AccountListResponse"]
    assert isinstance(account_list, dict)
    accounts = account_list["Accounts"]
    assert isinstance(accounts, dict)
    rows = accounts["Account"]
    assert isinstance(rows, list)
    rows[0].pop("accountId")
    missing, _, missing_transport = _adapter([_response(missing_account)])
    _raise_code(missing.fetch_balances, "etrade_read_balance_account_identity_missing")
    assert len(_api_calls(missing_transport)) == 1


def test_balance_without_broker_as_of_uses_receipt_time_and_investable_cash() -> None:
    payload = _balance_payload()
    response = payload["BalanceResponse"]
    assert isinstance(response, dict)
    response.pop("asOfDate")
    computed = response["Computed"]
    assert isinstance(computed, dict)
    computed["cashBalance"] = Decimal("-14945.0112")
    computed["cashAvailableForInvestment"] = Decimal("17587.6688")
    computed["settledCashForInvestment"] = Decimal("17587.6688")
    reader, _, _ = _adapter([_response(_account_payload()), _response(payload)])

    balance = reader.fetch_balances()

    assert balance.cash_usd == Decimal("17587.6688")
    assert balance.settled_cash_for_investment_usd == Decimal("17587.6688")
    assert balance.as_of_source is None
    assert balance.as_of == balance.received_at == NOW
    assert balance.source_fields["Computed"] == computed


@pytest.mark.parametrize(
    ("payload", "expected_code"),
    [
        ({"balanceResponse": {}}, "etrade_read_balances_malformed"),
        (
            _balance_payload(computed={"settledCashForInvestment": Decimal(1)}),
            "etrade_read_balance_field_missing",
        ),
        (
            _balance_payload(as_of="1797912345678"),
            "etrade_read_balance_as_of_invalid",
        ),
        (
            _balance_payload(as_of=Decimal("1797912345678.5")),
            "etrade_read_balance_as_of_invalid",
        ),
        (
            _balance_payload(
                computed={"cashAvailableForInvestment": "NaN", "settledCashForInvestment": "1"}
            ),
            "etrade_read_quantity_invalid",
        ),
    ],
)
def test_balance_required_documented_shape_and_values_are_validated(
    payload: dict[str, object], expected_code: str
) -> None:
    reader, _, _ = _adapter([_response(_account_payload()), _response(payload)])
    _raise_code(reader.fetch_balances, expected_code)


def test_quote_batches_have_independent_pacing_after_account_reads() -> None:
    clock = FakePacingClock()
    reader, _, _ = _adapter(
        [_response(_account_payload()), _response(status=204), _response(status=204)],
        pacing_clock=clock,
    )
    reader.list_accounts()
    reader.get_quotes((), [f"Q{i:02d}" for i in range(51)])
    assert clock.sleeps == pytest.approx([0.1])


def test_quote_union_batches_at_fifty_and_preserves_quote_metadata() -> None:
    held_symbols = [f"H{index:02d}" for index in range(50)]
    first_batch = [_quote(symbol) for symbol in held_symbols]
    reader, _, transport = _adapter(
        [
            _response(_quote_payload(*first_batch)),
            _response(_quote_payload(_quote("REPLACEMENT"))),
        ]
    )
    held = [_position(symbol) for symbol in held_symbols]
    candidates = [
        _candidate("H00"),
        _candidate("REPLACEMENT"),
    ]

    result = reader.get_quotes(held, candidates)

    assert result.complete
    assert result.requested_symbols == (*held_symbols, "REPLACEMENT")

    assert len(result.records) == 51
    batch_sizes = [
        len(urlsplit(_request_url(call)).path.rsplit("/", maxsplit=1)[-1].split(","))
        for call in _api_calls(transport)
    ]
    assert batch_sizes == [50, 1]
    assert all(
        parse_qs(urlsplit(_request_url(call)).query)
        == {
            "detailFlag": ["FUNDAMENTAL"],
            "skipMiniOptionsCheck": ["true"],
            "overrideSymbolCount": ["true"],
        }
        for call in _api_calls(transport)
    )
    assert all(_header_text(call).startswith("OAuth ") for call in _api_calls(transport))
    record = result.records[-1]
    assert record.ticker == "REPLACEMENT"
    assert record.quote_status_source == "REALTIME"
    assert record.date_time_utc_source == _NOW_SECONDS
    assert record.as_of == NOW
    assert record.last_usd == Decimal("10.02")

    quote_input = result.as_quote_inputs(4)[-1]
    assert isinstance(quote_input, QuoteInput)
    assert quote_input.source == "ETRADE"
    assert quote_input.quality == "good"
    assert quote_input.sync_generation == 4
    assert quote_input.last_usd == Decimal("10.02")


def test_empty_missing_and_unusable_quote_coverage_is_explicit() -> None:
    empty_reader, _, empty_transport = _adapter([])
    empty = empty_reader.get_quotes([], [])
    assert empty.complete
    assert empty.requested_symbols == ()
    assert empty.records == ()
    assert _api_calls(empty_transport) == []

    reader, _, _ = _adapter(
        [
            _response(
                _quote_payload(
                    _quote("PRESENT"),
                    _quote("NO-TIME", date_time_utc=_MISSING),
                )
            )
        ]
    )
    result = reader.get_quotes(
        [_position("PRESENT"), _position("MISSING"), _position("NO-TIME")], []
    )
    assert not result.complete
    assert result.missing_symbols == ("MISSING",)
    assert result.unusable_symbols == ("NO-TIME",)
    assert result.records[1].as_of is None
    assert result.records[1].date_time_utc_source is None
    assert [quote.ticker for quote in result.as_quote_inputs(4)] == ["PRESENT"]


def test_bad_quote_timestamps_fail_closed() -> None:
    cases: list[tuple[object, str]] = [
        ("not-an-epoch", "unusable"),
        (0, "unusable"),
        (-1, "unusable"),
        (Decimal("1797912345.5"), "unusable"),
        (_MISSING, "unusable"),
    ]
    for index, (raw_time, expected_quality) in enumerate(cases):
        reader, _, _ = _adapter(
            [_response(_quote_payload(_quote(f"Q{index}", date_time_utc=raw_time)))]
        )
        coverage = reader.get_quotes([_position(f"Q{index}")], [])
        record = coverage.records[0]
        assert record.date_time_utc_source == (None if raw_time is _MISSING else raw_time)
        assert record.quality == expected_quality
        assert coverage.complete is (expected_quality == "good")


def test_nonpositive_and_missing_last_trade_prices_are_unusable() -> None:
    rows = (
        _quote("ZERO", last=Decimal(0)),
        _quote("NO-PRICE", last=None),
    )
    reader, _, _ = _adapter([_response(_quote_payload(*rows))])
    result = reader.get_quotes([_position("ZERO"), _position("NO-PRICE")], [])

    assert not result.complete
    assert result.unusable_symbols == ("ZERO", "NO-PRICE")
    assert all(record.quality == "unusable" for record in result.records)
    assert result.records[0].last_usd == Decimal(0)

    rejected_quote = result.records[0].as_quote_input(4)
    assert rejected_quote is not None
    assert rejected_quote.quality == "unusable"


def test_duplicate_foreign_malformed_and_batch_cap_responses_fail_closed() -> None:
    duplicate_reader, _, _ = _adapter([_response(_quote_payload(_quote("AAA"), _quote("AAA")))])
    _raise_code(
        lambda: duplicate_reader.get_quotes([_position("AAA")], []),
        "etrade_read_duplicate_quote",
    )

    foreign_reader, _, _ = _adapter([_response(_quote_payload(_quote("OTHER")))])
    _raise_code(
        lambda: foreign_reader.get_quotes([_position("AAA")], []),
        "etrade_read_quote_symbol_foreign",
    )

    malformed_reader, _, _ = _adapter(
        [_response(_quote_payload({"Product": {"symbol": "AAA"}, "Fundamental": {}}))]
    )
    _raise_code(
        lambda: malformed_reader.get_quotes([_position("AAA")], []),
        "etrade_read_quote_price_missing",
    )

    bad_price_reader, _, _ = _adapter(
        [
            _response(
                _quote_payload(
                    _quote("AAA", last="not-money"),
                )
            )
        ]
    )
    _raise_code(
        lambda: bad_price_reader.get_quotes([_position("AAA")], []),
        "etrade_read_quantity_invalid",
    )

    bounded_reader, _, bounded_transport = _adapter([])
    excessive = [_position(f"X{index:04d}") for index in range(5001)]
    _raise_code(
        lambda: bounded_reader.get_quotes(excessive, []),
        "etrade_read_quote_batch_limit",
    )
    assert _api_calls(bounded_transport) == []


@pytest.mark.parametrize("failure_kind", ["rate-limit", "timeout", "malformed"])
def test_later_quote_batch_failure_returns_no_partial_coverage_after_bounded_retries(
    failure_kind: str,
) -> None:
    first_batch = [_quote(f"B{index:02d}") for index in range(50)]
    if failure_kind == "rate-limit":
        failures: list[requests.Response | Exception] = [_response(status=429) for _ in range(3)]
    elif failure_kind == "timeout":
        failures = [requests.Timeout("synthetic timeout") for _ in range(3)]
    else:
        failures = [_response({"QuoteResponse": {}})]
    reader, _, transport = _adapter([_response(_quote_payload(*first_batch)), *failures])
    held = [_position(f"B{index:02d}") for index in range(50)] + [_position("LAST")]

    expected_code = {
        "rate-limit": "etrade_read_http_error",
        "timeout": "etrade_read_transport_error",
        "malformed": "etrade_read_quotes_malformed",
    }[failure_kind]
    _raise_code(lambda: reader.get_quotes(held, []), expected_code)
    assert len(_api_calls(transport)) == 1 + len(failures)
