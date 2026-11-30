from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from tests.fakes.telegram import FakePublicTelegramReader
from tgjob.common.errors import AppError
from tgjob.db.models import Channel, Message, SyncRun
from tgjob.registry.models import ChannelInput
from tgjob.registry.service import RegistryService
from tgjob.settings import ReaderSettings
from tgjob.telegram.entities import PublicChannel, PublicMessage
from tgjob.telegram.errors import FloodWaitDeferred
from tgjob.telegram.sync_service import SyncRequest, SyncService


def _settings(url: str, **overrides: object) -> ReaderSettings:
    return ReaderSettings(app_env="test", database_url=url, _env_file=None, **overrides)


@pytest.mark.asyncio
async def test_truncated_sync_does_not_drop_older_messages_on_continuation(
    db_runtime: tuple[str, AsyncEngine, async_sessionmaker[AsyncSession]],
) -> None:
    url, _, sessions = db_runtime
    await RegistryService(sessions).add(ChannelInput(username="limitfeed"))
    now = datetime(2026, 11, 1, 12, tzinfo=UTC)
    messages = [
        PublicMessage(index, now - timedelta(hours=index), f"job {index}") for index in range(1, 6)
    ]
    fake = FakePublicTelegramReader(
        [PublicChannel(1, "limitfeed", "Limit", True, False)], {"limitfeed": messages}
    )
    service = SyncService(fake, sessions, _settings(url, max_messages_per_channel_per_sync=3))
    since = now - timedelta(days=2)
    first = await service.run_now(SyncRequest(since=since, until=now, mode="bootstrap"))
    assert first.status == "partial"
    assert first.messages_inserted == 3
    async with sessions() as session:
        channel = await session.scalar(select(Channel).where(Channel.username == "limitfeed"))
        ids = set((await session.scalars(select(Message.telegram_message_id))).all())
    assert channel is not None
    assert channel.history_checkpoint_at is not None
    assert ids == {1, 2, 3}

    second = await service.run_now(SyncRequest(since=since, until=now, mode="bootstrap"))
    assert second.status == "completed"
    async with sessions() as session:
        channel = await session.scalar(select(Channel).where(Channel.username == "limitfeed"))
        ids = set((await session.scalars(select(Message.telegram_message_id))).all())
    assert channel is not None
    assert channel.history_checkpoint_at is None
    assert ids == {1, 2, 3, 4, 5}


@pytest.mark.asyncio
async def test_historical_until_watermark_does_not_skip_the_gap_to_now(
    db_runtime: tuple[str, AsyncEngine, async_sessionmaker[AsyncSession]],
) -> None:
    url, _, sessions = db_runtime
    await RegistryService(sessions).add(ChannelInput(username="historyfeed"))
    now = datetime(2026, 11, 30, 12, tzinfo=UTC)
    until = now - timedelta(days=10)
    in_window = PublicMessage(1, until - timedelta(hours=2), "historical vacancy")
    gap = PublicMessage(2, now - timedelta(days=8), "gap vacancy after until")
    recent = PublicMessage(3, now - timedelta(hours=1), "recent vacancy")
    fake = FakePublicTelegramReader(
        [PublicChannel(1, "historyfeed", "History", True, False)],
        {"historyfeed": [in_window, gap, recent]},
    )
    service = SyncService(fake, sessions, _settings(url))
    historical = await service.run_now(
        SyncRequest(since=until - timedelta(days=2), until=until, mode="full")
    )
    assert historical.status == "completed"
    async with sessions() as session:
        channel = await session.scalar(select(Channel).where(Channel.username == "historyfeed"))
        ids = set((await session.scalars(select(Message.telegram_message_id))).all())
    assert channel is not None
    assert channel.last_synced_at == until
    assert ids == {1}

    follow_up = await service.run_now(
        SyncRequest(since=until - timedelta(days=2), mode="incremental")
    )
    assert follow_up.status == "completed"
    async with sessions() as session:
        ids = set((await session.scalars(select(Message.telegram_message_id))).all())
    assert ids == {1, 2, 3}


