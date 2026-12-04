from __future__ import annotations

import logging
from datetime import UTC, datetime
from decimal import Decimal, localcontext
from itertools import pairwise
from urllib.parse import parse_qs, urlsplit

import pytest
import requests

from tests.etrade_read_support import (
    FakePacingClock,
    FixedClock,
)
from tests.etrade_read_support import PaginationMarkers as _PaginationMarkers
from tests.etrade_read_support import account as _account
from tests.etrade_read_support import accounts as _accounts
from tests.etrade_read_support import adapter as _adapter
from tests.etrade_read_support import api_calls as _api_calls
from tests.etrade_read_support import detail as _detail
from tests.etrade_read_support import header_text as _header_text
from tests.etrade_read_support import lot as _lot
from tests.etrade_read_support import portfolio as _portfolio
from tests.etrade_read_support import position as _position
from tests.etrade_read_support import raise_code as _raise_code
from tests.etrade_read_support import response as _response


def test_configured_account_paginates_and_always_fetches_detail_lots() -> None:
    clock = FixedClock(datetime(2026, 11, 5, 16, 0, tzinfo=UTC))
    inline = _lot(
        "lot-exact-40",
        Decimal(40),
        available=Decimal(0),
        total_cost=Decimal("255.87"),
        acquired_ms=1772168400000,
        price=Decimal("6.3967"),
        totalCostForGainPct=Decimal("255.868"),
        adjPrice=Decimal(0),
        orderNo=0,
    )
    page_one = _portfolio(
        [_position("AAA", "101", Decimal(40), inline_lots=[inline])],
        account_key="chosen-account",
        totalNoOfPages=2,
        nextPageNo=2,
    )
    page_two = _portfolio(
        [_position("BBB", "102", Decimal("0.5"), asset_type="ETF")],
        account_key="chosen-account",
        totalNoOfPages=2,
    )
    detail_one = _detail(inline)
    detail_two = _detail(
        _lot(
            "lot-fractional",
            Decimal("0.5"),
            available=Decimal("0.25"),
            total_cost=Decimal("1.2345"),
        )
    )
    reader, oauth, transport, clock = _adapter(
        [
            _response(
                _accounts(
                    _account("other-account"),
                    _account("chosen-account"),
                    _account("retirement", account_type="IRA"),
                )
            ),
            _response(page_one),
            _response(detail_one),
            _response(page_two),
            _response(detail_two),
        ],
        configured="chosen-account",
        clock=clock,
    )
    clock.now = datetime(2026, 11, 5, 16, 1, tzinfo=UTC)

    result = reader.fetch_portfolio_with_lots()

    assert result.account.account_id_key == "chosen-account"
    assert result.account.display_name == "Synthetic chosen-account"
    assert [position.ticker for position in result.positions] == ["AAA", "BBB"]
    assert result.positions[0].broker_position_id == "101"
    assert result.positions[0].broker_product_id == '{"symbol":"AAA","typeCode":"EQUITY"}'
    assert result.positions[0].asset_type == "EQUITY"
    assert result.positions[0].cusip == "123456789"
    assert result.positions[0].isin == "US1234567890"
    assert result.positions[1].asset_type == "ETF"
    assert result.positions[1].broker_product_id == '{"symbol":"BBB","typeCode":"EQUITY"}'
    assert result.positions[1].shares == Decimal("0.5")
    assert [lot.broker_lot_id for lot in result.lots] == ["lot-exact-40", "lot-fractional"]
    first, second = result.lots
    assert first.shares == Decimal(40)
    assert first.available_shares == Decimal(0)
    assert first.reserved_shares == Decimal(40)
    assert first.broker_total_cost_usd == Decimal("255.87")
    assert first.adjusted_unit_basis_usd == Decimal("6.39675")
    assert first.adjusted_unit_basis_usd * first.shares != Decimal("255.87") * Decimal("6.3967")
    assert first.acquired_date.isoformat() == "2026-02-27"
    assert first.broker_acquired_date_source == '{"type":"integer","value":"1772168400000"}'
    assert second.shares == Decimal("0.5")
    assert first.ticker == "AAA"
    assert second.ticker == "BBB"
    assert second.available_shares == Decimal("0.25")
    assert second.reserved_shares == Decimal("0.25")
    assert second.adjusted_unit_basis_usd == Decimal("2.469")
    assert all(isinstance(item, type(result.positions[0])) for item in result.positions)
    assert all(lot.source == "ETRADE" for lot in result.lots)
    assert result.as_of == datetime(2026, 11, 5, 16, 1, tzinfo=UTC)
    assert result.positions[0].as_of == result.as_of
    assert result.positions[1].broker_position_id == "102"
    assert first.as_of == result.as_of
    assert oauth.status()["last_activity_at"] == datetime(2026, 11, 5, 16, 1, tzinfo=UTC)

    calls = _api_calls(transport)
    assert len(calls) == 5
    assert calls[0].url == "https://apisb.etrade.com/v1/accounts/list"
    portfolio_urls = [str(call.url) for call in calls if "/portfolio?" in str(call.url)]
    assert len(portfolio_urls) == 2
    assert parse_qs(urlsplit(portfolio_urls[0]).query) == {
        "sortBy": ["SYMBOL"],
        "sortOrder": ["ASC"],
        "count": ["200"],
        "pageNumber": ["1"],
    }
    assert parse_qs(urlsplit(portfolio_urls[1]).query)["pageNumber"] == ["2"]
    assert calls[2].url == "https://apisb.etrade.com/v1/accounts/chosen-account/portfolio/101"
    assert calls[4].url == "https://apisb.etrade.com/v1/accounts/chosen-account/portfolio/102"
    assert all(call.method == "GET" for call in calls)
    assert all(_header_text(call.headers.get("Accept")) == "application/json" for call in calls)
    assert all(
        _header_text(call.headers.get("Authorization")).startswith("OAuth ") for call in calls
    )
    assert all("access-secret-test" not in str(call.headers) for call in calls)


