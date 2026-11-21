from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
import requests

from app.services.broker_snapshot import EtradeReadOnlyBroker
from app.services.errors import AppError
from tests.etrade_snapshot_support import (
    ACCOUNT_KEY,
    BALANCE_AS_OF_MS,
    HISTORY_END,
    HISTORY_START,
    NOW,
)
from tests.etrade_snapshot_support import account as _account
from tests.etrade_snapshot_support import adapter as _adapter
from tests.etrade_snapshot_support import api_urls as _api_urls
from tests.etrade_snapshot_support import composer as _composer
from tests.etrade_snapshot_support import database as _database
from tests.etrade_snapshot_support import epoch_seconds as _epoch_seconds
from tests.etrade_snapshot_support import http_responses as _http_responses
from tests.etrade_snapshot_support import quote as _quote
from tests.etrade_snapshot_support import seed_account as _seed_account
from tests.etrade_snapshot_support import seed_policy as _seed_policy
from tests.etrade_snapshot_support import transaction as _transaction


def test_composes_exact_complete_snapshot_and_provenance_with_bound_account_and_candidates(
    tmp_path: Path,
) -> None:
    engine, factory = _database(tmp_path)
    try:
        _seed_account(factory, "bound-account")
        _seed_policy(
            factory,
            status="ACTIVE",
            revision_id="active-policy",
            candidates=(
                ("IVV", True, None),
                ("VTI", True, None),
                ("VTI", True, "sub-sleeve"),
                ("SPY", False, None),
            ),
        )
        _seed_policy(
            factory,
            status="SUPERSEDED",
            revision_id="old-policy",
            candidates=(("VOO", True, None),),
        )

        def assert_session_closed(_: requests.PreparedRequest) -> None:
            checkedout = getattr(engine.pool, "checkedout", None)
            assert callable(checkedout)
            assert checkedout() == 0

        quote_time = _epoch_seconds(NOW - timedelta(seconds=15))
        account_rows = (_account("first-listed-account", 111), _account("bound-account", 222))
        responses = _http_responses(
            accounts_by_section=(account_rows, account_rows, account_rows),
            portfolio_account_key="bound-account",
            transaction_rows=(_transaction(account_id=222),),
            quote_rows=tuple(
                _quote(ticker, timestamp=quote_time) for ticker in ("AAA", "IVV", "VTI")
            ),
        )
        adapter, transport = _adapter(responses, before_send=assert_session_closed)
        snapshot = _composer(adapter, factory).fetch_snapshot()

        assert _composer(adapter, factory).mode == "etrade"
        assert snapshot.source == "ETRADE"
        assert snapshot.account_id_key == "bound-account"
        assert snapshot.as_of == datetime(2026, 11, 12, 8, 0, tzinfo=UTC)
        assert snapshot.balance_as_of_source_ms == BALANCE_AS_OF_MS
        assert snapshot.balance_received_at == NOW
        assert snapshot.cash_usd == Decimal("1234.567890123456789")
        assert snapshot.settled_buying_power_usd == Decimal("987.654321098765432")
        assert snapshot.coverage.transaction_history_start_date == HISTORY_START
        assert snapshot.coverage.transaction_history_end_date == HISTORY_END
        assert snapshot.transactions[0].trade_date == date(2026, 11, 10)
        assert [quote.ticker for quote in snapshot.quotes] == ["AAA", "IVV", "VTI"]
        assert snapshot.quotes[0].as_of == NOW - timedelta(seconds=15)
        assert snapshot.quotes[0].quality == "good"

        assert len(snapshot.positions) == 1
        assert snapshot.positions[0].shares == Decimal(1)
        assert snapshot.broker_position_metadata[0].ticker == "AAA"
        assert snapshot.broker_position_metadata[0].broker_position_id == "101"
        assert snapshot.broker_position_metadata[0].broker_product_id == {
            "symbol": "AAA",
            "typeCode": "EQUITY",
        }
        assert snapshot.broker_position_metadata[0].as_of == NOW
        assert snapshot.lots[0].broker_lot_id == "lot-aaa-1"
        assert snapshot.lots[0].shares == Decimal(1)
        assert snapshot.lots[0].available_shares == Decimal("0.75")
        assert snapshot.lots[0].as_of == NOW
        lot_metadata = snapshot.broker_lot_metadata[0]
        assert lot_metadata.broker_position_id == "101"
        assert lot_metadata.total_cost_usd == Decimal("255.87")
        assert lot_metadata.total_cost_source == Decimal("255.87")
        assert lot_metadata.reserved_shares == Decimal("0.25")
        assert lot_metadata.acquired_date_source == 1_772_168_400_000

        urls = _api_urls(transport)
        assert any("/accounts/bound-account/portfolio" in url for url in urls)
        assert any("/accounts/bound-account/transactions" in url for url in urls)
        assert any("/accounts/bound-account/balance" in url for url in urls)
        assert not any("first-listed-account" in url for url in urls)
        quote_url = next(url for url in urls if "/market/quote/" in url)
        requested_symbols = urlsplit(quote_url).path.rsplit("/", maxsplit=1)[-1].split(",")
        assert requested_symbols == ["AAA", "IVV", "VTI"]
        transaction_url = next(url for url in urls if "/transactions?" in url)
        assert parse_qs(urlsplit(transaction_url).query)["startDate"] == ["01022024"]
        assert parse_qs(urlsplit(transaction_url).query)["endDate"] == ["11132026"]
        assert transport.responses == []
    finally:
        engine.dispose()


