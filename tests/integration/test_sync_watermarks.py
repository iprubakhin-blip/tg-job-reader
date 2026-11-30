"""Regression tests for sync coverage watermarks and resumable history cursors.

Invariant under test: a coverage watermark never advances over an interval that
was not fully processed, and truncated history is resumed by message id, not time.
"""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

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

T0 = datetime(2026, 11, 1, 12, tzinfo=UTC)
Runtime = tuple[str, AsyncEngine, async_sessionmaker[AsyncSession]]


class Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    value = Clock(T0)
    monkeypatch.setattr("tgjob.telegram.sync_service.utc_now", value)
    return value


def _settings(url: str, **overrides: Any) -> ReaderSettings:
    return ReaderSettings(app_env="test", database_url=url, _env_file=None, **overrides)


async def _service(
    runtime: Runtime,
    messages: list[PublicMessage],
    *,
    username: str = "jobfeed",
    reader: FakePublicTelegramReader | None = None,
    **settings: Any,
) -> tuple[SyncService, FakePublicTelegramReader]:
    url, _, sessions = runtime
    await RegistryService(sessions).add(ChannelInput(username=username))
    fake = reader or FakePublicTelegramReader(
        [PublicChannel(1, username, username, True, False)], {username: messages}
    )
    return SyncService(fake, sessions, _settings(url, **settings)), fake


async def _channel(
    sessions: async_sessionmaker[AsyncSession], username: str = "jobfeed"
) -> Channel:
    async with sessions() as session:
        channel = await session.scalar(select(Channel).where(Channel.username == username))
    assert channel is not None
    return channel


async def _ids(sessions: async_sessionmaker[AsyncSession]) -> set[int]:
    async with sessions() as session:
        return set((await session.scalars(select(Message.telegram_message_id))).all())


def _msg(message_id: int, hours: float, text: str = "job") -> PublicMessage:
    return PublicMessage(message_id, T0 + timedelta(hours=hours), f"{text} {message_id}")


@pytest.mark.asyncio
async def test_exhausted_budget_after_backfill_never_skips_new_posts(
    db_runtime: Runtime, clock: Clock
) -> None:
    """Review P1: finishing a backfill with the budget exactly spent must not claim coverage
    of 'now'. A post that arrived during the backfill (outside the overlap window) must
    still be ingested by a later incremental run."""
    _, _, sessions = db_runtime
    messages = [_msg(i, -5 + i) for i in range(1, 5)]  # ids 1..4, T0-4h .. T0-1h
    service, _ = await _service(db_runtime, messages, max_messages_per_channel_per_sync=2)
    since = T0 - timedelta(days=2)

    first = await service.run_now(SyncRequest(since=since, mode="bootstrap"))
    assert first.status == "partial"
    assert await _ids(sessions) == {3, 4}

    clock.now = T0 + timedelta(hours=10)  # far beyond the 6h overlap
    messages.append(PublicMessage(5, T0 + timedelta(hours=2), "arrived during backfill"))

    resumed = await service.run_now(SyncRequest(since=since, mode="incremental"))
    assert await _ids(sessions) >= {1, 2, 3, 4}
    assert resumed.status in {"partial", "completed"}

    for _ in range(3):
        await service.run_now(SyncRequest(since=since, mode="incremental"))
    assert await _ids(sessions) == {1, 2, 3, 4, 5}


@pytest.mark.asyncio
async def test_many_messages_share_the_boundary_timestamp(
    db_runtime: Runtime, clock: Clock
) -> None:
    """Timestamp-only checkpoints lose or re-read ties; the id cursor must not."""
    _, _, sessions = db_runtime
    same = T0 - timedelta(hours=1)
    messages = [PublicMessage(i, same, f"album {i}") for i in range(1, 6)]
    service, fake = await _service(db_runtime, messages, max_messages_per_channel_per_sync=2)
    since = T0 - timedelta(days=1)

    fetched = 0
    for _ in range(6):
        run = await service.run_now(SyncRequest(since=since, mode="bootstrap"))
        fetched += run.messages_fetched
        if run.status == "completed":
            break
    assert run.status == "completed"
    assert await _ids(sessions) == {1, 2, 3, 4, 5}
    assert fetched == 5, "every tied message is read exactly once, none re-read"
    assert fake.fetch_calls[1][4] == 4, "second run resumes strictly below the lowest id"


