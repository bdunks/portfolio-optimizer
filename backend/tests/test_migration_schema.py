from __future__ import annotations

import os
import stat
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.migrate import upgrade_database
from app.db.models import (
    Account,
    ActivityEvent,
    Base,
    BrokerTransaction,
    CurrentPosition,
    ExposureCacheState,
    ExposureListing,
    OptimizerOperation,
    OptimizerRun,
    Policy,
    PolicyAllowedSecurity,
    PolicySleeve,
    RecommendationGroup,
    Security,
    SecurityExposure,
    SyncState,
)
from app.db.session import create_database_engine


def _schema_sql(engine: Engine) -> dict[tuple[str, str], str]:
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT type, name, sql FROM sqlite_master "
                "WHERE type IN ('table', 'index') AND sql IS NOT NULL "
                "AND name NOT LIKE 'sqlite_%' AND name != 'alembic_version'"
            )
        )
        return {(row.type, row.name): row.sql for row in rows}


def _upgrade_to_initial_schema(engine: Engine) -> None:
    backend_root = Path(__file__).resolve().parents[1]
    config = Config(str(backend_root / "alembic.ini"))
    config.set_main_option("script_location", str(backend_root / "migrations"))
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "0001_initial_schema")


def test_optimizer_operation_upgrade_preserves_confirmed_run_and_activity(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = create_database_engine(f"sqlite:///{tmp_path / 'optimizer-operation.sqlite3'}")
    root = Path(__file__).resolve().parents[1]
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "migrations"))
    now = datetime(2026, 1, 1, tzinfo=UTC)
    try:
        monkeypatch.setenv("PORTFOLIO_DATABASE_URL", str(engine.url))
        command.upgrade(config, "0008_stock_exit_policy")
        with Session(engine) as session, session.begin():
            session.add(
                OptimizerRun(
                    id="confirmed",
                    policy_revision_id="policy",
                    source_generation=1,
                    as_of=now,
                    status="COMPLETE",
                    metrics={"basket_revision": 3},
                    frozen_input_bundle={"precision": "0.333333333333333333"},
                )
            )
            session.add(
                ActivityEvent(
                    id="saved-planning-event",
                    event_type="production_optimizer_run",
                    status="complete",
                    created_at=now,
                    correlation_id="correlation",
                    details={"run_id": "confirmed"},
                )
            )
        upgrade_database(engine)
        with Session(engine) as session:
            run = session.get(OptimizerRun, "confirmed")
            assert run is not None
            assert run.metrics == {"basket_revision": 3}
            assert run.frozen_input_bundle == {"precision": "0.333333333333333333"}
            (event,) = session.query(ActivityEvent).all()
            assert event.details == {"run_id": "confirmed"}
            assert session.query(OptimizerOperation).all() == []
    finally:
        engine.dispose()


def test_listing_upgrade_preserves_cached_publication_and_saved_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = create_database_engine(f"sqlite:///{tmp_path / 'listings.sqlite3'}")
    root = Path(__file__).resolve().parents[1]
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "migrations"))
    now = datetime(2026, 1, 1, tzinfo=UTC)
    try:
        monkeypatch.setenv("PORTFOLIO_DATABASE_URL", str(engine.url))
        command.upgrade(config, "0006_market_quote_refresh")
        with Session(engine) as session, session.begin():
            session.add(
                ExposureCacheState(
                    ticker="ITOT",
                    provider="ishares",
                    as_of_date=now.date(),
                    cached_at=now,
                    publication_revision=3,
                    last_attempt_status="success",
                )
            )
            session.add(
                OptimizerRun(
                    id="saved",
                    policy_revision_id="policy",
                    source_generation=1,
                    as_of=now,
                    status="COMPLETE",
                    frozen_input_bundle={"original": "0.333333333333333333"},
                )
            )

        upgrade_database(engine)

        with Session(engine) as session:
            state = session.get(ExposureCacheState, "ITOT")
            run = session.get(OptimizerRun, "saved")
            assert state is not None
            assert state.publication_revision == 3
            assert run is not None
            assert run.frozen_input_bundle == {"original": "0.333333333333333333"}
            assert session.get(ExposureListing, ("ITOT", 0)) is None
    finally:
        engine.dispose()


