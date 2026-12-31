"""Preserve E*TRADE placement errors including nonnumeric codes and messages."""

import sqlalchemy as sa
from alembic import op

revision = "0020_placement_error"
down_revision = "0019_order_rejection"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("order_intent", sa.Column("rejection", sa.JSON(none_as_null=True)))
    op.execute("""
        UPDATE order_intent SET rejection = json_object('code', rejection_code)
        WHERE rejection_code IS NOT NULL
    """)
    op.drop_column("order_intent", "rejection_code")


def downgrade() -> None:
    raise NotImplementedError("Older versions cannot represent all placement rejections safely.")