def test_empty_portfolio_and_history_compose_without_demo_fills_or_quote_http(
    tmp_path: Path,
) -> None:
    engine, factory = _database(tmp_path)
    try:
        responses = _http_responses(
            position_rows=(),
            lot_rows=(),
            transaction_rows=(),
            include_quote_response=False,
        )
        adapter, transport = _adapter(responses)
        snapshot = _composer(adapter, factory).fetch_snapshot()

        assert snapshot.positions == []
        assert snapshot.lots == []
        assert snapshot.transactions == []
        assert snapshot.quotes == []
        assert snapshot.source == "ETRADE"
        assert snapshot.coverage.positions is True
        assert snapshot.coverage.lots is True
        assert snapshot.coverage.transactions is True
        assert snapshot.coverage.quotes is True
        assert not any("/market/quote/" in url for url in _api_urls(transport))
        assert transport.responses == []
    finally:
        engine.dispose()


def test_unbound_single_brokerage_account_is_selected_and_explicit_bounds_are_coverage(
    tmp_path: Path,
) -> None:
    engine, factory = _database(tmp_path)
    try:
        adapter, transport = _adapter(
            _http_responses(
                transaction_rows=(_transaction(trade_date=date(2026, 11, 10)),),
                quote_rows=(_quote("AAA", timestamp=_epoch_seconds(NOW)),),
            )
        )
        snapshot = _composer(adapter, factory).fetch_snapshot()

        assert snapshot.account_id_key == ACCOUNT_KEY
        assert snapshot.coverage.transaction_history_start_date == HISTORY_START
        assert snapshot.coverage.transaction_history_end_date == HISTORY_END
        assert snapshot.transactions[0].trade_date == date(2026, 11, 10)
        transaction_url = next(url for url in _api_urls(transport) if "/transactions?" in url)
        query = parse_qs(urlsplit(transaction_url).query)
        assert query["startDate"] == ["01022024"]
        assert query["endDate"] == ["11132026"]
    finally:
        engine.dispose()