def test_upgrade_removes_legacy_recommendation_annotations(tmp_path: Path) -> None:
    engine = create_database_engine(f"sqlite:///{tmp_path / 'legacy-recommendations.sqlite3'}")
    try:
        _upgrade_to_initial_schema(engine)
        with Session(engine) as session, session.begin():
            # Re-create the shape of the baseline before recommendation annotations were removed.
            session.execute(text("ALTER TABLE recommendation_group ADD COLUMN note TEXT"))
            session.execute(
                text("ALTER TABLE recommendation_group ADD COLUMN rejected BOOLEAN NOT NULL")
            )
            session.execute(
                text("ALTER TABLE recommendation_group ADD COLUMN rejection_reason TEXT")
            )
            session.add(
                OptimizerRun(
                    id="run",
                    policy_revision_id="policy",
                    source_generation=1,
                    as_of=datetime(2026, 1, 1, tzinfo=UTC),
                    status="COMPLETE",
                )
            )
            session.flush()
            session.execute(
                text(
                    "INSERT INTO recommendation_group "
                    "(id, run_id, rank, group_type, rationale, impact, dependencies, selected, "
                    "note, rejected, rejection_reason) "
                    "VALUES ('old', 'run', 1, 'optimizer_trade', 'old group', '{}', '[]', 0, "
                    "'old note', 1, 'old reason')"
                )
            )

        upgrade_database(engine)

        with Session(engine) as session, session.begin():
            existing = session.get(RecommendationGroup, "old")
            assert existing is not None
            assert not existing.selected
            session.add(
                RecommendationGroup(
                    id="new",
                    run_id="run",
                    rank=2,
                    group_type="optimizer_trade",
                    rationale="new group",
                )
            )
        columns = _schema_sql(engine)["table", "recommendation_group"]
        assert not any(column in columns for column in ("note", "rejected", "rejection_reason"))
    finally:
        engine.dispose()


def _insert_policy_without_exit_intent(connection: Connection) -> None:
    connection.execute(
        text(
            "INSERT INTO policy ("
            "id, save_token, saved_at, short_term_tax_rate, long_term_tax_rate, "
            "st_loss_carryforward_usd, lt_loss_carryforward_usd, "
            "ytd_realized_st_usd, ytd_realized_lt_usd, target_retained_net_loss_usd, "
            "min_tlh_loss_pct, min_tlh_loss_usd, gain_budget_usd, "
            "max_sell_tickers_per_batch, max_sell_lots_per_batch, "
            "max_incremental_tax_cost_usd, max_total_orders_per_batch, "
            "objective_band_weight, objective_allocation_weight, objective_tax_weight, "
            "objective_cleanup_weight) VALUES ("
            ":id, :save_token, :saved_at, :short_term_tax_rate, :long_term_tax_rate, "
            ":st_loss_carryforward_usd, :lt_loss_carryforward_usd, "
            ":ytd_realized_st_usd, :ytd_realized_lt_usd, :target_retained_net_loss_usd, "
            ":min_tlh_loss_pct, :min_tlh_loss_usd, :gain_budget_usd, "
            ":max_sell_tickers_per_batch, :max_sell_lots_per_batch, "
            ":max_incremental_tax_cost_usd, :max_total_orders_per_batch, "
            ":objective_band_weight, :objective_allocation_weight, :objective_tax_weight, "
            ":objective_cleanup_weight)"
        ),
        {
            "id": 1,
            "save_token": "server-default-test",
            "saved_at": "2026-01-01 00:00:00",
            "short_term_tax_rate": None,
            "long_term_tax_rate": None,
            "st_loss_carryforward_usd": "0",
            "lt_loss_carryforward_usd": "0",
            "ytd_realized_st_usd": "0",
            "ytd_realized_lt_usd": "0",
            "target_retained_net_loss_usd": "3000",
            "min_tlh_loss_pct": "3",
            "min_tlh_loss_usd": "100",
            "gain_budget_usd": None,
            "max_incremental_tax_cost_usd": None,
            "max_sell_tickers_per_batch": 10,
            "max_sell_lots_per_batch": 20,
            "max_total_orders_per_batch": 12,
            "objective_band_weight": "1",
            "objective_allocation_weight": "1",
            "objective_tax_weight": "1",
            "objective_cleanup_weight": "1",
        },
    )


