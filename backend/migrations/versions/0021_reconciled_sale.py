"""Persist accepted daily realized gains by transition and symbol."""

import sqlalchemy as sa
from alembic import op

revision = "0021_reconciled_sale"
down_revision = "0020_placement_error"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "reconciled_sale",
        sa.Column("transition_id", sa.String(36), primary_key=True),
        sa.Column("ticker", sa.Text(), primary_key=True),
        sa.Column("trade_date", sa.Date(), primary_key=True),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("gross", sa.Text(), nullable=False),
        sa.Column("short", sa.Text(), nullable=False),
        sa.Column("long", sa.Text(), nullable=False),
    )


def downgrade() -> None:
    raise NotImplementedError("Removing accepted sales would lose budget evidence.")
