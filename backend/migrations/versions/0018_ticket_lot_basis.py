"""Retain exact selected basis independently of replaceable holdings and saved runs."""

import hashlib
import json
from datetime import date
from fractions import Fraction

import sqlalchemy as sa
from alembic import op

revision = "0018_ticket_lot_basis"
down_revision = "0017_optional_ticket_quote"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("order_ticket_lot", sa.Column("acquired_date", sa.Date()))
    op.add_column("order_ticket_lot", sa.Column("adjusted_basis_usd", sa.Text()))
    db = op.get_bind()
    # Cleared or unverifiable plans leave the original reservation pending.
    rows = db.execute(
        sa.text("""
        SELECT t.client_order_id, t.ticker, t.transition_id, l.lot_id, l.shares,
               r.frozen_input_bundle, r.input_fingerprint
        FROM order_ticket t JOIN order_ticket_lot l USING (client_order_id)
        JOIN order_intent USING (client_order_id) JOIN optimizer_run r ON r.id = t.run_id
        WHERE t.side = 'SELL' AND t.basket_revision = json_extract(r.metrics, '$.basket_revision')
    """)
    )
    for row in rows:
        try:
            bundle = json.loads(row.frozen_input_bundle)
            if bundle.pop("input_fingerprint") != row.input_fingerprint:
                continue
            encoded = json.dumps(bundle, sort_keys=True, separators=(",", ":"))
            if hashlib.sha256(encoded.encode()).hexdigest() != row.input_fingerprint:
                continue
            if bundle["transition_budget"]["transition_id"] != row.transition_id:
                continue
            (lot,) = (
                item
                for item in bundle["lots"]
                if item["broker_lot_id"] == row.lot_id and item["ticker"] == row.ticker
            )
            sold, held = Fraction(row.shares), Fraction(lot["shares"])
            if not 0 < sold <= held:
                continue
            total = lot.get("broker_total_cost_usd")
            basis = sold * (
                Fraction(total) / held
                if total is not None
                else Fraction(lot["adjusted_unit_basis_usd"])
            )
            acquired = date.fromisoformat(lot["acquired_date"])
        except KeyError, TypeError, ValueError, ZeroDivisionError:
            continue
        if basis >= 0:
            db.execute(
                sa.text("""
                UPDATE order_ticket_lot SET acquired_date = :acquired, adjusted_basis_usd = :basis
                WHERE client_order_id = :client AND lot_id = :lot
            """),
                {
                    "acquired": acquired.isoformat(),
                    "basis": str(basis),
                    "client": row.client_order_id,
                    "lot": row.lot_id,
                },
            )


def downgrade() -> None:
    op.drop_column("order_ticket_lot", "adjusted_basis_usd")
    op.drop_column("order_ticket_lot", "acquired_date")
