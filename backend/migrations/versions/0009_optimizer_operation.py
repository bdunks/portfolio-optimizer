"""Durable optimizer operation identity and outcome; leave saved baskets intact."""

import sqlalchemy as sa
from alembic import op

revision = "0009_optimizer_operation"
down_revision = "0008_stock_exit_policy"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "optimizer_operation",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("request", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("stage", sa.String(16)),
        sa.Column("mode", sa.String(16), nullable=False),
        sa.Column("proposed_trade_date", sa.Date(), nullable=False),
        sa.Column("source_fingerprint", sa.String(128), nullable=False),
        sa.Column("correlation_id", sa.String(36), nullable=False),
        sa.Column("result_run_id", sa.String(36)),
        sa.Column("basket_revision", sa.Integer()),
        sa.Column("outcome", sa.String(32)),
        sa.Column("reason", sa.String(64)),
        sa.Column("message", sa.Text()),
        sa.Column("details", sa.JSON()),
    )


def downgrade() -> None:
    op.drop_table("optimizer_operation")
