"""An ETF composition target cannot opt a policy into individual stock sales."""

import sqlalchemy as sa
from alembic import op

revision = "0008_stock_exit_policy"
down_revision = "0007_exposure_listing"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "policy", sa.Column("stock_exit", sa.String(4), nullable=False, server_default="hold")
    )


def downgrade() -> None:
    op.drop_column("policy", "stock_exit")