def test_unique_brokerage_account_supports_singleton_wrappers_and_empty_holdings() -> None:
    account_payload = {
        "AccountListResponse": {
            "Accounts": {"Account": _account("unique-brokerage")},
        }
    }
    empty_positions: list[dict[str, object]] = []
    portfolio_payload = {
        "PortfolioResponse": {
            "AccountPortfolio": {"Position": empty_positions, "totalNoOfPages": 1},
        }
    }
    reader, _, transport, _ = _adapter([_response(account_payload), _response(portfolio_payload)])

    result = reader.fetch_portfolio_with_lots()

    assert result.account.account_id_key == "unique-brokerage"
    assert result.positions == ()
    assert result.lots == ()
    assert len(_api_calls(transport)) == 2


def test_previous_binding_selects_one_account_and_accepts_documented_key_casing() -> None:
    accounts = _accounts(_account("first"), _account("previous"))
    position = _position(
        "AAA", "123", Decimal(1), product_id={"symbol": "AAA", "typeCode": "EQUITY"}
    )
    position["product"] = position.pop("Product")
    portfolio = {
        "PortfolioResponse": {
            "accountPortfolio": {
                "position": position,
                "accountIdKey": "previous",
            }
        }
    }
    detail = _detail(_lot("lot-123", Decimal(1), total_cost=Decimal("7.25")))
    reader, _, transport, _ = _adapter(
        [_response(accounts), _response(portfolio), _response(detail)]
    )

    result = reader.fetch_portfolio_with_lots(previously_bound_account_id_key="previous")

    assert result.account.account_id_key == "previous"
    assert result.positions[0].broker_product_id == '{"symbol":"AAA","typeCode":"EQUITY"}'
    assert (
        _api_calls(transport)[2].url
        == "https://apisb.etrade.com/v1/accounts/previous/portfolio/123"
    )


