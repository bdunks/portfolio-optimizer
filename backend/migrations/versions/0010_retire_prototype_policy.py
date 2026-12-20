"""Retire prototype controls without rewriting policy facts or saved baskets."""

import sqlalchemy as sa
from alembic import op

revision = "0010_retire_prototype_policy"
down_revision = "0009_optimizer_operation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    connection = op.get_bind()
    unexpected_history = connection.scalar(
        sa.text("""
            SELECT EXISTS (
                SELECT 1 FROM optimizer_run WHERE CASE
                    WHEN json_valid(batch_settings) AND json_valid(frozen_input_bundle)
                         AND json_valid(metrics) THEN NOT COALESCE(
                        json_extract(batch_settings, '$.mode') IN ('orders_20', 'full_portfolio')
                        AND json_extract(frozen_input_bundle, '$.schema') = 'optimizer-run-input-v1'
                        AND json_extract(frozen_input_bundle, '$.batch_settings.mode') =
                            json_extract(batch_settings, '$.mode')
                        AND json_type(metrics, '$.basket_revision') = 'integer'
                        AND json_extract(metrics, '$.basket_revision') >= 0
                        AND proposed_trade_date IS NOT NULL,
                        0
                    ) ELSE 1 END
            )
        """)
    )
    if unexpected_history:
        raise RuntimeError(
            "Unexpected prototype or invalid optimizer history. Upgrade refused; no rows were changed."
        )

    # In-place column removal preserves the policy row and its dependent sleeves and ranked ETFs.
    for column in (
        "us_etf_target_pct",
        "max_sell_tickers_per_batch",
        "max_sell_lots_per_batch",
        "max_total_orders_per_batch",
        "objective_band_weight",
        "objective_allocation_weight",
        "objective_tax_weight",
        "objective_cleanup_weight",
    ):
        op.drop_column("policy", column)


def downgrade() -> None:
    raise RuntimeError("The retired policy settings cannot be restored by downgrade.")
