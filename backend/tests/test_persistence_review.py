from __future__ import annotations

import importlib
import json
import os
import stat
import subprocess
import sys
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from fastapi.testclient import TestClient
from sqlalchemy import Column, Integer, Table, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.broker.fake import FakeBroker
from app.db.migrate import upgrade_database
from app.db.models import (
    Account,
    Base,
    BrokerTransaction,
    CurrentPosition,
    CurrentQuote,
    CurrentTaxLot,
    ExposureCacheState,
    OptimizerRun,
    PolicyAllowedSecurity,
    PolicyRevision,
    PolicySleeve,
    RecommendationGroup,
    RecommendationGroupLeg,
    RecommendationLeg,
    RecommendationSelectedLot,
    Security,
    SecurityExposure,
    UTCDateTime,
)
from app.db.session import create_database_engine, make_session_factory
from app.domain.financial_inputs import financial_inputs_from_provenance
from app.main import create_app
from app.services.demo_optimizer import _fingerprint
from app.services.errors import AppError
from app.services.exposure_cache import LocalCsvExposureConfig, refresh_exposure_cache


def test_legacy_exposure_date_is_preserved_and_guards_first_cache_publication(
    tmp_path: Path,
) -> None:
    engine = create_database_engine(f"sqlite:///{tmp_path / 'legacy-exposure.sqlite3'}")
    _upgrade_to(engine, "0012_portfolio_lot_cache")
    factory = make_session_factory(engine)
    legacy_date = date(2026, 11, 18)
    with factory.begin() as session:
        security = Security(ticker="SCHD", asset_type="ETF")
        session.add(security)
        session.flush()
        session.add(
            SecurityExposure(
                security_id=security.id,
                dimension="security",
                exposure_key="OLD",
                weight=Decimal(1),
                provider="manual_csv",
                as_of_date=legacy_date,
            )
        )

    upgrade_database(engine)
    path = tmp_path / "legacy.csv"
    source = LocalCsvExposureConfig("SCHD", path)
    with factory() as session:
        assert session.query(SecurityExposure).one().exposure_key == "OLD"
        assert session.get(ExposureCacheState, "SCHD") is None

    def write_csv(as_of: date, key: str) -> None:
        path.write_text(
            "ticker,as_of_date,dimension,exposure_key,weight\n"
            f"SCHD,{as_of.isoformat()},security,{key},1\n",
            encoding="utf-8",
        )

    write_csv(legacy_date - timedelta(days=1), "OLDER")
    with pytest.raises(AppError) as error:
        refresh_exposure_cache(factory, [source], clock=lambda: datetime(2026, 11, 19, tzinfo=UTC))
    assert error.value.code == "exposure_refresh_failed"
    with factory() as session:
        assert session.query(SecurityExposure).one().exposure_key == "OLD"
        state = session.get(ExposureCacheState, "SCHD")
        assert state is not None
        assert state.as_of_date is None
        assert state.last_attempt_status == "failure"

    for accepted_date, key in ((legacy_date, "SAME"), (legacy_date + timedelta(days=1), "NEW")):
        write_csv(accepted_date, key)
        refresh_exposure_cache(factory, [source], clock=lambda: datetime(2026, 11, 19, tzinfo=UTC))
        with factory() as session:
            assert [row.exposure_key for row in session.query(SecurityExposure).all()] == [key]
            state = session.get(ExposureCacheState, "SCHD")
            assert state is not None
            assert state.as_of_date == accepted_date
    engine.dispose()


def _backend_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _upgrade_to(engine: Engine, revision: str) -> None:
    backend_root = _backend_root()
    config = Config(str(backend_root / "alembic.ini"))
    config.set_main_option("script_location", str(backend_root / "migrations"))
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, revision)


def _constraint_names(engine: Engine, table: str) -> set[str | None]:
    return {item["name"] for item in inspect(engine).get_check_constraints(table)}


def test_each_migration_revision_is_frozen_and_integrity_checks_are_present(tmp_path: Path) -> None:
    engine = create_database_engine(f"sqlite:///{tmp_path / 'revisions.sqlite3'}")
    try:
        _upgrade_to(engine, "0001_normalized_foundation")
        inspector = inspect(engine)
        assert "settings" in {column["name"] for column in inspector.get_columns("policy_revision")}
        assert "short_term_tax_rate" not in {
            column["name"] for column in inspector.get_columns("policy_revision")
        }
        assert "note" not in {
            column["name"] for column in inspector.get_columns("recommendation_group")
        }
        assert "selected" not in {
            column["name"] for column in inspector.get_columns("recommendation_selected_lot")
        }
        assert {
            "ck_lot_available_nonnegative",
            "ck_lot_shares_positive",
        } <= _constraint_names(engine, "current_tax_lot")
        assert "ck_quote_last_positive" in _constraint_names(engine, "current_quote")
        assert "ck_exposure_provider" in _constraint_names(engine, "security_exposure")
        assert "ck_selected_lot_term" in _constraint_names(engine, "recommendation_selected_lot")

        # An application model added after 0001 must not leak into that historical revision.
        latest_only = Table(
            "latest_only_model", Base.metadata, Column("id", Integer, primary_key=True)
        )
        revision_0001 = importlib.import_module("migrations.versions.0001_normalized_foundation")
        with (
            engine.begin() as connection,
            Operations.context(MigrationContext.configure(connection)),
        ):
            revision_0001.upgrade()
        assert not inspect(engine).has_table("latest_only_model")
        Base.metadata.remove(latest_only)

        _upgrade_to(engine, "0002_typed_policy_settings")
        inspector = inspect(engine)
        policy_columns = {column["name"] for column in inspector.get_columns("policy_revision")}
        assert "settings" not in policy_columns
        assert {"short_term_tax_rate", "target_retained_net_loss_usd"} <= policy_columns
        assert "note" not in {
            column["name"] for column in inspector.get_columns("recommendation_group")
        }

        _upgrade_to(engine, "0003_demo_recommendation_state")
        assert {"note", "rejected", "rejection_reason"} <= {
            column["name"] for column in inspect(engine).get_columns("recommendation_group")
        }
        assert "selected" in {
            column["name"] for column in inspect(engine).get_columns("recommendation_selected_lot")
        }

        upgrade_database(engine)
        assert "ck_quote_bid_positive" in _constraint_names(engine, "current_quote")
        assert "ck_quote_ask_positive" in _constraint_names(engine, "current_quote")
        assert "ck_quote_last_positive" in _constraint_names(engine, "current_quote")
        assert "ck_selected_lot_shares_positive" in _constraint_names(
            engine, "recommendation_selected_lot"
        )
    finally:
        if "latest_only" in locals() and latest_only in Base.metadata.tables.values():
            Base.metadata.remove(latest_only)
        engine.dispose()


def test_startup_migration_preserves_legacy_policy_dependents_and_foreign_keys(
    tmp_path: Path,
) -> None:
    engine = create_database_engine(f"sqlite:///{tmp_path / 'legacy-populated.sqlite3'}")
    _upgrade_to(engine, "0001_normalized_foundation")
    legacy_settings = (
        '{"short_term_tax_rate":"0.35","target_retained_net_loss_usd":"'
        '1234567890123456789012345678.123456789","max_sell_lots_per_batch":7}'
    )
    created_at = "2026-11-05 20:00:00"
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO account (id, broker_account_id_key, display_name, account_type, cash_usd, "
                "settled_buying_power_usd, source, as_of) VALUES "
                "(1, 'acct-key', 'Test account', 'BROKERAGE', '10', '10', 'TEST', :created)"
            ),
            {"created": created_at},
        )
        connection.execute(
            text(
                "INSERT INTO security (id, ticker, asset_type, is_completion_etf, tradable) "
                "VALUES (1, 'ABC', 'EQUITY', 0, 1)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO policy_revision (id, revision_number, status, created_at, settings) "
                "VALUES ('policy-1', 1, 'DRAFT', :created, :settings)"
            ),
            {"created": created_at, "settings": legacy_settings},
        )
        connection.execute(
            text(
                "INSERT INTO policy_sleeve (policy_revision_id, sleeve_key, display_name, sort_order, "
                "target_pct, drift_band_pp, is_direct_index_container, is_direct_index_sleeve, "
                "is_cash_sleeve, enabled) VALUES ('policy-1', 'equities', 'Equities', 0, '100', '5', 0, 0, 0, 1)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO policy_allowed_security (policy_revision_id, sleeve_key, ticker, "
                "replacement_set_id, priority, enabled) VALUES ('policy-1', 'equities', 'ABC', 'default', 0, 1)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO policy_security_override (policy_revision_id, security_id, sleeve_key) "
                "VALUES ('policy-1', 1, 'equities')"
            )
        )
        connection.execute(
            text(
                "INSERT INTO optimizer_run (id, policy_revision_id, source_generation, as_of, status, "
                "batch_settings, metrics, warnings, frozen_input_bundle) "
                "VALUES ('run-1', 'policy-1', 1, :created, 'COMPLETE', '{}', '{}', '[]', '{}')"
            ),
            {"created": created_at},
        )

    # This is the protected engine path used during application startup.
    upgrade_database(engine)
    with engine.connect() as connection:
        assert connection.scalar(
            text(
                "SELECT is_transition_destination FROM policy_sleeve WHERE policy_revision_id = 'policy-1'"
            )
        ) in (0, False)
        assert connection.execute(text("PRAGMA foreign_key_check")).all() == []
        for table in (
            "account",
            "security",
            "policy_revision",
            "policy_sleeve",
            "policy_allowed_security",
            "policy_security_override",
            "optimizer_run",
        ):
            assert connection.scalar(text(f"SELECT count(*) FROM {table}")) == 1
        typed = connection.execute(
            text(
                "SELECT short_term_tax_rate, target_retained_net_loss_usd, max_sell_lots_per_batch "
                "FROM policy_revision WHERE id = 'policy-1'"
            )
        ).one()
        assert typed == ("0.35", "1234567890123456789012345678.123456789", 7)
    engine.dispose()


