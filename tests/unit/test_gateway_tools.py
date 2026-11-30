"""MCP tool -> private reader routing and server-side limit clamping (no network)."""

from typing import Any

import pytest

from tgjob.mcp_gateway.server import create_mcp


class RecordingReader:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict[str, Any] | None]] = []

    async def get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self.calls.append(("GET", path, params))
        return {"ok": True}

    async def post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(("POST", path, payload))
        return {"ok": True}

    async def close(self) -> None:
        return None


@pytest.fixture
def reader() -> RecordingReader:
    return RecordingReader()


async def _call(reader: RecordingReader, name: str, arguments: dict[str, Any]) -> Any:
    mcp = create_mcp(reader, max_search_results=50, max_batch_searches=3)  # type: ignore[arg-type]
    return await mcp.call_tool(name, arguments)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("tool", "arguments", "method", "path"),
    [
        ("telegram_health", {}, "GET", "/ready"),
        ("telegram_registry_stats", {}, "GET", "/v1/registry/stats"),
        ("telegram_list_channels", {}, "GET", "/v1/channels"),
        ("telegram_get_channel", {"channel": "@JobFeed"}, "GET", "/v1/channels/jobfeed"),
        ("telegram_get_sync_status", {"run_id": "abc"}, "GET", "/v1/sync/abc"),
        (
            "telegram_get_message",
            {"channel": "jobfeed", "message_id": 7},
            "GET",
            "/v1/messages/jobfeed/7",
        ),
        (
            "telegram_find_exact_reposts",
            {"content_hash": "ab" * 32},
            "GET",
            f"/v1/messages/reposts/{'ab' * 32}",
        ),
        ("telegram_discover_channels", {"query": "python"}, "GET", "/v1/discovery/channels"),
        ("telegram_list_sync_runs", {}, "GET", "/v1/sync"),
        ("telegram_search_messages", {"query": "angular"}, "POST", "/v1/messages/search"),
        (
            "telegram_recent_messages",
            {"since": "2026-11-01T00:00:00Z"},
            "POST",
            "/v1/messages/search",
        ),
        ("telegram_start_sync", {"since": "2026-11-01T00:00:00Z"}, "POST", "/v1/sync"),
        (
            "telegram_preview_channel",
            {"channel": "jobfeed", "since": "2026-11-01T00:00:00Z"},
            "POST",
            "/v1/preview/jobfeed",
        ),
        (
            "telegram_batch_search_messages",
            {"searches": [{"query": "a"}]},
            "POST",
            "/v1/messages/search/batch",
        ),
    ],
)
async def test_each_tool_hits_exactly_one_reader_route(
    reader: RecordingReader, tool: str, arguments: dict[str, Any], method: str, path: str
) -> None:
    await _call(reader, tool, arguments)
    assert [(m, p) for m, p, _ in reader.calls] == [(method, path)]


@pytest.mark.asyncio
async def test_search_limit_is_clamped_to_the_configured_maximum(reader: RecordingReader) -> None:
    await _call(reader, "telegram_search_messages", {"query": "x", "limit": 10_000})
    assert reader.calls[0][2]["limit"] == 50  # type: ignore[index]


@pytest.mark.asyncio
async def test_none_arguments_are_not_forwarded(reader: RecordingReader) -> None:
    await _call(reader, "telegram_search_messages", {"query": "x"})
    payload = reader.calls[0][2]
    assert payload is not None and "cursor" not in payload and "since" not in payload


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("tool", "arguments", "key", "ceiling"),
    [
        ("telegram_discover_channels", {"query": "q", "limit": 999}, "limit", 50),
        ("telegram_list_sync_runs", {"limit": 999}, "limit", 100),
        (
            "telegram_preview_channel",
            {"channel": "jobfeed", "since": "2026-11-01T00:00:00Z", "limit": 999},
            "limit",
            200,
        ),
        ("telegram_find_exact_reposts", {"content_hash": "ab", "limit": 999}, "limit", 50),
    ],
)
async def test_other_limits_are_clamped(
    reader: RecordingReader, tool: str, arguments: dict[str, Any], key: str, ceiling: int
) -> None:
    await _call(reader, tool, arguments)
    assert reader.calls[0][2][key] == ceiling  # type: ignore[index]


@pytest.mark.asyncio
async def test_batch_search_rejects_oversized_batches_before_any_reader_call(
    reader: RecordingReader,
) -> None:
    with pytest.raises(Exception, match="At most 3 searches"):
        await _call(reader, "telegram_batch_search_messages", {"searches": [{"query": "q"}] * 4})
    assert reader.calls == []


@pytest.mark.asyncio
async def test_batch_search_splits_the_result_budget(reader: RecordingReader) -> None:
    await _call(
        reader,
        "telegram_batch_search_messages",
        {"searches": [{"query": "a", "limit": 500}, {"query": "b"}]},
    )
    limits = [item["limit"] for item in reader.calls[0][2]["searches"]]  # type: ignore[index]
    assert limits == [25, 25]


@pytest.mark.asyncio
async def test_channel_refs_are_normalised_and_invites_are_rejected(
    reader: RecordingReader,
) -> None:
    await _call(reader, "telegram_get_channel", {"channel": "https://t.me/JobFeed"})
    assert reader.calls[0][1] == "/v1/channels/jobfeed"
    with pytest.raises(Exception, match="public Telegram channel"):
        await _call(reader, "telegram_get_channel", {"channel": "https://t.me/+privateInvite"})
    assert len(reader.calls) == 1
