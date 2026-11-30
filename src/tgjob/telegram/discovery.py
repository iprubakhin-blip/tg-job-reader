from dataclasses import asdict

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tgjob.common.errors import AppError
from tgjob.db.models import ChannelCandidate
from tgjob.telegram.entities import PublicChannel
from tgjob.telegram.readonly_client import PublicTelegramReader


class DiscoveryService:
    def __init__(
        self,
        reader: PublicTelegramReader,
        sessions: async_sessionmaker[AsyncSession],
    ) -> None:
        self._reader = reader
        self._sessions = sessions

    async def search(self, query: str, limit: int) -> list[PublicChannel]:
        if not query.strip() or len(query) > 200:
            raise AppError(
                "INVALID_DISCOVERY_QUERY", "Discovery query must contain 1-200 characters."
            )
        channels = await self._reader.search_public_channels(query.strip(), min(limit, 50))
        async with self._sessions() as session:
            for channel in channels:
                existing = await session.scalar(
                    select(ChannelCandidate).where(
                        ChannelCandidate.telegram_id == channel.telegram_id,
                        ChannelCandidate.discovery_query == query.strip(),
                    )
                )
                if existing is None:
                    session.add(
                        ChannelCandidate(
                            **asdict(channel),
                            discovery_query=query.strip(),
                        )
                    )
            await session.commit()
        return channels
