from dataclasses import dataclass, field
from datetime import datetime


@dataclass(frozen=True, slots=True)
class PublicChannel:
    telegram_id: int
    username: str
    title: str
    broadcast: bool
    megagroup: bool
    verified: bool = False
    scam: bool = False
    fake: bool = False


@dataclass(frozen=True, slots=True)
class PublicMessage:
    message_id: int
    date_utc: datetime
    text: str
    edit_date_utc: datetime | None = None
    views: int | None = None
    forwards: int | None = None
    replies_count: int | None = None
    post_author: str | None = None
    grouped_id: int | None = None
    has_media: bool = False
    media_type: str | None = None
    forward_origin_name: str | None = None
    forward_origin_channel_id: int | None = None
    entity_urls: tuple[str, ...] = field(default_factory=tuple)
    entity_mentions: tuple[str, ...] = field(default_factory=tuple)
    entity_hashtags: tuple[str, ...] = field(default_factory=tuple)
