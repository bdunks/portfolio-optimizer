from __future__ import annotations

import os
import stat
import subprocess
import sys
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.broker.fake import FakeBroker
from app.db.migrate import upgrade_database
from app.db.models import (
    Account,
    BrokerTransaction,
    CurrentPosition,
    CurrentQuote,
    CurrentTaxLot,
    OptimizerRun,
    PolicyRevision,
    PolicySleeve,
    RecommendationGroup,
    RecommendationLeg,
    RecommendationSelectedLot,
    Security,
    SecurityExposure,
    UTCDateTime,
)
from app.db.session import create_database_engine, make_session_factory
from tests.test_support import create_app


def test_alembic_cli_uses_private_protected_engine_and_environment_url(tmp_path: Path) -> None:
    database_path = tmp_path / "new-private-dir" / "nested" / "cli.sqlite3"
    database_url = f"sqlite:///{database_path}"
    env = os.environ.copy()
    env["PORTFOLIO_DATABASE_URL"] = database_url
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "-c", "alembic.ini", "upgrade", "head"],
        cwd=Path(__file__).resolve().parents[1],
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    assert stat.S_IMODE(database_path.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(database_path.stat().st_mode) == 0o600

    engine = create_database_engine(database_url)
    try:
        with engine.connect() as connection:
            assert connection.scalar(text("PRAGMA foreign_keys")) == 1
            assert connection.scalar(text("PRAGMA journal_mode")).lower() == "wal"
            assert connection.scalar(text("PRAGMA busy_timeout")) == 5000
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == (
                "0001_initial_schema"
            )
    finally:
        engine.dispose()


def test_orm_persistence_rejects_invalid_decimal_and_enum_values(tmp_path: Path) -> None:
    engine = create_database_engine(f"sqlite:///{tmp_path / 'checks.sqlite3'}")
    upgrade_database(engine)
    factory: sessionmaker[Session] = make_session_factory(engine)
    timestamp = datetime(2026, 11, 5, 20, tzinfo=UTC)
    with factory.begin() as session:
        session.add(
            Account(
                id=1,
                broker_account_id_key="acct",
                display_name="Test",
                account_type="BROKERAGE",
                cash_usd=Decimal(0),
                settled_buying_power_usd=Decimal(0),
                source="TEST",
                as_of=timestamp,
            )
        )
        security = Security(ticker="ABC", asset_type="EQUITY")
        revision = PolicyRevision(
            id="policy", revision_number=1, status="DRAFT", created_at=timestamp
        )
        session.add_all([security, revision])
        session.flush()
        sleeve = PolicySleeve(
            policy_revision_id=revision.id,
            sleeve_key="equities",
            display_name="Equities",
            sort_order=0,
            target_pct=Decimal(100),
            drift_band_pp=Decimal(5),
        )
        session.add(sleeve)
        run = OptimizerRun(
            id="run",
            policy_revision_id=revision.id,
            source_generation=1,
            as_of=timestamp,
            status="COMPLETE",
        )
        session.add(run)
        group = RecommendationGroup(
            id="group",
            run_id=run.id,
            rank=1,
            group_type="SELL",
            rationale="test",
        )
        session.add(group)
        leg = RecommendationLeg(
            id="leg",
            group_id=group.id,
            account_id=1,
            security_id=security.id,
            side="SELL",
            shares=Decimal(1),
            estimated_unit_price_usd=Decimal(10),
            net_st_realized_usd=Decimal(0),
            net_lt_realized_usd=Decimal(0),
            sequence=1,
        )
        session.add(leg)

    def assert_rejected(record: object) -> None:
        with pytest.raises(IntegrityError), factory.begin() as session:
            session.add(record)

    lot_values = {
        "account_id": 1,
        "broker_lot_id": "lot",
        "security_id": 1,
        "acquired_date": date(2025, 1, 1),
        "shares": Decimal(1),
        "available_shares": Decimal(-1),
        "adjusted_unit_basis_usd": Decimal(1),
        "source": "TEST",
        "as_of": timestamp,
        "sync_generation": 1,
    }
    assert_rejected(CurrentTaxLot(**lot_values))
    assert_rejected(
        CurrentTaxLot(
            **{
                **lot_values,
                "broker_lot_id": "zero-lot",
                "shares": Decimal(0),
                "available_shares": Decimal(0),
            }
        )
    )

    for field in ("bid_usd", "ask_usd", "last_usd"):
        assert_rejected(
            CurrentQuote(
                security_id=1,
                source="TEST",
                as_of=timestamp,
                **{field: Decimal(0)},
            )
        )
    assert_rejected(
        SecurityExposure(
            security_id=1,
            dimension="sector",
            exposure_key="technology",
            weight=Decimal(1),
            provider="unknown",
            as_of_date=date(2026, 11, 5),
        )
    )
    selected_lot = {
        "leg_id": "leg",
        "broker_lot_id": "selected-lot",
        "shares": Decimal(1),
        "acquired_date": date(2025, 1, 1),
        "adjusted_basis_usd": Decimal(1),
        "st_lt_term": "XX",
        "realized_pl_usd": Decimal(0),
    }
    assert_rejected(RecommendationSelectedLot(**selected_lot))
    assert_rejected(
        RecommendationSelectedLot(
            **{
                **selected_lot,
                "broker_lot_id": "zero-selected-lot",
                "shares": Decimal(0),
                "st_lt_term": "ST",
            }
        )
    )
    engine.dispose()


def test_offset_timestamps_survive_sync_restart_and_frozen_run(tmp_path: Path) -> None:
    database_url = f"sqlite:///{tmp_path / 'offset.sqlite3'}"
    expected = datetime(2026, 11, 5, 20, tzinfo=UTC)
    supplied = datetime(2026, 11, 5, 15, tzinfo=timezone(timedelta(hours=-5)))
    snapshot = FakeBroker.demo_snapshot()
    snapshot = snapshot.model_copy(
        update={
            "as_of": supplied,
            "lots": [lot.model_copy(update={"as_of": supplied}) for lot in snapshot.lots],
            "quotes": [quote.model_copy(update={"as_of": supplied}) for quote in snapshot.quotes],
            "transactions": [
                txn.model_copy(update={"transaction_time": supplied})
                for txn in snapshot.transactions
            ],
        }
    )
    broker = FakeBroker(snapshot)
    app = create_app(database_url=database_url, broker=broker, seed_demo_data=True)
    with TestClient(app, base_url="http://localhost") as client:
        created = client.post("/api/v1/optimizer/runs", json={})
        assert created.status_code == 201, created.text
        run_id = created.json()["run_id"]
        detail = client.get(f"/api/v1/optimizer/runs/{run_id}").json()
        assert isinstance(detail["as_of"], str)
        assert datetime.fromisoformat(detail["as_of"]) == expected
        with app.state.session_factory() as session:
            assert session.get(Account, 1).as_of == expected
            assert all(
                position.as_of == expected for position in session.query(CurrentPosition).all()
            )
            assert session.query(CurrentTaxLot).first().as_of == expected
            assert session.query(CurrentQuote).first().as_of == expected
            assert session.query(BrokerTransaction).one().transaction_time == expected
            persisted_run = session.get(OptimizerRun, run_id)
            assert persisted_run is not None
            assert persisted_run.as_of == expected
            assert persisted_run.frozen_input_bundle["account"]["as_of"] == expected.isoformat()
            assert session.query(CurrentTaxLot).first().acquired_date == date(2025, 1, 10)

    restarted = create_app(database_url=database_url, broker=broker, seed_demo_data=True)
    with TestClient(restarted, base_url="http://localhost") as client:
        detail = client.get(f"/api/v1/optimizer/runs/{run_id}").json()
        assert datetime.fromisoformat(detail["as_of"]) == expected
        with restarted.state.session_factory() as session:
            assert session.get(Account, 1).as_of == expected
            assert (
                session.get(OptimizerRun, run_id).frozen_input_bundle["account"]["as_of"]
                == expected.isoformat()
            )
    bound_timestamp = UTCDateTime().process_bind_param(datetime(2026, 1, 1), None)
    assert bound_timestamp is not None
    assert bound_timestamp.tzinfo is UTC
