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
    PolicyAllowedSecurity,
    PolicyRevision,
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
            expression_index = connection.scalar(
                text(
                    "SELECT sql FROM sqlite_master WHERE type = 'index' "
                    "AND name = 'uq_allowed_security_sleeve_ticker'"
                )
            )
            assert expression_index is not None
            assert "coalesce(sub_sleeve_key, '')" in expression_index
    finally:
        migrated.dispose()
        reference.dispose()


def test_allowed_security_expression_index_enforces_null_and_empty_sub_sleeves(
    tmp_path: Path,
) -> None:
    engine = create_database_engine(f"sqlite:///{tmp_path / 'allowed-security.sqlite3'}")
    try:
        upgrade_database(engine)
        with Session(engine) as session, session.begin():
            session.add(Security(ticker="AAA", asset_type="EQUITY"))
            session.add(
                PolicyRevision(
                    id="revision",
                    revision_number=1,
                    created_at=datetime(2026, 1, 1, tzinfo=UTC),
                )
            )
            session.add(
                PolicySleeve(
                    policy_revision_id="revision",
                    sleeve_key="sleeve",
                    display_name="Sleeve",
                    sort_order=0,
                    target_pct="1",
                    drift_band_pp="0",
                )
            )
            session.flush()

            session.add(
                PolicyAllowedSecurity(
                    policy_revision_id="revision",
                    sleeve_key="sleeve",
                    sub_sleeve_key=None,
                    ticker="AAA",
                )
            )
            session.flush()

            for duplicate in (None, ""):
                with pytest.raises(IntegrityError) as error, session.begin_nested():
                    session.add(
                        PolicyAllowedSecurity(
                            policy_revision_id="revision",
                            sleeve_key="sleeve",
                            sub_sleeve_key=duplicate,
                            ticker="AAA",
                        )
                    )
                assert "uq_allowed_security_sleeve_ticker" in str(error.value.orig)

            session.add(
                PolicyAllowedSecurity(
                    policy_revision_id="revision",
                    sleeve_key="sleeve",
                    sub_sleeve_key="distinct",
                    ticker="AAA",
                )
            )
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
