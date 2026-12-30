from __future__ import annotations

from collections.abc import Callable, Generator, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from threading import Event
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
import requests
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import event, select
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import Session, sessionmaker

from app.broker.etrade_oauth import EtradeOAuthService
from app.broker.etrade_read import EtradeReadAdapter
from app.db.models import (
    Account,
    BrokerTransaction,
    CurrentPosition,
    CurrentQuote,
    CurrentTaxLot,
    OptimizerRun,
    Policy,
    PolicyAllowedSecurity,
    Security,
    SecurityExposure,
    SyncState,
)
from app.db.session import create_database_engine, make_session_factory
from app.domain.trade_dates import current_eastern_trade_date
from app.optimizer.core import optimize_worker
from app.schemas import (
    BrokerSnapshot,
    CoverageInput,
    ExposureInput,
    LotInput,
    PositionInput,
    QuoteInput,
    TransactionInput,
)
from app.services.errors import AppError
from app.services.optimizer_operations import SearchWorker
from app.services.sync import refresh_prices, sync_portfolio
from tests.etrade_snapshot_support import (
    ACCOUNT_ID,
    ACCOUNT_KEY,
    HISTORY_END,
    HISTORY_START,
    NOW,
    StubTransport,
)
from tests.etrade_snapshot_support import account as _account
from tests.etrade_snapshot_support import accounts as _accounts
from tests.etrade_snapshot_support import adapter as _adapter
from tests.etrade_snapshot_support import detail as _detail
from tests.etrade_snapshot_support import epoch_seconds as _epoch_seconds
from tests.etrade_snapshot_support import http_responses as _http_responses
from tests.etrade_snapshot_support import lot as _lot
from tests.etrade_snapshot_support import portfolio as _portfolio
from tests.etrade_snapshot_support import position as _position
from tests.etrade_snapshot_support import quote as _quote
from tests.etrade_snapshot_support import quote_response as _quote_response
from tests.etrade_snapshot_support import response as _response
from tests.etrade_snapshot_support import seed_policy as _seed_policy
from tests.etrade_snapshot_support import transaction as _transaction
from tests.optimizer_operation_support import (
    confirmed_basket,
    start_fresh,
    start_selection,
    sync_result,
    terminal_operation,
)
from tests.policy_fixture import activate_test_policy
from tests.test_support import AppFactory


def _successful_cycle(
    *,
    cash_usd: Decimal = Decimal("1234.567890123456789"),
    settled_cash_usd: Decimal = Decimal("987.654321098765432"),
    position_rows: Sequence[dict[str, object]] | None = None,
    lot_rows: Sequence[dict[str, object]] | None = None,
    account_rows: Sequence[dict[str, object]] | None = None,
    candidate_quotes: Sequence[dict[str, object]] = (),
    quote_failure: requests.Response | None = None,
    held_price: Decimal = Decimal("100.25"),
) -> list[requests.Response]:
    if position_rows is None:
        position_rows = (
            _position(
                product_id={
                    "symbol": "AAA",
                    "typeCode": "EQUITY",
                    "nested": {
                        "precise": Decimal("0.123456789012345678901234567890123456789"),
                        "unicode": "é",
                    },
                }
            ),
        )
    responses = _http_responses(
        position_rows=position_rows,
        lot_rows=lot_rows,
        transaction_rows=(_transaction(account_id=ACCOUNT_ID),),
        balance_cash_usd=cash_usd,
        balance_settled_cash_usd=settled_cash_usd,
        account_rows=account_rows,
    )
    held_quotes = [
        _quote(str(row["symbol"]), timestamp=_epoch_seconds(NOW), last=held_price)
        for row in position_rows
    ]
    if held_quotes or candidate_quotes:
        responses.append(
            quote_failure
            if quote_failure is not None
            else _response(_quote_response(*held_quotes, *candidate_quotes))
        )
    return responses


def _assert_refresh_endpoint_counts(transport: StubTransport, expected: int) -> None:
    assert all(request.method == "GET" for request in transport.calls)
    urls = [request.url for request in transport.calls if request.url is not None]
    endpoints = (
        "/accounts/list",
        f"/accounts/{ACCOUNT_KEY}/portfolio?",
        f"/accounts/{ACCOUNT_KEY}/portfolio/101",
        f"/accounts/{ACCOUNT_KEY}/transactions",
        f"/accounts/{ACCOUNT_KEY}/balance",
    )
    for endpoint in endpoints:
        assert sum(endpoint in url for url in urls) == expected


def _failure_cycle(kind: str) -> list[requests.Response | Exception]:
    if kind == "invalid_balance":
        responses = _http_responses(balance_source=-1)
    elif kind == "foreign_balance":
        responses = _http_responses(balance_account_id=ACCOUNT_ID + 1)
    elif kind == "foreign_transaction":
        responses = _http_responses(transaction_rows=(_transaction(account_id=ACCOUNT_ID + 1),))
    elif kind == "partial_page":
        responses = _http_responses(transaction_rows=(_transaction(account_id=ACCOUNT_ID),))
        responses = [
            responses[0],
            requests.ConnectionError("synthetic transaction page failure"),
            requests.ConnectionError("synthetic transaction page failure"),
            requests.ConnectionError("synthetic transaction page failure"),
            *responses[2:],
        ]
    elif kind == "incomplete_history":
        responses = _http_responses(
            transaction_rows=(_transaction(transaction_type="Option Assignment"),)
        )
    elif kind == "out_of_range_balance":
        responses = _http_responses(balance_source=10**30)
    else:
        raise AssertionError(f"unknown synthetic failure case: {kind}")
    return list(responses)


def _publication_app(
    app_factory: AppFactory,
    tmp_path: Path,
    responses: Sequence[requests.Response | Exception],
    *,
    history_end: date = HISTORY_END,
    before_send: Callable[[requests.PreparedRequest], None] | None = None,
    oauth_out: list[EtradeOAuthService] | None = None,
    phase_c_worker: SearchWorker | None = None,
) -> tuple[FastAPI, Engine, sessionmaker[Session], StubTransport, EtradeReadAdapter]:
    engine = create_database_engine(f"sqlite:///{tmp_path / 'etrade-sync.sqlite3'}")

    def assert_no_open_database_connection(request: requests.PreparedRequest) -> None:
        checked_out = getattr(engine.pool, "checkedout", None)
        assert callable(checked_out)
        assert checked_out() == 0, (
            f"database connection checked out during {request.method} {request.path_url}"
        )
        if before_send is not None:
            before_send(request)

    factory = make_session_factory(engine)
    adapter, transport, oauth = _adapter(
        responses,
        before_send=assert_no_open_database_connection,
        session_factory=factory,
        history_start_date=HISTORY_START,
        history_end_date=history_end,
    )
    if oauth_out is not None:
        oauth_out.append(oauth)
    app = app_factory(
        engine=engine,
        broker=adapter,
        etrade_oauth=oauth if oauth_out is not None else None,
        phase_c_worker=phase_c_worker,
    )
    return app, engine, factory, transport, adapter


def _financial_signature(factory: sessionmaker[Session]) -> tuple[object, ...]:
    with factory() as session:
        account = session.get(Account, 1)
        state = session.get(SyncState, 1)
        securities = {row.id: row for row in session.scalars(select(Security)).all()}
        assert account is not None
        assert state is not None
        account_rows = (
            account.id,
            account.broker_account_id_key,
            account.display_name,
            account.cash_usd,
            account.settled_buying_power_usd,
            account.source,
            account.as_of,
        )
        positions = tuple(
            (
                row.id,
                securities[row.security_id].ticker,
                row.shares,
                row.market_value_usd,
                row.sync_generation,
                row.as_of,
                row.broker_position_id,
                row.broker_product_id,
            )
            for row in session.scalars(select(CurrentPosition).order_by(CurrentPosition.id)).all()
        )
        lots = tuple(
            (
                row.id,
                securities[row.security_id].ticker,
                row.broker_lot_id,
                row.acquired_date,
                row.shares,
                row.adjusted_unit_basis_usd,
                row.as_of,
                row.sync_generation,
                row.broker_total_cost_usd,
                row.broker_total_cost_source_usd,
                row.broker_acquired_date_source,
            )
            for row in session.scalars(select(CurrentTaxLot).order_by(CurrentTaxLot.id)).all()
        )
        quotes = tuple(
            (
                row.id,
                securities[row.security_id].ticker,
                row.bid_usd,
                row.ask_usd,
                row.last_usd,
                row.source,
                row.as_of,
                row.quality,
                row.sync_generation,
            )
            for row in session.scalars(select(CurrentQuote).order_by(CurrentQuote.id)).all()
        )
        transactions = tuple(
            (
                row.id,
                row.broker_transaction_key,
                securities[row.security_id].ticker,
                row.transaction_kind,
                row.transaction_time,
                row.trade_date,
                row.shares,
                row.amount_usd,
                row.realized_pl_usd,
                row.is_acquisition,
                row.source,
            )
            for row in session.scalars(
                select(BrokerTransaction).order_by(BrokerTransaction.id)
            ).all()
        )
        exposures = tuple(
            (
                row.id,
                securities[row.security_id].ticker,
                row.dimension,
                row.exposure_key,
                row.weight,
                row.provider,
                row.as_of_date,
            )
            for row in session.scalars(select(SecurityExposure).order_by(SecurityExposure.id)).all()
        )
        sync = (
            state.current_generation,
            state.completed_at,
            dict(state.coverage),
            state.complete,
        )
        return account_rows, positions, lots, quotes, transactions, exposures, sync


def _seed_independent_exposure(factory: sessionmaker[Session]) -> None:
    with factory.begin() as session:
        security = session.scalar(select(Security).where(Security.ticker == "AAA"))
        state = session.get(SyncState, 1)
        assert security is not None
        assert state is not None
        session.add(
            SecurityExposure(
                security_id=security.id,
                dimension="sector",
                exposure_key="Synthetic sector",
                weight=Decimal("0.75"),
                provider="manual_csv",
                as_of_date=date(2025, 8, 1),
            )
        )
        state.coverage = {**state.coverage, "lookthrough": True}


