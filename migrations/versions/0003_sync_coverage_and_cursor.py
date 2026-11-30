"""Replace the timestamp checkpoint with a coverage interval and a message-id cursor."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("channels", sa.Column("coverage_start_at", sa.DateTime(), nullable=True))
    op.add_column("channels", sa.Column("backfill_since_at", sa.DateTime(), nullable=True))
    op.add_column("channels", sa.Column("backfill_until_at", sa.DateTime(), nullable=True))
    op.add_column("channels", sa.Column("backfill_cursor_message_id", sa.Integer(), nullable=True))
    # Every pre-0003 watermark is untrusted: the old code advanced `last_synced_at` after
    # truncated reads and historical windows too, and a timestamp checkpoint cannot be
    # converted into an id cursor. Forget them all; the next sync re-reads its requested
    # window (bounded by MAX_SYNC_DAYS, upserts are idempotent). Safe direction: re-read, never skip.
    op.execute("UPDATE channels SET last_synced_at = NULL")
    op.drop_column("channels", "history_checkpoint_at")


def downgrade() -> None:
    op.add_column("channels", sa.Column("history_checkpoint_at", sa.DateTime(), nullable=True))
    # Coverage intervals and id cursors have no timestamp-only equivalent: forget them.
    op.execute("UPDATE channels SET last_synced_at = NULL")
    op.drop_column("channels", "backfill_cursor_message_id")
    op.drop_column("channels", "backfill_until_at")
    op.drop_column("channels", "backfill_since_at")
    op.drop_column("channels", "coverage_start_at")
