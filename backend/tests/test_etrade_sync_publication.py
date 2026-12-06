from __future__ import annotations

from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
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
from app.services.sync import sync_portfolio
from tests.etrade_snapshot_support import (
    ACCOUNT_ID,
    ACCOUNT_KEY,
    HISTORY_END,
    HISTORY_START,
    NOW,
    StubTransport,
)
from tests.etrade_snapshot_support import account as _account
from tests.etrade_snapshot_support import adapter as _adapter
from tests.etrade_snapshot_support import epoch_seconds as _epoch_seconds
from tests.etrade_snapshot_support import http_responses as _http_responses
from tests.etrade_snapshot_support import lot as _lot
from tests.etrade_snapshot_support import position as _position
from tests.etrade_snapshot_support import quote as _quote
from tests.etrade_snapshot_support import quote_response as _quote_response
from tests.etrade_snapshot_support import response as _response
from tests.etrade_snapshot_support import seed_policy as _seed_policy
from tests.etrade_snapshot_support import transaction as _transaction
from tests.policy_fixture import activate_test_policy
from tests.test_support import AppFactory


def _successful_cycle(
    *,
    cash_usd: Decimal = Decimal("1234.567890123456789"),
    settled_cash_usd: Decimal = Decimal("987.654321098765432"),
    position_rows: Sequence[dict[str, object]] | None = None,
    lot_rows: Sequence[dict[str, object]] | None = None,
    account_rows: Sequence[dict[str, object]] | None = None,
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
    return _http_responses(
        position_rows=position_rows,
        lot_rows=lot_rows,
        transaction_rows=(_transaction(account_id=ACCOUNT_ID),),
        balance_cash_usd=cash_usd,
        balance_settled_cash_usd=settled_cash_usd,
        account_rows=account_rows,
    )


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
    elif kind == "lot_mismatch":
        responses = _http_responses(
            position_rows=(_position(shares=Decimal(2)),),
            lot_rows=(_lot(shares=Decimal(1)),),
        )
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
    before_send: Callable[[requests.PreparedRequest], None] | None = None,
    clock: Callable[[], datetime] | None = None,
    oauth_out: list[EtradeOAuthService] | None = None,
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
        history_end_date=HISTORY_END,
        clock=clock,
    )
    if oauth_out is not None:
        oauth_out.append(oauth)
    app = app_factory(
        engine=engine,
        broker=adapter,
        etrade_oauth=oauth if oauth_out is not None else None,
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
                row.available_shares,
                row.adjusted_unit_basis_usd,
                row.as_of,
                row.sync_generation,
                row.broker_total_cost_usd,
                row.broker_total_cost_source_usd,
                row.reserved_shares,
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
                available_shares=Decimal(1),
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
            assert client.post("/api/v1/portfolio/sync").status_code == 200
            assert client.post("/api/v1/portfolio/sync").status_code == 200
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
    )
    try:
        with TestClient(app, base_url="http://localhost:8000") as client:
            activate_test_policy(client)
            initial_sync = client.post("/api/v1/portfolio/sync")
            assert initial_sync.status_code == 200, initial_sync.text
            created = client.post(
                "/api/v1/optimizer/runs", json={"proposed_trade_date": "2026-11-13"}
            )
            assert created.status_code == 201, created.text
            run_id = created.json()["run_id"]

            unclassified_sync = client.post("/api/v1/portfolio/sync")
            assert unclassified_sync.status_code == 200, unclassified_sync.text
            portfolio = client.get("/api/v1/portfolio").json()
            assert portfolio["positions"][0]["asset_type"] == "UNCLASSIFIED"
            assert Decimal(portfolio["portfolio_total_usd"]) == Decimal(
                "1234.567890123456789"
            ) + Decimal("100.25")
            assert portfolio["unassigned_tickers"] == ["VTI"]
            assert client.get("/api/v1/lots?ticker=VTI").json()["items"][0]["asset_type"] == (
                "UNCLASSIFIED"
            )

            blocked_run = client.post(
                "/api/v1/optimizer/runs", json={"proposed_trade_date": "2026-11-13"}
            )
            assert blocked_run.status_code == 422
            assert blocked_run.json()["code"] == "unclassified_holdings_present"
            blocked_selection = client.post(
                f"/api/v1/optimizer/runs/{run_id}/selection",
                json={"selected_group_ids": [], "selected_sell_lots": {}},
            )
            assert blocked_selection.status_code == 409
            assert blocked_selection.json()["code"] == "stale_run_source"
            assert blocked_selection.json()["details"]["basket_unchanged"] is True

            recovered_sync = client.post("/api/v1/portfolio/sync")
            assert recovered_sync.status_code == 200, recovered_sync.text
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
        lot_rows=(_lot(shares=Decimal(1), available=Decimal(1), total_cost=Decimal(12)),),
        transaction_rows=(_transaction(account_id=ACCOUNT_ID),),
    )
    second_cycle = [
        *_http_responses(
            position_rows=(
                _position(ticker="AAA", position_id="101"),
                _position(ticker="BBB", position_id="202"),
            ),
            lot_rows=(_lot(shares=Decimal(1), available=Decimal(1), total_cost=Decimal(10)),),
            transaction_rows=(_transaction(account_id=ACCOUNT_ID),),
        ),
        _response({"private": "synthetic-detail-failure"}, status=503),
        _response({"private": "synthetic-detail-failure"}, status=503),
        _response({"private": "synthetic-detail-failure"}, status=503),
    ]
    app, engine, _, _, _ = _publication_app(app_factory, tmp_path, [*first_cycle, *second_cycle])
    try:
        with TestClient(app, base_url="http://localhost:8000") as client:
            first = client.post("/api/v1/portfolio/sync")
            assert first.status_code == 200, first.text
            assert first.json()["omitted_tickers"] == []
            assert client.get("/api/v1/lots?ticker=BBB").json()["total"] == 1

            second = client.post("/api/v1/portfolio/sync")
            assert second.status_code == 200, second.text
            assert second.json()["status"] == "complete"
            assert second.json()["omitted_tickers"] == ["BBB"]
            portfolio = client.get("/api/v1/portfolio").json()
            assert portfolio["sync"]["complete"] is True
            assert "omitted_tickers" not in portfolio
            assert [item["ticker"] for item in portfolio["positions"]] == ["AAA"]
            assert client.get("/api/v1/lots?ticker=BBB").json()["items"] == []
            assert client.get("/api/v1/lots?ticker=AAA").json()["total"] == 1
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
        lot_rows=(_lot(shares=Decimal(3), available=Decimal("2.75"), total_cost=Decimal(1)),),
    )
    second_cycle = _successful_cycle(
        account_rows=(_account("other-account", ACCOUNT_ID + 1), _account()),
    )
    app, engine, factory, transport, _ = _publication_app(
        app_factory,
        tmp_path,
        [
            *first_cycle,
            *second_cycle,
            _response(
                _quote_response(
                    _quote("BBB", timestamp=_epoch_seconds(NOW)),
                    _quote("CCC", timestamp=_epoch_seconds(NOW)),
                )
            ),
        ],
    )
    database_url = f"sqlite:///{tmp_path / 'etrade-sync.sqlite3'}"
    try:
        with TestClient(app, base_url="http://localhost:8000") as client:
            first_sync = client.post("/api/v1/portfolio/sync")
            assert first_sync.status_code == 200, first_sync.text
            assert first_sync.json()["generation"] == 1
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

            assert portfolio["coverage"]["quotes"] is False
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
            assert position["quote_as_of"] is None

            lot_page = client.get("/api/v1/lots?ticker=AAA").json()
            assert lot_page["source_generation"] == 1
            assert lot_page["cache"]["current_generation"] == 1
            assert lot_page["cache"]["quantity_coverage_complete"] is True
            filtered_empty = client.get("/api/v1/lots?ticker=NOT-HELD").json()
            assert filtered_empty["items"] == []
            assert filtered_empty["cache"] == lot_page["cache"]
            assert lot_page["total"] == 1
            lot = lot_page["items"][0]
            assert lot["broker_lot_id"] == "lot-aaa-1"
            assert "broker_total_cost_usd" not in lot
            assert "broker_acquired_date_source" not in lot
            assert "reserved_shares" not in lot
            assert lot["remaining_shares"] == "3"
            assert lot["available_shares"] == "2.75"
            assert lot["adjusted_unit_basis_usd"] == "0.333333333333"
            assert lot["adjusted_total_basis_usd"] == "1"
            assert lot["current_price_usd"] == "33.416666666667"
            assert lot["unrealized_pl_usd"] == "99.25"
            assert lot["unrealized_pl_pct"] == "9925.00"
            assert lot["quality_flags"] == [
                "lot_unit_basis_approximate",
                "position_value_mark_estimated",
            ]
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
                assert quote_row is None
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
                assert lot_row.reserved_shares == Decimal("0.25")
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
            second_sync = client.post("/api/v1/portfolio/sync")
            assert second_sync.status_code == 200, second_sync.text
            assert second_sync.json()["generation"] == 2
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
                "/v1/market/quote/BBB,CCC",
            ]
            assert client.get("/api/v1/portfolio").json()["coverage"]["lookthrough"] is True
            with factory() as session:
                account = session.get(Account, 1)
                assert account is not None
                assert account.broker_account_id_key == ACCOUNT_KEY
                assert len(session.scalars(select(CurrentPosition)).all()) == 1
                assert len(session.scalars(select(CurrentTaxLot)).all()) == 1
                assert len(session.scalars(select(CurrentQuote)).all()) == 2
                assert len(session.scalars(select(BrokerTransaction)).all()) == 1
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
                assert lot_row.reserved_shares == Decimal("0.25")
                assert lot_row.broker_acquired_date_source == (
                    '{"type":"integer","value":"1772168400000"}'
                )
        finally:
            restarted_engine.dispose()
    finally:
        engine.dispose()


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
            result = client.post("/api/v1/portfolio/sync")
            assert result.status_code == 200, result.text
            assert result.json()["generation"] == 1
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
            *_successful_cycle(),
            _response(_quote_response(accepted_quote)),
            *_successful_cycle(cash_usd=Decimal("9876.54")),
            unauthorized,
        ],
    )
    try:
        with TestClient(app, base_url="http://localhost:8000") as client:
            activate_test_policy(client, candidate_ticker="ITOT")
            first = client.post("/api/v1/portfolio/sync")
            assert first.status_code == 200, first.text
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
            failed = client.post("/api/v1/portfolio/sync")
            assert failed.status_code == 502, failed.text
            assert failed.json()["code"] == "etrade_read_http_error"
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
                sum("/market/quote/ITOT" in (request.url or "") for request in transport.calls) == 2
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
        if not save_policy_during_quote[0] or "/market/quote/ITOT" not in (request.url or ""):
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
            *_successful_cycle(),
            _response(_quote_response(quote)),
            *_successful_cycle(cash_usd=Decimal("9876.54")),
            _response(_quote_response(quote)),
        ],
        before_send=change_policy,
    )
    factory_holder.append(factory)
    try:
        with TestClient(app, base_url="http://localhost:8000") as client:
            activate_test_policy(client, candidate_ticker="ITOT")
            initial = client.post("/api/v1/portfolio/sync")
            assert initial.status_code == 200, initial.text
            published = _financial_signature(factory)
            save_policy_during_quote[0] = True
            rejected = client.post("/api/v1/portfolio/sync")
            assert rejected.status_code == 409, rejected.text
            assert rejected.json()["code"] == "etrade_sync_policy_changed"
            assert "retry Sync Portfolio" in rejected.json()["message"]
            assert rejected.json()["details"]["retry_sync"] is True
            assert _financial_signature(factory) == published
            assert (
                sum("/market/quote/ITOT" in (request.url or "") for request in transport.calls) == 2
            )
    finally:
        engine.dispose()