@pytest.mark.parametrize(
    "classification",
    [
        {"securityType": "synthetic-private-type"},
        {"securityType": "EQ", "securitySubType": "synthetic-private-type"},
        {"securityType": "EQ", "securitySubType": None},
        {"securityType": "EQ", "securitySubType": ""},
        {"securityType": "EQ", "securitySubType": " "},
        {"securityType": 1},
        {"securityType": "ETF"},
        {"SecurityType": "EQ"},
        {"assetType": "EQUITY", "securityTypeDisplay": "Equity"},
        {},
    ],
)
def test_unsupported_position_classification_is_retained_as_unclassified(
    classification: dict[str, object],
) -> None:
    position = _position("AAA", "123", Decimal(1))
    product = position["Product"]
    assert isinstance(product, dict)
    product.pop("securityType", None)
    product.pop("securitySubType", None)
    product.update(classification)
    reader, _, _, _ = _adapter(
        [
            _response(_accounts(_account("one"))),
            _response(_portfolio(position)),
            _response(
                _detail(_lot("synthetic-unclassified-lot", Decimal(1), total_cost=Decimal(10)))
            ),
        ]
    )

    snapshot = reader.fetch_portfolio_with_lots()

    assert snapshot.positions[0].asset_type == "UNCLASSIFIED"
    assert snapshot.positions[0].broker_position_id == "123"
    assert [lot.broker_lot_id for lot in snapshot.lots] == ["synthetic-unclassified-lot"]


@pytest.mark.parametrize(
    ("exception_type", "expected_calls"),
    [
        (requests.Timeout, 5),
        (requests.ConnectionError, 5),
        (requests.RequestException, 3),
    ],
)
def test_position_detail_transport_error_is_sanitized(
    exception_type: type[requests.RequestException],
    expected_calls: int,
    caplog: pytest.LogCaptureFixture,
) -> None:
    failures = [
        exception_type("synthetic-private-url-and-response") for _ in range(expected_calls - 2)
    ]
    reader, _, transport, _ = _adapter(
        [
            _response(_accounts(_account("one"))),
            _response(_portfolio(_position("AAA", "123", Decimal(1)))),
            *failures,
        ]
    )

    caplog.set_level(logging.WARNING, logger="uvicorn.error.etrade_read")
    error = _raise_code(lambda: reader.fetch_portfolio_with_lots(), "etrade_read_transport_error")

    assert error.status_code == 502
    assert error.message == "E*TRADE position-lots read failed."
    assert error.details == {}
    assert "synthetic-private-url-and-response" not in str(error)
    assert (
        f"E*TRADE upstream: GET https://apisb.etrade.com/v1/accounts/one/portfolio/123 -> "
        f"{exception_type.__name__} after 0.00s: synthetic-private-url-and-response"
        in caplog.messages
    )
    assert len(_api_calls(transport)) == expected_calls


def test_response_body_is_logged_once_at_debug_before_validation(
    caplog: pytest.LogCaptureFixture,
) -> None:
    success_body = b'{"AccountListResponse":{"Accounts":{"Account":'
    success_body += b'{"accountIdKey":"one","accountName":"Synthetic",'
    success_body += b'"accountType":"INDIVIDUAL","institutionType":"BROKERAGE"}}}}'
    success = _response(raw_body=success_body.decode())
    failure_info = _response(status=500)
    failure_info._content = b"\xff\x00 private-error-body"
    failure_info.headers["X-Request-Id"] = "req-500-info"
    failure_debug = _response(status=500)
    failure_debug._content = b"\xff\x00 private-error-body"
    failure_debug.headers["X-Request-Id"] = "req-500-debug"

    reader, _, _, _ = _adapter([success])
    caplog.set_level(logging.INFO, logger="uvicorn.error.etrade_read")
    assert reader.list_accounts()[0].account_id_key == "one"
    assert (
        "E*TRADE upstream: GET https://apisb.etrade.com/v1/accounts/list -> HTTP 200"
        in caplog.messages
    )
    assert "Synthetic" not in caplog.text
    assert "response headers" not in caplog.text

    reader, _, _, _ = _adapter([_response(raw_body=success_body.decode())])
    caplog.clear()
    caplog.set_level(logging.DEBUG, logger="uvicorn.error.etrade_read")
    assert reader.list_accounts()[0].account_id_key == "one"
    assert caplog.text.count(repr(success_body)) == 1
    assert "response headers" not in caplog.text

    reader, _, _, _ = _adapter([failure_info])
    caplog.clear()
    caplog.set_level(logging.INFO, logger="uvicorn.error.etrade_read")
    error = _raise_code(lambda: reader.list_accounts(), "etrade_read_http_error")
    assert error.status_code == 502
    assert "response headers" not in caplog.text
    assert "req-500-info" not in caplog.text

    reader, _, _, _ = _adapter([failure_debug])
    caplog.clear()
    caplog.set_level(logging.DEBUG, logger="uvicorn.error.etrade_read")
    error = _raise_code(lambda: reader.list_accounts(), "etrade_read_http_error")

    assert error.status_code == 502
    assert caplog.text.count(repr(failure_debug.content)) == 1
    assert (
        "E*TRADE upstream: GET https://apisb.etrade.com/v1/accounts/list -> HTTP 500"
        in caplog.messages
    )
    assert "E*TRADE read accounts HTTP 500 response headers:" in caplog.text
    assert "req-500-debug" in caplog.text
    assert "E*TRADE read accounts HTTP 500 response body" in caplog.text


