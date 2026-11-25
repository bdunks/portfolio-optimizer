from __future__ import annotations

import os
import stat
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.migrate import upgrade_database
from app.db.models import (
    Base,
    Policy,
    PolicyAllowedSecurity,
    PolicySleeve,
    Security,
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


def test_fresh_migration_schema_matches_current_sqlalchemy_metadata(tmp_path: Path) -> None:
    migrated = create_database_engine(f"sqlite:///{tmp_path / 'fresh.sqlite3'}")
    reference = create_database_engine("sqlite:///:memory:")
    try:
        upgrade_database(migrated)
        Base.metadata.create_all(reference)

        assert _schema_sql(migrated) == _schema_sql(reference)
        with migrated.connect() as connection:
            assert (
                connection.scalar(text("SELECT version_num FROM alembic_version"))
                == "0001_initial_schema"
            )
            connection.execute(
                text(
                    "INSERT INTO policy ("
                    "id, save_token, saved_at, short_term_tax_rate, long_term_tax_rate, "
                    "st_loss_carryforward_usd, lt_loss_carryforward_usd, "
                    "ytd_realized_st_usd, ytd_realized_lt_usd, target_retained_net_loss_usd, "
                    "ordinary_income_deduction_limit_usd, carryforward_loss_discount_factor, "
                    "min_tlh_loss_pct, min_tlh_loss_usd, gain_budget_usd, "
                    "max_incremental_tax_cost_usd, st_gain_limit_usd, lt_gain_limit_usd, "
                    "max_sell_tickers_per_batch, max_sell_lots_per_batch, "
                    "max_total_orders_per_batch, max_batch_turnover_pct, max_sector_drift_pp, "
                    "objective_band_weight, objective_allocation_weight, objective_tax_weight, "
                    "objective_cleanup_weight) VALUES ("
                    ":id, :save_token, :saved_at, :short_term_tax_rate, :long_term_tax_rate, "
                    ":st_loss_carryforward_usd, :lt_loss_carryforward_usd, "
                    ":ytd_realized_st_usd, :ytd_realized_lt_usd, :target_retained_net_loss_usd, "
                    ":ordinary_income_deduction_limit_usd, :carryforward_loss_discount_factor, "
                    ":min_tlh_loss_pct, :min_tlh_loss_usd, :gain_budget_usd, "
                    ":max_incremental_tax_cost_usd, :st_gain_limit_usd, :lt_gain_limit_usd, "
                    ":max_sell_tickers_per_batch, :max_sell_lots_per_batch, "
                    ":max_total_orders_per_batch, :max_batch_turnover_pct, :max_sector_drift_pp, "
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
                    "ordinary_income_deduction_limit_usd": "3000",
                    "carryforward_loss_discount_factor": "0.5",
                    "min_tlh_loss_pct": "3",
                    "min_tlh_loss_usd": "100",
                    "gain_budget_usd": None,
                    "max_incremental_tax_cost_usd": None,
                    "st_gain_limit_usd": None,
                    "lt_gain_limit_usd": None,
                    "max_sell_tickers_per_batch": 10,
                    "max_sell_lots_per_batch": 20,
                    "max_total_orders_per_batch": 12,
                    "max_batch_turnover_pct": "5",
                    "max_sector_drift_pp": None,
                    "objective_band_weight": "1",
                    "objective_allocation_weight": "1",
                    "objective_tax_weight": "1",
                    "objective_cleanup_weight": "1",
                },
            )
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
                    PolicyAllowedSecurity(policy_id=1, sleeve_key="sleeve", ticker="AAA", priority=0),
                    PolicyAllowedSecurity(policy_id=1, sleeve_key="sleeve", ticker="BBB", priority=1),
                    # Another sleeve may use the same rank for a different ticker.
                    PolicyAllowedSecurity(policy_id=1, sleeve_key="other", ticker="CCC", priority=0),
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
                == "0001_initial_schema"
            )
    finally:
        engine.dispose()
