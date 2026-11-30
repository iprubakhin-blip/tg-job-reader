from collections.abc import AsyncIterator
from datetime import datetime

from tgjob.common.errors import AppError
from tgjob.telegram.channel_ref import normalize_channel_ref
from tgjob.telegram.entities import PublicChannel, PublicMessage


class FakePublicTelegramReader:
    def __init__(
        self,
        channels: list[PublicChannel],
        messages: dict[str, list[PublicMessage]],
        failures: dict[str, Exception] | None = None,
    ) -> None:
        self.channels = {channel.username: channel for channel in channels}
        self.messages = messages
        self.failures = failures or {}
        self.authorized = True
        self.connected = True

    async def resolve_public_channel(self, channel: str) -> PublicChannel:
        username = normalize_channel_ref(channel)
        if username in self.failures:
            raise self.failures[username]
        if username not in self.channels:
            raise AppError("CHANNEL_NOT_FOUND", "Not found", 404)
        return self.channels[username]

    async def fetch_public_messages(
        self,
        channel: PublicChannel,
        since: datetime,
        until: datetime | None,
        limit: int,
    ) -> AsyncIterator[PublicMessage]:
        if channel.username in self.failures:
            raise self.failures[channel.username]
        count = 0
        for message in self.messages.get(channel.username, []):
            if message.date_utc >= since and (until is None or message.date_utc <= until):
                if count >= limit:
                    break
                count += 1
                yield message

    async def get_public_message(
        self, channel: PublicChannel, message_id: int
    ) -> PublicMessage | None:
        return next(
            (m for m in self.messages.get(channel.username, []) if m.message_id == message_id), None
        )

    async def search_public_channels(self, query: str, limit: int) -> list[PublicChannel]:
        term = query.casefold()
        return [c for c in self.channels.values() if term in c.title.casefold()][:limit]