def test_integrity_migration_repairs_existing_head_tables_without_losing_rows(
    tmp_path: Path,
) -> None:
    engine = create_database_engine(f"sqlite:///{tmp_path / 'old-head.sqlite3'}")
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)"
        )
        connection.exec_driver_sql(
            "INSERT INTO alembic_version VALUES ('0003_demo_recommendation_state')"
        )
        connection.exec_driver_sql("CREATE TABLE account (id INTEGER PRIMARY KEY)")
        connection.exec_driver_sql("CREATE TABLE security (id INTEGER PRIMARY KEY)")
        connection.exec_driver_sql("CREATE TABLE recommendation_leg (id VARCHAR(36) PRIMARY KEY)")
        connection.exec_driver_sql(
            "CREATE TABLE current_tax_lot (id INTEGER PRIMARY KEY, account_id INTEGER NOT NULL, "
            "broker_lot_id VARCHAR(128) NOT NULL, security_id INTEGER NOT NULL, acquired_date DATE NOT NULL, "
            "shares TEXT NOT NULL, available_shares TEXT NOT NULL, adjusted_unit_basis_usd TEXT NOT NULL, "
            "broker_wash_adjustment_usd TEXT, source VARCHAR(40) NOT NULL, as_of DATETIME NOT NULL, "
            "quality_flags JSON NOT NULL, fractional_cleanup_unsupported BOOLEAN NOT NULL, "
            "sync_generation INTEGER NOT NULL, FOREIGN KEY(account_id) REFERENCES account(id) ON DELETE CASCADE, "
            "FOREIGN KEY(security_id) REFERENCES security(id))"
        )
        connection.exec_driver_sql(
            "CREATE TABLE current_quote (id INTEGER PRIMARY KEY, security_id INTEGER UNIQUE, bid_usd TEXT, "
            "ask_usd TEXT, last_usd TEXT, source VARCHAR(40) NOT NULL, as_of DATETIME NOT NULL, "
            "quality VARCHAR(32) NOT NULL, sync_generation INTEGER NOT NULL, "
            "FOREIGN KEY(security_id) REFERENCES security(id) ON DELETE CASCADE)"
        )
        connection.exec_driver_sql(
            "CREATE TABLE security_exposure (id INTEGER PRIMARY KEY, security_id INTEGER NOT NULL, "
            "dimension VARCHAR(32) NOT NULL, exposure_key VARCHAR(128) NOT NULL, weight TEXT NOT NULL, "
            "provider VARCHAR(24) NOT NULL, as_of_date DATE NOT NULL, "
            "FOREIGN KEY(security_id) REFERENCES security(id) ON DELETE CASCADE)"
        )
        connection.exec_driver_sql(
            "CREATE TABLE recommendation_selected_lot (id INTEGER PRIMARY KEY, leg_id VARCHAR(36) NOT NULL, "
            "broker_lot_id VARCHAR(128) NOT NULL, shares TEXT NOT NULL, acquired_date DATE NOT NULL, "
            "adjusted_basis_usd TEXT NOT NULL, st_lt_term VARCHAR(2) NOT NULL, realized_pl_usd TEXT NOT NULL, "
            "selected BOOLEAN NOT NULL, FOREIGN KEY(leg_id) REFERENCES recommendation_leg(id) ON DELETE CASCADE)"
        )
        connection.exec_driver_sql("INSERT INTO account VALUES (1)")
        connection.exec_driver_sql("INSERT INTO security VALUES (1)")
        connection.exec_driver_sql("INSERT INTO recommendation_leg VALUES ('leg')")
        connection.exec_driver_sql(
            "INSERT INTO current_tax_lot VALUES (1, 1, 'lot', 1, '2025-01-01', '2', '1', '10', NULL, "
            "'TEST', '2026-11-05 20:00:00', '[]', 0, 1)"
        )
        connection.exec_driver_sql(
            "INSERT INTO current_quote VALUES (1, 1, '10', '11', '10.5', 'TEST', "
            "'2026-11-05 20:00:00', 'good', 1)"
        )
        connection.exec_driver_sql(
            "INSERT INTO security_exposure VALUES (1, 1, 'sector', 'technology', '1', 'vanguard', '2026-11-05')"
        )
        connection.exec_driver_sql(
            "INSERT INTO recommendation_selected_lot VALUES "
            "(1, 'leg', 'lot', '1', '2025-01-01', '10', 'ST', '1', 1)"
        )

    upgrade_database(engine)
    with engine.connect() as connection:
        assert connection.execute(text("PRAGMA foreign_key_check")).all() == []
        assert (
            connection.scalar(text("SELECT available_shares FROM current_tax_lot WHERE id = 1"))
            == "1"
        )
        assert connection.scalar(text("SELECT last_usd FROM current_quote WHERE id = 1")) == "10.5"
        assert (
            connection.scalar(text("SELECT provider FROM security_exposure WHERE id = 1"))
            == "vanguard"
        )
        assert (
            connection.scalar(
                text("SELECT st_lt_term FROM recommendation_selected_lot WHERE id = 1")
            )
            == "ST"
        )
        assert "ck_lot_available_nonnegative" in _constraint_names(engine, "current_tax_lot")
        assert "ck_quote_last_positive" in _constraint_names(engine, "current_quote")
        assert "ck_exposure_provider" in _constraint_names(engine, "security_exposure")
        assert "ck_selected_lot_term" in _constraint_names(engine, "recommendation_selected_lot")
    with pytest.raises(IntegrityError), engine.begin() as connection:
        connection.execute(text("UPDATE current_tax_lot SET available_shares = '-1' WHERE id = 1"))
    engine.dispose()


