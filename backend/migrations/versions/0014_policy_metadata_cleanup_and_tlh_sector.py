"""Clean up dead policy metadata, make core objective weights non-null, and add TLH/sector settings.

Revision ID: 0014_policy_metadata_cleanup_and_tlh_sector
Revises: 0013_exposure_cache
"""

from __future__ import annotations

import sqlite3

import sqlalchemy as sa
from alembic import op

revision = "0014_policy_metadata_cleanup_and_tlh_sector"
down_revision = "0013_exposure_cache"
branch_labels = None
depends_on = None

_CORE_OBJECTIVE_WEIGHTS = (
    "objective_band_weight",
    "objective_allocation_weight",
    "objective_tax_weight",
    "objective_cleanup_weight",
)
_DEAD_POLICY_COLUMNS = ("ytd_source", "ytd_as_of", "budget_period")


def _drop_column_direct(connection: sa.Connection, table: str, column: str) -> None:
    if connection.dialect.name == "sqlite":
        connection.exec_driver_sql(f'ALTER TABLE "{table}" DROP COLUMN "{column}"')
    else:
        op.drop_column(table, column)


def upgrade() -> None:
    connection = op.get_bind()
    if connection.dialect.name == "sqlite" and sqlite3.sqlite_version_info < (3, 35, 0):
        raise RuntimeError(
            "SQLite 3.35 or newer is required to safely alter policy_revision columns"
        )

    inspector = sa.inspect(connection)
    existing_tables = set(inspector.get_table_names())

    if "policy_revision" in existing_tables:
        policy_columns = {
            column["name"]: column for column in inspector.get_columns("policy_revision")
        }
        if "min_tlh_loss_pct" not in policy_columns:
            op.add_column(
                "policy_revision",
                sa.Column(
                    "min_tlh_loss_pct",
                    sa.Text(),
                    nullable=False,
                    server_default=sa.text("'3.0'"),
                ),
            )
        if "min_tlh_loss_usd" not in policy_columns:
            op.add_column(
                "policy_revision",
                sa.Column(
                    "min_tlh_loss_usd",
                    sa.Text(),
                    nullable=False,
                    server_default=sa.text("'100.00'"),
                ),
            )
        if "max_sector_drift_pp" not in policy_columns:
            op.add_column(
                "policy_revision",
                sa.Column("max_sector_drift_pp", sa.Text(), nullable=True),
            )

        # Preserve incoming optimizer_run / policy_sleeve FKs by swapping columns in place
        # rather than recreating policy_revision.
        for col in _CORE_OBJECTIVE_WEIGHTS:
            if col not in policy_columns:
                op.add_column(
                    "policy_revision",
                    sa.Column(
                        col,
                        sa.Text(),
                        nullable=False,
                        server_default=sa.text("'1.0'"),
                    ),
                )
                continue
            col_info = policy_columns[col]
            if col_info.get("nullable", True) or col_info.get("default") is None:
                temp_col = f"{col}_nn"
                if temp_col not in policy_columns:
                    op.add_column(
                        "policy_revision",
                        sa.Column(
                            temp_col,
                            sa.Text(),
                            nullable=False,
                            server_default=sa.text("'1.0'"),
                        ),
                    )
                connection.execute(
                    sa.text(f'UPDATE policy_revision SET "{temp_col}" = COALESCE("{col}", \'1.0\')')
                )
                _drop_column_direct(connection, "policy_revision", col)
                if connection.dialect.name == "sqlite":
                    connection.exec_driver_sql(
                        f'ALTER TABLE "policy_revision" RENAME COLUMN "{temp_col}" TO "{col}"'
                    )
                else:
                    op.alter_column(
                        "policy_revision",
                        temp_col,
                        new_column_name=col,
                        existing_type=sa.Text(),
                        nullable=False,
                    )

        for col in _DEAD_POLICY_COLUMNS:
            if col in policy_columns:
                _drop_column_direct(connection, "policy_revision", col)

    if "policy_allowed_security" in existing_tables:
        allowed_columns = {
            column["name"] for column in inspector.get_columns("policy_allowed_security")
        }
        unique_constraints = {
            uc["name"] for uc in inspector.get_unique_constraints("policy_allowed_security")
        }

        connection.execute(
            sa.text(
                """
                DELETE FROM policy_allowed_security
                WHERE EXISTS (
                    SELECT 1
                    FROM policy_allowed_security AS keeper
                    WHERE keeper.policy_revision_id = policy_allowed_security.policy_revision_id
                      AND keeper.sleeve_key = policy_allowed_security.sleeve_key
                      AND COALESCE(keeper.sub_sleeve_key, '') = COALESCE(policy_allowed_security.sub_sleeve_key, '')
                      AND keeper.ticker = policy_allowed_security.ticker
                      AND (
                          keeper.priority < policy_allowed_security.priority
                          OR (
                              keeper.priority = policy_allowed_security.priority
                              AND keeper.id < policy_allowed_security.id
                          )
                      )
                )
                """
            )
        )

        if (
            "uq_allowed_security_set" in unique_constraints
            or "replacement_set_id" in allowed_columns
            or "exposure_suitability" in allowed_columns
        ):
            with op.batch_alter_table("policy_allowed_security", recreate="always") as batch:
                if "uq_allowed_security_set" in unique_constraints:
                    batch.drop_constraint("uq_allowed_security_set", type_="unique")
                if "replacement_set_id" in allowed_columns:
                    batch.drop_column("replacement_set_id")
                if "exposure_suitability" in allowed_columns:
                    batch.drop_column("exposure_suitability")

        if connection.dialect.name == "sqlite":
            index_exists = (
                connection.execute(
                    sa.text(
                        "SELECT 1 FROM sqlite_master WHERE type = 'index' "
                        "AND name = 'uq_allowed_security_sleeve_ticker'"
                    )
                ).first()
                is not None
            )
        else:
            index_exists = "uq_allowed_security_sleeve_ticker" in {
                idx["name"] for idx in inspector.get_indexes("policy_allowed_security")
            }

        if not index_exists:
            op.create_index(
                "uq_allowed_security_sleeve_ticker",
                "policy_allowed_security",
                [
                    "policy_revision_id",
                    "sleeve_key",
                    sa.func.coalesce(sa.column("sub_sleeve_key"), ""),
                    "ticker",
                ],
                unique=True,
            )