def test_late_sync_failure_does_not_replace_newer_failure_status(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    quote = _quote("ITOT", timestamp=_epoch_seconds(NOW))
    late_failure = _response({})
    late_failure.status_code = 401
    newer_failure = _response({})
    newer_failure.status_code = 401
    quote_waiting = Event()
    release_quote = Event()
    block_late_quote = [False]

    def pause_late_quote(request: requests.PreparedRequest) -> None:
        if block_late_quote[0] and "/market/quote/ITOT" in (request.url or ""):
            block_late_quote[0] = False
            quote_waiting.set()
            assert release_quote.wait(timeout=20)

    app, engine, factory, _, late_broker = _publication_app(
        app_factory,
        tmp_path,
        [
            *_successful_cycle(),
            _response(_quote_response(quote)),
            *_successful_cycle(cash_usd=Decimal("567.89")),
            late_failure,
        ],
        before_send=pause_late_quote,
    )
    newer_success_broker, _, _ = _adapter(
        [*_successful_cycle(cash_usd=Decimal("567.89")), _response(_quote_response(quote))],
        session_factory=factory,
        history_start_date=HISTORY_START,
        history_end_date=HISTORY_END,
    )
    newer_failure_broker, _, _ = _adapter(
        [*_successful_cycle(cash_usd=Decimal("9876.54")), newer_failure],
        session_factory=factory,
        history_start_date=HISTORY_START,
        history_end_date=HISTORY_END,
    )
    try:
        with TestClient(app, base_url="http://localhost:8000") as client:
            activate_test_policy(client, candidate_ticker="ITOT")
            initial = client.post("/api/v1/portfolio/sync")
            assert initial.status_code == 200, initial.text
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
                finally:
                    release_quote.set()
                with pytest.raises(AppError) as late_error:
                    late_sync.result(timeout=20)
                assert late_error.value.code == "etrade_read_http_error"
            lots_status = client.get("/api/v1/lots").json()["cache"]
            assert lots_status["current_generation"] == 2
            assert lots_status["last_error_code"] == newer_error.value.code
            failures = client.get("/api/v1/activity?event_type=sync&status=failed").json()["items"]
            ignored = next(item for item in failures if item["details"].get("status_ignored"))
            active = next(item for item in failures if not item["details"].get("status_ignored"))
            assert datetime.fromisoformat(
                lots_status["last_attempted_at"]
            ) == datetime.fromisoformat(active["details"]["attempt_started_at"])
            assert lots_status["last_attempted_at"] != ignored["details"]["attempt_started_at"]
            with factory() as session:
                account = session.get(Account, 1)
                assert account is not None
                assert account.cash_usd == Decimal("567.89")
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    "case", ["unheld_candidate", "missing_position_mark", "unusable_quote", "crossed_quote"]
)
def test_etrade_sync_quotes_only_unheld_candidates_and_fails_atomically(
    app_factory: AppFactory, tmp_path: Path, case: str
) -> None:
    if case == "missing_position_mark":
        position = _position("VTI", shares=Decimal(3))
        position["marketValue"] = Decimal(0)
        product = position["Product"]
        assert isinstance(product, dict)
        product["securitySubType"] = "ETF"
        responses = _successful_cycle(
            position_rows=(position,),
            lot_rows=(_lot(shares=Decimal(3), available=Decimal(3)),),
        )
    elif case == "unusable_quote":
        delayed_quote = _quote("VTI", timestamp=_epoch_seconds(NOW), status="DELAYED")
        responses = [*_successful_cycle(), _response(_quote_response(delayed_quote))]
    elif case == "crossed_quote":
        crossed_quote = _quote("VTI", timestamp=_epoch_seconds(NOW))
        all_quote = crossed_quote["All"]
        assert isinstance(all_quote, dict)
        all_quote["bid"] = Decimal("10.03")
        all_quote["ask"] = Decimal("10.01")
        responses = [*_successful_cycle(), _response(_quote_response(crossed_quote))]
    else:
        valid_quote = _quote("VTI", timestamp=_epoch_seconds(NOW))
        responses = [*_successful_cycle(), _response(_quote_response(valid_quote))]
    app, engine, factory, transport, _ = _publication_app(app_factory, tmp_path, responses)
    try:
        with TestClient(app, base_url="http://localhost:8000") as client:
            activate_test_policy(client)
            synced = client.post("/api/v1/portfolio/sync")
            if case in {"unusable_quote", "crossed_quote"}:
                assert synced.status_code == 502, synced.text
                assert synced.json()["code"] == "etrade_sync_quote_unavailable"
                assert synced.json()["details"]["tickers"] == ["VTI"]
                assert client.get("/api/v1/portfolio").json()["status"] == "not_synced"
                return

            assert synced.status_code == 200, synced.text
            assert client.get("/api/v1/portfolio").json()["coverage"]["quotes"] is False
            with factory() as session:
                quote = session.scalar(select(CurrentQuote))
                if case == "unheld_candidate":
                    assert quote is not None
                    assert quote.source == "ETRADE"
                    assert quote.quality == "good"
                    assert quote.sync_generation == synced.json()["generation"]
                else:
                    assert quote is None
            quote_requests = [
                request
                for request in transport.calls
                if request.url is not None and "/market/quote/" in request.url
            ]
            assert len(quote_requests) == (1 if case == "unheld_candidate" else 0)
            if case == "missing_position_mark":
                blocked = client.post(
                    "/api/v1/optimizer/runs", json={"proposed_trade_date": "2026-11-13"}
                )
                assert blocked.status_code == 422, blocked.text
                assert blocked.json()["details"]["tickers"] == ["VTI"]
                assert "Sync Portfolio" in blocked.json()["message"]
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    ("kind", "expected_code"),
    [
        ("invalid_balance", "etrade_read_balance_as_of_invalid"),
        ("foreign_balance", "etrade_read_balance_account_mismatch"),
        ("foreign_transaction", "etrade_read_transaction_account_mismatch"),
        ("lot_mismatch", "etrade_read_incomplete_lots"),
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
            successful = client.post("/api/v1/portfolio/sync")
            assert successful.status_code == 200, successful.text
            assert successful.json()["generation"] == 1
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
            failed = client.post("/api/v1/portfolio/sync")
            assert failed.status_code in {409, 422, 502}, failed.text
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
            assert failed.json()["code"] == expected_code
            if kind == "incomplete_history":
                assert failed.json()["message"] == (
                    "E*TRADE transaction 'transaction-1': unsupported transactionType "
                    "'Option Assignment'; current state was not changed"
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
            failed = client.post("/api/v1/portfolio/sync")
            assert failed.status_code == 500
            assert failed.json()["code"] == "sync_publish_failed"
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

            successful = client.post("/api/v1/portfolio/sync")
            assert successful.status_code == 200, successful.text
            assert successful.json()["generation"] == 1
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
            first = client.post("/api/v1/portfolio/sync")
            assert first.status_code == 200, first.text
            _seed_independent_exposure(factory)
            before = _financial_signature(factory)
            listener, observed = _arm_post_flush_failure(engine)
            try:
                failed = client.post("/api/v1/portfolio/sync")
            finally:
                event.remove(engine, "after_cursor_execute", listener)
            assert failed.status_code == 500
            assert failed.json()["code"] == "sync_publish_failed"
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
            recovered = client.post("/api/v1/portfolio/sync")
            assert recovered.status_code == 200, recovered.text
            assert recovered.json()["generation"] == 2
            assert failures["items"][0]["details"]["code"] == "sync_publish_failed"
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    ("position_value", "total_cost", "expected_price", "expected_pl", "expected_pct"),
    [
        (
            Decimal(2),
            Decimal("1e-25"),
            "0.666666666667",
            "1.9999999999999999999999999",
            "1999999999999999999999999900.00",
        ),
        (
            Decimal("1e-12"),
            Decimal("1e-40"),
            "3.333333333333333333333333333E-13",
            "9.999999999999999999999999999E-13",
            "999999999999999999999999999900.00",
        ),
    ],
)
def test_quote_free_lot_percentage_handles_large_and_tiny_exact_estimates(
    app_factory: AppFactory,
    tmp_path: Path,
    position_value: Decimal,
    total_cost: Decimal,
    expected_price: str,
    expected_pl: str,
    expected_pct: str,
) -> None:
    position = _position(shares=Decimal(3))
    position["marketValue"] = position_value
    cycle = _successful_cycle(
        position_rows=(position,),
        lot_rows=(_lot(shares=Decimal(3), available=Decimal(3), total_cost=total_cost),),
    )
    app, engine, _, _, _ = _publication_app(app_factory, tmp_path, cycle)
    try:
        with TestClient(app, base_url="http://localhost:8000") as client:
            synced = client.post("/api/v1/portfolio/sync")
            assert synced.status_code == 200, synced.text
            page = client.get("/api/v1/lots?ticker=AAA")
            assert page.status_code == 200, page.text
            lot = page.json()["items"][0]
            assert lot["current_price_usd"] == expected_price
            assert lot["unrealized_pl_usd"] == expected_pl
            assert lot["unrealized_pl_pct"] == expected_pct
            assert "position_value_mark_estimated" in lot["quality_flags"]
    finally:
        engine.dispose()


def test_optimizer_run_freezes_unheld_candidate_quotes_and_reuses_them(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    quote = _quote("ITOT", timestamp=_epoch_seconds(NOW))
    responses = [*_successful_cycle(), _response(_quote_response(quote))]
    oauth_services: list[EtradeOAuthService] = []
    current_time = [NOW]
    app, engine, factory, transport, _ = _publication_app(
        app_factory,
        tmp_path,
        responses,
        clock=lambda: current_time[0],
        oauth_out=oauth_services,
    )
    try:
        with TestClient(app, base_url="http://localhost:8000") as client:
            activate_test_policy(
                client, candidate_ticker="ITOT", allocation_weight="1", tax_weight="1"
            )
            synced = client.post("/api/v1/portfolio/sync")
            assert synced.status_code == 200, synced.text
            with factory.begin() as session:
                state = session.get(SyncState, 1)
                security = session.scalar(select(Security).where(Security.ticker == "ITOT"))
                assert state is not None
                assert security is not None
                session.add(
                    SecurityExposure(
                        security_id=security.id,
                        dimension="security",
                        exposure_key="US_MARKET",
                        weight=Decimal(1),
                        provider="manual_csv",
                        as_of_date=HISTORY_END,
                    )
                )
                session.add(
                    SecurityExposure(
                        security_id=security.id,
                        dimension="sector",
                        exposure_key="Synthetic sector",
                        weight=Decimal(1),
                        provider="manual_csv",
                        as_of_date=HISTORY_END,
                    )
                )
                state.coverage = {**state.coverage, "lookthrough": True}
                held_security = session.scalar(select(Security).where(Security.ticker == "AAA"))
                assert held_security is not None
                session.add(
                    SecurityExposure(
                        security_id=held_security.id,
                        dimension="sector",
                        exposure_key="Synthetic sector",
                        weight=Decimal(1),
                        provider="manual_csv",
                        as_of_date=HISTORY_END,
                    )
                )
            auth_status = client.get("/api/v1/auth/etrade/status")
            assert auth_status.status_code == 200, auth_status.text
            assert auth_status.json()["authenticated"] is True
            oauth_services[0].close()
            logged_out_status = client.get("/api/v1/auth/etrade/status")
            assert logged_out_status.status_code == 200, logged_out_status.text
            assert logged_out_status.json()["authenticated"] is False
            with factory() as session:
                cached_quote = session.scalar(select(CurrentQuote))
                assert cached_quote is not None
                cached_quote_before = (
                    cached_quote.source,
                    cached_quote.as_of,
                    cached_quote.quality,
                    cached_quote.sync_generation,
                    cached_quote.bid_usd,
                    cached_quote.ask_usd,
                    cached_quote.last_usd,
                )
            current_time[0] = NOW + timedelta(minutes=30)
            calls_before_run = len(transport.calls)

            created = client.post(
                "/api/v1/optimizer/runs", json={"proposed_trade_date": str(HISTORY_END)}
            )
            assert created.status_code == 201, created.text
            assert len(transport.calls) == calls_before_run
            with factory() as session:
                cached_quote = session.scalar(select(CurrentQuote))
                assert cached_quote is not None
                assert (
                    cached_quote.source,
                    cached_quote.as_of,
                    cached_quote.quality,
                    cached_quote.sync_generation,
                    cached_quote.bid_usd,
                    cached_quote.ask_usd,
                    cached_quote.last_usd,
                ) == cached_quote_before
            itot_buys = [
                leg
                for leg in created.json()["consolidated_legs"]
                if leg["ticker"] == "ITOT" and leg["side"] == "BUY"
            ]
            assert itot_buys, created.json()
            assert itot_buys[0]["estimated_unit_price_usd"] == "10.02"
            run_id = created.json()["run_id"]
            with factory() as session:
                run = session.get(OptimizerRun, run_id)
                assert run is not None
                bundle = run.frozen_input_bundle
                assert "quote_read_at" not in bundle
                assert bundle["pricing_mode"] == "etrade_sync_candidate_quotes_v1"
                quote_inputs = bundle["quotes"]
                assert len(quote_inputs) == 1
                assert quote_inputs[0]["ticker"] == "ITOT"
                assert quote_inputs[0]["source"] == "ETRADE"
                assert quote_inputs[0]["quality"] == "good"
                assert quote_inputs[0]["bid_usd"] == "10.01"
                assert quote_inputs[0]["ask_usd"] == "10.03"
                assert quote_inputs[0]["last_usd"] == "10.02"
                assert session.scalar(select(CurrentQuote)) is not None

            quote_urls = [
                request.url
                for request in transport.calls
                if request.url is not None and "/market/quote/ITOT" in request.url
            ]
            assert len(quote_urls) == 1
            reopened = client.get(f"/api/v1/optimizer/runs/{run_id}/recommendations")
            assert reopened.status_code == 200, reopened.text
            reopened_itot_buy = next(
                leg
                for leg in reopened.json()["consolidated_legs"]
                if leg["ticker"] == "ITOT" and leg["side"] == "BUY"
            )
            assert reopened_itot_buy["estimated_unit_price_usd"] == "10.02"
            quote_urls = [
                request.url
                for request in transport.calls
                if request.url is not None and "/market/quote/ITOT" in request.url
            ]
            assert len(quote_urls) == 1
    finally:
        engine.dispose()


def test_etrade_subset_review_reuses_frozen_candidate_quotes(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    quote = _quote("ITOT", timestamp=_epoch_seconds(NOW))
    responses = [
        *_http_responses(
            position_rows=(_position(shares=Decimal(3)),),
            lot_rows=(_lot(shares=Decimal(3), available=Decimal(3)),),
            transaction_rows=(),
            balance_source=int(NOW.timestamp() * 1000),
            balance_cash_usd=Decimal(0),
            balance_settled_cash_usd=Decimal(0),
        ),
        _response(_quote_response(quote)),
    ]
    unauthorized = _response({})
    unauthorized.status_code = 401
    responses.extend([*_successful_cycle(cash_usd=Decimal("9876.54")), unauthorized])
    app, engine, _factory, transport, _ = _publication_app(app_factory, tmp_path, responses)
    try:
        with TestClient(app, base_url="http://localhost:8000") as client:
            activate_test_policy(
                client,
                candidate_ticker="ITOT",
                allocation_weight="1",
                tax_weight="1",
                allocation_targets=("100", "0"),
            )
            synced = client.post("/api/v1/portfolio/sync")
            assert synced.status_code == 200, synced.text
            with _factory.begin() as session:
                state = session.get(SyncState, 1)
                security = session.scalar(select(Security).where(Security.ticker == "ITOT"))
                held_security = session.scalar(select(Security).where(Security.ticker == "AAA"))
                assert state is not None
                assert security is not None
                assert held_security is not None
                for exposed_security, dimension, exposure_key in (
                    (security, "security", "US_MARKET"),
                    (security, "sector", "Synthetic sector"),
                    (held_security, "sector", "Synthetic sector"),
                ):
                    session.add(
                        SecurityExposure(
                            security_id=exposed_security.id,
                            dimension=dimension,
                            exposure_key=exposure_key,
                            weight=Decimal(1),
                            provider="manual_csv",
                            as_of_date=HISTORY_END,
                        )
                    )
                state.coverage = {**state.coverage, "lookthrough": True}

            created = client.post(
                "/api/v1/optimizer/runs", json={"proposed_trade_date": str(HISTORY_END)}
            )
            assert created.status_code == 201, created.text
            initial_legs = created.json()["consolidated_legs"]
            itot_buys = [
                leg for leg in initial_legs if leg["ticker"] == "ITOT" and leg["side"] == "BUY"
            ]
            aaa_sells = [
                leg for leg in initial_legs if leg["ticker"] == "AAA" and leg["side"] == "SELL"
            ]
            assert itot_buys, created.json()
            assert aaa_sells, created.json()
            assert aaa_sells[0]["shares"] == "3"
            assert aaa_sells[0]["estimated_notional_usd"] == "100.25"
            assert itot_buys[0]["estimated_unit_price_usd"] == "10.02"
            assert any(
                lot["broker_lot_id"] == "lot-aaa-1"
                for leg in aaa_sells
                for lot in leg["selected_lots"]
            ), created.json()
            sell_leg_ids = {leg["leg_id"] for leg in aaa_sells}
            assert sell_leg_ids.intersection(itot_buys[0]["dependencies"]), created.json()
            quote_urls = [
                request.url
                for request in transport.calls
                if request.url is not None and "/market/quote/ITOT" in request.url
            ]
            assert len(quote_urls) == 1
            with _factory() as session:
                before_failed_sync = session.get(SyncState, 1)
                assert before_failed_sync is not None
                successful_started_at = before_failed_sync.started_at
                successful_completed_at = before_failed_sync.completed_at
            failed_sync = client.post("/api/v1/portfolio/sync")
            assert failed_sync.status_code == 502, failed_sync.text
            with _factory() as session:
                after_failed_sync = session.get(SyncState, 1)
                assert after_failed_sync is not None
                assert after_failed_sync.current_generation == created.json()["source_generation"]
                assert after_failed_sync.started_at == successful_started_at
                assert after_failed_sync.completed_at == successful_completed_at
                preserved_account = session.get(Account, 1)
                assert preserved_account is not None
                assert preserved_account.cash_usd == Decimal(0)

            reviewed = client.post(
                f"/api/v1/optimizer/runs/{created.json()['run_id']}/lot-review-intent",
                json={
                    "source_generation": created.json()["source_generation"],
                    "broker_lot_ids": ["lot-aaa-1"],
                },
            )
            assert reviewed.status_code == 200, reviewed.text
            reviewed_itot_buys = [
                leg
                for leg in reviewed.json()["consolidated_legs"]
                if leg["ticker"] == "ITOT" and leg["side"] == "BUY"
            ]
            assert reviewed_itot_buys, reviewed.json()
            assert reviewed_itot_buys[0]["estimated_unit_price_usd"] == "10.02"
            quote_urls = [
                request.url
                for request in transport.calls
                if request.url is not None and "/market/quote/ITOT" in request.url
            ]
            assert len(quote_urls) == 2
    finally:
        engine.dispose()


def test_newly_configured_candidate_requires_another_sync(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    app, engine, _, transport, _ = _publication_app(app_factory, tmp_path, _successful_cycle())
    try:
        with TestClient(app, base_url="http://localhost:8000") as client:
            synced = client.post("/api/v1/portfolio/sync")
            assert synced.status_code == 200, synced.text
            activate_test_policy(client, candidate_ticker="ITOT")
            created = client.post(
                "/api/v1/optimizer/runs", json={"proposed_trade_date": str(HISTORY_END)}
            )
            assert created.status_code == 422, created.text
            assert created.json()["code"] == "etrade_planning_mark_unavailable"
            assert created.json()["details"]["tickers"] == ["ITOT"]
            assert "Sync Portfolio" in created.json()["message"]
            assert not any("/market/quote/" in (request.url or "") for request in transport.calls)
    finally:
        engine.dispose()


def test_optimizer_lists_missing_held_and_cached_candidate_marks_together(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    quote = _quote("ITOT", timestamp=_epoch_seconds(NOW))
    app, engine, factory, _, _ = _publication_app(
        app_factory,
        tmp_path,
        [*_successful_cycle(), _response(_quote_response(quote))],
    )
    try:
        with TestClient(app, base_url="http://localhost:8000") as client:
            activate_test_policy(client, candidate_ticker="ITOT")
            synced = client.post("/api/v1/portfolio/sync")
            assert synced.status_code == 200, synced.text
            with factory.begin() as session:
                position = session.scalar(select(CurrentPosition))
                cached_quote = session.scalar(select(CurrentQuote))
                assert position is not None
                assert cached_quote is not None
                position.market_value_usd = Decimal(0)
                cached_quote.quality = "bad"
            created = client.post(
                "/api/v1/optimizer/runs", json={"proposed_trade_date": str(HISTORY_END)}
            )
            assert created.status_code == 422, created.text
            assert created.json()["details"]["tickers"] == ["AAA", "ITOT"]
    finally:
        engine.dispose()


def test_typed_quote_reader_failure_keeps_upstream_error_and_ticker_context(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    unauthorized = _response({})
    unauthorized.status_code = 401
    app, engine, _, transport, _ = _publication_app(
        app_factory, tmp_path, [*_successful_cycle(), unauthorized]
    )
    try:
        with TestClient(app, base_url="http://localhost:8000") as client:
            activate_test_policy(client, candidate_ticker="ITOT")
            failed = client.post("/api/v1/portfolio/sync")
            assert failed.status_code == 502, failed.text
            assert failed.json()["code"] == "etrade_read_http_error"
            assert client.get("/api/v1/portfolio").json()["status"] == "not_synced"
            assert client.get("/api/v1/lots").json()["cache"]["last_attempted_at"] is not None
            assert (
                sum("/market/quote/ITOT" in (request.url or "") for request in transport.calls) == 1
            )
    finally:
        engine.dispose()


def test_etrade_tlh_sale_funds_itot_buy_with_frozen_candidate_quote(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    quote = _quote("ITOT", timestamp=_epoch_seconds(NOW))
    responses = [
        *_http_responses(
            position_rows=(_position(shares=Decimal(1)),),
            lot_rows=(_lot(shares=Decimal(1), available=Decimal(1)),),
            transaction_rows=(),
            balance_source=_epoch_seconds(NOW) * 1000,
            balance_cash_usd=Decimal(0),
            balance_settled_cash_usd=Decimal(0),
        ),
        _response(_quote_response(quote)),
    ]
    app, engine, factory, transport, _ = _publication_app(app_factory, tmp_path, responses)
    try:
        with TestClient(app, base_url="http://localhost:8000") as client:
            activate_test_policy(
                client,
                candidate_ticker="ITOT",
                allocation_weight="1",
                tax_weight="1",
                allocation_targets=("100", "0"),
            )
            synced = client.post("/api/v1/portfolio/sync")
            assert synced.status_code == 200, synced.text
            with factory.begin() as session:
                state = session.get(SyncState, 1)
                itot = session.scalar(select(Security).where(Security.ticker == "ITOT"))
                aaa = session.scalar(select(Security).where(Security.ticker == "AAA"))
                assert state is not None
                assert itot is not None
                assert aaa is not None
                session.add_all(
                    [
                        SecurityExposure(
                            security_id=itot.id,
                            dimension="security",
                            exposure_key="US_MARKET",
                            weight=Decimal(1),
                            provider="manual_csv",
                            as_of_date=HISTORY_END,
                        ),
                        SecurityExposure(
                            security_id=itot.id,
                            dimension="sector",
                            exposure_key="Synthetic sector",
                            weight=Decimal(1),
                            provider="manual_csv",
                            as_of_date=HISTORY_END,
                        ),
                        SecurityExposure(
                            security_id=aaa.id,
                            dimension="sector",
                            exposure_key="Synthetic sector",
                            weight=Decimal(1),
                            provider="manual_csv",
                            as_of_date=HISTORY_END,
                        ),
                    ]
                )
                state.coverage = {**state.coverage, "lookthrough": True}

            created = client.post(
                "/api/v1/optimizer/runs", json={"proposed_trade_date": str(HISTORY_END)}
            )
            assert created.status_code == 201, created.text
            run_id = created.json()["run_id"]
            recommendations = created.json()
            group = recommendations["groups"][0]
            selected_lot_ids = [
                lot["broker_lot_id"]
                for leg in recommendations["consolidated_legs"]
                if leg["side"] == "SELL" and leg["ticker"] == "AAA"
                for lot in leg["selected_lots"]
            ]
            assert selected_lot_ids == ["lot-aaa-1"]
            selection = client.post(
                f"/api/v1/optimizer/runs/{run_id}/selection",
                json={
                    "selected_group_ids": [group["group_id"]],
                    "selected_sell_lots": {group["group_id"]: selected_lot_ids},
                },
            )
            assert selection.status_code == 200, selection.text
            itot_buys = [
                leg
                for leg in selection.json()["consolidated_legs"]
                if leg["ticker"] == "ITOT" and leg["side"] == "BUY"
            ]
            assert itot_buys, selection.json()
            assert itot_buys[0]["estimated_unit_price_usd"] == "10.02"
            assert (
                sum("/market/quote/ITOT" in (request.url or "") for request in transport.calls) == 1
            )
    finally:
        engine.dispose()
