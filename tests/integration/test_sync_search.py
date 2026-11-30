from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from tests.fakes.telegram import FakePublicTelegramReader
from tgjob.common.errors import AppError
from tgjob.common.pagination import encode_cursor
from tgjob.db.models import ChannelSyncResult
from tgjob.registry.models import ChannelInput
from tgjob.registry.service import RegistryService
from tgjob.search.models import SearchQuery
from tgjob.search.service import SearchService
from tgjob.settings import ReaderSettings
from tgjob.telegram.entities import PublicChannel, PublicMessage
from tgjob.telegram.errors import FloodWaitDeferred
from tgjob.telegram.sync_service import SyncRequest, SyncService


@pytest.mark.asyncio
async def test_bootstrap_idempotency_edit_search_and_reposts(
    db_runtime: tuple[str, AsyncEngine, async_sessionmaker[AsyncSession]],
) -> None:
    url, _, sessions = db_runtime
    registry = RegistryService(sessions)
    await registry.add(
        ChannelInput(username="angularjobs", categories=["angular"], regions=["global"])
    )
    await registry.add(ChannelInput(username="nodejobs", categories=["nodejs"], regions=["global"]))
    channel_a = PublicChannel(101, "angularjobs", "Angular Jobs", True, False)
    channel_b = PublicChannel(102, "nodejobs", "Node Jobs", True, False)
    now = datetime.now(UTC)
    shared = "Remote Angular and Node.js developer role"
    fake = FakePublicTelegramReader(
        [channel_a, channel_b],
        {
            "angularjobs": [
                PublicMessage(1, now, shared),
                PublicMessage(2, now - timedelta(hours=1), "Claude Code agentic"),
            ],
            "nodejobs": [PublicMessage(7, now, shared)],
        },
    )
    settings = ReaderSettings(app_env="test", database_url=url, _env_file=None)
    sync = SyncService(fake, sessions, settings)
    request = SyncRequest(since=now - timedelta(days=1), mode="bootstrap")

    first = await sync.run_now(request)
    assert first.status == "completed"
    assert first.messages_inserted == 3
    second = await sync.run_now(request)
    assert second.messages_inserted == 0
    assert second.messages_updated == 0

    fake.messages["angularjobs"][0] = PublicMessage(1, now, shared + " updated", edit_date_utc=now)
    edited = await sync.run_now(request)
    assert edited.messages_updated == 1

    search = SearchService(sessions, b"secret")
    result = await search.search(
        SearchQuery(keywords_any=["Angular", "NestJS"], categories=["angular"], limit=1)
    )
    assert len(result.items) == 1
    assert result.items[0]["channel"]["username"] == "angularjobs"

    relevance_first = await search.search(
        SearchQuery(keywords_any=["developer", "agentic"], limit=1, sort="relevance")
    )
    assert relevance_first.next_cursor is not None
    relevance_second = await search.search(
        SearchQuery(
            keywords_any=["developer", "agentic"],
            limit=1,
            sort="relevance",
            cursor=relevance_first.next_cursor,
        )
    )
    assert relevance_second.items
    assert relevance_second.items[0]["message_id"] != relevance_first.items[0]["message_id"]

    wrong_shape = encode_cursor({"id": 1}, b"secret")
    with pytest.raises(AppError, match="cursor is invalid"):
        await search.search(SearchQuery(query="Angular", cursor=wrong_shape))

    shared_result = await search.search(SearchQuery(phrases=["Remote Angular"], limit=10))
    unchanged_hash = next(
        item["content_hash"]
        for item in shared_result.items
        if item["channel"]["username"] == "nodejobs"
    )
    reposts = await search.exact_reposts(unchanged_hash)
    assert len(reposts) == 1  # edited text is no longer an exact duplicate

    assert await registry.purge("angularjobs") == 2
    assert (await registry.get("angularjobs")).username == "angularjobs"
    assert (await search.search(SearchQuery(channels=["angularjobs"]))).items == []


@pytest.mark.asyncio
async def test_flood_wait_is_deferred_and_next_channel_continues(
    db_runtime: tuple[str, AsyncEngine, async_sessionmaker[AsyncSession]],
) -> None:
    url, _, sessions = db_runtime
    registry = RegistryService(sessions)
    for username in ("firstfeed", "waitfeed", "thirdfeed"):
        await registry.add(ChannelInput(username=username))
    now = datetime.now(UTC)
    channels = [
        PublicChannel(index, username, username, True, False)
        for index, username in enumerate(("firstfeed", "waitfeed", "thirdfeed"), 1)
    ]
    fake = FakePublicTelegramReader(
        channels,
        {
            "firstfeed": [PublicMessage(1, now, "one")],
            "thirdfeed": [PublicMessage(1, now, "three")],
        },
        {"waitfeed": FloodWaitDeferred(180)},
    )
    settings = ReaderSettings(
        app_env="test",
        database_url=url,
        telegram_flood_sleep_threshold=60,
        _env_file=None,
    )
    run = await SyncService(fake, sessions, settings).run_now(
        SyncRequest(since=now - timedelta(days=1), mode="bootstrap")
    )
    assert run.status == "partial"
    assert run.channels_completed == 2
    assert run.channels_deferred == 1
    assert run.messages_inserted == 2


