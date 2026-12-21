"""Track sync outcomes and the current generation's omitted holdings."""

import sqlalchemy as sa
from alembic import op

revision = "0012_sync_operation"
down_revision = "0011_managed_transition"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "sync_operation",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("correlation_id", sa.String(36), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("result", sa.JSON()),
        sa.Column("error", sa.JSON()),
    )
    op.add_column("sync_state", sa.Column("omitted_tickers", sa.JSON()))


def downgrade() -> None:
    op.drop_column("sync_state", "omitted_tickers")
    op.drop_table("sync_operation")
