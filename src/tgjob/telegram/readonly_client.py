from collections.abc import AsyncIterator
from datetime import datetime
from typing import Protocol

from tgjob.telegram.entities import PublicChannel, PublicMessage


class PublicTelegramReader(Protocol):
    """The only Telegram capability visible to business services."""

    @property
    def authorized(self) -> bool: ...

    @property
    def connected(self) -> bool: ...

    async def resolve_public_channel(self, channel: str) -> PublicChannel: ...

    def fetch_public_messages(
        self,
        channel: PublicChannel,
        since: datetime,
        until: datetime | None,
        limit: int,
    ) -> AsyncIterator[PublicMessage]: ...

    async def get_public_message(
        self, channel: PublicChannel, message_id: int
    ) -> PublicMessage | None: ...

    async def search_public_channels(self, query: str, limit: int) -> list[PublicChannel]: ...
