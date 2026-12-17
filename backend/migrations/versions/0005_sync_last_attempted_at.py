"""Store the latest sync attempt independently of Activity history."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0005_sync_last_attempted_at"
down_revision = "0004_remaining_lot_quantity"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("sync_state", sa.Column("last_attempted_at", sa.DateTime(timezone=True)))
    # Keep the full UTC microseconds; SQLite's date functions only retain milliseconds.
    op.execute("""
        WITH failed_attempts AS (
            SELECT json_extract(details, '$.attempt_started_at') AS started
            FROM activity_event
            WHERE event_type = 'sync' AND status = 'failed'
                AND json_type(details, '$.status_ignored') = 'false'
        )
        UPDATE sync_state
        SET last_attempted_at = (
            SELECT max(started)
            FROM (
                SELECT sync_state.started_at AS started
                UNION ALL
                SELECT replace(substr(started, 1, length(started) - 6), 'T', ' ')
                FROM failed_attempts
                WHERE datetime(started) IS NOT NULL AND (
                    started LIKE '____-__-__T__:__:__+00:00'
                    OR started LIKE '____-__-__T__:__:__.______+00:00'
                )
            )
        )
        """)


def downgrade() -> None:
    op.drop_column("sync_state", "last_attempted_at")