def _arm_post_flush_failure(engine: Engine) -> tuple[Callable[..., None], set[str]]:
    armed = True
    observed: set[str] = set()

    def fail_after_tax_lot_insert(
        connection: Connection,
        cursor: object,
        statement: str,
        parameters: object,
        context: object,
        executemany: bool,
    ) -> None:
        del connection, cursor, parameters, context, executemany
        nonlocal armed
        normalized = " ".join(statement.lower().split())
        for prefix in (
            "update account",
            "delete from current_tax_lot",
            "insert into current_position",
            "insert into current_tax_lot",
        ):
            if normalized.startswith(prefix):
                observed.add(prefix)
        if armed and normalized.startswith("insert into current_tax_lot"):
            armed = False
            raise RuntimeError("synthetic post-flush failure")

    event.listen(engine, "after_cursor_execute", fail_after_tax_lot_insert)
    return fail_after_tax_lot_insert, observed


def test_nonposition_snapshot_rows_do_not_promote_absent_unclassified_securities(
    app_factory: AppFactory,
    tmp_path: Path,
) -> None:
    coverage = CoverageInput(
        positions=True,
        lots=True,
        transactions=True,
        balances=True,
        quotes=True,
        lookthrough=True,
        transaction_history_start_date=HISTORY_START,
        transaction_history_end_date=HISTORY_END,
    )

    def snapshot(
        *,
        positions: list[PositionInput] | None = None,
        lots: list[LotInput] | None = None,
        quotes: list[QuoteInput] | None = None,
        transactions: list[TransactionInput] | None = None,
        exposures: list[ExposureInput] | None = None,
    ) -> BrokerSnapshot:
        if exposures is None:
            exposures = []
        if transactions is None:
            transactions = []
        if quotes is None:
            quotes = []
        if lots is None:
            lots = []
        if positions is None:
            positions = []
        return BrokerSnapshot(
            account_id_key=ACCOUNT_KEY,
            display_name="Synthetic managed account",
            account_type="INDIVIDUAL",
            tax_treatment="TAXABLE",
            source="ETRADE",
            as_of=NOW,
            cash_usd=Decimal(1000),
            settled_buying_power_usd=Decimal(1000),
            coverage=coverage,
            positions=positions,
            lots=lots,
            quotes=quotes,
            transactions=transactions,
            exposures=exposures,
        )

    tickers = ("VTI", "EXPO", "TXNQ")
    initial = snapshot(
        positions=[
            PositionInput(
                ticker=t,
                asset_type="UNCLASSIFIED",
                shares=Decimal(1),
                market_value_usd=Decimal("100.25"),
                broker_position_id=f"pos-{t}",
            )
            for t in tickers
        ],
        lots=[
            LotInput(
                ticker=t,
                broker_lot_id=f"lot-{t}",
                acquired_date=HISTORY_START,
                shares=Decimal(1),
                adjusted_unit_basis_usd=Decimal("10.25"),
                broker_total_cost_usd=Decimal("10.25"),
                source="ETRADE",
                as_of=NOW,
            )
            for t in tickers
        ],
        quotes=[
            QuoteInput(
                ticker=t,
                bid_usd=Decimal("10.01"),
                ask_usd=Decimal("10.03"),
                last_usd=Decimal("10.02"),
                source="ETRADE",
                as_of=NOW,
            )
            for t in tickers
        ],
    )
    absent = snapshot(
        quotes=[
            QuoteInput(
                ticker=t,
                bid_usd=Decimal("10.01"),
                ask_usd=Decimal("10.03"),
                last_usd=Decimal("10.02"),
                source="ETRADE",
                as_of=NOW,
            )
            for t in ("VTI", "FRESH")
        ],
        transactions=[
            TransactionInput(
                broker_transaction_key="tx-TXNQ",
                ticker="TXNQ",
                transaction_kind="BUY",
                transaction_time=NOW,
                trade_date=HISTORY_END,
                shares=Decimal(1),
                amount_usd=Decimal("10.02"),
                is_acquisition=True,
                source="ETRADE",
            )
        ],
        exposures=[
            ExposureInput(
                ticker="EXPO",
                dimension="sector",
                exposure_key="Synthetic",
                weight=Decimal(1),
                provider="manual_csv",
                as_of_date=HISTORY_END,
            )
        ],
    )

    snapshots = [initial, absent]

    class SnapshotSequence:
        def fetch_snapshot(self) -> BrokerSnapshot:
            return snapshots.pop(0)

    engine = create_database_engine(f"sqlite:///{tmp_path / 'unclassified-fallbacks.sqlite3'}")
    factory = make_session_factory(engine)
    app = app_factory(engine=engine, broker=SnapshotSequence())
    try:
        with TestClient(app, base_url="http://localhost:8000") as client:
            activate_test_policy(client)
            sync_result(client)
            sync_result(client)
            with factory() as session:
                by_ticker = {
                    row.ticker: row.asset_type
                    for row in session.scalars(
                        select(Security).where(Security.ticker.in_((*tickers, "FRESH")))
                    ).all()
                }
                assert by_ticker == {
                    "VTI": "UNCLASSIFIED",
                    "EXPO": "UNCLASSIFIED",
                    "TXNQ": "UNCLASSIFIED",
                    "FRESH": "ETF",
                }
    finally:
        engine.dispose()


def test_unclassified_position_is_published_but_blocks_recommendations_and_recovers(
    app_factory: AppFactory,
    tmp_path: Path,
) -> None:
    unclassified_position = _position("VTI", position_id="102")
    unclassified_product = unclassified_position["Product"]
    assert isinstance(unclassified_product, dict)
    unclassified_product["cusip"] = "987654321"
    unclassified_product["securityType"] = "synthetic-unsupported-classification"

    known_etf_position = _position("VTI", position_id="102")
    known_etf_product = known_etf_position["Product"]
    assert isinstance(known_etf_product, dict)
    known_etf_product["cusip"] = "987654321"
    known_etf_product["securitySubType"] = "ETF"

    initial_vti_position = _position("VTI", position_id="102")
    initial_vti_product = initial_vti_position["Product"]
    assert isinstance(initial_vti_product, dict)
    initial_vti_product["securitySubType"] = "ETF"

    app, engine, _, _, _ = _publication_app(
        app_factory,
        tmp_path,
        [
            *_successful_cycle(position_rows=(initial_vti_position,)),
            *_successful_cycle(position_rows=(unclassified_position,)),
            *_successful_cycle(position_rows=(known_etf_position,)),
        ],
        phase_c_worker=optimize_worker,
    )
    try:
        with TestClient(app, base_url="http://localhost:8000") as client:
            activate_test_policy(client)
            sync_result(client)
            original = confirmed_basket(client, start_fresh(client, date(2026, 11, 13))).json()

            sync_result(client)
            portfolio = client.get("/api/v1/portfolio").json()
            assert portfolio["positions"][0]["asset_type"] == "UNCLASSIFIED"
            assert Decimal(portfolio["portfolio_total_usd"]) == Decimal(
                "1234.567890123456789"
            ) + Decimal("100.25")
            assert portfolio["unassigned_tickers"] == ["VTI"]
            assert client.get("/api/v1/lots?ticker=VTI").json()["items"][0]["asset_type"] == (
                "UNCLASSIFIED"
            )

            blocked_run = start_fresh(client, date(2026, 11, 13))
            blocked = terminal_operation(client, blocked_run)
            assert blocked["status"] == "failed"
            assert blocked["reason"] == "unclassified_holdings_present"
            blocked_selection = start_selection(client, original, [])
            assert blocked_selection.status_code == 409
            assert blocked_selection.json()["code"] == "stale_run_source"
            assert blocked_selection.json()["details"]["basket_unchanged"] is True

            sync_result(client)
            recovered = client.get("/api/v1/portfolio").json()
            assert recovered["positions"][0]["asset_type"] == "ETF"
            assert recovered["unassigned_tickers"] == []
    finally:
        engine.dispose()