def test_plain_account_id_change_between_sections_is_rejected(tmp_path: Path) -> None:
    engine, factory = _database(tmp_path)
    try:
        same_key_changed_id = (
            (_account(ACCOUNT_KEY, 123),),
            (_account(ACCOUNT_KEY, 456),),
            (_account(ACCOUNT_KEY, 456),),
        )
        adapter, _ = _adapter(
            _http_responses(
                accounts_by_section=same_key_changed_id,
                transaction_rows=(_transaction(account_id=456),),
                quote_rows=(_quote("AAA", timestamp=_epoch_seconds(NOW)),),
            )
        )
        with pytest.raises(AppError) as captured:
            _composer(adapter, factory).fetch_snapshot()
        assert captured.value.code == "etrade_read_cross_section_account_mismatch"
    finally:
        engine.dispose()


def test_later_section_cannot_switch_away_from_the_first_resolved_account(tmp_path: Path) -> None:
    engine, factory = _database(tmp_path)
    try:
        adapter, _ = _adapter(
            _http_responses(
                accounts_by_section=(
                    (_account("first-account", 111),),
                    (_account("different-account", 222),),
                    (_account("different-account", 222),),
                ),
                portfolio_account_key="first-account",
                transaction_rows=(_transaction(account_id=222),),
            )
        )
        with pytest.raises(AppError) as captured:
            _composer(adapter, factory).fetch_snapshot()
        assert captured.value.code == "etrade_read_account_not_found"
    finally:
        engine.dispose()


def test_incomplete_history_is_rejected_even_when_pages_return_successfully(tmp_path: Path) -> None:
    engine, factory = _database(tmp_path)
    try:
        unknown = _transaction(transaction_type="Option Assignment")
        adapter, _ = _adapter(
            _http_responses(
                transaction_rows=(unknown,),
                quote_rows=(_quote("AAA", timestamp=_epoch_seconds(NOW)),),
            )
        )
        with pytest.raises(AppError) as captured:
            _composer(adapter, factory).fetch_snapshot()
        assert captured.value.code == "incomplete_transaction_history"
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    ("quote_rows", "expected_code"),
    [
        ((), "incomplete_quote_coverage"),
        (
            (_quote("AAA", timestamp=_epoch_seconds(NOW - timedelta(minutes=15, seconds=1))),),
            "incomplete_quote_coverage",
        ),
        (
            (_quote("AAA", timestamp=_epoch_seconds(NOW), status="DELAYED"),),
            "incomplete_quote_coverage",
        ),
    ],
)
def test_missing_stale_and_unusable_quotes_are_rejected(
    tmp_path: Path, quote_rows: Sequence[dict[str, object]], expected_code: str
) -> None:
    engine, factory = _database(tmp_path)
    try:
        adapter, _ = _adapter(_http_responses(quote_rows=quote_rows))
        with pytest.raises(AppError) as captured:
            _composer(adapter, factory).fetch_snapshot()
        assert captured.value.code == expected_code
    finally:
        engine.dispose()


@pytest.mark.parametrize("source", [-1, True, 10**30])
def test_invalid_or_out_of_range_balance_milliseconds_are_rejected(
    tmp_path: Path, source: object
) -> None:
    engine, factory = _database(tmp_path)
    try:
        adapter, _ = _adapter(
            _http_responses(
                balance_source=source,
                quote_rows=(_quote("AAA", timestamp=_epoch_seconds(NOW)),),
            )
        )
        with pytest.raises(AppError) as captured:
            _composer(adapter, factory).fetch_snapshot()
        assert captured.value.code == "etrade_read_balance_as_of_invalid"
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    ("start", "end"),
    [
        (date(2026, 1, 2), date(2026, 1, 1)),
        (datetime(2026, 1, 1, tzinfo=UTC), date(2026, 1, 2)),
    ],
)
def test_history_bounds_must_be_explicit_ordered_calendar_dates(
    tmp_path: Path, start: date, end: date
) -> None:
    engine, factory = _database(tmp_path)
    adapter, _ = _adapter(())
    try:
        with pytest.raises(ValueError, match="explicit ordered dates"):
            EtradeReadOnlyBroker(
                adapter,
                factory,
                history_start_date=start,
                history_end_date=end,
            )
    finally:
        engine.dispose()
