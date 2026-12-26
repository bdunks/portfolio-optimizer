"""Retain exact independently verified SELL lot contributions."""

import sqlalchemy as sa
from alembic import op

revision = "0014_order_budget"
down_revision = "0013_order_intent"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "order_lot_contribution",
        sa.Column(
            "client_order_id",
            sa.String(20),
            sa.ForeignKey("order_intent.client_order_id"),
            primary_key=True,
        ),
        sa.Column("lot_id", sa.Text, primary_key=True),
        sa.Column("shares", sa.Text, nullable=False),
        sa.Column("trade_date", sa.Date, nullable=False),
        sa.Column("holding_start", sa.Date, nullable=False),
        sa.Column("gross_proceeds_usd", sa.Text, nullable=False),
        sa.Column("adjusted_basis_usd", sa.Text, nullable=False),
        sa.Column("fees_usd", sa.Text, nullable=False),
        sa.ForeignKeyConstraint(
            ["client_order_id", "lot_id"],
            ["order_ticket_lot.client_order_id", "order_ticket_lot.lot_id"],
        ),
    )


def downgrade() -> None:
    op.drop_table("order_lot_contribution")