@pytest.mark.asyncio
async def test_incremental_after_complete_sync_ingests_new_messages(
    db_runtime: tuple[str, AsyncEngine, async_sessionmaker[AsyncSession]],
) -> None:
    url, _, sessions = db_runtime
    await RegistryService(sessions).add(ChannelInput(username="livefeed"))
    now = datetime(2026, 11, 1, 12, tzinfo=UTC)
    fake = FakePublicTelegramReader(
        [PublicChannel(1, "livefeed", "Live", True, False)],
        {"livefeed": [PublicMessage(1, now - timedelta(hours=2), "old vacancy")]},
    )
    service = SyncService(fake, sessions, _settings(url))
    since = now - timedelta(days=2)
    first = await service.run_now(SyncRequest(since=since, until=now, mode="bootstrap"))
    assert first.status == "completed"
    fake.messages["livefeed"].insert(0, PublicMessage(99, now + timedelta(minutes=5), "brand new"))
    follow_up = await service.run_now(
        SyncRequest(since=since, until=now + timedelta(hours=1), mode="incremental")
    )
    assert follow_up.status == "completed"
    async with sessions() as session:
        ids = set((await session.scalars(select(Message.telegram_message_id))).all())
    assert ids == {1, 99}


@pytest.mark.asyncio
async def test_recover_interrupted_and_reject_enqueue_after_shutdown(
    db_runtime: tuple[str, AsyncEngine, async_sessionmaker[AsyncSession]],
) -> None:
    url, _, sessions = db_runtime
    await RegistryService(sessions).add(ChannelInput(username="idlefeed"))
    now = datetime.now(UTC)
    service = SyncService(
        FakePublicTelegramReader(
            [PublicChannel(1, "idlefeed", "Idle", True, False)],
            {"idlefeed": [PublicMessage(1, now, "job")]},
        ),
        sessions,
        _settings(url),
    )
    async with sessions() as session:
        session.add(
            SyncRun(
                requested_since=now - timedelta(days=1),
                mode="full",
                status="running",
                channels_requested=1,
            )
        )
        await session.commit()
    assert await service.recover_interrupted() == 1
    service.start_worker()
    await service.shutdown()
    with pytest.raises(AppError, match="shutting down"):
        await service.enqueue(SyncRequest(since=now - timedelta(days=1)))


@pytest.mark.asyncio
async def test_short_flood_wait_is_slept_then_retried(
    db_runtime: tuple[str, AsyncEngine, async_sessionmaker[AsyncSession]],
) -> None:
    url, _, sessions = db_runtime
    await RegistryService(sessions).add(ChannelInput(username="retryfeed"))
    now = datetime.now(UTC)
    slept: list[float] = []

    class OnceFlood(FakePublicTelegramReader):
        def __init__(self) -> None:
            super().__init__(
                [PublicChannel(1, "retryfeed", "Retry", True, False)],
                {"retryfeed": [PublicMessage(1, now, "retry vacancy")]},
            )
            self.flipped = False

        async def fetch_public_messages(self, channel, since, until, limit):  # type: ignore[no-untyped-def]
            if not self.flipped:
                self.flipped = True
                raise FloodWaitDeferred(1)
            async for message in super().fetch_public_messages(channel, since, until, limit):
                yield message

    async def sleeper(seconds: float) -> None:
        slept.append(seconds)

    run = await SyncService(
        OnceFlood(), sessions, _settings(url, telegram_flood_sleep_threshold=60), sleeper=sleeper
    ).run_now(SyncRequest(since=now - timedelta(days=1)))
    assert slept == [1]
    assert run.status == "completed"
    assert run.messages_inserted == 1
    async with sessions() as session:
        assert await session.scalar(select(func.count(Message.id))) == 1
