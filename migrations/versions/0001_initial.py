"""Initial schema with synchronized FTS5 index."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "channels",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("telegram_id", sa.BigInteger(), nullable=True),
        sa.Column("username", sa.String(32), nullable=False),
        sa.Column("title", sa.String(255), nullable=True),
        sa.Column("broadcast", sa.Boolean(), nullable=False),
        sa.Column("megagroup", sa.Boolean(), nullable=False),
        sa.Column("verified", sa.Boolean(), nullable=False),
        sa.Column("scam", sa.Boolean(), nullable=False),
        sa.Column("fake", sa.Boolean(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("categories", sa.JSON(), nullable=False),
        sa.Column("regions", sa.JSON(), nullable=False),
        sa.Column("source_type", sa.String(32), nullable=False),
        sa.Column("trust_label", sa.String(32), nullable=False),
        sa.Column("notes", sa.Text(), nullable=False),
        sa.Column("last_resolved_at", sa.DateTime(), nullable=True),
        sa.Column("last_synced_at", sa.DateTime(), nullable=True),
        sa.Column("last_message_id", sa.Integer(), nullable=True),
        sa.Column("sync_error", sa.Text(), nullable=True),
        sa.Column("sync_error_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("telegram_id"),
    )
    op.create_index("ix_channels_username", "channels", ["username"], unique=True)
    op.create_index("ix_channels_enabled", "channels", ["enabled"])

    op.create_table(
        "sync_runs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("requested_since", sa.DateTime(), nullable=False),
        sa.Column("requested_until", sa.DateTime(), nullable=True),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
        sa.Column("mode", sa.String(16), nullable=False),
        sa.Column("channels_requested", sa.Integer(), nullable=False),
        sa.Column("channels_completed", sa.Integer(), nullable=False),
        sa.Column("channels_failed", sa.Integer(), nullable=False),
        sa.Column("channels_deferred", sa.Integer(), nullable=False),
        sa.Column("messages_fetched", sa.Integer(), nullable=False),
        sa.Column("messages_inserted", sa.Integer(), nullable=False),
        sa.Column("messages_updated", sa.Integer(), nullable=False),
        sa.Column("flood_wait_seconds", sa.Integer(), nullable=False),
        sa.Column("error_summary", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_sync_runs_status", "sync_runs", ["status"])

    op.create_table(
        "channel_candidates",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("telegram_id", sa.BigInteger(), nullable=False),
        sa.Column("username", sa.String(32), nullable=False),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("broadcast", sa.Boolean(), nullable=False),
        sa.Column("megagroup", sa.Boolean(), nullable=False),
        sa.Column("verified", sa.Boolean(), nullable=False),
        sa.Column("scam", sa.Boolean(), nullable=False),
        sa.Column("fake", sa.Boolean(), nullable=False),
        sa.Column("discovery_query", sa.String(255), nullable=False),
        sa.Column("found_at", sa.DateTime(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("notes", sa.Text(), nullable=False),
    )
    op.create_index("ix_channel_candidates_username", "channel_candidates", ["username"])

    op.create_table(
        "schema_metadata",
        sa.Column("key", sa.String(64), primary_key=True),
        sa.Column("value", sa.Text(), nullable=False),
    )
    op.create_table(
        "maintenance_runs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("type", sa.String(32), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=False),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("details", sa.JSON(), nullable=False),
    )

    op.create_table(
        "messages",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "channel_id",
            sa.Integer(),
            sa.ForeignKey("channels.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("telegram_message_id", sa.Integer(), nullable=False),
        sa.Column("date_utc", sa.DateTime(), nullable=False),
        sa.Column("edit_date_utc", sa.DateTime(), nullable=True),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("normalized_text", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("permalink", sa.String(255), nullable=True),
        sa.Column("views", sa.Integer(), nullable=True),
        sa.Column("forwards", sa.Integer(), nullable=True),
        sa.Column("replies_count", sa.Integer(), nullable=True),
        sa.Column("post_author", sa.String(255), nullable=True),
        sa.Column("grouped_id", sa.BigInteger(), nullable=True),
        sa.Column("has_media", sa.Boolean(), nullable=False),
        sa.Column("media_type", sa.String(32), nullable=True),
        sa.Column("forward_origin_name", sa.String(255), nullable=True),
        sa.Column("forward_origin_channel_id", sa.BigInteger(), nullable=True),
        sa.Column("urls", sa.JSON(), nullable=False),
        sa.Column("mentions", sa.JSON(), nullable=False),
        sa.Column("hashtags", sa.JSON(), nullable=False),
        sa.Column("discovered_at", sa.DateTime(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint(
            "channel_id", "telegram_message_id", name="uq_message_channel_telegram"
        ),
    )
    op.create_index("ix_messages_channel_id", "messages", ["channel_id"])
    op.create_index("ix_messages_date_utc", "messages", ["date_utc"])
    op.create_index("ix_messages_date", "messages", ["date_utc", "id"])
    op.create_index("ix_messages_content_hash", "messages", ["content_hash"])

    op.create_table(
        "channel_sync_results",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "sync_run_id",
            sa.String(36),
            sa.ForeignKey("sync_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("channel_id", sa.Integer(), sa.ForeignKey("channels.id"), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("messages_fetched", sa.Integer(), nullable=False),
        sa.Column("messages_inserted", sa.Integer(), nullable=False),
        sa.Column("messages_updated", sa.Integer(), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=False),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
        sa.Column("error_type", sa.String(64), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("flood_wait_seconds", sa.Integer(), nullable=False),
        sa.Column("truncated", sa.Boolean(), nullable=False),
        sa.UniqueConstraint("sync_run_id", "channel_id"),
    )
    op.create_index("ix_channel_sync_results_sync_run_id", "channel_sync_results", ["sync_run_id"])
    op.create_index("ix_channel_sync_results_channel_id", "channel_sync_results", ["channel_id"])

    op.execute(
        "CREATE VIRTUAL TABLE messages_fts USING fts5("
        "normalized_text, content='messages', content_rowid='id', tokenize='unicode61')"
    )
    op.execute(
        "CREATE TRIGGER messages_ai AFTER INSERT ON messages BEGIN "
        "INSERT INTO messages_fts(rowid, normalized_text) VALUES (new.id, new.normalized_text); END"
    )
    op.execute(
        "CREATE TRIGGER messages_ad AFTER DELETE ON messages BEGIN "
        "INSERT INTO messages_fts(messages_fts, rowid, normalized_text) "
        "VALUES ('delete', old.id, old.normalized_text); END"
    )
    op.execute(
        "CREATE TRIGGER messages_au AFTER UPDATE OF normalized_text ON messages BEGIN "
        "INSERT INTO messages_fts(messages_fts, rowid, normalized_text) "
        "VALUES ('delete', old.id, old.normalized_text); "
        "INSERT INTO messages_fts(rowid, normalized_text) VALUES (new.id, new.normalized_text); END"
    )
    op.execute("INSERT INTO schema_metadata(key, value) VALUES ('schema_version', '0001')")


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS messages_au")
    op.execute("DROP TRIGGER IF EXISTS messages_ad")
    op.execute("DROP TRIGGER IF EXISTS messages_ai")
    op.execute("DROP TABLE IF EXISTS messages_fts")
    op.drop_table("channel_sync_results")
    op.drop_table("messages")
    op.drop_table("maintenance_runs")
    op.drop_table("schema_metadata")
    op.drop_table("channel_candidates")
    op.drop_table("sync_runs")
    op.drop_table("channels")
