"""Distinguish verified placement rejections from unresolved dispatches."""

import sqlalchemy as sa
from alembic import op

revision = "0019_order_rejection"
down_revision = "0018_ticket_lot_basis"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("order_intent", sa.Column("rejection_code", sa.Integer()))


def downgrade() -> None:
    op.drop_column("order_intent", "rejection_code")
