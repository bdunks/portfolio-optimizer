"""Persist a managed-account provisional transition independently of Activity."""

import sqlalchemy as sa
from alembic import op

revision = "0011_managed_transition"
down_revision = "0010_retire_prototype_policy"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "managed_transition",
        sa.Column("account_id", sa.Integer, sa.ForeignKey("account.id"), primary_key=True),
        sa.Column("transition_id", sa.String(36), nullable=False),
        sa.Column("revision", sa.Integer, nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("tax_year", sa.Integer, nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("opening", sa.JSON, nullable=False),
        sa.Column("counted", sa.JSON, nullable=False),
        sa.CheckConstraint("revision > 0", name="ck_transition_revision"),
        sa.CheckConstraint(
            "status IN ('active', 'paused', 'finished')", name="ck_transition_status"
        ),
    )


def downgrade() -> None:
    raise RuntimeError("Managed transition state cannot be discarded by downgrade.")