def test_product_identity_remains_optional_and_undocumented_casing_is_ignored() -> None:
    position = _position("AAA", "123", Decimal(1))
    product = position["Product"]
    assert isinstance(product, dict)
    product["ProductId"] = product.pop("productId")
    reader, _, _, _ = _adapter(
        [
            _response(_accounts(_account("one"))),
            _response(_portfolio(position)),
            _response(_detail(_lot("lot-123", Decimal(1)))),
        ]
    )

    result = reader.fetch_portfolio_with_lots()

    assert result.positions[0].broker_product_id is None


@pytest.mark.parametrize(
    ("accounts", "configured", "previous", "expected_code"),
    [
        (
            (_account("ira", institution_type="OTHER"),),
            None,
            None,
            "etrade_read_no_brokerage_account",
        ),
        ((_account("one"), _account("two")), None, None, "etrade_read_account_ambiguous"),
        ((_account("one"),), "missing", None, "etrade_read_account_not_found"),
        ((_account("one"),), "one", "two", "etrade_read_account_binding_mismatch"),
        (
            (_account("ira", institution_type="OTHER"),),
            "ira",
            None,
            "etrade_read_account_not_brokerage",
        ),
    ],
)
def test_account_resolution_fails_closed(
    accounts: tuple[dict[str, object], ...],
    configured: str | None,
    previous: str | None,
    expected_code: str,
) -> None:
    reader, _, transport, _ = _adapter([_response(_accounts(*accounts))], configured=configured)

    _raise_code(
        lambda: reader.fetch_portfolio_with_lots(previously_bound_account_id_key=previous),
        expected_code,
    )

    assert len(_api_calls(transport)) == 1
    assert str(_api_calls(transport)[0].url).endswith("/accounts/list")


@pytest.mark.parametrize(
    ("nickname", "expected"),
    [
        (None, "E*TRADE account"),
        ("  ", "E*TRADE account"),
        ({"private": "synthetic-broker-value"}, "E*TRADE account"),
        (" My nickname ", "My nickname"),
    ],
)
def test_account_nickname_is_only_a_display_label(nickname: object, expected: str) -> None:
    account = _account("one")
    account["accountName"] = nickname
    reader, _, _, _ = _adapter([_response(_accounts(account))])

    (candidate,) = reader.list_accounts()

    assert candidate.display_name == expected
    assert candidate.account_id_key == "one"
    assert candidate.account_type == "INDIVIDUAL"


@pytest.mark.parametrize("field", ["accountType", "institutionType"])
@pytest.mark.parametrize("invalid_value", [None, "", {"private": "synthetic-broker-value"}])
def test_invalid_account_text_reports_only_the_field_name(
    field: str, invalid_value: object
) -> None:
    account = _account("one")
    if invalid_value is None:
        del account[field]
    else:
        account[field] = invalid_value
    reader, _, transport, _ = _adapter([_response(_accounts(account))], configured="one")

    error = _raise_code(lambda: reader.fetch_portfolio_with_lots(), "etrade_read_field_missing")

    assert error.status_code == 422
    assert error.message == f"E*TRADE {field} field is missing or invalid."
    assert len(_api_calls(transport)) == 1