@pytest.mark.parametrize(
    ("legacy_details", "expected_details"),
    [
        (
            {"depends_on_leg_id": "sell-a", "min_buy_order_notional_usd": "500"},
            {"min_buy_order_notional_usd": "500"},
        ),
        ([], {}),
        (
            [["depends_on_leg_id", "sell-a"], ["legacy_note", "preserved"]],
            {"legacy_note": "preserved"},
        ),
        ("invalid", None),
    ],
)
def test_consolidation_migration_preserves_legacy_subset_notes_and_frozen_inputs(
    tmp_path: Path,
    legacy_details: object,
    expected_details: dict[str, object] | None,
) -> None:
    database_url = f"sqlite:///{tmp_path / 'legacy-consolidated.sqlite3'}"
    engine = create_database_engine(database_url)
    _upgrade_to(engine, "0004_database_integrity_checks")
    factory = make_session_factory(engine)
    timestamp = datetime(2026, 11, 5, 20, tzinfo=UTC)
    frozen = {
        "schema": "demo-run-input-v1",
        "account": {"as_of": timestamp.isoformat()},
        "original_bundle": "unchanged",
        "lot_ids": ["lot-a1", "lot-a2", "lot-b"],
    }
    with factory.begin() as session:
        session.add(
            Account(
                id=1,
                broker_account_id_key="legacy-account",
                display_name="Legacy test account",
                account_type="BROKERAGE",
                cash_usd=Decimal(0),
                settled_buying_power_usd=Decimal(0),
                source="TEST",
                as_of=timestamp,
            )
        )
        sell_security = Security(ticker="ABC", asset_type="EQUITY")
        buy_security = Security(ticker="ETF", asset_type="ETF")
        sell_security_b = Security(ticker="XYZ", asset_type="EQUITY")
        session.add_all([sell_security, sell_security_b, buy_security])
        session.flush()
        policy_id = "legacy-policy"
        session.execute(
            text(
                "INSERT INTO policy_revision (id, revision_number, status, created_at) VALUES (:id, 1, 'ACTIVE', :created_at)"
            ),
            {"id": policy_id, "created_at": timestamp.strftime("%Y-%m-%d %H:%M:%S.%f")},
        )
        run_id = "legacy-run"
        session.execute(
            text(
                "INSERT INTO optimizer_run "
                "(id, policy_revision_id, source_generation, as_of, solver_version, status, "
                "batch_settings, metrics, warnings, input_fingerprint, frozen_input_bundle) "
                "VALUES (:id, :policy, :generation, :as_of, :solver, :status, :batch, :metrics, "
                ":warnings, :fingerprint, :bundle)"
            ),
            {
                "id": run_id,
                "policy": policy_id,
                "generation": 7,
                "as_of": timestamp.strftime("%Y-%m-%d %H:%M:%S.%f"),
                "solver": "DEMO",
                "status": "COMPLETE",
                "batch": json.dumps({"max_total_orders_per_batch": 3}),
                "metrics": json.dumps({"orders_count": 4, "legacy_metric": "preserve me"}),
                "warnings": json.dumps(["legacy"]),
                "fingerprint": "original-fingerprint",
                "bundle": json.dumps(frozen),
            },
        )
        session.execute(
            text(
                "INSERT INTO optimizer_run "
                "(id, policy_revision_id, source_generation, as_of, status, batch_settings, "
                "metrics, warnings, frozen_input_bundle) "
                "VALUES ('legacy-no-date', :policy, 7, :as_of, 'COMPLETE', '{}', '{}', '[]', :bundle)"
            ),
            {
                "policy": policy_id,
                "as_of": timestamp.strftime("%Y-%m-%d %H:%M:%S.%f"),
                "bundle": json.dumps({"legacy": True}),
            },
        )
        session.execute(
            text(
                "INSERT INTO optimizer_run "
                "(id, policy_revision_id, source_generation, as_of, status, batch_settings, "
                "metrics, warnings, frozen_input_bundle) "
                "VALUES ('legacy-explicit-date', :policy, 7, :as_of, 'COMPLETE', '{}', '{}', '[]', :bundle)"
            ),
            {
                "policy": policy_id,
                "as_of": timestamp.strftime("%Y-%m-%d %H:%M:%S.%f"),
                "bundle": json.dumps({"proposed_trade_date": "2026-11-07"}),
            },
        )
        legacy_impact: dict[str, object] = {
            "demo": True,
            "wash_status": "not_validated_demo",
            "selected_sell_lots_count": 1,
            "sell_proceeds_usd": "200",
            "realized_st_usd": "0",
            "realized_lt_usd": "-20",
            "replacement_buy_shares": "3",
            "replacement_buy_cost_usd": "600",
            "cash_after_usd": "0",
            "portfolio_effects": {
                "allocation": {"current": None, "proposed": None, "target": None},
                "us_transition": None,
            },
            "risk_tracking_score": None,
        }
        group_a = RecommendationGroup(
            id="group-a",
            run_id=run_id,
            rank=1,
            group_type="demo_loss_harvest",
            rationale="A",
            sleeve_key="us",
            impact=legacy_impact,
            selected=True,
            rejected=False,
            note="preserve note A",
        )
        group_b = RecommendationGroup(
            id="group-b",
            run_id=run_id,
            rank=2,
            group_type="demo_loss_harvest",
            rationale="B",
            sleeve_key="us",
            impact=legacy_impact,
            selected=False,
            rejected=True,
            note="preserve note B",
            rejection_reason="old rejection",
        )
        session.add_all([group_a, group_b])
        session.flush()
        sell_a = RecommendationLeg(
            id="sell-a",
            group_id=group_a.id,
            account_id=1,
            security_id=sell_security.id,
            side="SELL",
            shares=Decimal(2),
            estimated_unit_price_usd=Decimal(100),
            net_st_realized_usd=Decimal(0),
            net_lt_realized_usd=Decimal(-20),
            sequence=1,
            details={"sleeve_key": "us"},
        )
        sell_b = RecommendationLeg(
            id="sell-b",
            group_id=group_b.id,
            account_id=1,
            security_id=sell_security_b.id,
            side="SELL",
            shares=Decimal(1),
            estimated_unit_price_usd=Decimal(100),
            net_st_realized_usd=Decimal(0),
            net_lt_realized_usd=Decimal(-10),
            sequence=1,
            details={"sleeve_key": "us"},
        )
        zero_sell = RecommendationLeg(
            id="sell-zero",
            group_id=group_b.id,
            account_id=1,
            security_id=sell_security_b.id,
            side="SELL",
            shares=Decimal(0),
            estimated_unit_price_usd=Decimal(100),
            net_st_realized_usd=Decimal(0),
            net_lt_realized_usd=Decimal(0),
            sequence=3,
            details={"sleeve_key": "us"},
        )
        buy_a = RecommendationLeg(
            id="buy-a",
            group_id=group_a.id,
            account_id=1,
            security_id=buy_security.id,
            side="BUY",
            shares=Decimal(1),
            estimated_unit_price_usd=Decimal(200),
            net_st_realized_usd=Decimal(0),
            net_lt_realized_usd=Decimal(0),
            sequence=2,
            details={"depends_on_leg_id": "sell-a", "min_buy_order_notional_usd": "500"},
        )
        buy_b = RecommendationLeg(
            id="buy-b",
            group_id=group_b.id,
            account_id=1,
            security_id=buy_security.id,
            side="BUY",
            shares=Decimal(2),
            estimated_unit_price_usd=Decimal(200),
            net_st_realized_usd=Decimal(0),
            net_lt_realized_usd=Decimal(0),
            sequence=2,
            details={"depends_on_leg_id": "sell-b", "min_buy_order_notional_usd": "500"},
        )
        session.add_all([sell_a, sell_b, zero_sell, buy_a, buy_b])
        session.flush()
        session.execute(
            text("UPDATE recommendation_leg SET details = :details WHERE id = 'buy-a'"),
            {"details": json.dumps(legacy_details)},
        )
        session.add_all(
            [
                RecommendationSelectedLot(
                    leg_id="sell-a",
                    broker_lot_id="lot-a1",
                    shares=Decimal(1),
                    acquired_date=date(2025, 1, 1),
                    adjusted_basis_usd=Decimal(110),
                    st_lt_term="LT",
                    realized_pl_usd=Decimal(-10),
                    selected=True,
                ),
                RecommendationSelectedLot(
                    leg_id="sell-a",
                    broker_lot_id="lot-a2",
                    shares=Decimal(1),
                    acquired_date=date(2025, 1, 2),
                    adjusted_basis_usd=Decimal(110),
                    st_lt_term="LT",
                    realized_pl_usd=Decimal(-10),
                    selected=False,
                ),
                RecommendationSelectedLot(
                    leg_id="sell-b",
                    broker_lot_id="lot-b",
                    shares=Decimal(1),
                    acquired_date=date(2025, 1, 3),
                    adjusted_basis_usd=Decimal(110),
                    st_lt_term="LT",
                    realized_pl_usd=Decimal(-10),
                    selected=True,
                ),
            ]
        )

    if expected_details is None:
        with pytest.raises(ValueError, match="dictionary update sequence"):
            _upgrade_to(engine, "0005_consolidated_recommendation_legs")
        assert "recommendation_group_leg" not in inspect(engine).get_table_names()
        engine.dispose()
        return
    _upgrade_to(engine, "0005_consolidated_recommendation_legs")
    with factory() as session:
        buys = session.query(RecommendationLeg).filter_by(side="BUY").all()
        assert len(buys) == 1
        assert buys[0].id == "buy-a"
        assert buys[0].shares == Decimal(3)
        assert buys[0].details == {
            **expected_details,
            "depends_on_leg_ids": ["sell-a", "sell-b"],
        }
        assert session.query(RecommendationGroupLeg).filter_by(leg_id="buy-a").count() == 2
        assert session.get(RecommendationLeg, "buy-b") is None
        sell_a = session.get(RecommendationLeg, "sell-a")
        assert sell_a is not None
        assert sell_a.shares == Decimal(2)
        sell_b = session.get(RecommendationLeg, "sell-b")
        assert sell_b is not None
        assert sell_b.shares == Decimal(1)
        zero_sell = session.get(RecommendationLeg, "sell-zero")
        assert zero_sell is not None
        assert zero_sell.shares == Decimal(0)
        run = (
            session.execute(
                text(
                    "SELECT metrics, batch_settings, frozen_input_bundle, input_fingerprint, warnings "
                    "FROM optimizer_run WHERE id = 'legacy-run'"
                )
            )
            .mappings()
            .one()
        )
        assert json.loads(run["metrics"]) == {"orders_count": 3, "legacy_metric": "preserve me"}
        assert json.loads(run["batch_settings"]) == {"max_total_orders_per_batch": 3}
        assert json.loads(run["frozen_input_bundle"]) == frozen
        assert run["input_fingerprint"] == "original-fingerprint"
        assert json.loads(run["warnings"]) == ["legacy"]
        group_a = session.get(RecommendationGroup, "group-a")
        assert group_a is not None
        assert group_a.note == "preserve note A"
        assert group_a.selected is True
        group_b = session.get(RecommendationGroup, "group-b")
        assert group_b is not None
        assert group_b.note == "preserve note B"
        assert group_b.selected is False
        assert group_b.rejected is True
        assert group_b.rejection_reason == "old rejection"
        assert (
            session.query(RecommendationSelectedLot)
            .filter_by(broker_lot_id="lot-a1")
            .one()
            .selected
            is True
        )
        assert (
            session.query(RecommendationSelectedLot)
            .filter_by(broker_lot_id="lot-a2")
            .one()
            .selected
            is False
        )
        assert {
            lot.broker_lot_id: lot.shares for lot in session.query(RecommendationSelectedLot).all()
        } == {"lot-a1": Decimal(1), "lot-a2": Decimal(1), "lot-b": Decimal(1)}

    # Simulate an already-upgraded 0005 database with a stale count and a deselected canonical owner.
    with factory.begin() as session:
        metrics = json.loads(
            session.scalar(text("SELECT metrics FROM optimizer_run WHERE id = 'legacy-run'"))
        )
        metrics["orders_count"] = 4
        session.execute(
            text("UPDATE optimizer_run SET metrics = :metrics WHERE id = 'legacy-run'"),
            {"metrics": json.dumps(metrics)},
        )
        group_a = session.get(RecommendationGroup, "group-a")
        assert group_a is not None
        group_a.selected = False
        group_b = session.get(RecommendationGroup, "group-b")
        assert group_b is not None
        group_b.selected = True
        group_b.rejected = False
    upgrade_database(engine)
    with factory.begin() as session:
        run = session.get(OptimizerRun, "legacy-run")
        assert run is not None
        policy = session.get(PolicyRevision, "legacy-policy")
        assert policy is not None
        assert policy.objective_band_weight == Decimal("1.0")
        assert policy.objective_cleanup_weight == Decimal("1.0")
        assert run.proposed_trade_date == date(2026, 11, 5)
        missing_date_run = session.get(OptimizerRun, "legacy-no-date")
        assert missing_date_run is not None
        assert missing_date_run.proposed_trade_date is None
        explicit_date_run = session.get(OptimizerRun, "legacy-explicit-date")
        assert explicit_date_run is not None
        assert explicit_date_run.proposed_trade_date == date(2026, 11, 7)
        assert run.metrics == {"orders_count": 3, "legacy_metric": "preserve me"}
        # Restore original subset state after exercising the forward repair's shared-BUY case.
        group_a = session.get(RecommendationGroup, "group-a")
        assert group_a is not None
        group_a.selected = True
        group_b = session.get(RecommendationGroup, "group-b")
        assert group_b is not None
        group_b.selected = False
        group_b.rejected = True
    with engine.connect() as connection:
        assert connection.execute(text("PRAGMA foreign_key_check")).all() == []
    engine.dispose()

    app = create_app(database_url=database_url, broker=FakeBroker(), seed_demo_data=False)
    with TestClient(app, base_url="http://localhost") as client:
        summary = client.get("/api/v1/optimizer/runs/legacy-run")
        assert summary.status_code == 200, summary.text
        assert summary.json()["orders_count"] == 3
        assert summary.json()["proposed_trade_date"] == "2026-11-05"
        missing_date = client.get("/api/v1/optimizer/runs/legacy-no-date")
        assert missing_date.status_code == 200, missing_date.text
        assert missing_date.json()["proposed_trade_date"] is None
        explicit_date = client.get("/api/v1/optimizer/runs/legacy-explicit-date")
        assert explicit_date.status_code == 200
        assert explicit_date.json()["proposed_trade_date"] == "2026-11-07"
        recommendations = client.get("/api/v1/optimizer/runs/legacy-run/recommendations")
        assert recommendations.status_code == 200, recommendations.text
        assert recommendations.json()["orders_count"] == 3
        exported = client.get("/api/v1/optimizer/runs/legacy-run/export?format=json")
        assert exported.status_code == 200, exported.text
        assert exported.json()["run"]["orders_count"] == 3


