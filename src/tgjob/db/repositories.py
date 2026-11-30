from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from tgjob.common.datetime_utils import utc_now
from tgjob.db.models import Channel, Message
from tgjob.telegram.entities import PublicMessage
from tgjob.telegram.normalizer import normalize_message


@dataclass(slots=True)
class UpsertOutcome:
    inserted: int = 0
    updated: int = 0


async def upsert_message(
    session: AsyncSession,
    channel: Channel,
    incoming: PublicMessage,
) -> UpsertOutcome:
    normalized = normalize_message(incoming)
    existing = await session.scalar(
        select(Message).where(
            Message.channel_id == channel.id,
            Message.telegram_message_id == incoming.message_id,
        )
    )
    values = {
        "date_utc": incoming.date_utc,
        "edit_date_utc": incoming.edit_date_utc,
        "text": normalized.text,
        "normalized_text": normalized.normalized_text,
        "content_hash": normalized.content_hash,
        "permalink": f"https://t.me/{channel.username}/{incoming.message_id}",
        "views": incoming.views,
        "forwards": incoming.forwards,
        "replies_count": incoming.replies_count,
        "post_author": incoming.post_author,
        "grouped_id": incoming.grouped_id,
        "has_media": incoming.has_media,
        "media_type": incoming.media_type,
        "forward_origin_name": incoming.forward_origin_name,
        "forward_origin_channel_id": incoming.forward_origin_channel_id,
        "urls": normalized.urls,
        "mentions": normalized.mentions,
        "hashtags": normalized.hashtags,
    }
    if existing is None:
        session.add(
            Message(
                channel_id=channel.id,
                telegram_message_id=incoming.message_id,
                **values,
            )
        )
        return UpsertOutcome(inserted=1)
    changed = any(getattr(existing, key) != value for key, value in values.items())
    if changed:
        for key, value in values.items():
            setattr(existing, key, value)
        existing.updated_at = utc_now()
        existing.deleted_at = None
        return UpsertOutcome(updated=1)
    return UpsertOutcome()