@pytest.mark.asyncio
async def test_repeated_truncated_runs_converge(db_runtime: Runtime, clock: Clock) -> None:
    _, _, sessions = db_runtime
    messages = [_msg(i, -24 + 2 * i) for i in range(1, 8)]  # all older than the 6h overlap
    service, _ = await _service(db_runtime, messages, max_messages_per_channel_per_sync=3)
    since = T0 - timedelta(days=1)

    statuses = []
    for _ in range(5):
        run = await service.run_now(SyncRequest(since=since, mode="bootstrap"))
        statuses.append(run.status)
        if run.status == "completed":
            break
    assert statuses == ["partial", "partial", "completed"]
    assert await _ids(sessions) == {1, 2, 3, 4, 5, 6, 7}
    channel = await _channel(sessions)
    assert channel.backfill_cursor_message_id is None
    assert channel.last_synced_at == T0

    follow = await service.run_now(SyncRequest(since=since, mode="incremental"))
    assert follow.status == "completed"
    assert follow.messages_inserted == 0


@pytest.mark.asyncio
async def test_restart_and_interrupted_continuation(db_runtime: Runtime, clock: Clock) -> None:
    url, _, sessions = db_runtime
    messages = [_msg(i, -6 + i) for i in range(1, 6)]
    service, _ = await _service(db_runtime, messages, max_messages_per_channel_per_sync=2)
    since = T0 - timedelta(days=1)
    await service.run_now(SyncRequest(since=since, mode="bootstrap"))
    cursor = (await _channel(sessions)).backfill_cursor_message_id
    assert cursor == 4

    async with sessions() as session:  # process killed mid-run: stale 'running' row
        session.add(
            SyncRun(requested_since=since, mode="bootstrap", status="running", channels_requested=1)
        )
        await session.commit()

    restarted_fake = FakePublicTelegramReader(
        [PublicChannel(1, "jobfeed", "jobfeed", True, False)], {"jobfeed": messages}
    )
    restarted = SyncService(
        restarted_fake, sessions, _settings(url, max_messages_per_channel_per_sync=2)
    )
    assert await restarted.recover_interrupted() == 1
    run = await restarted.run_now(SyncRequest(since=since, mode="bootstrap"))
    assert restarted_fake.fetch_calls[0][4] == cursor, "continues from the persisted cursor"
    assert run.status == "partial"
    final = await restarted.run_now(SyncRequest(since=since, mode="bootstrap"))
    assert final.status == "completed"
    assert await _ids(sessions) == {1, 2, 3, 4, 5}


@pytest.mark.asyncio
async def test_failure_mid_backfill_leaves_cursor_and_is_idempotent(
    db_runtime: Runtime, clock: Clock
) -> None:
    _, _, sessions = db_runtime
    messages = [_msg(i, -7 + i) for i in range(1, 7)]
    state = {"explode": False}

    class Flaky(FakePublicTelegramReader):
        async def fetch_public_messages(  # type: ignore[override]
            self,
            channel: PublicChannel,
            since: datetime,
            until: datetime | None,
            limit: int,
            before_message_id: int | None = None,
        ) -> AsyncIterator[PublicMessage]:
            count = 0
            async for message in super().fetch_public_messages(
                channel, since, until, limit, before_message_id
            ):
                if state["explode"] and count == 1:
                    raise RuntimeError("C:\\secret\\session.file")
                count += 1
                yield message

    fake = Flaky([PublicChannel(1, "jobfeed", "jobfeed", True, False)], {"jobfeed": messages})
    service, _ = await _service(
        db_runtime, messages, reader=fake, max_messages_per_channel_per_sync=3
    )
    since = T0 - timedelta(days=1)
    await service.run_now(SyncRequest(since=since, mode="bootstrap"))
    before = (await _channel(sessions)).backfill_cursor_message_id
    assert before == 4

    state["explode"] = True
    failed = await service.run_now(SyncRequest(since=since, mode="bootstrap"))
    assert failed.status == "failed"
    assert (await _channel(sessions)).backfill_cursor_message_id == before

    state["explode"] = False
    done = await service.run_now(SyncRequest(since=since, mode="bootstrap"))
    assert done.status == "completed"
    assert await _ids(sessions) == {1, 2, 3, 4, 5, 6}
    async with sessions() as session:
        assert await session.scalar(select(func.count(Message.id))) == 6


