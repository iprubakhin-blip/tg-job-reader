from datetime import UTC, datetime, timedelta
from time import monotonic

import pytest
from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from tgjob.db.models import Message
from tgjob.registry.models import ChannelInput
from tgjob.registry.service import RegistryService
from tgjob.search.models import SearchQuery
from tgjob.search.service import SearchService


@pytest.mark.asyncio
async def test_fts_search_at_fifty_thousand_messages(
    db_runtime: tuple[str, AsyncEngine, async_sessionmaker[AsyncSession]],
) -> None:
    _, _, sessions = db_runtime
    channel = await RegistryService(sessions).add(ChannelInput(username="scalefeed"))
    now = datetime.now(UTC)
    async with sessions() as session:
        for start in range(0, 50_000, 5_000):
            await session.execute(
                insert(Message),
                [
                    {
                        "channel_id": channel.id,
                        "telegram_message_id": index + 1,
                        "date_utc": now - timedelta(seconds=index),
                        "text": f"Angular developer vacancy {index}",
                        "normalized_text": f"angular developer vacancy {index}",
                        "content_hash": f"{index:064x}",
                        "has_media": False,
                    }
                    for index in range(start, start + 5_000)
                ],
            )
            await session.commit()
    started = monotonic()
    page = await SearchService(sessions, b"scale-secret").search(
        SearchQuery(keywords_any=["Angular"], limit=20)
    )
    assert len(page.items) == 20
    assert monotonic() - started < 30