def test_fresh_migration_schema_matches_current_sqlalchemy_metadata(tmp_path: Path) -> None:
    migrated = create_database_engine(f"sqlite:///{tmp_path / 'fresh.sqlite3'}")
    reference = create_database_engine("sqlite:///:memory:")
    try:
        upgrade_database(migrated)
        Base.metadata.create_all(reference)

        migrated_schema = _schema_sql(migrated)
        reference_schema = _schema_sql(reference)
        migrated_schema.pop(("table", "current_tax_lot"))
        reference_schema.pop(("table", "current_tax_lot"))
        # SQLite appends nullable columns with different whitespace in sqlite_master.
        for table in ("sync_state", "current_quote", "policy"):
            key = ("table", table)
            assert migrated_schema.pop(key).split() == reference_schema.pop(key).split()
        assert migrated_schema == reference_schema
        with migrated.connect() as connection:
            assert (
                connection.scalar(text("SELECT version_num FROM alembic_version"))
                == "0009_optimizer_operation"
            )
            lot_columns = {
                str(row[1])
                for row in connection.exec_driver_sql("PRAGMA table_info(current_tax_lot)")
            }
            assert lot_columns == set(Base.metadata.tables["current_tax_lot"].columns.keys())
            lot_schema = connection.scalar(
                text(
                    "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'current_tax_lot'"
                )
            )
            assert isinstance(lot_schema, str)
            assert "ck_lot_shares_positive" in lot_schema
            _insert_policy_without_exit_intent(connection)
            persisted_target = connection.scalar(
                text("SELECT us_etf_target_pct FROM policy WHERE id = 1")
            )
            assert isinstance(persisted_target, str)
            assert persisted_target == "100"
            expression_index = connection.scalar(
                text(
                    "SELECT sql FROM sqlite_master WHERE type = 'index' "
                    "AND name = 'uq_allowed_security_sleeve_ticker'"
                )
            )
            assert expression_index is not None
            assert "policy_id, sleeve_key, ticker" in expression_index
    finally:
        migrated.dispose()
        reference.dispose()


def test_unclassified_asset_type_migration_preserves_security_dependents(tmp_path: Path) -> None:
    engine = create_database_engine(f"sqlite:///{tmp_path / 'unclassified-migration.sqlite3'}")
    timestamp = datetime(2026, 1, 1, tzinfo=UTC)
    try:
        _upgrade_to_initial_schema(engine)
        with Session(engine) as session, session.begin():
            account = Account(
                id=1,
                broker_account_id_key="synthetic-account-key",
                display_name="Synthetic account",
                account_type="INDIVIDUAL",
                cash_usd=Decimal("5.00"),
                settled_buying_power_usd=Decimal("5.00"),
                source="ETRADE",
                as_of=timestamp,
            )
            security = Security(
                ticker="SYN",
                cusip="123456789",
                isin="US1234567890",
                asset_type="ETF",
            )
            _insert_policy_without_exit_intent(session.connection())
            session.add_all(
                [
                    account,
                    security,
                    PolicySleeve(
                        policy_id=1,
                        sleeve_key="us",
                        display_name="US",
                        sort_order=0,
                        target_pct=Decimal(100),
                        drift_band_pp=Decimal(0),
                        is_direct_index_container=True,
                    ),
                ]
            )
            session.flush()
            assert security.id is not None
            session.add_all(
                [
                    CurrentPosition(
                        account_id=1,
                        security_id=security.id,
                        shares=Decimal(2),
                        market_value_usd=Decimal("25.50"),
                        sync_generation=1,
                        as_of=timestamp,
                        broker_position_id="synthetic-position-id",
                        broker_product_id='{"symbol":"SYN"}',
                    ),
                    BrokerTransaction(
                        broker_transaction_key="synthetic-transaction-id",
                        account_id=1,
                        security_id=security.id,
                        transaction_kind="BUY",
                        transaction_time=timestamp,
                        trade_date=timestamp.date(),
                        shares=Decimal(2),
                        amount_usd=Decimal("20.50"),
                        is_acquisition=True,
                        source="ETRADE",
                    ),
                    SecurityExposure(
                        security_id=security.id,
                        dimension="sector",
                        exposure_key="synthetic-sector",
                        weight=Decimal(1),
                        provider="manual_csv",
                        as_of_date=timestamp.date(),
                    ),
                    PolicyAllowedSecurity(
                        policy_id=1,
                        sleeve_key="us",
                        ticker="SYN",
                        priority=0,
                    ),
                ]
            )
            session.execute(
                text(
                    "INSERT INTO current_quote (security_id, bid_usd, ask_usd, last_usd, source, "
                    "as_of, quality, sync_generation) VALUES "
                    "(:security_id, '12', '13', '12.5', 'ETRADE', :as_of, 'good', 1)"
                ),
                {"security_id": security.id, "as_of": timestamp},
            )
            session.execute(
                text(
                    "INSERT INTO current_tax_lot (account_id, broker_lot_id, security_id, acquired_date, "
                    "shares, available_shares, adjusted_unit_basis_usd, source, as_of, quality_flags, "
                    "fractional_cleanup_unsupported, sync_generation) VALUES "
                    "(1, 'synthetic-lot-id', :security_id, '2026-01-01', '2', '2', '10.25', "
                    "'ETRADE', :as_of, '[]', 0, 1)"
                ),
                {"security_id": security.id, "as_of": timestamp},
            )

        upgrade_database(engine)
        with engine.connect() as connection:
            assert connection.execute(
                text("SELECT us_etf_target_pct, stock_exit FROM policy")
            ).one() == ("100", "hold")
            for table in (
                "current_position",
                "current_tax_lot",
                "current_quote",
                "broker_transaction",
                "security_exposure",
                "policy_allowed_security",
            ):
                assert connection.scalar(text(f"SELECT count(*) FROM {table}")) == 1
            assert (
                connection.scalar(text("SELECT asset_type FROM security WHERE ticker = 'SYN'"))
                == "ETF"
            )
            assert connection.execute(
                text("SELECT broker_position_id, broker_product_id FROM current_position")
            ).one() == ("synthetic-position-id", '{"symbol":"SYN"}')
            assert connection.execute(
                text("SELECT broker_lot_id, adjusted_unit_basis_usd FROM current_tax_lot")
            ).one() == ("synthetic-lot-id", "10.25")
            assert connection.execute(
                text("SELECT last_usd, sync_generation, quote_status FROM current_quote")
            ).one() == ("12.5", 1, None)
            assert connection.execute(text("PRAGMA foreign_key_check")).all() == []

        with Session(engine) as session, session.begin():
            session.add(Security(ticker="UNCLASSIFIED", asset_type="UNCLASSIFIED"))
    finally:
        engine.dispose()