def test_alembic_cli_uses_private_protected_engine_and_environment_url(tmp_path: Path) -> None:
    database_path = tmp_path / "new-private-dir" / "nested" / "cli.sqlite3"
    database_url = f"sqlite:///{database_path}"
    env = os.environ.copy()
    env["PORTFOLIO_DATABASE_URL"] = database_url
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "-c", "alembic.ini", "upgrade", "head"],
        cwd=_backend_root(),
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
                "0015_drop_optimizer_policy_columns_and_sector_bands"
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


def test_migration_0013_to_0014_preserves_fks_deduplicates_allowed_and_reopens_legacy_runs(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "upgrade-0013-to-0014.sqlite3"
    database_url = f"sqlite:///{database_path}"
    engine = create_database_engine(database_url)
    _upgrade_to(engine, "0013_exposure_cache")
    timestamp = datetime(2026, 11, 5, 20, tzinfo=UTC)
    created_sql = timestamp.strftime("%Y-%m-%d %H:%M:%S.%f")

    legacy_bundle: dict[str, object] = {
        "schema": "demo-run-input-v2",
        "account": {
            "local_account_id": 1,
            "account_key_fingerprint": "acct-fp",
            "display_name": "Legacy 0013 account",
            "account_type": "BROKERAGE",
            "tax_treatment": "TAXABLE",
            "source": "DEMO",
            "as_of": timestamp.isoformat(),
            "cash_usd": "1000",
            "settled_buying_power_usd": "1000",
        },
        "source_generation": 1,
        "proposed_trade_date": "2026-11-05",
        "securities": [
            {
                "security_id": 1,
                "ticker": "AAPL",
                "asset_type": "EQUITY",
                "is_completion_etf": False,
                "tradable": True,
            },
            {
                "security_id": 2,
                "ticker": "VTI",
                "asset_type": "ETF",
                "is_completion_etf": False,
                "tradable": True,
            },
        ],
        "positions": [
            {
                "ticker": "AAPL",
                "asset_type": "EQUITY",
                "is_completion_etf": False,
                "shares": "10",
                "sync_generation": 1,
                "as_of": timestamp.isoformat(),
                "market_value_usd": "1500",
                "sleeve_key": "us_equities",
                "sub_sleeve_key": "direct_indexing",
            }
        ],
        "lots": [
            {
                "ticker": "AAPL",
                "broker_lot_id": "LOT-0013-1",
                "acquired_date": "2025-01-10",
                "shares": "10",
                "available_shares": "10",
                "adjusted_unit_basis_usd": "200",
                "broker_wash_adjustment_usd": None,
                "source": "DEMO",
                "as_of": timestamp.isoformat(),
                "fractional_cleanup_unsupported": False,
                "quality_flags": [],
                "sync_generation": 1,
            }
        ],
        "quotes": {
            "AAPL": {
                "bid_usd": "149",
                "ask_usd": "151",
                "last_usd": "150",
                "source": "DEMO",
                "as_of": timestamp.isoformat(),
                "quality": "good",
                "sync_generation": 1,
            },
            "VTI": {
                "bid_usd": "249",
                "ask_usd": "251",
                "last_usd": "250",
                "source": "DEMO",
                "as_of": timestamp.isoformat(),
                "quality": "good",
                "sync_generation": 1,
            },
        },
        "policy": {
            "id": "policy-null",
            "revision_number": 1,
            "status": "ACTIVE",
            "created_at": timestamp.isoformat(),
            "activated_at": timestamp.isoformat(),
            "settings": {
                "short_term_tax_rate": "0.35",
                "long_term_tax_rate": "0.15",
                "st_loss_carryforward_usd": "0",
                "lt_loss_carryforward_usd": "0",
                "ytd_realized_st_usd": "25",
                "ytd_realized_lt_usd": "0",
                "ytd_source": "manual entry",
                "ytd_as_of": "2026-11-05",
                "target_retained_net_loss_usd": "3000",
                "ordinary_income_deduction_limit_usd": "3000",
                "carryforward_loss_discount_factor": "0.50",
                "gain_budget_usd": "0",
                "max_incremental_tax_cost_usd": None,
                "st_gain_limit_usd": None,
                "lt_gain_limit_usd": None,
                "budget_period": "calendar_year",
                "max_sell_tickers_per_batch": 10,
                "max_sell_lots_per_batch": 20,
                "max_total_orders_per_batch": 12,
                "max_batch_turnover_pct": "10",
                "min_buy_order_notional_usd": "0",
                "cash_reserve_usd": "0",
                "prefer_etf_buys": True,
                "allow_gain_sales": False,
                "permit_etf_harvest": False,
                "permit_muni_exit": False,
                "objective_band_weight": None,
                "objective_allocation_weight": None,
                "objective_tax_weight": None,
                "objective_trading_cost_weight": None,
                "objective_turnover_weight": None,
                "objective_cleanup_weight": None,
                "estimated_spread_bps": None,
                "estimated_fee_per_order_usd": None,
            },
            "sleeves": [
                {
                    "sleeve_key": "us_equities",
                    "display_name": "US Equities",
                    "sort_order": 0,
                    "parent_sleeve_key": None,
                    "target_pct": "80",
                    "drift_band_pp": "5",
                    "enabled": True,
                    "is_direct_index_container": True,
                    "is_direct_index_sleeve": False,
                    "is_transition_destination": False,
                    "is_cash_sleeve": False,
                },
                {
                    "sleeve_key": "direct_indexing",
                    "display_name": "Direct Indexing",
                    "sort_order": 0,
                    "parent_sleeve_key": "us_equities",
                    "target_pct": "50",
                    "drift_band_pp": "5",
                    "enabled": True,
                    "is_direct_index_container": False,
                    "is_direct_index_sleeve": True,
                    "is_transition_destination": False,
                    "is_cash_sleeve": False,
                },
                {
                    "sleeve_key": "us_etf",
                    "display_name": "US ETF",
                    "sort_order": 1,
                    "parent_sleeve_key": "us_equities",
                    "target_pct": "50",
                    "drift_band_pp": "5",
                    "enabled": True,
                    "is_direct_index_container": False,
                    "is_direct_index_sleeve": False,
                    "is_transition_destination": True,
                    "is_cash_sleeve": False,
                },
                {
                    "sleeve_key": "intl",
                    "display_name": "International",
                    "sort_order": 1,
                    "parent_sleeve_key": None,
                    "target_pct": "20",
                    "drift_band_pp": "5",
                    "enabled": True,
                    "is_direct_index_container": False,
                    "is_direct_index_sleeve": False,
                    "is_transition_destination": False,
                    "is_cash_sleeve": False,
                },
            ],
            "sector_bands": [
                {"sector_key": "Technology", "target_weight_pct": "100", "band_pct": "10"}
            ],
            "allowed_securities": [
                {
                    "ticker": "VTI",
                    "sleeve_key": "us_equities",
                    "sub_sleeve_key": None,
                    "replacement_set_id": "set-a",
                    "priority": 1,
                    "enabled": True,
                    "exposure_suitability": "legacy broad market",
                },
                {
                    "ticker": "VTI",
                    "sleeve_key": "us_equities",
                    "sub_sleeve_key": "us_etf",
                    "replacement_set_id": "set-c",
                    "priority": 3,
                    "enabled": True,
                    "exposure_suitability": "legacy etf sleeve",
                },
            ],
            "overrides": [
                {
                    "ticker": "AAPL",
                    "sleeve_key": "us_equities",
                    "sub_sleeve_key": "direct_indexing",
                }
            ],
        },
        "transactions": [],
        "exposures": [],
        "source_metadata": {
            "sync_complete": True,
            "sync_started_at": timestamp.isoformat(),
            "sync_completed_at": timestamp.isoformat(),
            "transaction_history_complete": True,
            "transaction_history_start_date": "2026-10-01",
            "transaction_history_end_date": "2026-11-05",
            "lookthrough_complete": True,
        },
        "source_checksum": None,
    }
    legacy_fingerprint = _fingerprint(legacy_bundle)
    legacy_bundle["input_fingerprint"] = legacy_fingerprint

    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO account (id, broker_account_id_key, display_name, account_type, cash_usd, "
                "settled_buying_power_usd, source, as_of) VALUES "
                "(1, 'acct-0013', 'Legacy 0013 account', 'BROKERAGE', '1000', '1000', 'DEMO', :ts)"
            ),
            {"ts": created_sql},
        )
        connection.execute(
            text(
                "INSERT INTO sync_state (id, current_generation, started_at, completed_at, coverage, complete) "
                "VALUES (1, 1, :ts, :ts, :coverage, 1)"
            ),
            {"ts": created_sql, "coverage": json.dumps({"positions": True, "lots": True})},
        )
        connection.execute(
            text(
                "INSERT INTO security (id, ticker, asset_type, is_completion_etf, tradable) VALUES "
                "(1, 'AAPL', 'EQUITY', 0, 1), "
                "(2, 'VTI', 'ETF', 0, 1), "
                "(3, 'ITOT', 'ETF', 0, 1), "
                "(4, 'VXUS', 'ETF', 0, 1)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO current_position (id, account_id, security_id, shares, market_value_usd, "
                "sync_generation, as_of) VALUES (1, 1, 1, '10', '1500', 1, :ts)"
            ),
            {"ts": created_sql},
        )
        connection.execute(
            text(
                "INSERT INTO current_tax_lot (id, account_id, broker_lot_id, security_id, acquired_date, "
                "shares, available_shares, adjusted_unit_basis_usd, source, as_of, quality_flags, "
                "fractional_cleanup_unsupported, sync_generation) VALUES "
                "(1, 1, 'LOT-0013-1', 1, '2025-01-10', '10', '10', '200', 'DEMO', :ts, '[]', 0, 1)"
            ),
            {"ts": created_sql},
        )
        connection.execute(
            text(
                "INSERT INTO current_quote (id, security_id, bid_usd, ask_usd, last_usd, source, as_of, "
                "quality, sync_generation) VALUES "
                "(1, 1, '149', '151', '150', 'DEMO', :ts, 'good', 1), "
                "(2, 2, '249', '251', '250', 'DEMO', :ts, 'good', 1)"
            ),
            {"ts": created_sql},
        )
        connection.execute(
            text(
                "INSERT INTO policy_revision (id, revision_number, status, created_at, activated_at, "
                "ytd_realized_st_usd, ytd_source, ytd_as_of, budget_period, "
                "objective_band_weight, objective_allocation_weight, objective_tax_weight, "
                "objective_cleanup_weight) VALUES "
                "('policy-null', 1, 'ACTIVE', :ts, :ts, '25', 'manual entry', '2026-11-05', "
                "'calendar_year', NULL, NULL, NULL, NULL), "
                "('policy-custom', 2, 'SUPERSEDED', :ts, :ts, '0', 'broker', '2026-11-04', "
                "'fiscal_year', '2.5', '0', '0.75', '1.25')"
            ),
            {"ts": created_sql},
        )
        connection.execute(
            text(
                "INSERT INTO policy_sleeve (policy_revision_id, sleeve_key, display_name, sort_order, "
                "parent_sleeve_key, target_pct, drift_band_pp, is_direct_index_container, "
                "is_direct_index_sleeve, is_transition_destination, is_cash_sleeve, enabled) VALUES "
                "('policy-null', 'us_equities', 'US Equities', 0, NULL, '80', '5', 1, 0, 0, 0, 1), "
                "('policy-null', 'direct_indexing', 'Direct Indexing', 0, 'us_equities', '50', '5', 0, 1, 0, 0, 1), "
                "('policy-null', 'us_etf', 'US ETF', 1, 'us_equities', '50', '5', 0, 0, 1, 0, 1), "
                "('policy-null', 'intl', 'International', 1, NULL, '20', '5', 0, 0, 0, 0, 1), "
                "('policy-custom', 'all', 'All', 0, NULL, '100', '5', 1, 0, 0, 0, 1)"
            )
        )
        # Insert colliding rows on (policy_revision_id, sleeve_key, NULL, ticker) across sets:
        # - VTI: id=1 (priority=5, set-b) vs id=2 (priority=1, set-a) -> id=2 wins by lowest priority
        # - ITOT: id=3 (priority=2, set-1) vs id=4 (priority=2, set-2) -> id=3 wins by lowest id
        # Plus non-colliding sub-sleeve/sleeve rows:
        # - VTI in sub_sleeve_key='us_etf' -> preserved
        # - VXUS in sleeve_key='intl' -> preserved
        connection.execute(
            text(
                "INSERT INTO policy_allowed_security (id, policy_revision_id, sleeve_key, sub_sleeve_key, "
                "ticker, replacement_set_id, priority, enabled, exposure_suitability) VALUES "
                "(1, 'policy-null', 'us_equities', NULL, 'VTI', 'set-b', 5, 0, 'worse priority'), "
                "(2, 'policy-null', 'us_equities', NULL, 'VTI', 'set-a', 1, 1, 'best priority'), "
                "(3, 'policy-null', 'us_equities', NULL, 'ITOT', 'set-1', 2, 1, 'lowest id'), "
                "(4, 'policy-null', 'us_equities', NULL, 'ITOT', 'set-2', 2, 0, 'higher id'), "
                "(5, 'policy-null', 'us_equities', 'us_etf', 'VTI', 'set-c', 3, 1, 'distinct sub'), "
                "(6, 'policy-null', 'intl', NULL, 'VXUS', 'set-intl', 0, 1, 'distinct sleeve')"
            )
        )
        connection.execute(
            text(
                "INSERT INTO policy_security_override (policy_revision_id, security_id, sleeve_key, sub_sleeve_key) "
                "VALUES ('policy-null', 1, 'us_equities', 'direct_indexing')"
            )
        )
        connection.execute(
            text(
                "INSERT INTO policy_sector_band (policy_revision_id, sector_key, target_weight_pct, band_pct) "
                "VALUES ('policy-null', 'Technology', '100', '10')"
            )
        )
        connection.execute(
            text(
                "INSERT INTO optimizer_run (id, policy_revision_id, source_generation, as_of, proposed_trade_date, "
                "solver_version, status, batch_settings, metrics, warnings, input_fingerprint, frozen_input_bundle) "
                "VALUES "
                "('run-legacy-0013', 'policy-null', 1, :ts, '2026-11-05', 'DEMO', 'COMPLETE', "
                ":batch, :metrics, '[]', :fingerprint, :bundle), "
                "('run-fallback-0013', 'policy-null', 1, :ts, '2026-11-05', 'DEMO', 'COMPLETE', "
                ":batch, :metrics, '[]', NULL, :fallback_bundle)"
            ),
            {
                "ts": created_sql,
                "batch": json.dumps({"max_total_orders_per_batch": 2}),
                "metrics": json.dumps(
                    {
                        "estimated_realized_st_usd": "-500",
                        "estimated_realized_lt_usd": "0",
                        "estimated_tax_benefit_status": "optimizer_unavailable",
                        "lots_sold_count": 1,
                        "positions_exited_count": 1,
                        "orders_count": 2,
                        "cash_before_usd": "1000",
                        "cash_after_usd": "1000",
                    }
                ),
                "fingerprint": legacy_fingerprint,
                "bundle": json.dumps(legacy_bundle),
                "fallback_bundle": json.dumps({"legacy": True}),
            },
        )
        connection.execute(
            text(
                "INSERT INTO recommendation_group (id, run_id, rank, group_type, sleeve_key, rationale, "
                "impact, dependencies, selected, rejected) VALUES "
                "('grp-0013', 'run-legacy-0013', 1, 'demo_loss_harvest', 'us_equities', 'Legacy group', "
                ":impact, '[]', 1, 0)"
            ),
            {
                "impact": json.dumps(
                    {
                        "demo": True,
                        "wash_status": "not_validated_demo",
                        "selected_sell_lots_count": 1,
                        "sell_proceeds_usd": "1500",
                        "realized_st_usd": "-500",
                        "realized_lt_usd": "0",
                        "replacement_buy_shares": "6",
                        "replacement_buy_cost_usd": "1500",
                        "cash_after_usd": "1000",
                        "portfolio_effects": {
                            "allocation": {"current": None, "proposed": None, "target": None},
                            "us_transition": None,
                        },
                        "risk_tracking_score": None,
                    }
                )
            },
        )
        connection.execute(
            text(
                "INSERT INTO recommendation_leg (id, group_id, account_id, security_id, side, shares, "
                "estimated_unit_price_usd, net_st_realized_usd, net_lt_realized_usd, sequence, details) VALUES "
                "('leg-sell-0013', 'grp-0013', 1, 1, 'SELL', '10', '150', '-500', '0', 1, '{}'), "
                "('leg-buy-0013', 'grp-0013', 1, 2, 'BUY', '6', '250', '0', '0', 2, :buy_details)"
            ),
            {"buy_details": json.dumps({"depends_on_leg_ids": ["leg-sell-0013"]})},
        )
        connection.execute(
            text(
                "INSERT INTO recommendation_group_leg (group_id, leg_id) VALUES "
                "('grp-0013', 'leg-sell-0013'), ('grp-0013', 'leg-buy-0013')"
            )
        )
        connection.execute(
            text(
                "INSERT INTO recommendation_selected_lot (leg_id, broker_lot_id, shares, acquired_date, "
                "adjusted_basis_usd, st_lt_term, realized_pl_usd, selected) VALUES "
                "('leg-sell-0013', 'LOT-0013-1', '10', '2025-01-10', '200', 'ST', '-500', 1)"
            )
        )

    upgrade_database(engine)

    with engine.connect() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == (
            "0015_drop_optimizer_policy_columns_and_sector_bands"
        )
        assert connection.execute(text("PRAGMA foreign_key_check")).all() == []

        # Zero FK cascade loss across all tables referencing policy_revision.
        assert connection.scalar(text("SELECT count(*) FROM policy_revision")) == 2
        assert connection.scalar(text("SELECT count(*) FROM policy_sleeve")) == 5
        assert connection.scalar(text("SELECT count(*) FROM policy_security_override")) == 1
        assert not inspect(connection).has_table("policy_sector_band")
        assert (
            connection.execute(
                text(
                    "SELECT sql FROM sqlite_master WHERE type = 'index' "
                    "AND name = 'ix_policy_sector_band_revision'"
                )
            ).scalar_one_or_none()
            is None
        )
        assert connection.scalar(text("SELECT count(*) FROM optimizer_run")) == 2
        assert connection.scalar(text("SELECT count(*) FROM recommendation_group")) == 1
        assert connection.scalar(text("SELECT count(*) FROM recommendation_leg")) == 2
        assert connection.scalar(text("SELECT count(*) FROM recommendation_group_leg")) == 2
        assert connection.scalar(text("SELECT count(*) FROM recommendation_selected_lot")) == 1

        policy_table_info = {
            row["name"]: row
            for row in connection.execute(text("PRAGMA table_info(policy_revision)")).mappings()
        }
        assert {
            "ytd_source",
            "ytd_as_of",
            "budget_period",
            "prefer_etf_buys",
            "allow_gain_sales",
            "permit_etf_harvest",
            "permit_muni_exit",
            "min_buy_order_notional_usd",
            "cash_reserve_usd",
            "estimated_spread_bps",
            "estimated_fee_per_order_usd",
            "objective_trading_cost_weight",
            "objective_turnover_weight",
        }.isdisjoint(policy_table_info)
        for col, expected_default in (
            ("min_tlh_loss_pct", "'3.0'"),
            ("min_tlh_loss_usd", "'100.00'"),
            ("objective_band_weight", "'1.0'"),
            ("objective_allocation_weight", "'1.0'"),
            ("objective_tax_weight", "'1.0'"),
            ("objective_cleanup_weight", "'1.0'"),
        ):
            assert policy_table_info[col]["notnull"] == 1
            assert policy_table_info[col]["dflt_value"] == expected_default
        assert policy_table_info["max_sector_drift_pp"]["notnull"] == 0

        allowed_cols = {
            row["name"]
            for row in connection.execute(
                text("PRAGMA table_info(policy_allowed_security)")
            ).mappings()
        }
        assert {"replacement_set_id", "exposure_suitability"}.isdisjoint(allowed_cols)
        assert (
            connection.execute(
                text(
                    "SELECT sql FROM sqlite_master WHERE type = 'index' "
                    "AND name = 'uq_allowed_security_sleeve_ticker'"
                )
            ).scalar_one_or_none()
            is not None
        )
        assert (
            connection.execute(
                text(
                    "SELECT sql FROM sqlite_master WHERE type = 'index' "
                    "AND name = 'uq_allowed_security_set'"
                )
            ).scalar_one_or_none()
            is None
        )

        allowed_rows = [
            tuple(row)
            for row in connection.execute(
                text(
                    "SELECT id, sleeve_key, sub_sleeve_key, ticker, priority, enabled "
                    "FROM policy_allowed_security ORDER BY id"
                )
            ).all()
        ]
        assert allowed_rows == [
            (2, "us_equities", None, "VTI", 1, 1),
            (3, "us_equities", None, "ITOT", 2, 1),
            (5, "us_equities", "us_etf", "VTI", 3, 1),
            (6, "intl", None, "VXUS", 0, 1),
        ]

    factory = make_session_factory(engine)
    with factory() as session:
        null_policy = session.get(PolicyRevision, "policy-null")
        assert null_policy is not None
        assert null_policy.min_tlh_loss_pct == Decimal("3.0")
        assert null_policy.min_tlh_loss_usd == Decimal("100.00")
        assert null_policy.max_sector_drift_pp is None
        assert null_policy.objective_band_weight == Decimal("1.0")
        assert null_policy.objective_allocation_weight == Decimal("1.0")
        assert null_policy.objective_tax_weight == Decimal("1.0")
        assert null_policy.objective_cleanup_weight == Decimal("1.0")

        custom_policy = session.get(PolicyRevision, "policy-custom")
        assert custom_policy is not None
        assert custom_policy.objective_band_weight == Decimal("2.5")
        assert custom_policy.objective_allocation_weight == Decimal(0)
        assert custom_policy.objective_tax_weight == Decimal("0.75")
        assert custom_policy.objective_cleanup_weight == Decimal("1.25")

        persisted_run = session.get(OptimizerRun, "run-legacy-0013")
        assert persisted_run is not None
        rehydrated = financial_inputs_from_provenance(
            persisted_run.frozen_input_bundle,
            proposed_trade_date=persisted_run.proposed_trade_date,
        )
        assert rehydrated.policy.revision_id == "policy-null"
        assert [row.ticker for row in rehydrated.policy.allocation.allowed_securities] == [
            "VTI",
            "VTI",
        ]

    # Coalesced unique index rejects NULL and empty-string sub_sleeve_key collisions.
    for colliding_sub in (None, ""):
        with pytest.raises(IntegrityError), factory.begin() as session:
            session.add(
                PolicyAllowedSecurity(
                    policy_revision_id="policy-null",
                    sleeve_key="us_equities",
                    sub_sleeve_key=colliding_sub,
                    ticker="VTI",
                    priority=9,
                    enabled=True,
                )
            )
    with factory.begin() as session:
        session.add(
            PolicyAllowedSecurity(
                policy_revision_id="policy-null",
                sleeve_key="us_equities",
                sub_sleeve_key="direct_indexing",
                ticker="VTI",
                priority=9,
                enabled=True,
            )
        )
    # Remove the test insert so legacy policy matches cleanly.
    with factory.begin() as session:
        session.query(PolicyAllowedSecurity).filter_by(
            policy_revision_id="policy-null",
            sleeve_key="us_equities",
            sub_sleeve_key="direct_indexing",
            ticker="VTI",
        ).delete()
    engine.dispose()

    app = create_app(database_url=database_url, broker=FakeBroker(), seed_demo_data=False)
    with TestClient(app, base_url="http://localhost") as client:
        policy_resp = client.get("/api/v1/policy")
        assert policy_resp.status_code == 200, policy_resp.text
        active_settings = policy_resp.json()["active"]["settings"]
        assert active_settings["min_tlh_loss_pct"] == "3.0"
        assert active_settings["min_tlh_loss_usd"] == "100.00"
        assert active_settings["max_sector_drift_pp"] is None
        assert active_settings["objective_band_weight"] == "1.0"

        for run_id, expected_source in (
            ("run-legacy-0013", "frozen_input_bundle"),
            ("run-fallback-0013", "policy_revision"),
        ):
            summary = client.get(f"/api/v1/optimizer/runs/{run_id}")
            assert summary.status_code == 200, summary.text
            ctx = summary.json()["frozen_display_context"]
            assert ctx["available"] is True
            assert ctx["source"] == expected_source
            assert all(
                "replacement_set_id" not in row and "exposure_suitability" not in row
                for row in ctx["allowed_securities"]
            )
            recs = client.get(f"/api/v1/optimizer/runs/{run_id}/recommendations")
            assert recs.status_code == 200, recs.text
            exported = client.get(f"/api/v1/optimizer/runs/{run_id}/export?format=json")
            assert exported.status_code == 200, exported.text
    app.state.engine.dispose()


