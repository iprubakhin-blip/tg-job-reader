import asyncio
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from typing import Any

import structlog
from telethon import TelegramClient, functions, types
from telethon.errors import (
    ChannelInvalidError,
    ChannelPrivateError,
    FloodWaitError,
    RPCError,
    UsernameInvalidError,
    UsernameNotOccupiedError,
)

from tgjob.common.datetime_utils import ensure_utc
from tgjob.common.errors import AppError, AuthenticationRequired
from tgjob.settings import ReaderSettings
from tgjob.telegram.channel_ref import normalize_channel_ref
from tgjob.telegram.entities import PublicChannel, PublicMessage
from tgjob.telegram.errors import FloodWaitDeferred


class TelethonPublicReader:
    """Telethon adapter. Raw TelegramClient never leaves this class."""

    def __init__(self, settings: ReaderSettings) -> None:
        if settings.telegram_api_id is None or settings.telegram_api_hash is None:
            self._client: TelegramClient | None = None
        else:
            self._client = TelegramClient(
                str(settings.telegram_session_path),
                settings.telegram_api_id,
                settings.telegram_api_hash.get_secret_value(),
                flood_sleep_threshold=settings.telegram_flood_sleep_threshold,
                receive_updates=False,
            )
        self._authorized = False
        self._connect_failed = False
        self._requests = asyncio.Semaphore(settings.telegram_request_concurrency)

    @property
    def authorized(self) -> bool:
        return self._authorized

    @property
    def connected(self) -> bool:
        return self._client is not None and self._client.is_connected()

    async def connect(self) -> None:
        if self._client is None:
            return
        try:
            await self._client.connect()
            self._authorized = await self._client.is_user_authorized()
            self._connect_failed = False
        except (RPCError, TimeoutError, ConnectionError, OSError) as exc:
            self._authorized = False
            self._connect_failed = True
            structlog.get_logger().warning("telegram_connect_failed", error_type=type(exc).__name__)
            if self._client.is_connected():
                await self._client.disconnect()

    async def disconnect(self) -> None:
        if self._client is not None and self._client.is_connected():
            await self._client.disconnect()

    def _require_client(self) -> TelegramClient:
        if self._connect_failed:
            raise AppError("TELEGRAM_UNAVAILABLE", "Telegram is temporarily unavailable.", 503)
        if self._client is None or not self._authorized:
            raise AuthenticationRequired()
        return self._client

    async def resolve_public_channel(self, channel: str) -> PublicChannel:
        username = normalize_channel_ref(channel)
        client = self._require_client()
        async with self._requests:
            try:
                entity = await client.get_entity(username)
            except FloodWaitError as exc:
                raise FloodWaitDeferred(int(exc.seconds)) from exc
            except (
                UsernameInvalidError,
                UsernameNotOccupiedError,
                ChannelInvalidError,
                ValueError,
            ) as exc:
                raise AppError("CHANNEL_NOT_FOUND", "Public channel was not found.", 404) from exc
            except ChannelPrivateError as exc:
                raise AppError(
                    "PRIVATE_CHANNEL_NOT_ALLOWED", "Private channels are not allowed."
                ) from exc
            except (RPCError, TimeoutError, ConnectionError, OSError) as exc:
                raise AppError(
                    "CHANNEL_INACCESSIBLE", "Telegram channel is unavailable.", 503
                ) from exc
        return _public_channel(entity)

    async def fetch_public_messages(
        self,
        channel: PublicChannel,
        since: datetime,
        until: datetime | None,
        limit: int,
        before_message_id: int | None = None,
    ) -> AsyncIterator[PublicMessage]:
        client = self._require_client()
        # Telethon's `offset_date` and `offset_id` are both EXCLUSIVE. `until` is inclusive
        # everywhere else (search, fake reader), and Telegram dates have 1-second
        # resolution, so offset one second later and filter inclusively below. When
        # resuming by id the cursor alone positions the page; `until` is still enforced.
        offset_date = (
            until + timedelta(seconds=1)
            if until is not None and before_message_id is None
            else None
        )
        yielded = 0
        async with self._requests:
            try:
                entity = await client.get_entity(channel.username)
                # `limit=None` + our own count: rows dropped by the filters below must not
                # shrink the page, or the caller's "limit+1 proves more history" check lies.
                async for raw in client.iter_messages(
                    entity,
                    limit=None,
                    offset_date=offset_date,
                    offset_id=before_message_id or 0,
                ):
                    message = _public_message(raw)
                    if before_message_id is not None and message.message_id >= before_message_id:
                        continue
                    if message.date_utc < since:
                        break
                    if until is None or message.date_utc <= until:
                        yield message
                        yielded += 1
                        if yielded >= limit:
                            break
            except FloodWaitError as exc:
                raise FloodWaitDeferred(int(exc.seconds)) from exc
            except (RPCError, TimeoutError, ConnectionError, OSError, ValueError) as exc:
                raise AppError(
                    "CHANNEL_INACCESSIBLE", "Telegram channel history is unavailable.", 503
                ) from exc

    async def get_public_message(
        self, channel: PublicChannel, message_id: int
    ) -> PublicMessage | None:
        client = self._require_client()
        async with self._requests:
            try:
                entity = await client.get_entity(channel.username)
                raw = await client.get_messages(entity, ids=message_id)
            except FloodWaitError as exc:
                raise FloodWaitDeferred(int(exc.seconds)) from exc
            except (RPCError, TimeoutError, ConnectionError, OSError, ValueError) as exc:
                raise AppError(
                    "CHANNEL_INACCESSIBLE", "Telegram message is unavailable.", 503
                ) from exc
        return _public_message(raw) if raw else None

    async def search_public_channels(self, query: str, limit: int) -> list[PublicChannel]:
        client = self._require_client()
        async with self._requests:
            try:
                result = await client(functions.contacts.SearchRequest(q=query, limit=limit))
            except FloodWaitError as exc:
                raise FloodWaitDeferred(int(exc.seconds)) from exc
            except (RPCError, TimeoutError, ConnectionError, OSError) as exc:
                raise AppError(
                    "TELEGRAM_UNAVAILABLE", "Telegram discovery is unavailable.", 503
                ) from exc
        channels: list[PublicChannel] = []
        for entity in result.chats:
            try:
                channels.append(_public_channel(entity))
            except AppError:
                continue
        return channels[:limit]


