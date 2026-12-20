"""Keep provider listing evidence with the current exposure publication."""

import sqlalchemy as sa
from alembic import op

revision = "0007_exposure_listing"
down_revision = "0006_market_quote_refresh"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "exposure_listing",
        sa.Column(
            "fund_ticker",
            sa.String(32),
            sa.ForeignKey("exposure_cache_state.ticker", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("ordinal", sa.Integer(), primary_key=True),
        sa.Column("ticker", sa.Text()),
        sa.Column("name", sa.Text()),
        sa.Column("asset_class", sa.Text(), nullable=False),
        sa.Column("weight", sa.Text()),
        sa.Column("country", sa.Text()),
        sa.Column("exchange", sa.Text()),
        sa.Column("cusip", sa.Text()),
        sa.Column("sedol", sa.Text()),
        sa.Column("sector", sa.Text()),
        sa.Column("industry", sa.Text()),
    )


def downgrade() -> None:
    op.drop_table("exposure_listing")