def test_missing_configured_account_does_not_select_another_eligible_account() -> None:
    reader, _, transport, _ = _adapter(
        [_response(_accounts(_account("first"), _account("second")))],
        configured="not-returned",
    )

    _raise_code(lambda: reader.fetch_portfolio_with_lots(), "etrade_read_account_not_found")

    assert len(_api_calls(transport)) == 1


@pytest.mark.parametrize(
    ("markers", "expected_code"),
    [
        ({"totalNoOfPages": 2, "totalPages": 3}, "etrade_read_pagination_conflict"),
        ({"nextPageNo": 1}, "etrade_read_pagination_repeated"),
        (
            {
                "next": "https://api.etrade.com/v1/accounts/not-this/portfolio?pageNumber=2",
                "nextPageNo": 3,
            },
            "etrade_read_pagination_conflict",
        ),
        ({"nextPageNo": 3}, "etrade_read_pagination_invalid"),
        ({"totalNoOfPages": 1, "nextPageNo": 2}, "etrade_read_pagination_conflict"),
    ],
)
def test_portfolio_pagination_marker_contradictions_are_rejected(
    markers: _PaginationMarkers, expected_code: str
) -> None:
    reader, _, transport, _ = _adapter(
        [
            _response(_accounts(_account("one"))),
            _response(_portfolio([], account_key=None, **markers)),
        ]
    )

    _raise_code(lambda: reader.fetch_portfolio_with_lots(), expected_code)

    assert len(_api_calls(transport)) == 2


def test_repeated_continuation_on_later_page_is_rejected() -> None:
    first = _portfolio([], nextPageNo=2)
    second = _portfolio([], nextPageNo=2)
    reader, _, transport, _ = _adapter(
        [_response(_accounts(_account("one"))), _response(first), _response(second)]
    )

    _raise_code(lambda: reader.fetch_portfolio_with_lots(), "etrade_read_pagination_repeated")

    assert len(_api_calls(transport)) == 3


def test_partial_portfolio_fetch_failure_returns_no_partial_result() -> None:
    first = _portfolio(
        [_position("AAA", "101", Decimal(1), inline_lots=[_lot("lot-a", Decimal(1))])],
        nextPageNo=2,
    )
    first_detail = _detail(_lot("lot-a", Decimal(1)))
    reader, _, transport, _ = _adapter(
        [
            _response(_accounts(_account("one"))),
            _response(first),
            _response(first_detail),
            _response({"private": "synthetic-upstream-body"}, status=503),
            _response({"private": "synthetic-upstream-body"}, status=503),
            _response({"private": "synthetic-upstream-body"}, status=503),
        ]
    )

    error = _raise_code(lambda: reader.fetch_portfolio_with_lots(), "etrade_read_http_error")

    assert "synthetic-upstream-body" not in str(error)
    assert len(_api_calls(transport)) == 6


def test_detail_lot_values_preserve_zero_availability_and_fractional_shares() -> None:
    position = _position("AAA", "101", Decimal("0.125"), inline_lots=[])
    lot = _lot(
        "fractional-lot", Decimal("0.125"), available=Decimal(0), total_cost=Decimal("0.3125")
    )
    reader, _, _, _ = _adapter(
        [
            _response(_accounts(_account("one"))),
            _response(_portfolio(position)),
            _response({"PositionLotsResponse": {"PositionLot": lot}}),
        ]
    )

    result = reader.fetch_portfolio_with_lots()

    assert result.lots[0].shares == Decimal("0.125")
    assert result.lots[0].available_shares == Decimal(0)
    assert result.lots[0].reserved_shares == Decimal("0.125")
    assert result.lots[0].available_shares == Decimal(0)
    assert result.lots[0].adjusted_unit_basis_usd == Decimal("2.5")


def test_reserved_quantity_subtraction_preserves_high_precision() -> None:
    remaining = Decimal("1.0000000000000000000000000000000000000001")
    available = Decimal("1.0000000000000000000000000000000000000000")
    position = _position("AAA", "101", remaining, inline_lots=[])
    reader, _, _, _ = _adapter(
        [
            _response(_accounts(_account("one"))),
            _response(_portfolio(position)),
            _response(
                _detail(
                    _lot("high-precision", remaining, available=available, total_cost=remaining)
                )
            ),
        ]
    )

    with localcontext() as context:
        context.prec = 3
        result = reader.fetch_portfolio_with_lots()

    assert result.lots[0].reserved_shares == Decimal("1E-40")