def downgrade() -> None:
    connection = op.get_bind()
    if connection.dialect.name == "sqlite" and sqlite3.sqlite_version_info < (3, 35, 0):
        raise RuntimeError(
            "SQLite 3.35 or newer is required to safely downgrade policy_revision columns"
        )

    inspector = sa.inspect(connection)
    existing_tables = set(inspector.get_table_names())

    if "policy_allowed_security" in existing_tables:
        allowed_columns = {
            column["name"] for column in inspector.get_columns("policy_allowed_security")
        }
        if connection.dialect.name == "sqlite":
            index_exists = (
                connection.execute(
                    sa.text(
                        "SELECT 1 FROM sqlite_master WHERE type = 'index' "
                        "AND name = 'uq_allowed_security_sleeve_ticker'"
                    )
                ).first()
                is not None
            )
        else:
            index_exists = "uq_allowed_security_sleeve_ticker" in {
                idx["name"] for idx in inspector.get_indexes("policy_allowed_security")
            }
        if index_exists:
            op.drop_index("uq_allowed_security_sleeve_ticker", table_name="policy_allowed_security")

        with op.batch_alter_table("policy_allowed_security", recreate="always") as batch:
            if "replacement_set_id" not in allowed_columns:
                batch.add_column(
                    sa.Column(
                        "replacement_set_id",
                        sa.String(length=64),
                        nullable=False,
                        server_default=sa.text("'default'"),
                    )
                )
            if "exposure_suitability" not in allowed_columns:
                batch.add_column(sa.Column("exposure_suitability", sa.String(length=200)))

        if "replacement_set_id" not in allowed_columns:
            connection.execute(
                sa.text(
                    "UPDATE policy_allowed_security "
                    "SET replacement_set_id = sleeve_key || ':' || COALESCE(sub_sleeve_key, '')"
                )
            )
        unique_constraints = {
            uc["name"]
            for uc in sa.inspect(connection).get_unique_constraints("policy_allowed_security")
        }
        if "uq_allowed_security_set" not in unique_constraints:
            with op.batch_alter_table("policy_allowed_security", recreate="always") as batch:
                batch.create_unique_constraint(
                    "uq_allowed_security_set",
                    ["policy_revision_id", "ticker", "replacement_set_id"],
                )

    if "policy_revision" in existing_tables:
        policy_columns = {
            column["name"]: column for column in inspector.get_columns("policy_revision")
        }
        if "ytd_source" not in policy_columns:
            op.add_column(
                "policy_revision", sa.Column("ytd_source", sa.String(length=80), nullable=True)
            )
        if "ytd_as_of" not in policy_columns:
            op.add_column("policy_revision", sa.Column("ytd_as_of", sa.Date(), nullable=True))
        if "budget_period" not in policy_columns:
            op.add_column(
                "policy_revision",
                sa.Column(
                    "budget_period",
                    sa.String(length=32),
                    nullable=False,
                    server_default=sa.text("'calendar_year'"),
                ),
            )

        for col in _CORE_OBJECTIVE_WEIGHTS:
            if col not in policy_columns:
                continue
            temp_col = f"{col}_nullable"
            if temp_col not in policy_columns:
                op.add_column("policy_revision", sa.Column(temp_col, sa.Text(), nullable=True))
            connection.execute(sa.text(f'UPDATE policy_revision SET "{temp_col}" = "{col}"'))
            _drop_column_direct(connection, "policy_revision", col)
            if connection.dialect.name == "sqlite":
                connection.exec_driver_sql(
                    f'ALTER TABLE "policy_revision" RENAME COLUMN "{temp_col}" TO "{col}"'
                )
            else:
                op.alter_column(
                    "policy_revision",
                    temp_col,
                    new_column_name=col,
                    existing_type=sa.Text(),
                    nullable=True,
                )

        for col in ("max_sector_drift_pp", "min_tlh_loss_usd", "min_tlh_loss_pct"):
            if col in policy_columns:
                _drop_column_direct(connection, "policy_revision", col)
