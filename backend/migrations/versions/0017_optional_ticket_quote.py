"""An exact saved order can have a position mark but no quote timestamp."""

from alembic import op

revision = "0017_optional_ticket_quote"
down_revision = "0016_sync_scope"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("order_ticket") as batch:
        batch.alter_column("quote_as_of", nullable=True)


def downgrade() -> None:
    with op.batch_alter_table("order_ticket") as batch:
        batch.alter_column("quote_as_of", nullable=False)