def test_nonterminating_basis_conversion_preserves_authoritative_total_and_marks_report() -> None:
    position = _position("AAA", "101", Decimal(3), inline_lots=[])
    reader, _, _, _ = _adapter(
        [
            _response(_accounts(_account("one"))),
            _response(_portfolio(position)),
            _response(_detail(_lot("thirds", Decimal(3), total_cost=Decimal(1)))),
        ]
    )

    lot = reader.fetch_portfolio_with_lots().lots[0]

    assert lot.broker_total_cost_usd == Decimal(1)
    assert lot.adjusted_unit_basis_usd == Decimal("0.333333333333")
    assert lot.quality_flags == ["lot_unit_basis_approximate"]


def test_missing_lot_fields_or_empty_detail_fail_closed() -> None:
    position = _position("AAA", "101", Decimal(1), inline_lots=[])
    missing_available = _lot("missing-available", Decimal(1))
    del missing_available["availableQty"]
    reader, _, _, _ = _adapter(
        [
            _response(_accounts(_account("one"))),
            _response(_portfolio(position)),
            _response(_detail(missing_available)),
        ]
    )

    _raise_code(lambda: reader.fetch_portfolio_with_lots(), "etrade_read_field_missing")

    missing_total_cost = _lot("missing-total-cost", Decimal(1))
    del missing_total_cost["totalCost"]
    total_cost_reader, _, _, _ = _adapter(
        [
            _response(_accounts(_account("one"))),
            _response(_portfolio(position)),
            _response(_detail(missing_total_cost)),
        ]
    )
    _raise_code(lambda: total_cost_reader.fetch_portfolio_with_lots(), "etrade_read_field_missing")

    empty_reader, _, _, _ = _adapter(
        [
            _response(_accounts(_account("one"))),
            _response(_portfolio(position)),
            _response({"PositionLotsResponse": {"PositionLot": []}}),
        ]
    )
    _raise_code(lambda: empty_reader.fetch_portfolio_with_lots(), "etrade_read_lots_missing")


def test_duplicate_lot_and_position_ids_are_rejected() -> None:
    position = _position("AAA", "101", Decimal(2), inline_lots=[])
    duplicate_lots = _detail(
        _lot("same-lot", Decimal(1), total_cost=Decimal(5)),
        _lot("same-lot", Decimal(1), total_cost=Decimal(5)),
    )
    reader, _, _, _ = _adapter(
        [
            _response(_accounts(_account("one"))),
            _response(_portfolio(position)),
            _response(duplicate_lots),
        ]
    )
    _raise_code(lambda: reader.fetch_portfolio_with_lots(), "etrade_read_duplicate_lot")

    first = _portfolio(
        [_position("AAA", "101", Decimal(1), inline_lots=[_lot("lot-1", Decimal(1))])],
        nextPageNo=2,
    )
    second = _portfolio(
        [_position("BBB", "101", Decimal(1), inline_lots=[_lot("lot-2", Decimal(1))])]
    )
    duplicate_positions, _, _, _ = _adapter(
        [
            _response(_accounts(_account("one"))),
            _response(first),
            _response(_detail(_lot("lot-1", Decimal(1)))),
            _response(second),
        ]
    )
    _raise_code(
        lambda: duplicate_positions.fetch_portfolio_with_lots(),
        "etrade_read_duplicate_position",
    )


