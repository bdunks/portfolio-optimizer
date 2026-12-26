"""Repair local databases stamped before the order reservation columns were finalized."""

import sqlalchemy as sa
from alembic import op

revision = "0015_repair_order_budget"
down_revision = "0014_order_budget"
branch_labels = None
depends_on = None


def upgrade() -> None:
    connection = op.get_bind()
    inspector = sa.inspect(connection)
    intent_columns = {column["name"] for column in inspector.get_columns("order_intent")}
    missing_holds = {"positive_st_hold_usd", "positive_lt_hold_usd"} - intent_columns
    if missing_holds and connection.exec_driver_sql("SELECT 1 FROM order_intent LIMIT 1").first():
        raise RuntimeError("Cannot repair order reservations: existing intents lack hold columns")
    for name in sorted(missing_holds):
        op.add_column("order_intent", sa.Column(name, sa.Text, nullable=False))

    lot_columns = {column["name"] for column in inspector.get_columns("order_ticket_lot")}
    if "planned_term" not in lot_columns:
        op.add_column("order_ticket_lot", sa.Column("planned_term", sa.String(2)))
    if "planned_positive_usd" not in lot_columns:
        op.add_column("order_ticket_lot", sa.Column("planned_positive_usd", sa.Text))


def downgrade() -> None:
    # The canonical 0014 schema already includes these columns.
    pass
