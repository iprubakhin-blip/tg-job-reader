import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    TypeDecorator,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from tgjob.common.datetime_utils import utc_now


class UTCDateTime(TypeDecorator[datetime]):
    """Persist UTC-naive in SQLite and expose only UTC-aware values."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: object) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("Naive datetimes are not allowed")
        return value.astimezone(UTC).replace(tzinfo=None)

    def process_result_value(self, value: datetime | None, dialect: object) -> datetime | None:
        return value.replace(tzinfo=UTC) if value is not None else None


class Base(DeclarativeBase):
    pass


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now, onupdate=utc_now)


class Channel(TimestampMixin, Base):
    __tablename__ = "channels"
    id: Mapped[int] = mapped_column(primary_key=True)
    telegram_id: Mapped[int | None] = mapped_column(BigInteger, unique=True)
    username: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    title: Mapped[str | None] = mapped_column(String(255))
    broadcast: Mapped[bool] = mapped_column(Boolean, default=False)
    megagroup: Mapped[bool] = mapped_column(Boolean, default=False)
    verified: Mapped[bool] = mapped_column(Boolean, default=False)
    scam: Mapped[bool] = mapped_column(Boolean, default=False)
    fake: Mapped[bool] = mapped_column(Boolean, default=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    categories: Mapped[list[str]] = mapped_column(JSON, default=list)
    regions: Mapped[list[str]] = mapped_column(JSON, default=list)
    source_type: Mapped[str] = mapped_column(String(32), default="other")
    trust_label: Mapped[str] = mapped_column(String(32), default="unknown")
    notes: Mapped[str] = mapped_column(Text, default="")
    last_resolved_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    # Fully processed forward coverage interval [coverage_start_at, last_synced_at].
    last_synced_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    coverage_start_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    # Resumable newest-first history cursor: window [backfill_since_at, backfill_until_at]
    # is processed for message ids >= backfill_cursor_message_id; older ids remain pending.
    backfill_since_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    backfill_until_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    backfill_cursor_message_id: Mapped[int | None] = mapped_column(Integer)
    last_message_id: Mapped[int | None] = mapped_column(Integer)
    sync_error: Mapped[str | None] = mapped_column(Text)
    sync_error_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    messages: Mapped[list["Message"]] = relationship(
        back_populates="channel", cascade="all, delete-orphan"
    )


class Message(TimestampMixin, Base):
    __tablename__ = "messages"
    __table_args__ = (
        UniqueConstraint("channel_id", "telegram_message_id", name="uq_message_channel_telegram"),
        Index("ix_messages_date", "date_utc", "id"),
        Index("ix_messages_content_hash", "content_hash"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    channel_id: Mapped[int] = mapped_column(
        ForeignKey("channels.id", ondelete="CASCADE"), index=True
    )
    telegram_message_id: Mapped[int] = mapped_column(Integer)
    date_utc: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)
    edit_date_utc: Mapped[datetime | None] = mapped_column(UTCDateTime())
    text: Mapped[str] = mapped_column(Text, default="")
    normalized_text: Mapped[str] = mapped_column(Text, default="")
    content_hash: Mapped[str] = mapped_column(String(64))
    permalink: Mapped[str | None] = mapped_column(String(255))
    views: Mapped[int | None] = mapped_column(Integer)
    forwards: Mapped[int | None] = mapped_column(Integer)
    replies_count: Mapped[int | None] = mapped_column(Integer)
    post_author: Mapped[str | None] = mapped_column(String(255))
    grouped_id: Mapped[int | None] = mapped_column(BigInteger)
    has_media: Mapped[bool] = mapped_column(Boolean, default=False)
    media_type: Mapped[str | None] = mapped_column(String(32))
    forward_origin_name: Mapped[str | None] = mapped_column(String(255))
    forward_origin_channel_id: Mapped[int | None] = mapped_column(BigInteger)
    urls: Mapped[list[str]] = mapped_column(JSON, default=list)
    mentions: Mapped[list[str]] = mapped_column(JSON, default=list)
    hashtags: Mapped[list[str]] = mapped_column(JSON, default=list)
    discovered_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)
    deleted_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    channel: Mapped[Channel] = relationship(back_populates="messages")


class SyncRun(Base):
    __tablename__ = "sync_runs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    status: Mapped[str] = mapped_column(String(16), default="queued", index=True)
    requested_since: Mapped[datetime] = mapped_column(UTCDateTime())
    requested_until: Mapped[datetime | None] = mapped_column(UTCDateTime())
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    mode: Mapped[str] = mapped_column(String(16))
    channels_requested: Mapped[int] = mapped_column(Integer, default=0)
    channels_completed: Mapped[int] = mapped_column(Integer, default=0)
    channels_failed: Mapped[int] = mapped_column(Integer, default=0)
    channels_deferred: Mapped[int] = mapped_column(Integer, default=0)
    messages_fetched: Mapped[int] = mapped_column(Integer, default=0)
    messages_inserted: Mapped[int] = mapped_column(Integer, default=0)
    messages_updated: Mapped[int] = mapped_column(Integer, default=0)
    flood_wait_seconds: Mapped[int] = mapped_column(Integer, default=0)
    error_summary: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)
    results: Mapped[list["ChannelSyncResult"]] = relationship(cascade="all, delete-orphan")


class ChannelSyncResult(Base):
    __tablename__ = "channel_sync_results"
    __table_args__ = (UniqueConstraint("sync_run_id", "channel_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    sync_run_id: Mapped[str] = mapped_column(
        ForeignKey("sync_runs.id", ondelete="CASCADE"), index=True
    )
    channel_id: Mapped[int] = mapped_column(ForeignKey("channels.id"), index=True)
    status: Mapped[str] = mapped_column(String(16))
    messages_fetched: Mapped[int] = mapped_column(Integer, default=0)
    messages_inserted: Mapped[int] = mapped_column(Integer, default=0)
    messages_updated: Mapped[int] = mapped_column(Integer, default=0)
    started_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    error_type: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(Text)
    flood_wait_seconds: Mapped[int] = mapped_column(Integer, default=0)
    truncated: Mapped[bool] = mapped_column(Boolean, default=False)


class ChannelCandidate(Base):
    __tablename__ = "channel_candidates"
    id: Mapped[int] = mapped_column(primary_key=True)
    telegram_id: Mapped[int] = mapped_column(BigInteger)
    username: Mapped[str] = mapped_column(String(32), index=True)
    title: Mapped[str] = mapped_column(String(255))
    broadcast: Mapped[bool] = mapped_column(Boolean, default=False)
    megagroup: Mapped[bool] = mapped_column(Boolean, default=False)
    verified: Mapped[bool] = mapped_column(Boolean, default=False)
    scam: Mapped[bool] = mapped_column(Boolean, default=False)
    fake: Mapped[bool] = mapped_column(Boolean, default=False)
    discovery_query: Mapped[str] = mapped_column(String(255))
    found_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)
    status: Mapped[str] = mapped_column(String(16), default="pending")
    notes: Mapped[str] = mapped_column(Text, default="")


class SchemaMetadata(Base):
    __tablename__ = "schema_metadata"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text)


class MaintenanceRun(Base):
    __tablename__ = "maintenance_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    type: Mapped[str] = mapped_column(String(32))
    started_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    status: Mapped[str] = mapped_column(String(16))
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
