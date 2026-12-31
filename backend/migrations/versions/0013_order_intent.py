"""Retain reviewed tickets and dispatch commitments independently of Activity."""

import sqlalchemy as sa
from alembic import op

revision = "0013_order_intent"
down_revision = "0012_sync_operation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "order_ticket",
        sa.Column("client_order_id", sa.String(20), primary_key=True),
        sa.Column(
            "account_key",
            sa.String(128),
            sa.ForeignKey("account.broker_account_id_key"),
            nullable=False,
        ),
        sa.Column("transition_id", sa.String(36), nullable=False),
        sa.Column("transition_revision", sa.Integer, nullable=False),
        sa.Column("run_id", sa.String(36), nullable=False),
        sa.Column("basket_revision", sa.Integer, nullable=False),
        sa.Column("leg_id", sa.String(128), nullable=False),
        sa.Column("session_id", sa.Text, nullable=False),
        sa.Column("side", sa.String(4), nullable=False),
        sa.Column("ticker", sa.Text, nullable=False),
        sa.Column("shares", sa.Text(), nullable=False),
        sa.Column("estimated_unit_price_usd", sa.Text(), nullable=False),
        sa.Column("estimated_notional_usd", sa.Text(), nullable=False),
        sa.Column("estimated_gain_usd", sa.Text()),
        sa.Column("quote_as_of", sa.DateTime(timezone=True), nullable=False),
        sa.Column("quote_status", sa.Text),
        sa.Column("proposed_trade_date", sa.Date, nullable=False),
        sa.Column("cash_usd", sa.Text(), nullable=False),
        sa.Column("settled_buying_power_usd", sa.Text(), nullable=False),
        sa.Column("review_digest", sa.String(64), nullable=False),
        sa.CheckConstraint("side IN ('BUY', 'SELL')", name="ck_order_ticket_side"),
        sa.Index("ix_order_ticket_plan", "run_id", "basket_revision", "leg_id"),
    )
    op.create_table(
        "order_ticket_lot",
        sa.Column(
            "client_order_id",
            sa.String(20),
            sa.ForeignKey("order_ticket.client_order_id"),
            primary_key=True,
        ),
        sa.Column("lot_id", sa.Text, primary_key=True),
        sa.Column("shares", sa.Text(), nullable=False),
        sa.Column("planned_term", sa.String(2)),
        sa.Column("planned_positive_usd", sa.Text()),
    )
    op.create_table(
        "order_preview",
        sa.Column(
            "client_order_id",
            sa.String(20),
            sa.ForeignKey("order_ticket.client_order_id"),
            primary_key=True,
        ),
        sa.Column("preview_id", sa.Text, nullable=False, unique=True),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.Column("evidence", sa.JSON, nullable=False),
        sa.Column("binding", sa.String(64), nullable=False),
    )
    op.create_table(
        "order_intent",
        sa.Column(
            "client_order_id",
            sa.String(20),
            sa.ForeignKey("order_preview.client_order_id"),
            primary_key=True,
        ),
        sa.Column("request_id", sa.String(36), nullable=False, unique=True),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("buy_debit_usd", sa.Text()),
        sa.Column("gross_gain_hold_usd", sa.Text, nullable=False),
        sa.Column("positive_st_hold_usd", sa.Text, nullable=False),
        sa.Column("positive_lt_hold_usd", sa.Text, nullable=False),
        sa.Column("tax_hold_usd", sa.Text, nullable=False),
        sa.Column("broker_order_id", sa.Text, unique=True),
        sa.Column("receipt_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "(broker_order_id IS NULL) = (receipt_at IS NULL)", name="ck_intent_receipt"
        ),
    )
    op.create_table(
        "order_observation",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column(
            "client_order_id",
            sa.String(20),
            sa.ForeignKey("order_intent.client_order_id"),
            nullable=False,
        ),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("order_type", sa.Text, nullable=False),
        sa.Column("messages", sa.JSON, nullable=False),
        sa.Column("details", sa.JSON, nullable=False),
    )
    op.create_table(
        "order_fill_observation",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column(
            "observation_id", sa.Integer, sa.ForeignKey("order_observation.id"), nullable=False
        ),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("executed_at", sa.DateTime(timezone=True)),
        sa.Column("shares", sa.Text(), nullable=False),
        sa.Column("price", sa.Text()),
    )


def downgrade() -> None:
    op.drop_table("order_fill_observation")
    op.drop_table("order_observation")
    op.drop_table("order_intent")
    op.drop_table("order_preview")
    op.drop_table("order_ticket_lot")
    op.drop_table("order_ticket")