def test_malformed_and_nonfinite_numeric_responses_are_sanitized(
    caplog: pytest.LogCaptureFixture,
) -> None:
    position = _position("AAA", "101", Decimal(1), inline_lots=[])
    nonfinite = _response(
        raw_body='{"PositionLotsResponse":{"PositionLot":{"positionLotId":"lot","remainingQty":NaN}}}'
    )
    reader, _, _, _ = _adapter(
        [
            _response(_accounts(_account("one"))),
            _response(_portfolio(position)),
            nonfinite,
        ]
    )
    caplog.set_level(logging.WARNING, logger="uvicorn.error.etrade_read")

    error = _raise_code(lambda: reader.fetch_portfolio_with_lots(), "etrade_read_invalid_json")

    assert "NaN" not in str(error)
    assert "NaN" not in caplog.text

    malformed, _, _, _ = _adapter(
        [
            _response(_accounts(_account("one"))),
            _response(_portfolio(position)),
            _response(_detail(_lot("bad-quantity", Decimal(1), available=Decimal(2)))),
        ]
    )
    _raise_code(lambda: malformed.fetch_portfolio_with_lots(), "etrade_read_lot_invalid")


def test_upstream_redirect_is_not_followed_and_response_body_is_not_exposed() -> None:
    redirect = _response(status=302, content_type="text/plain", raw_body="synthetic-secret-body")
    redirect.headers["Location"] = "https://unexpected.example/collect"
    reader, _, transport, _ = _adapter([redirect])

    error = _raise_code(lambda: reader.list_accounts(), "etrade_read_http_error")

    assert "synthetic-secret-body" not in str(error)
    assert len(_api_calls(transport)) == 1
    assert _api_calls(transport)[0].url == "https://apisb.etrade.com/v1/accounts/list"
    assert "unexpected.example" not in str(_api_calls(transport)[0].url)


def test_malformed_inline_lots_still_request_detail_and_never_invent_availability() -> None:
    inline: dict[str, object] = {
        "positionLotId": "legacy-inline",
        "positionLotQuantity": Decimal(1),
        "pricePaid": Decimal(8),
        "dateAcquired": "2024-01-02",
        "orderNo": 0,
    }
    position = _position("AAA", "101", Decimal(1), inline_lots=[inline])
    missing_availability = _lot("detail-lot", Decimal(1), total_cost=Decimal(8))
    del missing_availability["availableQty"]
    reader, _, transport, _ = _adapter(
        [
            _response(_accounts(_account("one"))),
            _response(_portfolio(position)),
            _response(_detail(missing_availability)),
        ]
    )

    _raise_code(lambda: reader.fetch_portfolio_with_lots(), "etrade_read_field_missing")

    assert len(_api_calls(transport)) == 3
    request_url = _api_calls(transport)[2].url
    assert request_url is not None
    assert request_url.endswith("/portfolio/101")


def test_poc_wrapper_cannot_supply_the_position_lot_http_response() -> None:
    position = _position("AAA", "101", Decimal(1), inline_lots=[_lot("inline-lot", Decimal(1))])
    wrapped_lots = _detail(_lot("wrapped-lot", Decimal(1)))
    poc_wrapper = {"data": wrapped_lots, "empty": False}
    reader, _, transport, _ = _adapter(
        [
            _response(_accounts(_account("one"))),
            _response(_portfolio(position)),
            _response(poc_wrapper),
        ]
    )

    error = _raise_code(
        lambda: reader.fetch_portfolio_with_lots(), "etrade_read_response_malformed"
    )

    assert "wrapped-lot" not in str(error)
    calls = _api_calls(transport)
    assert len(calls) == 3
    assert calls[2].url == "https://apisb.etrade.com/v1/accounts/one/portfolio/101"


def test_date_acquired_alias_cannot_replace_canonical_acquired_date() -> None:
    position = _position("AAA", "101", Decimal(1), inline_lots=[])
    lot = _lot("date-alias", Decimal(1))
    del lot["acquiredDate"]
    lot["dateAcquired"] = "2024-01-02"
    reader, _, _, _ = _adapter(
        [
            _response(_accounts(_account("one"))),
            _response(_portfolio(position)),
            _response(_detail(lot)),
        ]
    )

    _raise_code(lambda: reader.fetch_portfolio_with_lots(), "etrade_read_field_missing")


