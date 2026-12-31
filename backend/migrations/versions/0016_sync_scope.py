"""Remember the requested sync action across reconnects and restarts."""

import sqlalchemy as sa
from alembic import op

revision = "0016_sync_scope"
down_revision = "0015_repair_order_budget"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "sync_operation", sa.Column("scope", sa.String(16), nullable=False, server_default="all")
    )


def downgrade() -> None:
    op.drop_column("sync_operation", "scope")