@pytest.mark.asyncio
async def test_registry_yaml_round_trip(
    db_runtime: tuple[str, AsyncEngine, async_sessionmaker[AsyncSession]], tmp_path: Path
) -> None:
    _, _, sessions = db_runtime
    source = tmp_path / "seed.yaml"
    source.write_text(
        "version: 1\nchannels:\n  - username: ExampleFeed\n    categories: [Angular]\n    regions: [Global]\n",
        encoding="utf-8",
    )
    service = RegistryService(sessions)
    assert await service.import_yaml(source) == 1
    output = tmp_path / "out.yaml"
    assert await service.export_yaml(output) == 1
    assert "examplefeed" in output.read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_sync_limit_uses_explicit_until(
    db_runtime: tuple[str, AsyncEngine, async_sessionmaker[AsyncSession]],
) -> None:
    url, _, sessions = db_runtime
    await RegistryService(sessions).add(ChannelInput(username="boundedfeed"))
    channel = PublicChannel(1, "boundedfeed", "Bounded", True, False)
    service = SyncService(
        FakePublicTelegramReader([channel], {"boundedfeed": []}),
        sessions,
        ReaderSettings(app_env="test", database_url=url, max_sync_days=30, _env_file=None),
    )
    now = datetime.now(UTC)
    with pytest.raises(AppError, match="configured limit"):
        await service.enqueue(SyncRequest(since=now, until=now + timedelta(days=31)))


@pytest.mark.asyncio
async def test_unexpected_sync_errors_are_sanitized(
    db_runtime: tuple[str, AsyncEngine, async_sessionmaker[AsyncSession]],
) -> None:
    url, _, sessions = db_runtime
    await RegistryService(sessions).add(ChannelInput(username="brokenfeed"))
    channel = PublicChannel(1, "brokenfeed", "Broken", True, False)
    fake = FakePublicTelegramReader(
        [channel],
        {"brokenfeed": []},
        {"brokenfeed": RuntimeError("C:\\sensitive\\session.file")},
    )
    run = await SyncService(
        fake, sessions, ReaderSettings(app_env="test", database_url=url, _env_file=None)
    ).run_now(SyncRequest(since=datetime.now(UTC) - timedelta(days=1)))
    assert run.status == "failed"
    async with sessions() as session:
        result = await session.scalar(
            select(ChannelSyncResult).where(ChannelSyncResult.sync_run_id == run.id)
        )
    assert result is not None
    assert result.error_message == "Unexpected channel sync failure."


@pytest.mark.asyncio
async def test_fifty_one_channel_sync_and_search_acceptance_terms(
    db_runtime: tuple[str, AsyncEngine, async_sessionmaker[AsyncSession]],
) -> None:
    url, _, sessions = db_runtime
    registry = RegistryService(sessions)
    now = datetime.now(UTC)
    terms = [
        "Angular TypeScript vacancy",
        "Node.js NestJS backend",
        "Вакансия разработчик Cursor",
        "Claude Code агент",
        "Angular разработчик mixed stack",
    ]
    channels = []
    messages: dict[str, list[PublicMessage]] = {}
    for index in range(51):
        username = f"feed{index:03d}"
        await registry.add(ChannelInput(username=username, categories=["jobs"]))
        channels.append(PublicChannel(index + 1, username, username, True, False))
        messages[username] = [
            PublicMessage(1, now - timedelta(minutes=index), terms[index] if index < 5 else "job")
        ]

    service = SyncService(
        FakePublicTelegramReader(channels, messages),
        sessions,
        ReaderSettings(app_env="test", database_url=url, _env_file=None),
    )
    run = await service.run_now(SyncRequest(since=now - timedelta(days=1)))
    assert run.status == "completed"
    assert run.channels_completed == 51
    assert run.messages_inserted == 51

    search = SearchService(sessions, b"acceptance-secret")
    for term in ("Angular", "Node.js", "NestJS", "разработчик", "Claude Code", "Cursor"):
        assert (await search.search(SearchQuery(query=term))).items
    filtered = await search.search(
        SearchQuery(
            query="Angular разработчик",
            channels=["feed004"],
            since=now - timedelta(minutes=10),
        )
    )
    assert [item["channel"]["username"] for item in filtered.items] == ["feed004"]