def test_sync_attempt_migration_preserves_current_status_and_audit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database_url = f"sqlite:///{tmp_path / 'sync-attempt.sqlite3'}"
    engine = create_database_engine(database_url)
    monkeypatch.setenv("PORTFOLIO_DATABASE_URL", database_url)
    backend_root = Path(__file__).resolve().parents[1]
    config = Config(str(backend_root / "alembic.ini"))
    config.set_main_option("script_location", str(backend_root / "migrations"))
    attempt = datetime(2026, 1, 2, 12, 1, 0, 123456, tzinfo=UTC)
    details = {
        "code": "broker_sync_failed",
        "message": "Snapshot unavailable",
        "attempt_started_at": attempt.isoformat(),
        "status_ignored": False,
    }
    try:
        command.upgrade(config, "0004_remaining_lot_quantity")
        with engine.begin() as connection:
            connection.exec_driver_sql("""
                INSERT INTO sync_state (
                    id, current_generation, started_at, completed_at, coverage, complete,
                    last_error_code, last_error_summary
                ) VALUES (
                    1, 2, '2026-01-02 12:00:00.000000', '2026-01-02 12:00:01.000000',
                    '{}', 1, 'broker_sync_failed', 'Snapshot unavailable'
                )
                """)
        with Session(engine) as session, session.begin():
            session.add(
                ActivityEvent(
                    id="failed-sync",
                    created_at=attempt + timedelta(seconds=2),
                    event_type="sync",
                    status="failed",
                    correlation_id="failed-sync",
                    details=details,
                )
            )

        upgrade_database(engine)

        with Session(engine) as session:
            state = session.get(SyncState, 1)
            assert state is not None
            assert state.current_generation == 2
            assert state.started_at == datetime(2026, 1, 2, 12, 0, tzinfo=UTC)
            assert state.completed_at == datetime(2026, 1, 2, 12, 0, 1, tzinfo=UTC)
            assert state.last_attempted_at == attempt
            assert state.prices_updated_at is None
            assert state.last_error_code == "broker_sync_failed"
            assert state.last_error_summary == "Snapshot unavailable"
            event = session.get(ActivityEvent, "failed-sync")
            assert event is not None
            assert event.details == details
    finally:
        engine.dispose()