@pytest.mark.asyncio
async def test_flood_wait_during_backfill_keeps_cursor(db_runtime: Runtime, clock: Clock) -> None:
    _, _, sessions = db_runtime
    messages = [_msg(i, -6 + i) for i in range(1, 6)]
    service, fake = await _service(db_runtime, messages, max_messages_per_channel_per_sync=2)
    since = T0 - timedelta(days=1)
    await service.run_now(SyncRequest(since=since, mode="bootstrap"))
    cursor = (await _channel(sessions)).backfill_cursor_message_id

    fake.failures["jobfeed"] = FloodWaitDeferred(500)
    deferred = await service.run_now(SyncRequest(since=since, mode="bootstrap"))
    assert deferred.status == "failed" or deferred.channels_deferred == 1
    assert (await _channel(sessions)).backfill_cursor_message_id == cursor

    del fake.failures["jobfeed"]
    for _ in range(4):
        run = await service.run_now(SyncRequest(since=since, mode="bootstrap"))
        if run.status == "completed":
            break
    assert await _ids(sessions) == {1, 2, 3, 4, 5}


@pytest.mark.asyncio
async def test_changing_since_between_requests_never_claims_unprocessed_history(
    db_runtime: Runtime, clock: Clock
) -> None:
    _, _, sessions = db_runtime
    messages = [_msg(i, -20 + 2 * i) for i in range(1, 9)]  # ids 1..8 over ~16h
    service, _ = await _service(db_runtime, messages, max_messages_per_channel_per_sync=3)
    recent = T0 - timedelta(hours=9)  # includes ids 6,7,8 only
    older = T0 - timedelta(days=1)

    await service.run_now(SyncRequest(since=recent, mode="bootstrap"))
    assert (await _channel(sessions)).last_synced_at == T0
    assert await _ids(sessions) == {6, 7, 8}

    widened = await service.run_now(SyncRequest(since=older, mode="bootstrap"))
    channel = await _channel(sessions)
    # 8 messages, budget 3: truncated, so coverage must not claim the older range yet
    assert widened.status == "partial"
    assert channel.coverage_start_at is not None and channel.coverage_start_at >= recent
    for _ in range(5):
        run = await service.run_now(SyncRequest(since=older, mode="bootstrap"))
        if run.status == "completed":
            break
    assert run.status == "completed"
    assert await _ids(sessions) == set(range(1, 9))
    assert (await _channel(sessions)).coverage_start_at == older


@pytest.mark.asyncio
async def test_explicit_until_does_not_regress_or_bridge_coverage(
    db_runtime: Runtime, clock: Clock
) -> None:
    _, _, sessions = db_runtime
    service, _ = await _service(db_runtime, [_msg(1, -1)], max_sync_days=90)

    async def run(since: datetime, until: datetime) -> Channel:
        await service.run_now(SyncRequest(since=since, until=until, mode="full"))
        return await _channel(sessions)

    base = await run(T0 - timedelta(days=2), T0)
    assert (base.coverage_start_at, base.last_synced_at) == (T0 - timedelta(days=2), T0)

    older = await run(T0 - timedelta(days=12), T0 - timedelta(days=10))  # disjoint, older
    assert (older.coverage_start_at, older.last_synced_at) == (T0 - timedelta(days=2), T0)

    merged = await run(T0 - timedelta(days=3), T0 - timedelta(days=1))  # overlaps -> union
    assert (merged.coverage_start_at, merged.last_synced_at) == (T0 - timedelta(days=3), T0)

    clock.now = T0 + timedelta(days=20)
    newer = await run(T0 + timedelta(days=15), T0 + timedelta(days=16))  # disjoint, newer
    assert (newer.coverage_start_at, newer.last_synced_at) == (
        T0 + timedelta(days=15),
        T0 + timedelta(days=16),
    )


@pytest.mark.asyncio
async def test_historical_window_does_not_hide_the_gap_to_now(
    db_runtime: Runtime, clock: Clock
) -> None:
    _, _, sessions = db_runtime
    clock.now = T0 + timedelta(days=10)
    until = T0
    messages = [_msg(1, -2), _msg(2, 48), _msg(3, 238)]  # historical, gap, recent
    service, _ = await _service(db_runtime, messages)

    await service.run_now(SyncRequest(since=until - timedelta(days=2), until=until, mode="full"))
    assert await _ids(sessions) == {1}
    assert (await _channel(sessions)).last_synced_at == until

    follow_up = await service.run_now(
        SyncRequest(since=until - timedelta(days=2), mode="incremental")
    )
    assert follow_up.status == "completed"
    assert await _ids(sessions) == {1, 2, 3}