def _public_channel(entity: object) -> PublicChannel:
    if not isinstance(entity, types.Channel):
        raise AppError("USER_ENTITY_NOT_ALLOWED", "Only public Telegram channels are allowed.")
    username = getattr(entity, "username", None)
    if not username:
        raise AppError("PRIVATE_CHANNEL_NOT_ALLOWED", "Private channels are not allowed.")
    if not bool(entity.broadcast) and not bool(entity.megagroup):
        raise AppError("PRIVATE_CHANNEL_NOT_ALLOWED", "Unsupported Telegram entity type.")
    return PublicChannel(
        telegram_id=int(entity.id),
        username=normalize_channel_ref(username),
        title=str(entity.title),
        broadcast=bool(entity.broadcast),
        megagroup=bool(entity.megagroup),
        verified=bool(entity.verified),
        scam=bool(entity.scam),
        fake=bool(entity.fake),
    )


def _public_message(raw: Any) -> PublicMessage:
    media_type = None
    media = getattr(raw, "media", None)
    if media is not None:
        name = type(media).__name__.lower()
        media_type = next(
            (kind for kind in ("photo", "video", "document", "poll", "webpage") if kind in name),
            "other",
        )
    replies = getattr(raw, "replies", None)
    forward = getattr(raw, "fwd_from", None)
    urls, mentions, hashtags = _extract_entities(raw)
    return PublicMessage(
        message_id=int(raw.id),
        date_utc=ensure_utc(raw.date),
        edit_date_utc=ensure_utc(raw.edit_date) if raw.edit_date else None,
        text=str(raw.message or ""),
        views=raw.views,
        forwards=raw.forwards,
        replies_count=getattr(replies, "replies", None),
        post_author=raw.post_author,
        grouped_id=raw.grouped_id,
        has_media=media is not None,
        media_type=media_type,
        forward_origin_name=getattr(forward, "from_name", None),
        forward_origin_channel_id=getattr(getattr(forward, "from_id", None), "channel_id", None),
        entity_urls=tuple(urls),
        entity_mentions=tuple(mentions),
        entity_hashtags=tuple(hashtags),
    )


def _extract_entities(raw: Any) -> tuple[list[str], list[str], list[str]]:
    urls: list[str] = []
    mentions: list[str] = []
    hashtags: list[str] = []
    getter = getattr(raw, "get_entities_text", None)
    if getter is None:
        return urls, mentions, hashtags
    for entity, value in getter():
        if isinstance(entity, types.MessageEntityTextUrl):
            urls.append(str(entity.url))
        elif isinstance(entity, types.MessageEntityUrl):
            urls.append(str(value))
        elif isinstance(entity, types.MessageEntityMention):
            mentions.append(str(value))
        elif isinstance(entity, types.MessageEntityHashtag):
            hashtags.append(str(value))
    return urls, mentions, hashtags
