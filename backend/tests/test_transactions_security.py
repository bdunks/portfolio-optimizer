from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from threading import Barrier, Event
from typing import override
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, select
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Session, sessionmaker

from app.db.migrate import upgrade_database
from app.db.models import (
    Account,
    CurrentPosition,
    CurrentQuote,
    CurrentTaxLot,
    Security,
    SyncOperation,
    SyncState,
)
from app.db.session import create_database_engine, make_session_factory
from app.schemas import BrokerSnapshot, CoverageInput, LotInput, PositionInput, QuoteInput
from app.services.sync import sync_portfolio
from tests.optimizer_operation_support import sync_result, terminal_operation
from tests.test_support import AppFactory

AS_OF = datetime(2026, 11, 5, 20, tzinfo=UTC)
TRADE_DATE = date(2026, 11, 5)


def _snapshot_with_values(cash: str, market_value: str, last_price: str = "100") -> BrokerSnapshot:
    return BrokerSnapshot(
        account_id_key="synthetic-account",
        display_name="Synthetic account",
        source="ETRADE",
        as_of=AS_OF,
        cash_usd=Decimal(cash),
        settled_buying_power_usd=Decimal(cash),
        coverage=CoverageInput(
            positions=True,
            lots=True,
            transactions=True,
            balances=True,
            quotes=True,
            transaction_history_start_date=date(2026, 10, 1),
            transaction_history_end_date=TRADE_DATE,
        ),
        positions=[
            PositionInput(
                ticker="AAA",
                asset_type="EQUITY",
                shares=1,
                market_value_usd=Decimal(market_value),
            )
        ],
        lots=[
            LotInput(
                ticker="AAA",
                broker_lot_id="LOT-1",
                acquired_date=date(2024, 1, 1),
                shares=1,
                adjusted_unit_basis_usd=50,
                broker_total_cost_usd=50,
                source="ETRADE",
                as_of=AS_OF,
            )
        ],
        quotes=[
            QuoteInput(ticker="AAA", last_usd=Decimal(last_price), source="ETRADE", as_of=AS_OF)
        ],
        transactions=[],
    )


class SnapshotBroker:
    mode = "ETRADE"

    def __init__(self, snapshot: BrokerSnapshot) -> None:
        self.snapshot = snapshot

    def fetch_snapshot(self) -> BrokerSnapshot:
        return self.snapshot


@pytest.mark.parametrize(
    "origin",
    [
        "http://localhost:7777",
        "http://localhost:9000",
        "https://remote.example",
        "null",
        "http://localhost:invalid",
        "http://localhost:",
        "http://localhost?",
        "http://localhost#",
    ],
)
def test_unconfigured_and_malformed_origins_cannot_trigger_sync(
    app_factory: AppFactory, tmp_path: Path, origin: str
) -> None:
    app = app_factory(database_url=f"sqlite:///{tmp_path / 'origin.sqlite3'}", allowed_origins=[])
    with TestClient(app, base_url="http://localhost:8000") as client:
        response = client.post(
            "/api/v1/portfolio/sync", json={"request_id": str(uuid4())}, headers={"Origin": origin}
        )
        assert response.status_code == 403
        assert response.json()["code"] == "origin_not_allowed"

    with app.state.runtime.session_factory() as session:
        assert session.get(Account, 1) is None
        assert session.get(SyncState, 1) is None


