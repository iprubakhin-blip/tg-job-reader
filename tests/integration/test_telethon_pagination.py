"""Live-adapter pagination semantics, exercised through a mocked Telethon client.

The mock mirrors Telegram history: newest-first by id, with EXCLUSIVE `offset_id` and
`offset_date`. No network and no Telegram credentials are involved.
"""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from tgjob.db.models import Message
from tgjob.registry.models import ChannelInput
from tgjob.registry.service import RegistryService
from tgjob.settings import ReaderSettings
from tgjob.telegram.client import TelethonPublicReader
from tgjob.telegram.entities import PublicChannel, PublicMessage
from tgjob.telegram.sync_service import SyncRequest, SyncService

TS = datetime(2026, 11, 20, 10, 0, tzinfo=UTC)
CHANNEL = PublicChannel(1, "jobfeed", "Job feed", True, False)


def _raw(message_id: int, date: datetime) -> SimpleNamespace:
    return SimpleNamespace(
        id=message_id,
        date=date,
        edit_date=None,
        message=f"post {message_id}",
        views=None,
        forwards=None,
        post_author=None,
        grouped_id=None,
        media=None,
        replies=None,
        fwd_from=None,
    )


class MockTelegramHistory:
    def __init__(self, posts: list[SimpleNamespace], *, ignore_offset_id: bool = False) -> None:
        self.posts = posts
        self.ignore_offset_id = ignore_offset_id
        self.calls: list[dict[str, Any]] = []

    async def get_entity(self, username: str) -> object:
        return SimpleNamespace(username=username)

    def iter_messages(
        self,
        entity: object,
        limit: int | None = None,
        offset_date: datetime | None = None,
        offset_id: int = 0,
    ) -> AsyncIterator[SimpleNamespace]:
        self.calls.append({"limit": limit, "offset_date": offset_date, "offset_id": offset_id})

        async def pages() -> AsyncIterator[SimpleNamespace]:
            produced = 0
            for post in sorted(self.posts, key=lambda item: item.id, reverse=True):
                if offset_id and post.id >= offset_id and not self.ignore_offset_id:
                    continue
                if offset_date is not None and post.date >= offset_date:  # exclusive
                    continue
                if limit is not None and produced >= limit:
                    return
                produced += 1
                yield post

        return pages()


class _Reader(TelethonPublicReader):
    async def resolve_public_channel(self, channel: str) -> PublicChannel:
        return CHANNEL


def _reader(history: MockTelegramHistory) -> TelethonPublicReader:
    reader = _Reader(ReaderSettings(app_env="test", _env_file=None))
    reader._client = history  # type: ignore[assignment]
    reader._authorized = True
    return reader


async def _collect(
    reader: TelethonPublicReader,
    since: datetime,
    until: datetime | None,
    limit: int = 50,
    before: int | None = None,
) -> list[PublicMessage]:
    return [
        message
        async for message in reader.fetch_public_messages(
            CHANNEL, since, until, limit, before_message_id=before
        )
    ]


@pytest.mark.asyncio
async def test_until_is_inclusive_even_though_telethon_offset_date_is_exclusive() -> None:
    history = MockTelegramHistory(
        [
            _raw(1, TS - timedelta(minutes=5)),
            _raw(2, TS),  # exactly at `until`: must be returned
            _raw(3, TS + timedelta(seconds=1)),  # after `until`: must not be
        ]
    )
    messages = await _collect(_reader(history), TS - timedelta(days=1), TS)
    assert [m.message_id for m in messages] == [2, 1]
    assert history.calls[0]["offset_date"] == TS + timedelta(seconds=1)
    assert history.calls[0]["offset_id"] == 0


@pytest.mark.asyncio
async def test_resume_cursor_is_an_exclusive_message_id() -> None:
    history = MockTelegramHistory([_raw(i, TS) for i in range(1, 7)])
    messages = await _collect(_reader(history), TS - timedelta(days=1), TS, before=4)
    assert [m.message_id for m in messages] == [3, 2, 1]
    assert history.calls[0]["offset_id"] == 4
    assert history.calls[0]["offset_date"] is None, "the id alone positions a resumed page"


@pytest.mark.asyncio
async def test_adapter_never_yields_ids_at_or_above_the_cursor() -> None:
    history = MockTelegramHistory([_raw(i, TS) for i in range(1, 7)], ignore_offset_id=True)
    messages = await _collect(_reader(history), TS - timedelta(days=1), None, before=4)
    assert [m.message_id for m in messages] == [3, 2, 1]


@pytest.mark.asyncio
async def test_iteration_stops_at_since_and_without_until_sends_no_offset_date() -> None:
    history = MockTelegramHistory(
        [_raw(1, TS - timedelta(days=3)), _raw(2, TS - timedelta(hours=1)), _raw(3, TS)]
    )
    messages = await _collect(_reader(history), TS - timedelta(days=1), None)
    assert [m.message_id for m in messages] == [3, 2]
    assert history.calls[0]["offset_date"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize("explicit_until", [True, False])
async def test_sync_over_live_adapter_reads_every_tied_message_once(
    db_runtime: tuple[str, AsyncEngine, async_sessionmaker[AsyncSession]], explicit_until: bool
) -> None:
    url, _, sessions = db_runtime
    posts = [_raw(i, TS) for i in range(1, 8)]  # seven posts in the same second
    history = MockTelegramHistory(posts)
    await RegistryService(sessions).add(ChannelInput(username="jobfeed"))
    settings = ReaderSettings(
        app_env="test",
        database_url=url,
        max_messages_per_channel_per_sync=3,
        _env_file=None,
    )
    service = SyncService(_reader(history), sessions, settings)
    request = SyncRequest(
        since=TS - timedelta(days=1),
        until=TS if explicit_until else None,
        mode="full",
    )

    fetched = 0
    status = ""
    for _ in range(5):
        run = await service.run_now(request)
        fetched += run.messages_fetched
        status = run.status
        if status == "completed":
            break
    assert status == "completed"
    assert fetched == 7, "no tie is skipped and none is read twice"
    async with sessions() as session:
        assert await session.scalar(select(func.count(Message.id))) == 7
    resumed_with_ids = [call["offset_id"] for call in history.calls if call["offset_id"]]
    assert resumed_with_ids == [5, 2]


@pytest.mark.asyncio
async def test_rows_dropped_by_filters_do_not_shrink_the_page() -> None:
    """If a server ever returns rows past `until`, the adapter must still deliver `limit`
    rows, otherwise the sync's limit+1 truncation probe reports false completeness."""

    class LooseHistory(MockTelegramHistory):
        def iter_messages(  # type: ignore[override]
            self,
            entity: object,
            limit: int | None = None,
            offset_date: Any = None,
            offset_id: int = 0,
        ) -> AsyncIterator[SimpleNamespace]:
            return super().iter_messages(entity, limit, None, offset_id)  # ignores offset_date

    history = LooseHistory([_raw(i, TS - timedelta(minutes=10 - i)) for i in range(1, 5)])
    history.posts.append(_raw(9, TS + timedelta(hours=1)))  # after `until`, newest id
    messages = await _collect(_reader(history), TS - timedelta(days=1), TS, limit=3)
    assert [m.message_id for m in messages] == [4, 3, 2]