@pytest.mark.asyncio
async def test_recover_interrupted_and_reject_enqueue_after_shutdown(
    db_runtime: Runtime,
) -> None:
    _, _, sessions = db_runtime
    now = datetime.now(UTC)
    service, _ = await _service(db_runtime, [PublicMessage(1, now, "job")])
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
async def test_short_flood_wait_is_slept_then_resumed_without_rereading(
    db_runtime: Runtime,
) -> None:
    _, _, sessions = db_runtime
    now = datetime.now(UTC)
    slept: list[float] = []
    messages = [
        PublicMessage(i, now - timedelta(minutes=10 - i), f"retry {i}") for i in range(1, 5)
    ]

    class MidStreamFlood(FakePublicTelegramReader):
        flipped = False

        async def fetch_public_messages(  # type: ignore[override]
            self,
            channel: PublicChannel,
            since: datetime,
            until: datetime | None,
            limit: int,
            before_message_id: int | None = None,
        ) -> AsyncIterator[PublicMessage]:
            count = 0
            async for message in super().fetch_public_messages(
                channel, since, until, limit, before_message_id
            ):
                if not self.flipped and count == 2:
                    self.flipped = True
                    raise FloodWaitDeferred(1)
                count += 1
                yield message

    async def sleeper(seconds: float) -> None:
        slept.append(seconds)

    fake = MidStreamFlood(
        [PublicChannel(1, "jobfeed", "jobfeed", True, False)], {"jobfeed": messages}
    )
    url = db_runtime[0]
    await RegistryService(sessions).add(ChannelInput(username="jobfeed"))
    run = await SyncService(
        fake, sessions, _settings(url, telegram_flood_sleep_threshold=60), sleeper=sleeper
    ).run_now(SyncRequest(since=now - timedelta(days=1)))
    assert slept == [1]
    assert run.status == "completed"
    assert run.messages_inserted == 4
    assert run.messages_fetched == 4, "resumed below the last ingested id instead of re-reading"
    assert fake.fetch_calls[1][4] == 3


@pytest.mark.asyncio
async def test_future_until_never_claims_coverage_beyond_now(
    db_runtime: Runtime, clock: Clock
) -> None:
    """Review blocker: `until` in the future (the demo seed does this) must not push the
    watermark into the future, or later incremental runs read nothing and lose posts."""
    _, _, sessions = db_runtime
    messages = [_msg(1, -1)]
    service, _ = await _service(db_runtime, messages)
    since = T0 - timedelta(days=1)

    await service.run_now(SyncRequest(since=since, until=T0 + timedelta(days=20), mode="full"))
    assert (await _channel(sessions)).last_synced_at == T0

    for day in (1, 2, 3):
        clock.now = T0 + timedelta(days=day)
        messages.append(PublicMessage(day + 1, clock.now - timedelta(hours=1), f"day {day}"))
        await service.run_now(SyncRequest(since=since, mode="incremental"))
    assert await _ids(sessions) == {1, 2, 3, 4}


@pytest.mark.asyncio
async def test_incremental_never_skips_a_gap_outside_the_proven_interval(
    db_runtime: Runtime, clock: Clock
) -> None:
    """Review blocker: incremental must honour coverage_start_at. After a later disjoint
    window replaced the coverage, an older `since` must be re-read, not skipped."""
    _, _, sessions = db_runtime
    messages = [_msg(1, -2)]
    service, _ = await _service(db_runtime, messages, max_sync_days=90)
    since = T0 - timedelta(days=1)

    await service.run_now(SyncRequest(since=since, mode="incremental"))
    assert await _ids(sessions) == {1}
    messages.append(PublicMessage(2, T0 + timedelta(days=5), "posted in the gap, nobody synced"))

    clock.now = T0 + timedelta(days=10)
    await service.run_now(SyncRequest(since=clock.now - timedelta(hours=12), mode="adhoc"))
    channel = await _channel(sessions)
    assert channel.coverage_start_at == clock.now - timedelta(hours=12)  # replaced, disjoint

    clock.now = T0 + timedelta(days=11)
    run = await service.run_now(SyncRequest(since=T0, mode="incremental"))
    assert run.status == "completed"
    assert await _ids(sessions) == {1, 2}


@pytest.mark.asyncio
async def test_a_different_channel_behind_the_same_username_resets_the_cursor(
    db_runtime: Runtime, clock: Clock
) -> None:
    _, _, sessions = db_runtime
    messages = [_msg(i, -6 + i) for i in range(1, 6)]
    service, fake = await _service(db_runtime, messages, max_messages_per_channel_per_sync=2)
    since = T0 - timedelta(days=1)
    await service.run_now(SyncRequest(since=since, mode="bootstrap"))
    assert (await _channel(sessions)).backfill_cursor_message_id is not None

    fake.channels["jobfeed"] = PublicChannel(999, "jobfeed", "Reused username", True, False)
    await service.run_now(SyncRequest(since=since, mode="bootstrap"))
    assert fake.fetch_calls[-1][4] is None, "a new channel id space must not reuse the old cursor"
