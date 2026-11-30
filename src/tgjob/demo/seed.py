from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tgjob.common.datetime_utils import utc_now
from tgjob.db.models import Channel, Message
from tgjob.demo.dataset import demo_channels
from tgjob.registry.models import ChannelInput
from tgjob.registry.service import RegistryService
from tgjob.telegram.sync_service import SyncRequest, SyncService


async def seed_demo_if_needed(
    sessions: async_sessionmaker[AsyncSession],
    sync: SyncService,
) -> None:
    registry = RegistryService(sessions)
    async with sessions() as session:
        channel_count = int(await session.scalar(select(func.count(Channel.id))) or 0)
        message_count = int(await session.scalar(select(func.count(Message.id))) or 0)
    if channel_count == 0:
        for channel, categories, regions, _posts in demo_channels():
            await registry.add(
                ChannelInput(username=channel.username, categories=categories, regions=regions)
            )
    if message_count == 0:
        await sync.run_now(
            SyncRequest(
                since=utc_now() - timedelta(days=14),
                until=utc_now() + timedelta(hours=1),
                mode="bootstrap",
            )
        )
