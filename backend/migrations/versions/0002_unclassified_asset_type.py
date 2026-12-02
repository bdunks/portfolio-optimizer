"""Allow unsupported broker positions to persist as explicitly unclassified."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import context, op

revision = "0002_unclassified_asset_type"
down_revision = "0001_initial_schema"
branch_labels = None
depends_on = None


def _require_safe_rebuild_connection() -> None:
    if context.is_offline_mode():
        raise RuntimeError(
            "Offline SQL generation is unsupported for migration "
            "0002_unclassified_asset_type because it rebuilds security"
        )
    connection = op.get_bind()
    if connection.dialect.name != "sqlite":
        raise RuntimeError("Migration 0002 requires an online SQLite connection")
    foreign_keys = connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one()
    if foreign_keys != 0:
        raise RuntimeError(
            "Migration 0002 requires PRAGMA foreign_keys=OFF before the migration "
            "transaction; disable it before opening the caller-supplied transaction"
        )


def _rebuild_security(asset_type_check: str) -> None:
    _require_safe_rebuild_connection()
    op.execute("PRAGMA legacy_alter_table=ON")
    op.execute("ALTER TABLE security RENAME TO _security_unclassified_tmp")
    op.execute(
        "CREATE TABLE security (\n"
        "\tid INTEGER NOT NULL, \n\tticker VARCHAR(32) NOT NULL, \n\tcusip VARCHAR(16), \n"
        "\tisin VARCHAR(16), \n\tasset_type VARCHAR(12) NOT NULL, \n"
        "\tis_completion_etf BOOLEAN NOT NULL, \n\tvanguard_fund_id VARCHAR(40), \n"
        "\tishares_holdings_url TEXT, \n\ttradable BOOLEAN NOT NULL, \n\tPRIMARY KEY (id), \n"
        f"\tCONSTRAINT ck_security_asset_type CHECK (asset_type IN ({asset_type_check})), \n"
        "\tUNIQUE (ticker), \n\tUNIQUE (cusip), \n\tUNIQUE (isin)\n"
        ")"
    )
    op.execute(
        "INSERT INTO security "
        "(id, ticker, cusip, isin, asset_type, is_completion_etf, vanguard_fund_id, "
        "ishares_holdings_url, tradable) "
        "SELECT id, ticker, cusip, isin, asset_type, is_completion_etf, vanguard_fund_id, "
        "ishares_holdings_url, tradable FROM _security_unclassified_tmp"
    )
    op.execute("DROP TABLE _security_unclassified_tmp")
    op.execute("CREATE INDEX ix_security_ticker ON security (ticker)")
    op.execute("PRAGMA legacy_alter_table=OFF")


def upgrade() -> None:
    """Extend the security check while preserving all dependent rows."""
    _rebuild_security("'EQUITY', 'ETF', 'UNCLASSIFIED'")


def downgrade() -> None:
    """Refuse a downgrade that would make persisted unclassified positions invalid."""
    _require_safe_rebuild_connection()
    if op.get_bind().scalar(
        sa.text("SELECT 1 FROM security WHERE asset_type = 'UNCLASSIFIED' LIMIT 1")
    ):
        raise RuntimeError("Cannot downgrade while unclassified securities are persisted")
    _rebuild_security("'EQUITY', 'ETF'")