def test_same_origin_and_originless_cli_reach_broker_check(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    app = app_factory(database_url=f"sqlite:///{tmp_path / 'same-origin.sqlite3'}")
    with TestClient(app, base_url="http://localhost:8000") as client:
        canonical = client.post(
            "/api/v1/portfolio/sync",
            json={"request_id": str(uuid4())},
            headers={"Origin": "http://LOCALHOST:08000"},
        )
        assert canonical.status_code == 503
        assert canonical.json()["code"] == "broker_unavailable"

        cli = client.post("/api/v1/portfolio/sync", json={"request_id": str(uuid4())})
        assert cli.status_code == 503
        assert cli.json()["code"] == "broker_unavailable"


def test_configured_dev_origin_and_mutation_preflights_are_authorized(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    origin = "http://localhost:9000"
    app = app_factory(
        database_url=f"sqlite:///{tmp_path / 'dev-origin.sqlite3'}", allowed_origins=[origin]
    )
    with TestClient(app, base_url="http://localhost:8000") as client:
        sync = client.post(
            "/api/v1/portfolio/sync", json={"request_id": str(uuid4())}, headers={"Origin": origin}
        )
        assert sync.status_code == 503
        assert sync.json()["code"] == "broker_unavailable"

        for path, method in (("/api/v1/policy", "PUT"), ("/api/v1/activity", "DELETE")):
            preflight = client.options(
                path,
                headers={
                    "Origin": origin,
                    "Access-Control-Request-Method": method,
                    "Access-Control-Request-Headers": "content-type",
                },
            )
            assert preflight.status_code == 200
            assert preflight.headers["access-control-allow-origin"] == origin
            assert method in preflight.headers["access-control-allow-methods"].split(", ")


class _BarrierBroker(SnapshotBroker):
    def __init__(self, snapshot: BrokerSnapshot, barrier: Barrier) -> None:
        super().__init__(snapshot)
        self._barrier = barrier

    @override
    def fetch_snapshot(self) -> BrokerSnapshot:
        snapshot = super().fetch_snapshot()
        self._barrier.wait(timeout=10)
        return snapshot


def _publish(
    factory: sessionmaker[Session], broker: SnapshotBroker, correlation_id: str
) -> dict[str, object]:
    return sync_portfolio(factory, broker, correlation_id=correlation_id)


def test_concurrent_syncs_on_separate_engines_allocate_distinct_generations(
    tmp_path: Path,
) -> None:
    database_url = f"sqlite:///{tmp_path / 'concurrent-sync.sqlite3'}"
    first_engine = create_database_engine(database_url)
    second_engine = create_database_engine(database_url)
    try:
        upgrade_database(first_engine)
        first_factory = make_session_factory(first_engine)
        second_factory = make_session_factory(second_engine)
        sync_portfolio(
            first_factory,
            SnapshotBroker(_snapshot_with_values("1000", "1100")),
            correlation_id="initial",
        )

        first_snapshot = _snapshot_with_values("1200", "2100")
        second_snapshot = _snapshot_with_values("2400", "3300")
        barrier = Barrier(2)
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(
                _publish, first_factory, _BarrierBroker(first_snapshot, barrier), "concurrent-a"
            )
            second = pool.submit(
                _publish, second_factory, _BarrierBroker(second_snapshot, barrier), "concurrent-b"
            )
            first_result = first.result(timeout=15)
            second_result = second.result(timeout=15)

        first_generation = first_result["generation"]
        second_generation = second_result["generation"]
        assert isinstance(first_generation, int)
        assert isinstance(second_generation, int)
        assert sorted((first_generation, second_generation)) == [2, 3]
        expected: dict[int, tuple[Decimal, Decimal]] = {
            first_generation: (Decimal(1200), Decimal(2100)),
            second_generation: (Decimal(2400), Decimal(3300)),
        }
        with first_factory() as session:
            state = session.get(SyncState, 1)
            account = session.get(Account, 1)
            position = session.scalar(select(CurrentPosition))
            lot = session.scalar(select(CurrentTaxLot))
            quote = session.scalar(select(CurrentQuote))
            security = session.scalar(select(Security))
            assert state is not None
            assert state.current_generation == 3
            assert account is not None
            assert position is not None
            assert lot is not None
            assert quote is not None
            assert security is not None
            expected_cash, expected_value = expected[3]
            assert account.cash_usd == expected_cash
            assert position.market_value_usd == expected_value
            assert position.sync_generation == lot.sync_generation == quote.sync_generation == 3
    finally:
        first_engine.dispose()
        second_engine.dispose()


def test_restart_marks_unfinished_sync_interrupted_without_replaying(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    engine = create_database_engine(f"sqlite:///{tmp_path / 'interrupted.sqlite3'}")
    request_id = str(uuid4())
    try:
        upgrade_database(engine)
        with Session(engine) as session, session.begin():
            session.add(SyncOperation(id=request_id, status="active", correlation_id=str(uuid4())))
        with TestClient(app_factory(engine=engine)) as client:
            path = "/api/v1/portfolio/sync"
            operation = client.get(f"{path}/operations/{request_id}").json()
            assert operation["status"] == "failed"
            assert operation["error"]["code"] == "sync_interrupted"
            assert client.get(f"{path}/operations/active").json()["operation"] is None
    finally:
        engine.dispose()


def test_sync_can_be_observed_and_deduplicated_while_publication_is_blocked(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    saving, release = Event(), Event()

    def hold_publication() -> None:
        saving.set()
        assert release.wait(timeout=10)

    app = app_factory(
        database_url=f"sqlite:///{tmp_path / 'sync.sqlite3'}",
        broker=SnapshotBroker(_snapshot_with_values("1000", "1100")),
        publication_hook=hold_publication,
    )
    path = "/api/v1/portfolio/sync"
    payload = {"request_id": str(uuid4())}
    with TestClient(app) as client:
        try:
            start = client.post(path, json=payload)
            assert start.status_code == 202
            assert saving.wait(timeout=10)
            active = client.get(f"{path}/operations/active").json()["operation"]
            assert active["operation_id"] == payload["request_id"]
            assert active["scope"] == "all"
            assert active["stage"] == "Saving portfolio"
            assert client.get(start.json()["status_url"]).json() == active
            assert client.post(path, json=payload).json() == start.json()
            assert client.post(path, json={"request_id": str(uuid4())}).status_code == 409
        finally:
            release.set()
        completed = terminal_operation(client, start)
        assert completed["result"]["generation"] == 1
        assert terminal_operation(client, client.post(path, json=payload)) == completed
        assert client.get(f"{path}/operations/active").json()["operation"] is None
    with TestClient(
        app_factory(database_url=f"sqlite:///{tmp_path / 'sync.sqlite3'}")
    ) as restarted:
        assert restarted.get(start.json()["status_url"]).json() == completed
        assert terminal_operation(restarted, restarted.post(path, json=payload)) == completed


def test_portfolio_response_keeps_one_read_snapshot_during_sync_commit(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    broker = SnapshotBroker(_snapshot_with_values("1000", "1100"))
    app = app_factory(database_url=f"sqlite:///{tmp_path / 'read-snapshot.sqlite3'}", broker=broker)
    with TestClient(app, base_url="http://localhost:8000") as client:
        sync_result(client)
        old_portfolio = client.get("/api/v1/portfolio").json()
        broker.snapshot = _snapshot_with_values("4321", "7654", "112.33")

        account_read = Event()
        continue_read = Event()

        def pause_after_account_select(
            connection: Connection,
            cursor: object,
            statement: str,
            parameters: object,
            context: object,
            executemany: bool,
        ) -> None:
            del connection, cursor, parameters, context, executemany
            normalized_sql = statement.lower()
            if (
                not account_read.is_set()
                and "from account" in normalized_sql
                and "account.id" in normalized_sql
            ):
                account_read.set()
                if not continue_read.wait(timeout=10):
                    raise RuntimeError("portfolio read was not released")

        event.listen(app.state.runtime.engine, "after_cursor_execute", pause_after_account_select)
        try:
            with ThreadPoolExecutor(max_workers=1) as pool:
                response_future = pool.submit(client.get, "/api/v1/portfolio")
                assert account_read.wait(timeout=10), "portfolio did not read its account row"
                published = sync_portfolio(
                    app.state.runtime.session_factory,
                    broker,
                    correlation_id="during-portfolio-read",
                )
                assert published["generation"] == old_portfolio["sync"]["generation"] + 1
                continue_read.set()
                response = response_future.result(timeout=10)
        finally:
            continue_read.set()
            event.remove(
                app.state.runtime.engine, "after_cursor_execute", pause_after_account_select
            )

        assert response.status_code == 200
        portfolio = response.json()
        assert portfolio["cash_usd"] == old_portfolio["cash_usd"]
        assert portfolio["sync"]["generation"] == old_portfolio["sync"]["generation"]
        assert (
            portfolio["positions"][0]["market_value_usd"]
            == old_portfolio["positions"][0]["market_value_usd"]
        )
        latest = client.get("/api/v1/portfolio").json()
        assert latest["cash_usd"] == "4321"
        assert latest["sync"]["generation"] == old_portfolio["sync"]["generation"] + 1
        assert latest["positions"][0]["market_value_usd"] == "112.33"