def test_sync_omits_unavailable_holding_atomically_and_reports_ticker(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    initial_bbb = _position(ticker="BBB", position_id="202")
    product = initial_bbb["Product"]
    assert isinstance(product, dict)
    product["cusip"] = "987654321"
    first_cycle = _http_responses(
        position_rows=(initial_bbb,),
        lot_rows=(_lot(shares=Decimal(1), total_cost=Decimal(12)),),
        transaction_rows=(_transaction(account_id=ACCOUNT_ID),),
    )
    first_cycle.append(_response(_quote_response(_quote("BBB", timestamp=_epoch_seconds(NOW)))))
    second_cycle = [
        *_http_responses(
            position_rows=(
                _position(ticker="AAA", position_id="101"),
                _position(ticker="BBB", position_id="202"),
            ),
            lot_rows=(_lot(shares=Decimal(1), total_cost=Decimal(10)),),
            transaction_rows=(_transaction(account_id=ACCOUNT_ID),),
        ),
        _response({"private": "synthetic-detail-failure"}, status=503),
        _response({"private": "synthetic-detail-failure"}, status=503),
        _response({"private": "synthetic-detail-failure"}, status=503),
        _response(_quote_response(_quote("AAA", timestamp=_epoch_seconds(NOW)))),
    ]
    app, engine, _, _, _ = _publication_app(app_factory, tmp_path, [*first_cycle, *second_cycle])
    try:
        with TestClient(app, base_url="http://localhost:8000") as client:
            first = sync_result(client)
            assert first["omitted_tickers"] == []
            assert client.get("/api/v1/lots?ticker=BBB").json()["total"] == 1

            second = sync_result(client)
            assert second["status"] == "complete"
            assert second["omitted_tickers"] == ["BBB"]
            portfolio = client.get("/api/v1/portfolio").json()
            assert portfolio["sync"]["complete"] is True
            assert portfolio["sync"]["omitted_tickers"] == ["BBB"]
            assert [item["ticker"] for item in portfolio["positions"]] == ["AAA"]
            assert client.get("/api/v1/lots?ticker=BBB").json()["items"] == []
            assert client.get("/api/v1/lots?ticker=AAA").json()["total"] == 1
        with TestClient(app_factory(engine=engine)) as restarted:
            assert restarted.get("/api/v1/portfolio").json()["sync"]["omitted_tickers"] == ["BBB"]
    finally:
        engine.dispose()


def test_composed_sync_publishes_exact_generation_readback_and_restart(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    first_cycle = _successful_cycle(
        position_rows=(
            _position(
                shares=Decimal(3),
                product_id={
                    "symbol": "AAA",
                    "typeCode": "EQUITY",
                    "nested": {
                        "precise": Decimal("0.123456789012345678901234567890123456789"),
                        "unicode": "é",
                    },
                },
            ),
        ),
        lot_rows=(_lot(shares=Decimal(3), total_cost=Decimal(1)),),
        held_price=Decimal("10.02"),
    )
    second_cycle = _successful_cycle(
        account_rows=(_account("other-account", ACCOUNT_ID + 1), _account()),
        candidate_quotes=(
            _quote("BBB", timestamp=_epoch_seconds(NOW)),
            _quote("CCC", timestamp=_epoch_seconds(NOW)),
        ),
    )
    app, engine, factory, transport, _ = _publication_app(
        app_factory,
        tmp_path,
        [
            *first_cycle,
            *second_cycle,
        ],
    )
    database_url = f"sqlite:///{tmp_path / 'etrade-sync.sqlite3'}"
    try:
        with TestClient(app, base_url="http://localhost:8000") as client:
            first_sync = sync_result(client)
            assert first_sync["generation"] == 1
            _assert_refresh_endpoint_counts(transport, 1)
            portfolio = client.get("/api/v1/portfolio").json()
            assert portfolio["status"] == "ready"
            assert "demo" not in portfolio
            assert portfolio["cash_usd"] == "1234.567890123456789"
            assert portfolio["settled_buying_power_usd"] == "987.654321098765432"
            assert datetime.fromisoformat(portfolio["as_of"]) == datetime(
                2026, 11, 12, 8, 0, tzinfo=NOW.tzinfo
            )
            assert portfolio["coverage"]["transactions"] is True

            assert portfolio["coverage"]["quotes"] is True
            assert portfolio["coverage"]["lookthrough"] is False
            assert (
                portfolio["coverage"]["transaction_history_start_date"] == HISTORY_START.isoformat()
            )
            assert portfolio["coverage"]["transaction_history_end_date"] == HISTORY_END.isoformat()
            position = portfolio["positions"][0]
            assert position["ticker"] == "AAA"
            assert "broker_position_id" not in position
            assert "broker_product_id" not in position
            assert "as_of" not in position
            assert datetime.fromisoformat(position["quote_as_of"]) == NOW
            assert position["market_value_usd"] == "30.06"

            lot_page = client.get("/api/v1/lots?ticker=AAA").json()
            assert lot_page["source_generation"] == 1
            assert lot_page["cache"]["current_generation"] == 1
            assert lot_page["cache"]["last_attempted_at"] == portfolio["sync"]["started_at"]
            assert lot_page["cache"]["quantity_coverage_complete"] is True
            filtered_empty = client.get("/api/v1/lots?ticker=NOT-HELD").json()
            assert filtered_empty["items"] == []
            assert filtered_empty["cache"] == lot_page["cache"]
            assert lot_page["total"] == 1
            lot = lot_page["items"][0]
            assert lot["broker_lot_id"] == "lot-aaa-1"
            assert "broker_total_cost_usd" not in lot
            assert "broker_acquired_date_source" not in lot
            assert lot["remaining_shares"] == "3"
            assert lot["has_fractional_shares"] is False
            assert lot["adjusted_unit_basis_usd"] == "0.333333333333"
            assert lot["current_price_usd"] == "10.02"
            assert lot["unrealized_pl_usd"] == "29.06"
            assert lot["unrealized_pl_pct"] == "2906.00"
            assert lot["quality_flags"] == ["lot_unit_basis_approximate"]
            assert datetime.fromisoformat(lot["as_of"]) == NOW

            wash = client.get("/api/v1/wash-sales").json()
            assert wash["history"][0]["broker_transaction_key"] == "transaction-1"
            assert wash["history"][0]["source"] == "ETRADE"
            assert wash["acquisitions"][0]["trade_date"] == date(2026, 11, 10).isoformat()

            with factory() as session:
                account = session.get(Account, 1)
                state = session.get(SyncState, 1)
                position_row = session.scalar(select(CurrentPosition))
                lot_row = session.scalar(select(CurrentTaxLot))
                quote_row = session.scalar(select(CurrentQuote))
                transaction_row = session.scalar(select(BrokerTransaction))
                assert account is not None
                assert state is not None
                assert position_row is not None
                assert lot_row is not None
                assert quote_row is not None
                assert quote_row.last_usd == Decimal("10.02")
                assert transaction_row is not None
                assert account.broker_account_id_key == ACCOUNT_KEY
                assert account.account_type == "INDIVIDUAL"
                assert account.as_of == datetime(2026, 11, 12, 8, 0, tzinfo=NOW.tzinfo)
                assert position_row.broker_position_id == "101"
                assert (
                    position_row.broker_product_id
                    == '{"nested":{"precise":{"$decimal":"0.123456789012345678901234567890123456789"},"unicode":"\\u00e9"},"symbol":"AAA","typeCode":"EQUITY"}'
                )
                assert position_row.as_of == NOW
                assert lot_row.broker_total_cost_usd == Decimal(1)
                assert lot_row.broker_total_cost_source_usd == Decimal(1)
                assert (
                    lot_row.broker_acquired_date_source
                    == '{"type":"integer","value":"1772168400000"}'
                )
                assert lot_row.as_of == NOW
                assert transaction_row.broker_transaction_key == "transaction-1"
                assert transaction_row.transaction_time == datetime(2026, 11, 10, tzinfo=NOW.tzinfo)
                assert state.coverage["lookthrough"] is False

            _seed_independent_exposure(factory)
            _seed_policy(factory, candidates=("BBB", "CCC"))
            second_cycle_call_offset = len(transport.calls)
            second_sync = sync_result(client)
            assert second_sync["generation"] == 2
            second_cycle_paths = [
                urlsplit(call.url).path
                for call in transport.calls[second_cycle_call_offset:]
                if call.url is not None
            ]
            assert second_cycle_paths == [
                "/v1/accounts/list",
                f"/v1/accounts/{ACCOUNT_KEY}/transactions",
                f"/v1/accounts/{ACCOUNT_KEY}/balance",
                f"/v1/accounts/{ACCOUNT_KEY}/portfolio",
                f"/v1/accounts/{ACCOUNT_KEY}/portfolio/101",
                "/v1/market/quote/AAA,BBB,CCC",
            ]
            assert client.get("/api/v1/portfolio").json()["coverage"]["lookthrough"] is True
            with factory() as session:
                account = session.get(Account, 1)
                assert account is not None
                assert account.broker_account_id_key == ACCOUNT_KEY
                assert len(session.scalars(select(CurrentPosition)).all()) == 1
                assert len(session.scalars(select(CurrentTaxLot)).all()) == 1
                assert len(session.scalars(select(CurrentQuote)).all()) == 3
                exposure = session.scalar(select(SecurityExposure))
                state = session.get(SyncState, 1)
                assert exposure is not None
                assert state is not None
                assert exposure.as_of_date == date(2025, 8, 1)
                assert state.current_generation == 2
                assert state.coverage["lookthrough"] is True

            assert transport.responses == []

        engine.dispose()
        restarted_engine = create_database_engine(database_url)
        restarted_app = app_factory(engine=restarted_engine)
        try:
            with TestClient(restarted_app, base_url="http://localhost:8000") as restarted_client:
                restarted_portfolio = restarted_client.get("/api/v1/portfolio").json()
                assert restarted_portfolio["sync"]["generation"] == 2
                assert restarted_portfolio["cash_usd"] == "1234.567890123456789"
                assert restarted_portfolio["coverage"]["lookthrough"] is True
                assert (
                    restarted_client.get("/api/v1/wash-sales").json()["history"][0][
                        "broker_transaction_key"
                    ]
                    == "transaction-1"
                )
                restarted_lots = restarted_client.get("/api/v1/lots").json()
                assert restarted_lots["items"][0]["broker_lot_id"] == "lot-aaa-1"
            with make_session_factory(restarted_engine)() as session:
                position_row = session.scalar(select(CurrentPosition))
                lot_row = session.scalar(select(CurrentTaxLot))
                assert position_row is not None
                assert lot_row is not None
                assert position_row.broker_position_id == "101"
                assert position_row.broker_product_id == (
                    '{"nested":{"precise":{"$decimal":"0.123456789012345678901234567890123456789"},'
                    '"unicode":"\\u00e9"},"symbol":"AAA","typeCode":"EQUITY"}'
                )
                assert position_row.as_of == NOW
                assert lot_row.broker_total_cost_usd == Decimal("255.87")
                assert lot_row.broker_total_cost_source_usd == Decimal("255.87")
                assert lot_row.broker_acquired_date_source == (
                    '{"type":"integer","value":"1772168400000"}'
                )
        finally:
            restarted_engine.dispose()
    finally:
        engine.dispose()


@contextmanager
def _synced_position_client(
    app_factory: AppFactory, tmp_path: Path, responses: Sequence[requests.Response]
) -> Generator[tuple[TestClient, sessionmaker[Session], StubTransport]]:
    app, engine, factory, transport, _ = _publication_app(app_factory, tmp_path, responses)
    try:
        with TestClient(app, base_url="http://localhost:8000") as client:
            sync_result(client)
            yield client, factory, transport
    finally:
        engine.dispose()


@pytest.mark.parametrize("foreign_quote", [False, True])
def test_order_funding_checks_all_orders_and_only_ticket_quote_without_publishing(
    app_factory: AppFactory, tmp_path: Path, foreign_quote: bool
) -> None:
    leg = {"Product": {"symbol": "AAA", "securityType": "EQ"}, "orderAction": "BUY"}
    detail = {"status": "OPEN", "Instrument": [leg]}
    order = {"orderId": 1, "orderType": "EQ", "OrderDetail": [detail]}
    computed = {
        "cashAvailableForInvestment": "30.123456789012345678",
        "settledCashForInvestment": "10.50",
    }
    prior = NOW - timedelta(days=3)
    quote = _quote(
        "AAA" if foreign_quote else "BBB", timestamp=_epoch_seconds(prior), last=Decimal("5.25")
    )
    quote["quoteStatus"] = "DELAYED"
    responses = [
        *_successful_cycle(),
        _response(_accounts(_account())),
        _response({"OrdersResponse": {"Order": [order]}}),
        _response({"BalanceResponse": {"accountId": ACCOUNT_ID, "Computed": computed}}),
        _response(_quote_response(quote)),
    ]
    with _synced_position_client(app_factory, tmp_path, responses) as (client, factory, transport):
        before = _financial_signature(factory)
        start = len(transport.calls)
        path = "/api/v1/orders/check-funding?ticker="
        for invalid in ("AAA,BBB", "AAA&ticker=BBB", "..", "AAA/BBB"):
            assert client.post(path + invalid).status_code == 422
        assert len(transport.calls) == start
        result = client.post(path + "bbb")
        assert _financial_signature(factory) == before
        if foreign_quote:
            assert result.status_code == 422
            assert result.json()["code"] == "etrade_read_quote_symbol_foreign"
            return
        assert result.status_code == 200, result.text
        data = result.json()
        assert data["ticker"] == "BBB"
        assert data["listing"]["orders"][0]["details"][0]["legs"][0]["symbol"] == "AAA"
        assert data["investable_cash_usd"] == "30.123456789012345678"
        assert data["settled_buying_power_usd"] == "10.50"
        assert data["balance_as_of"] is None
        assert datetime.fromisoformat(data["quote_as_of"]) == prior
        assert data["quote_status"] == "DELAYED"
        assert data["last_trade_usd"] == "5.25"
        calls = transport.calls[start:]
        assert len(calls) == 4
        assert all(call.method == "GET" for call in calls)
        assert (calls[-1].url or "").split("?")[0].endswith("/market/quote/BBB")


def test_order_activity_widens_to_published_history_without_changing_snapshot(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    last = HISTORY_END - timedelta(days=1)
    leg = {"Product": {"symbol": "AAA", "securityType": "EQ"}, "orderAction": "BUY"}
    detail = {"placedTime": int(NOW.timestamp()) * 1000, "status": "OPEN", "Instrument": [leg]}
    order = {"orderId": 1, "orderType": "EQ", "OrderDetail": [detail]}
    responses = [
        *_successful_cycle(),
        _response(_accounts(_account())),
        _response({"OrdersResponse": {"Order": [order]}}),
        _response(
            {
                "TransactionListResponse": {
                    "transactionCount": 0,
                    "moreTransactions": False,
                    "Transaction": [],
                }
            }
        ),
        _response({"OrdersResponse": {"Order": []}}),
    ]
    app, engine, factory, transport, _ = _publication_app(
        app_factory, tmp_path, responses, history_end=last
    )
    try:
        with TestClient(app, base_url="http://localhost:8000") as client:
            sync_result(client)
            before = _financial_signature(factory)
            calls = len(transport.calls)
            path = "/api/v1/orders/check-activity"
            assert client.post(path, params={"order_id": "0"}).status_code == 422
            assert len(transport.calls) == calls
            result = client.post(path, params={"order_id": "1"})
            assert result.status_code == 200, result.text
            assert result.json()["start_date"] == last.isoformat()
            assert f"startDate={last:%m%d%Y}" in transport.calls[-2].path_url
            assert _financial_signature(factory) == before
    finally:
        engine.dispose()


@pytest.mark.parametrize("stale", [False, True])
def test_order_position_check_is_targeted_and_read_only(
    app_factory: AppFactory, tmp_path: Path, stale: bool
) -> None:
    responses = [*_successful_cycle(), _response(_accounts(_account()))]
    if stale:
        responses.extend(
            [
                _response({}, status=404),
                _response(
                    _portfolio([_position("BBB", position_id="201"), _position(position_id="202")])
                ),
            ]
        )
    leg = {
        "Product": {"securityType": " eq ", "symbol": " aaa "},
        "orderAction": "SELL",
        "orderedQuantity": "0.75",
        "filledQuantity": "0.125",
    }
    responses.extend(
        [
            _response(
                _detail({**_lot(), "availableQty": 0, "symbol": " aaa ", "securityType": " eq "})
            ),
            _response(
                {
                    "OrdersResponse": {
                        "Order": [
                            {
                                "orderId": 1,
                                "orderType": "EQ",
                                "OrderDetail": [
                                    {"status": "OPEN", "Instrument": [leg]},
                                    {"status": "CANCELLED", "Instrument": [leg]},
                                ],
                            }
                        ]
                    }
                }
            ),
        ]
    )
    with _synced_position_client(app_factory, tmp_path, responses) as (client, factory, transport):
        before = _financial_signature(factory)
        start = len(transport.calls)
        result = client.post("/api/v1/orders/check-position?ticker=aaa")
        assert result.status_code == 200, result.text
        data = result.json()
        assert data["position_id"] == ("202" if stale else "101")
        assert data["lots"][0]["lot_id"] == "lot-aaa-1"
        assert data["lots"][0]["remaining"] == "1"
        details = data["open_orders"]["orders"][0]["details"]
        assert len(details) == 1
        assert details[0]["legs"][0]["filled"] == "0.125"
        urls = [call.url or "" for call in transport.calls[start:]]
        assert [urlsplit(url).path.split("/")[-1] for url in urls] == (
            ["list", "101", "portfolio", "202", "orders"] if stale else ["list", "101", "orders"]
        )
        assert "symbol=AAA" in urls[-1]
        assert _financial_signature(factory) == before


@pytest.mark.parametrize(
    "override",
    [
        {"accountIdKey": "wrong"},
        {"Product": {"symbol": "BBB"}},
        {"positionId": "222"},
        {"acquiredDate": 1_772_081_000_000},
        None,
    ],
)
def test_order_position_rejects_unconfirmed_detail(
    app_factory: AppFactory, tmp_path: Path, override: dict[str, object] | None
) -> None:
    responses = [*_successful_cycle(), _response(_accounts(_account()))]
    if override is None:
        responses.extend([_response(_detail()), _response(_portfolio([_position()]))])
    else:
        responses.append(_response(_detail({**_lot(), **override})))
    with _synced_position_client(app_factory, tmp_path, responses) as (client, _, _):
        result = client.post("/api/v1/orders/check-position?ticker=AAA")
        assert result.status_code == 422, result.text


@pytest.mark.parametrize(
    ("lots", "shares"),
    [
        ([_lot(lot_id="new")], "1"),
        ([_lot(), _lot(lot_id="new", shares=Decimal("0.125"))], "1.125"),
        ([_lot(shares=Decimal("0.75"))], "0.75"),
    ],
)
def test_order_position_reconciles_live_lots_without_publishing(
    app_factory: AppFactory, tmp_path: Path, lots: list[dict[str, object]], shares: str
) -> None:
    account = _account()
    del account["accountId"]
    summary = {
        "accountIdKey": None,
        "accountId": ACCOUNT_ID,
        "Position": [_position(shares=Decimal(shares))],
    }
    responses = [
        *_successful_cycle(),
        _response(_accounts(account)),
        _response(_detail(*lots)),
        _response({"PortfolioResponse": {"AccountPortfolio": summary}}),
        _response({}, status=204),
    ]
    with _synced_position_client(app_factory, tmp_path, responses) as (client, factory, transport):
        before = _financial_signature(factory)
        result = client.post("/api/v1/orders/check-position?ticker=AAA")
        assert result.status_code == 200, result.text
        assert result.json()["position_quantity"] == shares
        assert [lot["lot_id"] for lot in result.json()["lots"]] == [
            lot["positionLotId"] for lot in lots
        ]
        assert "/portfolio?" in (transport.calls[-2].url or "")
        assert _financial_signature(factory) == before


@pytest.mark.parametrize(
    ("summary", "code"),
    [
        (_portfolio([_position("BBB")]), "etrade_position_missing"),
        (
            _portfolio([{**_position(), "Product": {"securityType": "EQ", "cusip": "different"}}]),
            "etrade_security_mismatch",
        ),
        (_portfolio([_position()], account_key="wrong"), "etrade_read_portfolio_account_mismatch"),
    ],
)
def test_order_position_requires_matching_summary_for_new_lot(
    app_factory: AppFactory, tmp_path: Path, summary: dict[str, object], code: str
) -> None:
    responses = [
        *_successful_cycle(),
        _response(_accounts(_account())),
        _response(_detail(_lot(lot_id="new"))),
        _response(summary),
    ]
    with _synced_position_client(app_factory, tmp_path, responses) as (client, _, _):
        result = client.post("/api/v1/orders/check-position?ticker=AAA")
        assert result.status_code == 422
        assert result.json()["code"] == code


@pytest.mark.parametrize("status", [404, 500, 429])
def test_order_position_preserves_upstream_failure(
    app_factory: AppFactory, tmp_path: Path, status: int
) -> None:
    responses = [*_successful_cycle(), _response(_accounts(_account()))]
    responses.extend(_response({}, status=status) for _ in range(3 if status == 429 else 1))
    if status == 404:
        responses.append(_response(_portfolio([_position()])))
    with _synced_position_client(app_factory, tmp_path, responses) as (client, _, transport):
        result = client.post("/api/v1/orders/check-position?ticker=AAA")
        assert result.status_code == 502
        assert result.json()["code"] == "etrade_read_http_error"
        assert ("/portfolio?" in (transport.calls[-1].url or "")) == (status == 404)


def test_order_position_unknown_ticker_stays_local(app_factory: AppFactory, tmp_path: Path) -> None:
    with _synced_position_client(app_factory, tmp_path, _successful_cycle()) as (
        client,
        _,
        transport,
    ):
        before = len(transport.calls)
        result = client.post("/api/v1/orders/check-position?ticker=BBB")
        assert result.status_code == 409
        assert result.json()["code"] == "etrade_position_unknown"
        assert len(transport.calls) == before


def test_empty_composed_portfolio_publishes_complete_first_binding(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    responses = _http_responses(
        position_rows=(),
        lot_rows=(),
        transaction_rows=(),
    )
    app, engine, factory, transport, _ = _publication_app(app_factory, tmp_path, responses)
    try:
        with TestClient(app, base_url="http://localhost:8000") as client:
            result = sync_result(client)
            assert result["generation"] == 1
            portfolio = client.get("/api/v1/portfolio").json()
            assert portfolio["status"] == "ready"
            assert portfolio["position_count"] == 0
            assert portfolio["positions"] == []
            assert portfolio["coverage"]["positions"] is True
            assert portfolio["coverage"]["lots"] is True
            assert client.get("/api/v1/lots").json()["items"] == []
            assert client.get("/api/v1/lots").json()["cache"]["quantity_coverage_complete"] is True
            with factory() as session:
                account = session.get(Account, 1)
                state = session.get(SyncState, 1)
                assert account is not None
                assert account.broker_account_id_key == ACCOUNT_KEY
                assert state is not None
                assert state.current_generation == 1
                assert state.complete
                assert session.scalar(select(CurrentPosition)) is None
                assert session.scalar(select(CurrentTaxLot)) is None
                assert session.scalar(select(CurrentQuote)) is None
                assert session.scalar(select(BrokerTransaction)) is None
            assert transport.responses == []
    finally:
        engine.dispose()


def test_failed_candidate_quote_read_preserves_published_financial_generation(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    unauthorized = _response({})
    unauthorized.status_code = 401
    accepted_quote = _quote("ITOT", timestamp=_epoch_seconds(NOW))
    app, engine, factory, transport, _ = _publication_app(
        app_factory,
        tmp_path,
        [
            *_successful_cycle(candidate_quotes=(accepted_quote,)),
            *_successful_cycle(cash_usd=Decimal("9876.54"), quote_failure=unauthorized),
        ],
    )
    try:
        with TestClient(app, base_url="http://localhost:8000") as client:
            activate_test_policy(client, candidate_ticker="ITOT")
            sync_result(client)
            with factory() as session:
                account = session.get(Account, 1)
                state = session.get(SyncState, 1)
                quote_row = session.scalar(select(CurrentQuote))
                assert account is not None
                assert account.cash_usd == Decimal("1234.567890123456789")
                assert state is not None
                successful_started_at = state.started_at
                assert quote_row is not None
                published_quote = (
                    quote_row.security_id,
                    quote_row.source,
                    quote_row.as_of,
                    quote_row.quality,
                    quote_row.sync_generation,
                    quote_row.bid_usd,
                    quote_row.ask_usd,
                    quote_row.last_usd,
                )
            failed = sync_result(client, failed=True)
            assert failed["code"] == "etrade_read_http_error"
            lots_status = client.get("/api/v1/lots").json()["cache"]
            failure = client.get("/api/v1/activity?event_type=sync&status=failed").json()["items"][
                0
            ]
            reported_attempt = datetime.fromisoformat(lots_status["last_attempted_at"])
            persisted_attempt = datetime.fromisoformat(failure["details"]["attempt_started_at"])
            assert reported_attempt == persisted_attempt
            assert reported_attempt != successful_started_at
            with factory() as session:
                state = session.get(SyncState, 1)
                account = session.get(Account, 1)
                position = session.scalar(select(CurrentPosition))
                lot = session.scalar(select(CurrentTaxLot))
                quote_row = session.scalar(select(CurrentQuote))
                assert state is not None
                assert state.current_generation == 1
                assert state.started_at == successful_started_at
                assert account is not None
                assert account.cash_usd == Decimal("1234.567890123456789")
                assert position is not None
                assert position.sync_generation == 1
                assert lot is not None
                assert lot.broker_lot_id == "lot-aaa-1"
                assert quote_row is not None
                assert (
                    quote_row.security_id,
                    quote_row.source,
                    quote_row.as_of,
                    quote_row.quality,
                    quote_row.sync_generation,
                    quote_row.bid_usd,
                    quote_row.ask_usd,
                    quote_row.last_usd,
                ) == published_quote
            assert (
                sum("/market/quote/AAA,ITOT" in (request.url or "") for request in transport.calls)
                == 2
            )
    finally:
        engine.dispose()


def test_etrade_candidate_quote_publication_rejects_concurrent_policy_save(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    quote = _quote("ITOT", timestamp=_epoch_seconds(NOW))
    factory_holder: list[sessionmaker[Session]] = []
    save_policy_during_quote = [False]

    def change_policy(request: requests.PreparedRequest) -> None:
        if not save_policy_during_quote[0] or "/market/quote/AAA,ITOT" not in (request.url or ""):
            return
        save_policy_during_quote[0] = False
        with factory_holder[0].begin() as session:
            policy = session.get(Policy, 1)
            allowed = session.scalar(
                select(PolicyAllowedSecurity).where(PolicyAllowedSecurity.ticker == "ITOT")
            )
            assert policy is not None
            assert allowed is not None
            if session.scalar(select(Security).where(Security.ticker == "VTI")) is None:
                session.add(Security(ticker="VTI", asset_type="ETF"))
                session.flush()
            allowed.ticker = "VTI"
            policy.save_token = str(uuid4())

    app, engine, factory, transport, _ = _publication_app(
        app_factory,
        tmp_path,
        [
            *_successful_cycle(candidate_quotes=(quote,)),
            *_successful_cycle(cash_usd=Decimal("9876.54"), candidate_quotes=(quote,)),
        ],
        before_send=change_policy,
    )
    factory_holder.append(factory)
    try:
        with TestClient(app, base_url="http://localhost:8000") as client:
            activate_test_policy(client, candidate_ticker="ITOT")
            sync_result(client)
            published = _financial_signature(factory)
            save_policy_during_quote[0] = True
            rejected = sync_result(client, failed=True)
            assert rejected["code"] == "etrade_sync_policy_changed"
            assert "retry Sync All" in rejected["message"]
            assert rejected["details"]["retry_sync"] is True
            assert _financial_signature(factory) == published
            assert (
                sum("/market/quote/AAA,ITOT" in (request.url or "") for request in transport.calls)
                == 2
            )
    finally:
        engine.dispose()


def test_late_sync_failure_does_not_replace_newer_failure_status(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    quote = _quote("ITOT", timestamp=_epoch_seconds(NOW))
    late_failure = _response({})
    late_failure.status_code = 403
    newer_failure = _response({})
    newer_failure.status_code = 401
    quote_waiting = Event()
    release_quote = Event()
    block_late_quote = [False]

    def pause_late_quote(request: requests.PreparedRequest) -> None:
        if block_late_quote[0] and "/market/quote/AAA,ITOT" in (request.url or ""):
            block_late_quote[0] = False
            quote_waiting.set()
            assert release_quote.wait(timeout=20)

    app, engine, factory, _, late_broker = _publication_app(
        app_factory,
        tmp_path,
        [
            *_successful_cycle(candidate_quotes=(quote,)),
            *_successful_cycle(cash_usd=Decimal("567.89"), quote_failure=late_failure),
        ],
        before_send=pause_late_quote,
    )
    newer_success_broker, _, _ = _adapter(
        _successful_cycle(cash_usd=Decimal("567.89"), candidate_quotes=(quote,)),
        session_factory=factory,
        history_start_date=HISTORY_START,
        history_end_date=HISTORY_END,
    )
    newer_failure_broker, _, _ = _adapter(
        _successful_cycle(cash_usd=Decimal("9876.54"), quote_failure=newer_failure),
        session_factory=factory,
        history_start_date=HISTORY_START,
        history_end_date=HISTORY_END,
    )
    try:
        with TestClient(app, base_url="http://localhost:8000") as client:
            activate_test_policy(client, candidate_ticker="ITOT")
            sync_result(client)
            block_late_quote[0] = True
            with ThreadPoolExecutor(max_workers=1) as executor:
                late_sync = executor.submit(
                    sync_portfolio, factory, late_broker, correlation_id="late-sync"
                )
                try:
                    assert quote_waiting.wait(timeout=20)
                    newer_success = sync_portfolio(
                        factory, newer_success_broker, correlation_id="newer-success"
                    )
                    assert newer_success["generation"] == 2
                    with pytest.raises(AppError) as newer_error:
                        sync_portfolio(
                            factory, newer_failure_broker, correlation_id="newer-failure"
                        )
                    assert newer_error.value.code == "etrade_read_http_error"
                    overview_sync = client.get("/api/v1/portfolio").json()["sync"]
                    assert overview_sync["last_error_summary"] == newer_error.value.message
                    lots_status = client.get("/api/v1/lots").json()["cache"]
                    assert lots_status["current_generation"] == 2
                    assert client.delete("/api/v1/activity").status_code == 204
                    assert client.get("/api/v1/lots").json()["cache"] == lots_status
                finally:
                    release_quote.set()
                with pytest.raises(AppError) as late_error:
                    late_sync.result(timeout=20)
                assert late_error.value.code == "etrade_read_http_error"
            assert client.get("/api/v1/portfolio").json()["sync"] == overview_sync
            assert client.get("/api/v1/lots").json()["cache"] == lots_status
            [ignored] = client.get("/api/v1/activity?correlation_id=late-sync").json()["items"]
            assert ignored["details"]["status_ignored"] is True
            with factory() as session:
                account = session.get(Account, 1)
                assert account is not None
                assert account.cash_usd == Decimal("567.89")
    finally:
        engine.dispose()


def test_sync_requires_each_held_quote(app_factory: AppFactory, tmp_path: Path) -> None:
    partial = _response(_quote_response(_quote("VTI", timestamp=_epoch_seconds(NOW))))
    app, engine, _, transport, _ = _publication_app(
        app_factory, tmp_path, _successful_cycle(quote_failure=partial)
    )
    try:
        with TestClient(app, base_url="http://localhost:8000") as client:
            activate_test_policy(client)
            synced = sync_result(client, failed=True)
            assert synced["details"]["tickers"] == ["AAA"]
            assert client.get("/api/v1/portfolio").json()["status"] == "not_synced"
            assert urlsplit(transport.calls[-1].url or "").path == "/v1/market/quote/AAA,VTI"
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    ("kind", "expected_code"),
    [
        ("invalid_balance", "etrade_read_balance_as_of_invalid"),
        ("foreign_balance", "etrade_read_balance_account_mismatch"),
        ("foreign_transaction", "etrade_read_transaction_account_mismatch"),
        ("partial_page", "etrade_read_transport_error"),
        ("incomplete_history", "incomplete_transaction_history"),
        ("out_of_range_balance", "etrade_read_balance_as_of_invalid"),
    ],
)
def test_failed_composed_publication_retains_all_prior_financial_rows(
    app_factory: AppFactory, tmp_path: Path, kind: str, expected_code: str
) -> None:
    responses = [*_successful_cycle(), *_failure_cycle(kind)]
    app, engine, factory, transport, _ = _publication_app(app_factory, tmp_path, responses)
    try:
        with TestClient(app, base_url="http://localhost:8000") as client:
            successful = sync_result(client)
            assert successful["generation"] == 1
            published = client.get("/api/v1/lots").json()["cache"]
            assert published["source_generation"] == 1
            assert published["source_as_of"] == client.get("/api/v1/portfolio").json()["as_of"]
            assert (
                published["cached_at"]
                == client.get("/api/v1/portfolio").json()["sync"]["completed_at"]
            )
            assert published["cache_revision"] is None
            before_cache = published.copy()
            _seed_independent_exposure(factory)
            before = _financial_signature(factory)
            failure_call_offset = len(transport.calls)
            failed = sync_result(client, failed=True)
            if kind in {"partial_page", "incomplete_history"}:
                failure_paths = [
                    urlsplit(call.url).path
                    for call in transport.calls[failure_call_offset:]
                    if call.url is not None
                ]
                expected_tx_attempts = 3 if kind == "partial_page" else 1
                assert failure_paths == [
                    "/v1/accounts/list",
                    *([f"/v1/accounts/{ACCOUNT_KEY}/transactions"] * expected_tx_attempts),
                ]
            assert failed["code"] == expected_code
            if kind == "incomplete_history":
                assert failed["message"] == (
                    "E*TRADE transaction 'transaction-1': unsupported transactionType "
                    "'Option Assignment' (trade date 2026-11-10, ticker 'AAA', quantity 1, "
                    "amount -10.25); current state was not changed"
                )
            assert _financial_signature(factory) == before
            portfolio = client.get("/api/v1/portfolio").json()
            assert portfolio["sync"]["generation"] == 1
            assert portfolio["sync"]["complete"] is True
            assert portfolio["sync"]["last_error_code"] == expected_code
            lots_cache = client.get("/api/v1/lots").json()["cache"]
            for key in ("source_generation", "source_as_of", "cached_at", "cache_revision"):
                assert lots_cache[key] == before_cache[key]
            assert lots_cache["current_generation"] == 1
            assert lots_cache["last_error_code"] == expected_code
            assert lots_cache["freshness"] == "current"
            assert portfolio["coverage"]["lookthrough"] is True
            failures = client.get("/api/v1/activity?event_type=sync&status=failed").json()
            assert failures["total"] == 1
            assert failures["items"][0]["details"]["code"] == expected_code
            if kind == "incomplete_history":
                assert failures["items"][0]["details"]["message"] == failed["message"]
                assert portfolio["sync"]["last_error_summary"] == failed["message"]
    finally:
        engine.dispose()


def test_first_account_binding_waits_for_a_successful_post_flush_commit(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    cycle = _successful_cycle()
    app, engine, factory, _, _ = _publication_app(app_factory, tmp_path, [*cycle, *cycle])
    listener, observed = _arm_post_flush_failure(engine)
    try:
        with TestClient(app, base_url="http://localhost:8000") as client:
            failed = sync_result(client, failed=True)
            assert failed["code"] == "sync_publish_failed"
            failed_lots = client.get("/api/v1/lots")
            assert failed_lots.status_code == 200, failed_lots.text
            failed_lots_payload = failed_lots.json()
            failed_cache = failed_lots_payload["cache"]
            assert failed_lots_payload["source_generation"] is None
            assert failed_cache["source_generation"] is None
            assert failed_cache["source_as_of"] is None
            assert failed_cache["cached_at"] is None
            assert failed_cache["cache_revision"] is None
            assert failed_cache["freshness"] == "unknown"
            assert failed_cache["quantity_coverage_complete"] is False
            assert failed_cache["last_error_code"] == "sync_publish_failed"

            assert {
                "insert into current_position",
                "insert into current_tax_lot",
            } <= observed
            with factory() as session:
                assert session.get(Account, 1) is None
                state = session.get(SyncState, 1)
                assert state is not None
                assert state.current_generation == 0
                assert state.complete is False
                assert session.scalar(select(CurrentPosition)) is None
                assert session.scalar(select(CurrentTaxLot)) is None
                assert session.scalar(select(CurrentQuote)) is None
                assert session.scalar(select(BrokerTransaction)) is None
            failed_events = client.get("/api/v1/activity?event_type=sync&status=failed").json()
            assert failed_events["total"] == 1
            assert failed_events["items"][0]["details"]["code"] == "sync_publish_failed"

            successful = sync_result(client)
            assert successful["generation"] == 1
            with factory() as session:
                account = session.get(Account, 1)
                assert account is not None
                assert account.broker_account_id_key == ACCOUNT_KEY
    finally:
        event.remove(engine, "after_cursor_execute", listener)
        engine.dispose()


def test_post_flush_failure_rolls_back_complete_generation_and_reports_failure(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    initial = _successful_cycle()
    changed_position = _position()
    changed_position["marketValue"] = Decimal("200.50")
    update = _successful_cycle(
        cash_usd=Decimal("4321.00"),
        settled_cash_usd=Decimal("6543.00"),
        position_rows=(changed_position,),
        lot_rows=(_lot(total_cost=Decimal("255.87")),),
    )
    app, engine, factory, _, _ = _publication_app(
        app_factory, tmp_path, [*initial, *update, *initial]
    )
    try:
        with TestClient(app, base_url="http://localhost:8000") as client:
            sync_result(client)
            _seed_independent_exposure(factory)
            before = _financial_signature(factory)
            listener, observed = _arm_post_flush_failure(engine)
            try:
                failed = sync_result(client, failed=True)
            finally:
                event.remove(engine, "after_cursor_execute", listener)
            assert failed["code"] == "sync_publish_failed"
            assert {
                "update account",
                "delete from current_tax_lot",
                "insert into current_position",
                "insert into current_tax_lot",
            } <= observed
            assert _financial_signature(factory) == before
            portfolio = client.get("/api/v1/portfolio").json()
            assert portfolio["cash_usd"] == "1234.567890123456789"
            assert portfolio["sync"]["generation"] == 1
            assert portfolio["sync"]["complete"] is True
            assert portfolio["sync"]["last_error_code"] == "sync_publish_failed"
            assert portfolio["coverage"]["lookthrough"] is True
            failures = client.get("/api/v1/activity?event_type=sync&status=failed").json()
            assert failures["total"] == 1
            recovered = sync_result(client)
            assert recovered["generation"] == 2
            assert failures["items"][0]["details"]["code"] == "sync_publish_failed"
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    ("expected_price", "total_cost", "expected_pl", "expected_pct"),
    [
        (
            "0.5",
            Decimal("1e-25"),
            "1.4999999999999999999999999",
            "1499999999999999999999999900.00",
        ),
        (
            "1E-13",
            Decimal("1e-40"),
            "2.999999999999999999999999999E-13",
            "299999999999999999999999999900.00",
        ),
    ],
)
def test_quote_backed_lot_percentage_handles_large_and_tiny_exact_estimates(
    app_factory: AppFactory,
    tmp_path: Path,
    expected_price: str,
    total_cost: Decimal,
    expected_pl: str,
    expected_pct: str,
) -> None:
    position = _position(shares=Decimal(3))
    cycle = _successful_cycle(
        position_rows=(position,),
        lot_rows=(_lot(shares=Decimal(3), total_cost=total_cost),),
        held_price=Decimal(expected_price),
    )
    app, engine, _, _, _ = _publication_app(app_factory, tmp_path, cycle)
    try:
        with TestClient(app, base_url="http://localhost:8000") as client:
            sync_result(client)
            page = client.get("/api/v1/lots?ticker=AAA")
            assert page.status_code == 200, page.text
            lot = page.json()["items"][0]
            assert lot["current_price_usd"] == expected_price
            assert lot["unrealized_pl_usd"] == expected_pl
            assert lot["unrealized_pl_pct"] == expected_pct
            assert "position_value_mark_estimated" not in lot["quality_flags"]
    finally:
        engine.dispose()


def _start_transition_opening_stock_value(client: TestClient) -> str | None:
    reviewed = client.get("/api/v1/policy")
    started = client.post(
        "/api/v1/transition/start",
        json={
            "expected_revision": 0,
            "reviewed_policy_save_token": reviewed.headers["ETag"].strip('"'),
            "reviewed_tax_year": current_eastern_trade_date().year,
        },
    )
    assert started.status_code == 200, started.text
    value: str | None = started.json()["provisional"]["budget"]["opening"]["direct_stock_value_usd"]
    return value


def test_transition_freezes_accepted_stock_marks_at_start(
    app_factory: AppFactory,
    tmp_path: Path,
) -> None:
    held = _position()  # Broker-reported value is 100.25 for the one share.
    responses = [
        *_successful_cycle(
            position_rows=(held,),
            held_price=Decimal("125.50"),
            candidate_quotes=(_quote("ITOT", timestamp=_epoch_seconds(NOW)),),
        ),
        *(
            _response(
                _quote_response(_quote("AAA", timestamp=_epoch_seconds(NOW), last=Decimal(price)))
            )
            for price in ("150.75", "175.25")
        ),
    ]
    app, engine, _, transport, _ = _publication_app(app_factory, tmp_path, responses)
    try:
        with TestClient(app, base_url="http://localhost:8000") as client:
            activate_test_policy(client, candidate_ticker="ITOT")
            sync_result(client)
            portfolio = client.get("/api/v1/portfolio").json()
            assert Decimal(portfolio["us_transition"]["stock_exit"]["opening_usd"]) == Decimal(
                "125.50"
            )
            assert client.post("/api/v1/portfolio/refresh-prices").status_code == 200
            portfolio = client.get("/api/v1/portfolio").json()
            assert Decimal(portfolio["us_transition"]["stock_exit"]["opening_usd"]) == Decimal(
                "150.75"
            )
            calls_before_start = len(transport.calls)
            assert _start_transition_opening_stock_value(client) == "150.75"
            assert len(transport.calls) == calls_before_start
            assert client.post("/api/v1/portfolio/refresh-prices").status_code == 200
            portfolio = client.get("/api/v1/portfolio").json()
            assert Decimal(portfolio["us_transition"]["stock_exit"]["opening_usd"]) == Decimal(
                "175.25"
            )
            readback = client.get("/api/v1/transition").json()
            assert (
                readback["provisional"]["budget"]["opening"]["direct_stock_value_usd"] == "150.75"
            )
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    ("source", "asset_type", "expected"),
    [
        ("ETRADE", "EQUITY", None),
        ("ETRADE", None, "0"),
        ("TEST", "EQUITY", "100.25"),
        ("TEST", "UNCLASSIFIED", None),
    ],
    ids=["missing-quote", "known-empty", "nonbroker", "unresolved"],
)
def test_transition_stock_reference_preserves_known_and_unavailable_values(
    app_factory: AppFactory,
    tmp_path: Path,
    source: str,
    asset_type: str | None,
    expected: str | None,
) -> None:
    app = app_factory(
        database_url=f"sqlite:///{tmp_path / 'opening-reference.sqlite3'}", seed_policy=True
    )
    engine = app.state.runtime.engine
    try:
        with app.state.runtime.session_factory.begin() as session:
            # Seed an already published synthetic generation with no cached quotes.
            session.add_all(
                [
                    Account(
                        id=1,
                        display_name="Synthetic",
                        broker_account_id_key="synthetic-reference",
                        source=source,
                        as_of=NOW,
                        cash_usd=Decimal(0),
                        settled_buying_power_usd=Decimal(0),
                    ),
                    SyncState(
                        id=1, current_generation=1, complete=True, coverage={"positions": True}
                    ),
                ]
            )
            if asset_type is not None:
                security = Security(ticker="AAA", asset_type=asset_type)
                session.add(security)
                session.flush()
                session.add(
                    CurrentPosition(
                        account_id=1,
                        security_id=security.id,
                        sync_generation=1,
                        as_of=NOW,
                        shares=Decimal(1),
                        market_value_usd=Decimal("100.25"),
                    )
                )
        with TestClient(app, base_url="http://localhost:8000") as client:
            assert _start_transition_opening_stock_value(client) == expected
    finally:
        engine.dispose()


def test_order_check_requires_binding_before_reading(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    app, engine, _, transport, _ = _publication_app(app_factory, tmp_path, [])
    try:
        with TestClient(app, base_url="http://localhost:8000") as client:
            before = len(transport.calls)
            result = client.post("/api/v1/orders/check")
            assert result.status_code == 409
            assert result.json()["code"] == "etrade_account_unbound"
            assert len(transport.calls) == before
    finally:
        engine.dispose()


def test_order_check_uses_persisted_binding_without_portfolio_sync(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    responses = [
        _response(
            {"AccountListResponse": {"Accounts": {"Account": [_account("other", 42), _account()]}}}
        ),
        _response({"OrdersResponse": {"Order": []}}),
    ]
    app, engine, factory, transport, _ = _publication_app(app_factory, tmp_path, responses)
    try:
        with TestClient(app, base_url="http://localhost:8000") as client:
            with factory.begin() as session:
                session.add(
                    Account(
                        broker_account_id_key=ACCOUNT_KEY,
                        display_name="Synthetic",
                        source="ETRADE",
                        as_of=NOW,
                        cash_usd=Decimal(0),
                        settled_buying_power_usd=Decimal(0),
                    )
                )
            result = client.post("/api/v1/debug/inspect/orders")
            assert result.status_code == 200, result.text
            assert result.headers["Cache-Control"] == "no-store"
            payload = result.json()
            assert payload["result"]["orders"] == []
            assert payload["reads"][-1]["request"] == "GET /v1/accounts/[account]/orders?count=100"
            assert transport.calls[-1].path_url == f"/v1/accounts/{ACCOUNT_KEY}/orders?count=100"
            with factory() as session:
                assert session.get(SyncState, 1) is None
    finally:
        engine.dispose()


def test_holdings_sync_keeps_history_and_prices_without_requesting_either(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    holdings = _http_responses(
        position_rows=(_position(shares=Decimal(3)),),
        lot_rows=(_lot(shares=Decimal(3)),),
        balance_cash_usd=Decimal(50),
    )
    candidate = _quote("ITOT", timestamp=_epoch_seconds(NOW))
    app, engine, factory, transport, _ = _publication_app(
        app_factory,
        tmp_path,
        [*_successful_cycle(candidate_quotes=(candidate,)), holdings[0], *holdings[2:]],
        phase_c_worker=optimize_worker,
    )
    try:
        with TestClient(app, base_url="http://localhost:8000") as client:
            activate_test_policy(client, candidate_ticker="ITOT")
            sync_result(client)
            before = client.get("/api/v1/portfolio").json()
            calls = len(transport.calls)
            sync_result(client, scope="holdings")
            assert len(transport.calls) - calls == 4
            current = client.get("/api/v1/portfolio").json()
            assert current["cash_usd"] == "50"
            assert current["positions"][0]["shares"] == "3"
            assert client.get("/api/v1/lots").json()["items"][0]["remaining_shares"] == "3"
            assert current["positions"][0]["quote_as_of"] == before["positions"][0]["quote_as_of"]
            assert current["positions"][0]["market_value_usd"] == "300.75"
            assert current["prices_updated_at"] == before["prices_updated_at"]
            assert current["coverage"] == before["coverage"]
            with factory() as session:
                assert session.scalar(select(BrokerTransaction)) is not None
            planned = terminal_operation(client, start_fresh(client, HISTORY_END))
            assert planned["status"] == "completed", planned
    finally:
        engine.dispose()


def test_holdings_sync_does_not_price_a_new_holding_from_broker_value(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    position = _position("BBB", position_id="202")
    product = position["Product"]
    assert isinstance(product, dict)
    product["cusip"] = "987654321"
    holdings = _http_responses(position_rows=(position,))
    app, engine, _, _, _ = _publication_app(
        app_factory, tmp_path, [*_successful_cycle(), holdings[0], *holdings[2:]]
    )
    try:
        with TestClient(app, base_url="http://localhost:8000") as client:
            sync_result(client)
            sync_result(client, scope="holdings")
            current = client.get("/api/v1/portfolio").json()
            assert current["unpriced_tickers"] == ["BBB"]
            [lot] = client.get("/api/v1/lots?ticker=BBB").json()["items"]
            assert lot["current_price_usd"] is None
            assert lot["unrealized_pl_usd"] is None
            assert lot["unrealized_pl_pct"] is None
            assert current["coverage"]["quotes"] is False
            assert current["portfolio_total_usd"] is None
    finally:
        engine.dispose()


def test_transaction_sync_only_reads_history_and_keeps_holdings_and_marks(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    responses = [
        *_http_responses(),
        _response(_quote_response(_quote("AAA", timestamp=_epoch_seconds(NOW)))),
        *_http_responses(transaction_rows=(_transaction(),))[:2],
    ]
    app, engine, factory, transport, _ = _publication_app(app_factory, tmp_path, responses)
    try:
        with TestClient(app, base_url="http://localhost:8000") as client:
            sync_result(client)
            before = client.get("/api/v1/portfolio").json()
            calls = len(transport.calls)
            payload = {"request_id": str(uuid4()), "scope": "transactions"}
            path = "/api/v1/portfolio/sync"
            completed = terminal_operation(client, client.post(path, json=payload))
            assert completed["status"] == "completed"
            assert completed["scope"] == "transactions"
            conflict = client.post(path, json={**payload, "scope": "all"})
            assert conflict.status_code == 409
            assert len(transport.calls) - calls == 2
            with factory() as session:
                assert session.scalars(select(BrokerTransaction)).one().amount_usd == Decimal(
                    "-10.25"
                )
            current = client.get("/api/v1/portfolio").json()
            for key in (
                "positions",
                "as_of",
                "cash_usd",
                "settled_buying_power_usd",
                "prices_updated_at",
            ):
                assert current[key] == before[key]
            assert current["sync"]["completed_at"] == before["sync"]["completed_at"]
            assert current["sync"]["generation"] > before["sync"]["generation"]
            assert client.get("/api/v1/lots").json()["items"]
    finally:
        engine.dispose()


def test_refresh_prices_updates_overview_and_new_runs_without_syncing(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    older_quote = NOW - timedelta(days=3)
    first_held = _quote("AAA", timestamp=_epoch_seconds(older_quote), last=Decimal(30))
    later_held = _quote("AAA", timestamp=_epoch_seconds(NOW), status="DELAYED", last=Decimal(40))
    candidate = _quote("ITOT", timestamp=_epoch_seconds(older_quote), status="DELAYED")
    held = _position(shares=Decimal(3))
    product = held["Product"]
    assert isinstance(product, dict)
    product["securitySubType"] = "ETF"
    responses = [
        *_http_responses(
            position_rows=(held,),
            lot_rows=({**_lot(shares=Decimal(3)), "availableQty": Decimal(0)},),
            # The broker balance may predate the holdings read in the same sync.
            balance_source=int((NOW - timedelta(seconds=1)).timestamp() * 1000),
            balance_cash_usd=Decimal(0),
            balance_settled_cash_usd=Decimal(0),
        ),
        _response(_quote_response(first_held, candidate)),
        _response(_quote_response(later_held)),
        RuntimeError("synthetic broker failure"),
    ]
    oauth_services: list[EtradeOAuthService] = []
    app, engine, factory, transport, _ = _publication_app(
        app_factory, tmp_path, responses, oauth_out=oauth_services, phase_c_worker=optimize_worker
    )
    try:
        with TestClient(app, base_url="http://localhost:8000") as client:
            activate_test_policy(
                client,
                candidate_ticker="ITOT",
                replacement_ticker="AAA",
                allocation_targets=("100", "0"),
            )
            sync_result(client)
            prior = client.get("/api/v1/portfolio").json()
            assert prior["portfolio_total_usd"] == "90"
            lots_before = client.get("/api/v1/lots").json()["items"]
            first = confirmed_basket(client, start_fresh(client, HISTORY_END))
            assert first.status_code == 200, first.text
            original = first.json()
            calls_before = len(transport.calls)

            refreshed = client.post("/api/v1/portfolio/refresh-prices")
            assert refreshed.status_code == 200, refreshed.text
            assert [urlsplit(call.url or "").path for call in transport.calls[calls_before:]] == [
                "/v1/market/quote/AAA"
            ]
            current = client.get("/api/v1/portfolio").json()
            assert current["prices_updated_at"] == refreshed.json()["prices_updated_at"]
            assert current["prices_updated_at"] != prior["prices_updated_at"]
            for key in ("sync", "as_of", "cash_usd", "settled_buying_power_usd"):
                assert current[key] == prior[key]
            assert current["portfolio_total_usd"] == "120"
            [position] = current["positions"]
            assert position["shares"] == "3"
            assert position["market_value_usd"] == "120"
            assert datetime.fromisoformat(position["quote_as_of"]) == NOW
            assert position["quote_status"] == "DELAYED"
            assert (
                client.get("/api/v1/lots").json()["items"][0]["remaining_shares"]
                == lots_before[0]["remaining_shares"]
            )

            unavailable = client.post("/api/v1/portfolio/refresh-prices")
            assert unavailable.status_code == 502, unavailable.text
            assert unavailable.json()["code"] == "etrade_quote_read_failed"
            assert client.get("/api/v1/portfolio").json() == current

            oauth_services[0].close()
            calls_after = len(transport.calls)
            second = confirmed_basket(client, start_fresh(client, HISTORY_END))
            assert second.status_code == 200, second.text
            result = second.json()
            assert result["source_generation"] == original["source_generation"]
            assert result["prices_updated_at"] == current["prices_updated_at"]
            sell = next(leg for leg in result["consolidated_legs"] if leg["side"] == "SELL")
            buy = next(leg for leg in result["consolidated_legs"] if leg["side"] == "BUY")
            assert sell["estimated_unit_price_usd"] == "40"
            assert Decimal(sell["estimated_notional_usd"]) == Decimal(40) * Decimal(sell["shares"])
            assert [lot["broker_lot_id"] for lot in sell["selected_lots"]] == ["lot-aaa-1"]
            assert sell["shares"] == sell["selected_lots"][0]["shares"]
            assert 0 < Decimal(sell["shares"]) <= 3
            assert sell["leg_id"] in buy["dependencies"]
            assert (buy["ticker"], buy["estimated_unit_price_usd"]) == ("ITOT", "10.02")
            reopened = client.get(f"/api/v1/optimizer/runs/{original['run_id']}/recommendations")
            assert reopened.json()["consolidated_legs"] == original["consolidated_legs"]
            assert (
                next(leg for leg in original["consolidated_legs"] if leg["side"] == "SELL")[
                    "estimated_unit_price_usd"
                ]
                == "30"
            )
            assert len(transport.calls) == calls_after
            with factory() as session:
                run = session.get(OptimizerRun, result["run_id"])
                assert run is not None
                quotes = {quote["ticker"]: quote for quote in run.frozen_input_bundle["quotes"]}
                assert datetime.fromisoformat(quotes["ITOT"]["as_of"]) == older_quote
                assert quotes["ITOT"]["quote_status"] == "DELAYED"
                assert datetime.fromisoformat(quotes["AAA"]["as_of"]) == NOW
    finally:
        engine.dispose()


def test_refresh_prices_publishes_usable_quotes_and_allows_planning_with_retained_marks(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    old = _epoch_seconds(NOW - timedelta(days=3))
    recent = _epoch_seconds(NOW)
    bbb_position = _position("BBB", position_id="202")
    product = bbb_position["Product"]
    assert isinstance(product, dict)
    product["cusip"] = "987654321"
    responses = [
        *_http_responses(position_rows=(_position(), bbb_position)),
        _response(_detail(_lot(lot_id="lot-bbb-1"))),
        _response(
            _quote_response(
                _quote("AAA", timestamp=old),
                _quote("BBB", timestamp=old),
                _quote("ITOT", timestamp=old),
            )
        ),
        _response(_quote_response(_quote("AAA", timestamp=recent, last=Decimal(40)))),
        _response(_quote_response(_quote("BBB", timestamp=recent, last=None))),
        _response(
            _quote_response(_quote("AAA", timestamp=recent), _quote("BBB", timestamp=recent))
        ),
    ]
    app, engine, _, _, _ = _publication_app(
        app_factory, tmp_path, responses, phase_c_worker=optimize_worker
    )
    try:
        with TestClient(app, base_url="http://localhost:8000") as client:
            activate_test_policy(client, candidate_ticker="ITOT")
            sync_result(client)
            prior = client.get("/api/v1/portfolio").json()
            path = "/api/v1/portfolio/refresh-prices"
            partial = client.post(path)
            assert partial.status_code == 200, partial.text
            current = client.get("/api/v1/portfolio").json()
            assert (
                current["unrefreshed_tickers"] == partial.json()["unrefreshed_tickers"] == ["BBB"]
            )
            assert current["prices_updated_at"] == partial.json()["prices_updated_at"]
            assert current["prices_updated_at"] != prior["prices_updated_at"]
            assert current["sync"] == prior["sync"]
            aaa, bbb = current["positions"]
            assert aaa["last_price_usd"] == "40"
            assert datetime.fromisoformat(aaa["quote_as_of"]) == NOW
            assert bbb == prior["positions"][1]
            assert current["portfolio_total_usd"] is not None

            planned = terminal_operation(client, start_fresh(client, HISTORY_END))
            assert planned["status"] == "completed", planned

            none = client.post(path)
            assert none.status_code == 200, none.text
            assert none.json() == {
                "prices_updated_at": current["prices_updated_at"],
                "unrefreshed_tickers": ["AAA", "BBB"],
            }
            assert client.get("/api/v1/portfolio").json()["positions"] == current["positions"]
            recovered = client.post(path)
            assert recovered.status_code == 200, recovered.text
            assert client.get("/api/v1/portfolio").json()["unrefreshed_tickers"] == []
    finally:
        engine.dispose()


def test_complementary_partial_price_refreshes_complete_quote_coverage(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    recent = _epoch_seconds(NOW)
    responses = [
        _response(_quote_response(_quote("AAA", timestamp=recent, last=Decimal(40)))),
        _response(_quote_response(_quote("BBB", timestamp=recent, last=Decimal(50)))),
    ]
    app, engine, factory, _, _ = _publication_app(app_factory, tmp_path, responses)
    try:
        with TestClient(app, base_url="http://localhost:8000") as client:
            with factory.begin() as session:
                session.add(
                    Account(
                        broker_account_id_key=ACCOUNT_KEY,
                        display_name="Synthetic account",
                        source="ETRADE",
                        as_of=NOW,
                        cash_usd=Decimal(0),
                        settled_buying_power_usd=Decimal(0),
                    )
                )
                session.add(
                    SyncState(
                        current_generation=1,
                        complete=True,
                        coverage={
                            "positions": True,
                            "lots": True,
                            "transactions": True,
                            "balances": True,
                            "quotes": False,
                        },
                    )
                )
                aaa = Security(ticker="AAA", asset_type="EQUITY", tradable=True)
                bbb = Security(ticker="BBB", asset_type="EQUITY", tradable=True)
                session.add_all([aaa, bbb])
                session.flush()
                session.add_all(
                    [
                        CurrentPosition(
                            account_id=1,
                            security_id=aaa.id,
                            shares=Decimal(1),
                            market_value_usd=Decimal(40),
                            sync_generation=1,
                            as_of=NOW,
                        ),
                        CurrentPosition(
                            account_id=1,
                            security_id=bbb.id,
                            shares=Decimal(1),
                            market_value_usd=Decimal(50),
                            sync_generation=1,
                            as_of=NOW,
                        ),
                    ]
                )

            first = client.post("/api/v1/portfolio/refresh-prices")
            assert first.status_code == 200, first.text
            after_first = client.get("/api/v1/portfolio").json()
            assert after_first["unrefreshed_tickers"] == ["BBB"]
            assert after_first["unpriced_tickers"] == ["BBB"]
            assert after_first["coverage"]["quotes"] is False
            assert after_first["portfolio_total_usd"] is None

            second = client.post("/api/v1/portfolio/refresh-prices")
            assert second.status_code == 200, second.text
            after_second = client.get("/api/v1/portfolio").json()
            assert after_second["unrefreshed_tickers"] == ["AAA"]
            assert after_second["unpriced_tickers"] == []
            assert after_second["coverage"]["quotes"] is True
            assert after_second["portfolio_total_usd"] == "90"
    finally:
        engine.dispose()


def test_refresh_prices_rejects_an_incomplete_snapshot_without_broker_reads(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    app, engine, factory, transport, _ = _publication_app(app_factory, tmp_path, [])
    try:
        with TestClient(app, base_url="http://localhost:8000") as client:
            with factory.begin() as session:
                session.add(
                    Account(
                        broker_account_id_key=ACCOUNT_KEY,
                        display_name="Synthetic account",
                        source="ETRADE",
                        as_of=NOW,
                        cash_usd=Decimal(0),
                        settled_buying_power_usd=Decimal(0),
                    )
                )
                session.add(SyncState(current_generation=1, complete=False))
            calls_before = len(transport.calls)
            blocked = client.post("/api/v1/portfolio/refresh-prices")
            assert blocked.status_code == 409, blocked.text
            assert blocked.json()["code"] == "portfolio_sync_required"
            assert len(transport.calls) == calls_before
    finally:
        engine.dispose()


@pytest.mark.parametrize("newer_action", ["sync", "refresh-prices", "no-usable-quotes"])
def test_late_price_refresh_cannot_overwrite_newer_portfolio_or_prices(
    app_factory: AppFactory, tmp_path: Path, newer_action: str
) -> None:
    newer_quote = _response(
        _quote_response(
            _quote(
                "AAA",
                timestamp=_epoch_seconds(NOW),
                last=None if newer_action == "no-usable-quotes" else Decimal(50),
            )
        )
    )
    next_read = (
        _successful_cycle(held_price=Decimal(50)) if newer_action == "sync" else [newer_quote]
    )
    app, engine, factory, _, _ = _publication_app(
        app_factory, tmp_path, [*_successful_cycle(), *next_read]
    )
    waiting, release = Event(), Event()

    def pause_quote(request: requests.PreparedRequest) -> None:
        if "/market/quote/" in (request.url or ""):
            waiting.set()
            assert release.wait(timeout=10)

    late_reader, _, _ = _adapter(
        [
            _response(
                _quote_response(_quote("AAA", timestamp=_epoch_seconds(NOW), last=Decimal(40)))
            )
        ],
        before_send=pause_quote,
        session_factory=factory,
    )
    try:
        with TestClient(app, base_url="http://localhost:8000") as client:
            sync_result(client)
            with ThreadPoolExecutor(max_workers=1) as executor:
                late = executor.submit(refresh_prices, factory, late_reader)
                try:
                    assert waiting.wait(timeout=10)
                    if newer_action == "sync":
                        sync_result(client)
                    else:
                        published = client.post("/api/v1/portfolio/refresh-prices")
                        assert published.status_code == 200, published.text
                    newer = client.get("/api/v1/portfolio").json()
                finally:
                    release.set()
                with pytest.raises(AppError) as rejected:
                    late.result(timeout=10)
                assert rejected.value.code == "etrade_pricing_inputs_changed"
            assert newer["positions"][0]["last_price_usd"] == (
                "100.25" if newer_action == "no-usable-quotes" else "50"
            )
            assert client.get("/api/v1/portfolio").json() == newer
    finally:
        engine.dispose()


@pytest.mark.parametrize("configure_before_sync", [True, False])
def test_unpriced_candidate_does_not_block_sync_or_planning(
    app_factory: AppFactory, tmp_path: Path, configure_before_sync: bool
) -> None:
    position = _position()
    position["marketValue"] = Decimal(0)
    app, engine, _, transport, _ = _publication_app(
        app_factory,
        tmp_path,
        _successful_cycle(position_rows=(position,)),
        phase_c_worker=optimize_worker,
    )
    try:
        with TestClient(app, base_url="http://localhost:8000") as client:
            if configure_before_sync:
                activate_test_policy(client, candidate_ticker="ITOT")
            sync_result(client)
            if not configure_before_sync:
                activate_test_policy(client, candidate_ticker="ITOT")
            portfolio = client.get("/api/v1/portfolio").json()
            assert portfolio["unpriced_candidates"] == ["ITOT"]
            planned = terminal_operation(client, start_fresh(client, HISTORY_END))
            assert planned["status"] == "completed", planned
            expected = "AAA,ITOT" if configure_before_sync else "AAA"
            assert urlsplit(transport.calls[-1].url or "").path == f"/v1/market/quote/{expected}"
    finally:
        engine.dispose()
