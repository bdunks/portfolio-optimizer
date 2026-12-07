"""Use remaining lot shares for planning; drop availability and reservation columns."""

from __future__ import annotations

from decimal import Decimal

import sqlalchemy as sa
from alembic import op

revision = "0004_remaining_lot_quantity"
down_revision = "0003_remove_group_annotations"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("current_tax_lot", recreate="always") as batch_op:
        batch_op.drop_constraint("ck_lot_available_nonnegative", type_="check")
        batch_op.drop_column("available_shares")
        batch_op.drop_column("reserved_shares")

    connection = op.get_bind()
    lots = connection.execute(sa.text("SELECT id, shares FROM current_tax_lot")).all()
    for lot_id, raw_shares in lots:
        shares = Decimal(str(raw_shares))
        connection.execute(
            sa.text(
                "UPDATE current_tax_lot SET fractional_cleanup_unsupported = :fractional "
                "WHERE id = :lot_id"
            ),
            {"fractional": shares != shares.to_integral_value(), "lot_id": lot_id},
        )


def downgrade() -> None:
    """This removal is irreversible because the dropped values cannot be reconstructed."""
    raise NotImplementedError(
        "Restore from a backup instead of downgrading availability/reservation semantics."
    )
