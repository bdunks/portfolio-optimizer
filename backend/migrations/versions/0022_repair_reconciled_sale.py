"""Repair databases stamped before 0021 included the acceptance timestamp."""

import sqlalchemy as sa
from alembic import op

revision = "0022_repair_reconciled_sale"
down_revision = "0021_reconciled_sale"
branch_labels = None
depends_on = None


def upgrade() -> None:
    connection = op.get_bind()
    columns = sa.inspect(connection).get_columns("reconciled_sale")
    if any(column["name"] == "accepted_at" for column in columns):
        return
    if connection.exec_driver_sql("SELECT 1 FROM reconciled_sale LIMIT 1").first():
        raise RuntimeError("Cannot infer acceptance times for existing reconciled sales")
    op.add_column(
        "reconciled_sale", sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=False)
    )


def downgrade() -> None:
    # Final 0021 already includes accepted_at.
    pass
