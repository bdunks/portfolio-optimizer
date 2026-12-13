"""Remove obsolete recommendation annotations from previously initialized databases."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0003_remove_group_annotations"
down_revision = "0002_unclassified_asset_type"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Fresh databases already omit these columns (d-0030); repair older installs (d-0050).
    table = "recommendation_group"
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns(table)}
    for name in ("note", "rejected", "rejection_reason"):
        if name in columns:
            op.drop_column(table, name)


def downgrade() -> None:
    """Leave the schema as defined by the current baseline, without annotations."""