def test_remaining_quantity_migration_preserves_lots_and_audit_records(tmp_path: Path) -> None:
    engine = create_database_engine(f"sqlite:///{tmp_path / 'remaining-quantity.sqlite3'}")
    as_of = "2026-01-01 00:00:00"
    frozen_json = (
        '{"schema":"optimizer-run-input-v1","lots":[{"shares":"2.5",'
        '"available_shares":"1.5","reserved_shares":"1.0"}]}'
    )
    try:
        _upgrade_to_initial_schema(engine)
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO account (id, broker_account_id_key, display_name, account_type, "
                    "cash_usd, settled_buying_power_usd, source, as_of) "
                    "VALUES (1, 'synthetic-account-key', 'Synthetic', 'INDIVIDUAL', '10', '10', "
                    "'ETRADE', :as_of)"
                ),
                {"as_of": as_of},
            )
            connection.execute(
                text(
                    "INSERT INTO security (id, ticker, asset_type, is_completion_etf, tradable) "
                    "VALUES (1, 'SYN', 'EQUITY', 0, 1)"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO current_tax_lot (account_id, broker_lot_id, security_id, "
                    "acquired_date, shares, available_shares, adjusted_unit_basis_usd, source, "
                    "as_of, quality_flags, fractional_cleanup_unsupported, sync_generation, "
                    "broker_total_cost_usd, reserved_shares) VALUES "
                    "(1, 'synthetic-lot', 1, '2025-01-01', '2.5', '2', '4', 'ETRADE', "
                    ":as_of, '[]', 0, 1, '10', '0.5')"
                ),
                {"as_of": as_of},
            )
            connection.execute(
                text(
                    "INSERT INTO optimizer_run (id, policy_revision_id, source_generation, as_of, "
                    "status, batch_settings, metrics, warnings, input_fingerprint, frozen_input_bundle) "
                    "VALUES ('legacy-run', 'legacy-policy', 1, :as_of, 'COMPLETE', '{}', '{}', '[]', "
                    "'legacy-fingerprint', :frozen_json)"
                ),
                {"as_of": as_of, "frozen_json": frozen_json},
            )
            connection.execute(
                text(
                    "INSERT INTO recommendation_group (id, run_id, rank, group_type, rationale, "
                    "impact, dependencies, selected) VALUES "
                    "('legacy-group', 'legacy-run', 1, 'optimizer_trade', 'Saved audit basket', "
                    "'{}', '[]', 1)"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO recommendation_leg (id, group_id, account_id, security_id, side, "
                    "shares, estimated_unit_price_usd, net_st_realized_usd, net_lt_realized_usd, "
                    "sequence, details) VALUES ('legacy-leg', 'legacy-group', 1, 1, 'SELL', '2', "
                    "'5', '0', '0', 0, '{}')"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO recommendation_group_leg (group_id, leg_id) "
                    "VALUES ('legacy-group', 'legacy-leg')"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO recommendation_selected_lot (leg_id, broker_lot_id, shares, "
                    "acquired_date, adjusted_basis_usd, st_lt_term, realized_pl_usd, selected) "
                    "VALUES ('legacy-leg', 'synthetic-lot', '2', '2025-01-01', '8', 'LT', '2', 1)"
                )
            )

        upgrade_database(engine)

        with engine.connect() as connection:
            assert connection.execute(
                text(
                    "SELECT broker_lot_id, shares, adjusted_unit_basis_usd, broker_total_cost_usd, "
                    "fractional_cleanup_unsupported FROM current_tax_lot"
                )
            ).one() == ("synthetic-lot", "2.5", "4", "10", 1)
            assert connection.execute(
                text(
                    "SELECT input_fingerprint, frozen_input_bundle FROM optimizer_run WHERE id = 'legacy-run'"
                )
            ).one() == ("legacy-fingerprint", frozen_json)
            assert connection.execute(
                text("SELECT id, selected FROM recommendation_group WHERE id = 'legacy-group'")
            ).one() == ("legacy-group", 1)
            assert connection.execute(
                text("SELECT broker_lot_id, shares, selected FROM recommendation_selected_lot")
            ).one() == ("synthetic-lot", "2", 1)
    finally:
        engine.dispose()


def test_allowed_security_constraints_match_migration_and_metadata(tmp_path: Path) -> None:
    engine = create_database_engine(f"sqlite:///{tmp_path / 'allowed-security.sqlite3'}")
    try:
        upgrade_database(engine)
        with Session(engine) as session, session.begin():
            session.add_all(
                Security(ticker=ticker, asset_type="ETF") for ticker in ("AAA", "BBB", "CCC")
            )
            session.add(Policy(id=1, saved_at=datetime(2026, 1, 1, tzinfo=UTC)))
            session.add_all(
                [
                    PolicySleeve(
                        policy_id=1,
                        sleeve_key=sleeve_key,
                        display_name=sleeve_key,
                        sort_order=index,
                        target_pct="1",
                        drift_band_pp="0",
                    )
                    for index, sleeve_key in enumerate(("sleeve", "other"))
                ]
            )
            session.flush()
            session.add_all(
                [
                    PolicyAllowedSecurity(
                        policy_id=1, sleeve_key="sleeve", ticker="AAA", priority=0
                    ),
                    PolicyAllowedSecurity(
                        policy_id=1, sleeve_key="sleeve", ticker="BBB", priority=1
                    ),
                    # Another sleeve may use the same rank for a different ticker.
                    PolicyAllowedSecurity(
                        policy_id=1, sleeve_key="other", ticker="CCC", priority=0
                    ),
                ]
            )
            session.flush()

            invalid_rows = [
                ("other", "AAA", 1, "policy_allowed_security.ticker"),
                ("sleeve", "CCC", 0, "policy_allowed_security.priority"),
                ("other", "BBB", -1, "ck_allowed_security_priority"),
            ]
            for sleeve_key, ticker, priority, constraint_name in invalid_rows:
                with session.begin_nested():
                    session.add(
                        PolicyAllowedSecurity(
                            policy_id=1,
                            sleeve_key=sleeve_key,
                            ticker=ticker,
                            priority=priority,
                        )
                    )
                    with pytest.raises(IntegrityError) as error:
                        session.flush()
                assert constraint_name in str(error.value.orig)
    finally:
        engine.dispose()


def test_policy_sleeve_order_and_role_uniqueness_constraints(tmp_path: Path) -> None:
    engine = create_database_engine(f"sqlite:///{tmp_path / 'policy-sleeve-constraints.sqlite3'}")
    try:
        upgrade_database(engine)
        with Session(engine) as session, session.begin():
            session.add(Policy(id=1, saved_at=datetime(2026, 1, 1, tzinfo=UTC)))
            session.add_all(
                [
                    PolicySleeve(
                        policy_id=1,
                        sleeve_key="us",
                        display_name="US",
                        sort_order=0,
                        target_pct="90",
                        drift_band_pp="5",
                        is_direct_index_container=True,
                    ),
                    PolicySleeve(
                        policy_id=1,
                        sleeve_key="cash",
                        display_name="Cash",
                        sort_order=1,
                        target_pct="10",
                        drift_band_pp="5",
                        is_cash_sleeve=True,
                    ),
                ]
            )
            session.flush()

            duplicates = (
                PolicySleeve(
                    policy_id=1,
                    sleeve_key="duplicate-order",
                    display_name="Duplicate order",
                    sort_order=0,
                    target_pct="0",
                    drift_band_pp="0",
                ),
                PolicySleeve(
                    policy_id=1,
                    sleeve_key="duplicate-us",
                    display_name="Duplicate US",
                    sort_order=2,
                    target_pct="0",
                    drift_band_pp="0",
                    is_direct_index_container=True,
                ),
                PolicySleeve(
                    policy_id=1,
                    sleeve_key="duplicate-cash",
                    display_name="Duplicate cash",
                    sort_order=3,
                    target_pct="0",
                    drift_band_pp="0",
                    is_cash_sleeve=True,
                ),
            )
            for duplicate in duplicates:
                with session.begin_nested():
                    session.add(duplicate)
                    with pytest.raises(IntegrityError):
                        session.flush()
    finally:
        engine.dispose()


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
            assert connection.scalar(text("PRAGMA journal_mode")).lower() == "wal"
            assert connection.scalar(text("PRAGMA busy_timeout")) == 5000
            assert (
                connection.scalar(text("SELECT version_num FROM alembic_version"))
                == "0009_optimizer_operation"
            )
    finally:
        engine.dispose()
