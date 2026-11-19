"""Drop deprecated optimizer-only policy columns and manual policy_sector_band table.

Revision ID: 0015_drop_optimizer_policy_columns_and_sector_bands
Revises: 0014_policy_metadata_cleanup_and_tlh_sector
"""

from __future__ import annotations

import sqlite3

import sqlalchemy as sa
from alembic import op

revision = "0015_drop_optimizer_policy_columns_and_sector_bands"
down_revision = "0014_policy_metadata_cleanup_and_tlh_sector"
branch_labels = None
depends_on = None

_DROPPED_POLICY_COLUMNS = (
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
)


def _drop_column_direct(connection: sa.Connection, table: str, column: str) -> None:
    if connection.dialect.name == "sqlite":
        connection.exec_driver_sql(f'ALTER TABLE "{table}" DROP COLUMN "{column}"')
    else:
        op.drop_column(table, column)


def _downgrade_columns() -> tuple[sa.Column[object], ...]:
    return (
        sa.Column(
            "min_buy_order_notional_usd",
            sa.Text(),
            nullable=False,
            server_default=sa.text("'500.00'"),
        ),
        sa.Column("cash_reserve_usd", sa.Text(), nullable=False, server_default=sa.text("'0'")),
        sa.Column("prefer_etf_buys", sa.Boolean(), nullable=False, server_default=sa.text("1")),
        sa.Column("allow_gain_sales", sa.Boolean(), nullable=False, server_default=sa.text("0")),
        sa.Column("permit_etf_harvest", sa.Boolean(), nullable=False, server_default=sa.text("0")),
        sa.Column("permit_muni_exit", sa.Boolean(), nullable=False, server_default=sa.text("0")),
        sa.Column("objective_trading_cost_weight", sa.Text(), nullable=True),
        sa.Column("objective_turnover_weight", sa.Text(), nullable=True),
        sa.Column("estimated_spread_bps", sa.Text(), nullable=True),
        sa.Column("estimated_fee_per_order_usd", sa.Text(), nullable=True),
    )


def upgrade() -> None:
    connection = op.get_bind()
    if connection.dialect.name == "sqlite" and sqlite3.sqlite_version_info < (3, 35, 0):
        raise RuntimeError(
            "SQLite 3.35 or newer is required to safely drop deprecated policy_revision columns"
        )

    inspector = sa.inspect(connection)
    existing_tables = set(inspector.get_table_names())

    if "policy_sector_band" in existing_tables:
        if connection.dialect.name == "sqlite":
            index_exists = (
                connection.execute(
                    sa.text(
                        "SELECT 1 FROM sqlite_master WHERE type = 'index' "
                        "AND name = 'ix_policy_sector_band_revision'"
                    )
                ).first()
                is not None
            )
        else:
            index_exists = "ix_policy_sector_band_revision" in {
                idx["name"] for idx in inspector.get_indexes("policy_sector_band")
            }
        if index_exists:
            op.drop_index("ix_policy_sector_band_revision", table_name="policy_sector_band")
        op.drop_table("policy_sector_band")

    if "policy_revision" in existing_tables:
        policy_columns = {column["name"] for column in inspector.get_columns("policy_revision")}
        # Drop columns directly in place so incoming optimizer_run / policy_sleeve FKs stay intact.
        for col in _DROPPED_POLICY_COLUMNS:
            if col in policy_columns:
                _drop_column_direct(connection, "policy_revision", col)


def downgrade() -> None:
    connection = op.get_bind()
    inspector = sa.inspect(connection)
    existing_tables = set(inspector.get_table_names())

    if "policy_revision" in existing_tables:
        policy_columns = {column["name"] for column in inspector.get_columns("policy_revision")}
        for column in _downgrade_columns():
            if column.name not in policy_columns:
                op.add_column("policy_revision", column)

    if "policy_sector_band" not in existing_tables:
        op.create_table(
            "policy_sector_band",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "policy_revision_id",
                sa.String(length=36),
                sa.ForeignKey("policy_revision.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("sector_key", sa.String(length=128), nullable=False),
            sa.Column("target_weight_pct", sa.Text(), nullable=False),
            sa.Column("band_pct", sa.Text(), nullable=False),
            sa.CheckConstraint(
                "target_weight_pct NOT LIKE '-%'", name="ck_sector_band_target_nonnegative"
            ),
            sa.CheckConstraint("band_pct NOT LIKE '-%'", name="ck_sector_band_band_nonnegative"),
            sa.UniqueConstraint(
                "policy_revision_id", "sector_key", name="uq_policy_sector_band_key"
            ),
        )
        op.create_index(
            "ix_policy_sector_band_revision",
            "policy_sector_band",
            ["policy_revision_id", "sector_key"],
        )