@pytest.mark.parametrize(
    ("lot_payload", "expected_code"),
    [
        (
            {"PositionLotsResponse": {"positionLot": _lot("wrong-wrapper-case", Decimal(1))}},
            "etrade_read_lots_missing",
        ),
        (
            _detail(
                {
                    **{
                        key: value
                        for key, value in _lot("wrong-field-case", Decimal(1)).items()
                        if key != "positionLotId"
                    },
                    "PositionLotId": "wrong-field-case",
                }
            ),
            "etrade_read_identifier_invalid",
        ),
    ],
)
def test_undocumented_position_lot_casing_aliases_fail_closed(
    lot_payload: dict[str, object], expected_code: str
) -> None:
    position = _position("AAA", "101", Decimal(1), inline_lots=[])
    reader, _, _, _ = _adapter(
        [
            _response(_accounts(_account("one"))),
            _response(_portfolio(position)),
            _response(lot_payload),
        ]
    )

    _raise_code(lambda: reader.fetch_portfolio_with_lots(), expected_code)


def test_request_pacing_spans_all_operations_and_repeated_refreshes_with_request_duration() -> None:
    pacing = FakePacingClock()
    first_page = _portfolio(
        [_position("AAA", "101", Decimal(1), inline_lots=[_lot("ignored-inline", Decimal(1))])],
        nextPageNo=2,
    )
    second_page = _portfolio([_position("BBB", "102", Decimal(1))])
    refresh_one = _portfolio([_position("CCC", "103", Decimal(1))])
    responses = [
        _response(_accounts(_account("one"))),
        _response(first_page),
        _response(_detail(_lot("lot-a", Decimal(1)))),
        _response(second_page),
        _response(_detail(_lot("lot-b", Decimal(1)))),
        _response(_accounts(_account("one"))),
        _response(refresh_one),
        _response(_detail(_lot("lot-c", Decimal(1)))),
    ]
    reader, _, transport, _ = _adapter(
        responses,
        pacing_clock=pacing,
        api_request_durations=(0.1, 0.0, 0.9, 0.25, 0.0, 0.0, 0.0, 0.0),
    )

    first_result = reader.fetch_portfolio_with_lots()
    second_result = reader.fetch_portfolio_with_lots()

    assert [lot.broker_lot_id for lot in first_result.lots] == ["lot-a", "lot-b"]
    assert [lot.broker_lot_id for lot in second_result.lots] == ["lot-c"]
    request_starts = [started_at for _, started_at in transport.api_request_starts]
    assert request_starts == pytest.approx([0.0, 0.75, 1.5, 2.4, 3.15, 3.9, 4.65, 5.4])
    assert all(later - earlier >= 0.75 for earlier, later in pairwise(request_starts))
    assert pacing.sleeps == pytest.approx([0.65, 0.75, 0.5, 0.75, 0.75, 0.75])


def test_transient_html_404_and_read_timeout_recover_with_bounded_backoff(
    caplog: pytest.LogCaptureFixture,
) -> None:
    pacing = FakePacingClock()
    html_404 = _response(
        status=404,
        content_type="text/html;charset=utf-8",
        raw_body="<!doctype html><h1>HTTP Status 404</h1>",
    )
    reader, _, transport, _ = _adapter(
        [
            html_404,
            requests.ReadTimeout("Read timed out."),
            _response(_accounts(_account("one"))),
        ],
        pacing_clock=pacing,
    )

    caplog.set_level(logging.WARNING, logger="uvicorn.error.etrade_read")
    accounts = reader.list_accounts()

    assert [account.account_id_key for account in accounts] == ["one"]
    assert len(_api_calls(transport)) == 3
    assert pacing.sleeps == pytest.approx([1.0, 2.0])
    assert (
        "E*TRADE upstream: GET https://apisb.etrade.com/v1/accounts/list -> HTTP 404 "
        "(attempt 1/3, retrying in 1.0s)" in caplog.messages
    )
    assert any(
        "ReadTimeout after 0.00s (attempt 2/3, retrying in 2.0s)" in msg for msg in caplog.messages
    )


def test_json_404_does_not_retry() -> None:
    pacing = FakePacingClock()
    json_404 = _response(
        {"Error": {"message": "Not Found"}},
        status=404,
        content_type="application/json",
    )
    reader, _, transport, _ = _adapter([json_404], pacing_clock=pacing)

    _raise_code(lambda: reader.list_accounts(), "etrade_read_http_error")

    assert len(_api_calls(transport)) == 1
    assert pacing.sleeps == []