def test_migration_0014_to_0015_drops_deprecated_columns_and_sector_bands_without_fk_loss(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "upgrade-0014-to-0015.sqlite3"
    database_url = f"sqlite:///{database_path}"
    engine = create_database_engine(database_url)
    _upgrade_to(engine, "0014_policy_metadata_cleanup_and_tlh_sector")
    timestamp = datetime(2026, 11, 5, 20, tzinfo=UTC)
    created_sql = timestamp.strftime("%Y-%m-%d %H:%M:%S.%f")

    legacy_bundle: dict[str, object] = {
        "schema": "demo-run-input-v2",
        "account": {
            "local_account_id": 1,
            "account_key_fingerprint": "acct-fp-0014",
            "display_name": "Legacy 0014 account",
            "account_type": "BROKERAGE",
            "tax_treatment": "TAXABLE",
            "source": "DEMO",
            "as_of": timestamp.isoformat(),
            "cash_usd": "1000",
            "settled_buying_power_usd": "1000",
        },
        "source_generation": 1,
        "proposed_trade_date": "2026-11-05",
        "securities": [
            {
                "security_id": 1,
                "ticker": "AAPL",
                "asset_type": "EQUITY",
                "is_completion_etf": False,
                "tradable": True,
            },
            {
                "security_id": 2,
                "ticker": "VTI",
                "asset_type": "ETF",
                "is_completion_etf": False,
                "tradable": True,
            },
        ],
        "positions": [
            {
                "ticker": "AAPL",
                "asset_type": "EQUITY",
                "is_completion_etf": False,
                "shares": "10",
                "sync_generation": 1,
                "as_of": timestamp.isoformat(),
                "market_value_usd": "1500",
                "sleeve_key": "us_equities",
                "sub_sleeve_key": "direct_indexing",
            }
        ],
        "lots": [
            {
                "ticker": "AAPL",
                "broker_lot_id": "LOT-0014-1",
                "acquired_date": "2025-01-10",
                "shares": "10",
                "available_shares": "10",
                "adjusted_unit_basis_usd": "200",
                "broker_wash_adjustment_usd": None,
                "source": "DEMO",
                "as_of": timestamp.isoformat(),
                "fractional_cleanup_unsupported": False,
                "quality_flags": [],
                "sync_generation": 1,
            }
        ],
        "quotes": {
            "AAPL": {
                "bid_usd": "149",
                "ask_usd": "151",
                "last_usd": "150",
                "source": "DEMO",
                "as_of": timestamp.isoformat(),
                "quality": "good",
                "sync_generation": 1,
            },
            "VTI": {
                "bid_usd": "249",
                "ask_usd": "251",
                "last_usd": "250",
                "source": "DEMO",
                "as_of": timestamp.isoformat(),
                "quality": "good",
                "sync_generation": 1,
            },
        },
        "policy": {
            "id": "policy-0014",
            "revision_number": 1,
            "status": "ACTIVE",
            "created_at": timestamp.isoformat(),
            "activated_at": timestamp.isoformat(),
            "settings": {
                "short_term_tax_rate": "0.35",
                "long_term_tax_rate": "0.15",
                "st_loss_carryforward_usd": "0",
                "lt_loss_carryforward_usd": "0",
                "ytd_realized_st_usd": "0",
                "ytd_realized_lt_usd": "0",
                "target_retained_net_loss_usd": "3000",
                "ordinary_income_deduction_limit_usd": "3000",
                "carryforward_loss_discount_factor": "0.50",
                "min_tlh_loss_pct": "2.5",
                "min_tlh_loss_usd": "75.00",
                "gain_budget_usd": "0",
                "max_incremental_tax_cost_usd": None,
                "st_gain_limit_usd": None,
                "lt_gain_limit_usd": None,
                "max_sell_tickers_per_batch": 10,
                "max_sell_lots_per_batch": 20,
                "max_total_orders_per_batch": 12,
                "max_batch_turnover_pct": "10",
                "max_sector_drift_pp": "5.5",
                "min_buy_order_notional_usd": "500.00",
                "cash_reserve_usd": "250.00",
                "prefer_etf_buys": True,
                "allow_gain_sales": False,
                "permit_etf_harvest": True,
                "permit_muni_exit": True,
                "objective_band_weight": "1.0",
                "objective_allocation_weight": "1.0",
                "objective_tax_weight": "1.0",
                "objective_trading_cost_weight": "0.5",
                "objective_turnover_weight": "0.25",
                "objective_cleanup_weight": "1.0",
                "estimated_spread_bps": "5.0",
                "estimated_fee_per_order_usd": "1.50",
            },
            "sleeves": [
                {
                    "sleeve_key": "us_equities",
                    "display_name": "US Equities",
                    "sort_order": 0,
                    "parent_sleeve_key": None,
                    "target_pct": "100",
                    "drift_band_pp": "5",
                    "enabled": True,
                    "is_direct_index_container": True,
                    "is_direct_index_sleeve": False,
                    "is_transition_destination": False,
                    "is_cash_sleeve": False,
                },
                {
                    "sleeve_key": "direct_indexing",
                    "display_name": "Direct Indexing",
                    "sort_order": 0,
                    "parent_sleeve_key": "us_equities",
                    "target_pct": "50",
                    "drift_band_pp": "5",
                    "enabled": True,
                    "is_direct_index_container": False,
                    "is_direct_index_sleeve": True,
                    "is_transition_destination": False,
                    "is_cash_sleeve": False,
                },
                {
                    "sleeve_key": "us_etf",
                    "display_name": "US ETF",
                    "sort_order": 1,
                    "parent_sleeve_key": "us_equities",
                    "target_pct": "50",
                    "drift_band_pp": "5",
                    "enabled": True,
                    "is_direct_index_container": False,
                    "is_direct_index_sleeve": False,
                    "is_transition_destination": True,
                    "is_cash_sleeve": False,
                },
            ],
            "sector_bands": [
                {"sector_key": "Technology", "target_weight_pct": "100", "band_pct": "10"}
            ],
            "allowed_securities": [
                {
                    "ticker": "VTI",
                    "sleeve_key": "us_equities",
                    "sub_sleeve_key": "us_etf",
                    "priority": 1,
                    "enabled": True,
                }
            ],
            "overrides": [],
        },
        "transactions": [],
        "exposures": [],
        "source_metadata": {
            "sync_complete": True,
            "sync_started_at": timestamp.isoformat(),
            "sync_completed_at": timestamp.isoformat(),
            "transaction_history_complete": True,
            "transaction_history_start_date": "2026-10-01",
            "transaction_history_end_date": "2026-11-05",
            "lookthrough_complete": True,
        },
        "source_checksum": None,
    }
    legacy_fingerprint = _fingerprint(legacy_bundle)
    legacy_bundle["input_fingerprint"] = legacy_fingerprint

    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO account (id, broker_account_id_key, display_name, account_type, cash_usd, "
                "settled_buying_power_usd, source, as_of) VALUES "
                "(1, 'acct-0014', 'Legacy 0014 account', 'BROKERAGE', '1000', '1000', 'DEMO', :ts)"
            ),
            {"ts": created_sql},
        )
        connection.execute(
            text(
                "INSERT INTO sync_state (id, current_generation, started_at, completed_at, coverage, complete) "
                "VALUES (1, 1, :ts, :ts, :coverage, 1)"
            ),
            {"ts": created_sql, "coverage": json.dumps({"positions": True, "lots": True})},
        )
        connection.execute(
            text(
                "INSERT INTO security (id, ticker, asset_type, is_completion_etf, tradable) VALUES "
                "(1, 'AAPL', 'EQUITY', 0, 1), (2, 'VTI', 'ETF', 0, 1)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO current_position (id, account_id, security_id, shares, market_value_usd, "
                "sync_generation, as_of) VALUES (1, 1, 1, '10', '1500', 1, :ts)"
            ),
            {"ts": created_sql},
        )
        connection.execute(
            text(
                "INSERT INTO current_tax_lot (id, account_id, broker_lot_id, security_id, acquired_date, "
                "shares, available_shares, adjusted_unit_basis_usd, source, as_of, quality_flags, "
                "fractional_cleanup_unsupported, sync_generation) VALUES "
                "(1, 1, 'LOT-0014-1', 1, '2025-01-10', '10', '10', '200', 'DEMO', :ts, '[]', 0, 1)"
            ),
            {"ts": created_sql},
        )
        connection.execute(
            text(
                "INSERT INTO current_quote (id, security_id, bid_usd, ask_usd, last_usd, source, as_of, "
                "quality, sync_generation) VALUES "
                "(1, 1, '149', '151', '150', 'DEMO', :ts, 'good', 1), "
                "(2, 2, '249', '251', '250', 'DEMO', :ts, 'good', 1)"
            ),
            {"ts": created_sql},
        )
        connection.execute(
            text(
                "INSERT INTO policy_revision (id, revision_number, status, created_at, activated_at, "
                "min_tlh_loss_pct, min_tlh_loss_usd, gain_budget_usd, max_sector_drift_pp, "
                "min_buy_order_notional_usd, cash_reserve_usd, prefer_etf_buys, allow_gain_sales, "
                "permit_etf_harvest, permit_muni_exit, objective_trading_cost_weight, "
                "objective_turnover_weight, estimated_spread_bps, estimated_fee_per_order_usd) VALUES "
                "('policy-0014', 1, 'ACTIVE', :ts, :ts, '2.5', '75.00', '0', '5.5', "
                "'500.00', '250.00', 1, 0, 1, 1, '0.5', '0.25', '5.0', '1.50')"
            ),
            {"ts": created_sql},
        )
        connection.execute(
            text(
                "INSERT INTO policy_sleeve (policy_revision_id, sleeve_key, display_name, sort_order, "
                "parent_sleeve_key, target_pct, drift_band_pp, is_direct_index_container, "
                "is_direct_index_sleeve, is_transition_destination, is_cash_sleeve, enabled) VALUES "
                "('policy-0014', 'us_equities', 'US Equities', 0, NULL, '100', '5', 1, 0, 0, 0, 1), "
                "('policy-0014', 'direct_indexing', 'Direct Indexing', 0, 'us_equities', '50', '5', 0, 1, 0, 0, 1), "
                "('policy-0014', 'us_etf', 'US ETF', 1, 'us_equities', '50', '5', 0, 0, 1, 0, 1)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO policy_allowed_security (policy_revision_id, sleeve_key, sub_sleeve_key, "
                "ticker, priority, enabled) VALUES "
                "('policy-0014', 'us_equities', 'us_etf', 'VTI', 1, 1)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO policy_security_override (policy_revision_id, security_id, sleeve_key, sub_sleeve_key) "
                "VALUES ('policy-0014', 1, 'us_equities', 'direct_indexing')"
            )
        )
        connection.execute(
            text(
                "INSERT INTO policy_sector_band (policy_revision_id, sector_key, target_weight_pct, band_pct) "
                "VALUES ('policy-0014', 'Technology', '100', '10')"
            )
        )
        connection.execute(
            text(
                "INSERT INTO optimizer_run (id, policy_revision_id, source_generation, as_of, proposed_trade_date, "
                "solver_version, status, batch_settings, metrics, warnings, input_fingerprint, frozen_input_bundle) "
                "VALUES "
                "('run-frozen-0014', 'policy-0014', 1, :ts, '2026-11-05', 'DEMO', 'COMPLETE', "
                ":batch, :metrics, '[]', :fingerprint, :bundle), "
                "('run-fallback-0014', 'policy-0014', 1, :ts, '2026-11-05', 'DEMO', 'COMPLETE', "
                ":batch, :metrics, '[]', NULL, :fallback_bundle)"
            ),
            {
                "ts": created_sql,
                "batch": json.dumps({"max_total_orders_per_batch": 2}),
                "metrics": json.dumps(
                    {
                        "estimated_realized_st_usd": "0",
                        "estimated_realized_lt_usd": "0",
                        "estimated_tax_benefit_status": "optimizer_unavailable",
                        "lots_sold_count": 0,
                        "positions_exited_count": 0,
                        "orders_count": 0,
                        "cash_before_usd": "1000",
                        "cash_after_usd": "1000",
                    }
                ),
                "fingerprint": legacy_fingerprint,
                "bundle": json.dumps(legacy_bundle),
                "fallback_bundle": json.dumps({"legacy": True}),
            },
        )

    upgrade_database(engine)

    with engine.connect() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == (
            "0015_drop_optimizer_policy_columns_and_sector_bands"
        )
        assert connection.execute(text("PRAGMA foreign_key_check")).all() == []
        assert not inspect(connection).has_table("policy_sector_band")
        assert (
            connection.execute(
                text(
                    "SELECT sql FROM sqlite_master WHERE type = 'index' "
                    "AND name = 'ix_policy_sector_band_revision'"
                )
            ).scalar_one_or_none()
            is None
        )
        policy_cols = {
            row["name"]
            for row in connection.execute(text("PRAGMA table_info(policy_revision)")).mappings()
        }
        assert {
            "prefer_etf_buys",
            "allow_gain_sales",
            "permit_etf_harvest",
            "permit_muni_exit",
            "min_buy_order_notional_usd",
            "cash_reserve_usd",
            "estimated_spread_bps",
            "estimated_fee_per_order_usd",
            "objective_trading_cost_weight",
            "objective_turnover_weight",
        }.isdisjoint(policy_cols)
        assert connection.scalar(text("SELECT count(*) FROM policy_revision")) == 1
        assert connection.scalar(text("SELECT count(*) FROM policy_sleeve")) == 3
        assert connection.scalar(text("SELECT count(*) FROM policy_allowed_security")) == 1
        assert connection.scalar(text("SELECT count(*) FROM policy_security_override")) == 1
        assert connection.scalar(text("SELECT count(*) FROM optimizer_run")) == 2

    factory = make_session_factory(engine)
    with factory() as session:
        policy = session.get(PolicyRevision, "policy-0014")
        assert policy is not None
        assert policy.min_tlh_loss_pct == Decimal("2.5")
        assert policy.min_tlh_loss_usd == Decimal("75.00")
        assert policy.gain_budget_usd == Decimal(0)
        assert policy.max_sector_drift_pp == Decimal("5.5")

        persisted_run = session.get(OptimizerRun, "run-frozen-0014")
        assert persisted_run is not None
        rehydrated = financial_inputs_from_provenance(
            persisted_run.frozen_input_bundle,
            proposed_trade_date=persisted_run.proposed_trade_date,
        )
        assert rehydrated.policy.revision_id == "policy-0014"
        assert rehydrated.policy.settings.get("max_sector_drift_pp") == Decimal("5.5")
        assert rehydrated.policy.settings.get("allow_gain_sales") is None
        assert rehydrated.policy.settings.get("cash_reserve_usd") is None
    engine.dispose()

    app = create_app(database_url=database_url, broker=FakeBroker(), seed_demo_data=False)
    with TestClient(app, base_url="http://localhost") as client:
        for run_id, expected_source in (
            ("run-frozen-0014", "frozen_input_bundle"),
            ("run-fallback-0014", "policy_revision"),
        ):
            summary = client.get(f"/api/v1/optimizer/runs/{run_id}")
            assert summary.status_code == 200, summary.text
            assert summary.json()["frozen_display_context"]["source"] == expected_source
    app.state.engine.dispose()

    # Verify downgrade 0015 -> 0014 restores the table and columns without FK loss, then re-upgrades cleanly.
    downgrade_engine = create_database_engine(database_url)
    backend_root = _backend_root()
    config = Config(str(backend_root / "alembic.ini"))
    config.set_main_option("script_location", str(backend_root / "migrations"))
    with downgrade_engine.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, "0014_policy_metadata_cleanup_and_tlh_sector")
    with downgrade_engine.connect() as connection:
        assert connection.execute(text("PRAGMA foreign_key_check")).all() == []
        assert inspect(connection).has_table("policy_sector_band")
        restored_cols = {
            row["name"]
            for row in connection.execute(text("PRAGMA table_info(policy_revision)")).mappings()
        }
        assert {
            "prefer_etf_buys",
            "allow_gain_sales",
            "permit_etf_harvest",
            "permit_muni_exit",
            "min_buy_order_notional_usd",
            "cash_reserve_usd",
            "estimated_spread_bps",
            "estimated_fee_per_order_usd",
            "objective_trading_cost_weight",
            "objective_turnover_weight",
        } <= restored_cols
    upgrade_database(downgrade_engine)
    with downgrade_engine.connect() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == (
            "0015_drop_optimizer_policy_columns_and_sector_bands"
        )
        assert not inspect(connection).has_table("policy_sector_band")
    downgrade_engine.dispose()
