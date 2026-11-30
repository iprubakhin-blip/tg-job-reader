"""End-to-end check of a RUNNING demo stack over the real MCP protocol (Streamable HTTP).

No REST shortcuts for the protocol checks: initialize, tools/list and tools/call go through
the official `mcp` client SDK. Plain HTTP is used only for the unauthenticated probes
(readiness shape, 401 on missing/wrong credentials), where a raw request is the point.

    MCP_AUTH_TOKEN=... python scripts/e2e_demo_mcp.py --base-url http://127.0.0.1:8000
"""

import argparse
import asyncio
import json
import os
import sys
import time
from typing import Any

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

EXPECTED_TOOLS = {
    "telegram_health",
    "telegram_registry_stats",
    "telegram_list_channels",
    "telegram_get_channel",
    "telegram_discover_channels",
    "telegram_preview_channel",
    "telegram_start_sync",
    "telegram_get_sync_status",
    "telegram_list_sync_runs",
    "telegram_search_messages",
    "telegram_batch_search_messages",
    "telegram_get_message",
    "telegram_recent_messages",
    "telegram_find_exact_reposts",
}
REPOST_PHRASE = "Remote Angular and Node.js developer role"
TERMINAL = {"completed", "partial", "failed", "interrupted"}


class SmokeFailure(Exception):
    pass


def check(condition: object, message: str) -> None:
    if not condition:
        raise SmokeFailure(message)
    print(f"  ok  {message}")


def wait_until_ready(base_url: str, timeout: float) -> None:
    deadline = time.monotonic() + timeout
    last = "no response"
    while time.monotonic() < deadline:
        try:
            response = httpx.get(f"{base_url}/ready", timeout=5)
            if response.status_code == 200:
                body = response.json()
                check(
                    set(body) == {"status", "service", "version"} and body["status"] == "ok",
                    "public /ready exposes only {status, service, version}",
                )
                return
            last = f"HTTP {response.status_code}"
        except httpx.HTTPError as exc:
            last = type(exc).__name__
        time.sleep(2)
    raise SmokeFailure(f"gateway not ready within {timeout:.0f}s (last: {last})")


def check_unauthorised_http(base_url: str) -> None:
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    headers = {"content-type": "application/json", "accept": "application/json, text/event-stream"}
    for label, extra in (
        ("no credentials", {}),
        ("wrong bearer token", {"authorization": "Bearer definitely-wrong"}),
    ):
        response = httpx.post(
            f"{base_url}/mcp", json=body, headers={**headers, **extra}, timeout=10
        )
        check(response.status_code == 401, f"/mcp rejects {label} with 401")
        check("tools" not in response.text, f"/mcp 401 body for {label} contains no tool data")


async def check_unauthorised_mcp_client(base_url: str) -> None:
    async def attempt() -> None:
        headers = {"Authorization": "Bearer definitely-wrong"}
        async with streamablehttp_client(f"{base_url}/mcp", headers=headers) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()

    try:
        await asyncio.wait_for(attempt(), timeout=20)
    except TimeoutError as exc:
        raise SmokeFailure("MCP client with a wrong token hung instead of being rejected") from exc
    except Exception as exc:
        if not _is_unauthorized(exc):
            raise SmokeFailure(
                f"wrong-token MCP client failed for another reason: {type(exc).__name__}"
            ) from exc
        print("  ok  real MCP client is rejected with HTTP 401 when it uses a wrong token")
        return
    raise SmokeFailure("MCP client initialised with a wrong token")


def _is_unauthorized(exc: BaseException) -> bool:
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code == 401
    if isinstance(exc, BaseExceptionGroup):
        return any(_is_unauthorized(item) for item in exc.exceptions)
    return False


def payload(result: Any) -> dict[str, Any]:
    if result.isError:
        text = " ".join(getattr(part, "text", "") for part in result.content)
        raise SmokeFailure(f"tool call returned an error: {text[:200]}")
    if result.structuredContent is not None:
        return dict(result.structuredContent)
    return dict(json.loads(result.content[0].text))


async def call(session: ClientSession, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    return payload(await session.call_tool(name, arguments))


def keyset(items: list[dict[str, Any]]) -> list[tuple[str, int]]:
    return [(item["channel"]["username"], item["message_id"]) for item in items]


async def run_protocol_checks(base_url: str, token: str, sync_timeout: float) -> None:
    headers = {"Authorization": f"Bearer {token}"}
    async with streamablehttp_client(f"{base_url}/mcp", headers=headers) as (read, write, _):
        async with ClientSession(read, write) as session:
            init = await session.initialize()
            check(init.serverInfo.name, f"initialize ok (server: {init.serverInfo.name})")

            tools = await session.list_tools()
            names = {tool.name for tool in tools.tools}
            check(
                names == EXPECTED_TOOLS,
                f"tools/list returns exactly the {len(names)} allowed tools",
            )

            health = await call(session, "telegram_health", {})
            check(
                health.get("demo_mode") is True, "telegram_health reports demo_mode (authenticated)"
            )
            check(health.get("database") == "ok", "telegram_health reports database ok")

            channels = await call(session, "telegram_list_channels", {})
            check(len(channels["items"]) == 5, "5 synthetic channels are registered")

            reposts_search = await call(
                session, "telegram_search_messages", {"phrases": [REPOST_PHRASE], "limit": 10}
            )
            hits = reposts_search["items"]
            check(len(hits) == 2, "phrase search finds the repost in exactly two channels")
            check(
                len({hit["channel"]["username"] for hit in hits}) == 2,
                "the two hits are in different channels",
            )

            full = await call(
                session,
                "telegram_search_messages",
                {"keywords_any": ["Python"], "categories": ["python"], "limit": 50},
            )
            expected = keyset(full["items"])
            check(len(expected) >= 2, f"unpaginated search returns {len(expected)} python posts")
            collected: list[tuple[str, int]] = []
            cursor: str | None = None
            for _ in range(len(expected) + 2):
                args: dict[str, Any] = {
                    "keywords_any": ["Python"],
                    "categories": ["python"],
                    "limit": 1,
                }
                if cursor:
                    args["cursor"] = cursor
                page = await call(session, "telegram_search_messages", args)
                collected.extend(keyset(page["items"]))
                cursor = page["next_cursor"]
                if not page["has_more"]:
                    break
            check(len(collected) == len(set(collected)), "pagination never repeats a message")
            check(collected == expected, "limit=1 pagination reproduces the unpaginated order")

            reposts = await call(
                session,
                "telegram_find_exact_reposts",
                {"content_hash": hits[0]["content_hash"]},
            )
            check(len(reposts["items"]) == 2, "exact-repost detection returns both copies")

            tampered = await session.call_tool(
                "telegram_search_messages", {"query": "python", "cursor": "not-a-valid-cursor"}
            )
            check(tampered.isError, "a forged pagination cursor is rejected")

            invite = await session.call_tool(
                "telegram_get_channel", {"channel": "https://t.me/+PrivateInviteHash"}
            )
            check(invite.isError, "private invite links are rejected by the gateway")

            runs = await call(session, "telegram_list_sync_runs", {"limit": 5})
            check(
                any(run["status"] == "completed" for run in runs["items"]),
                "the seed bootstrap sync is recorded as completed",
            )

            since = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 86400))
            started = await call(
                session, "telegram_start_sync", {"since": since, "mode": "incremental"}
            )
            run_id = started["run_id"]
            deadline = time.monotonic() + sync_timeout
            status: dict[str, Any] = {}
            while time.monotonic() < deadline:
                status = await call(session, "telegram_get_sync_status", {"run_id": run_id})
                if status["status"] in TERMINAL:
                    break
                await asyncio.sleep(1)
            check(status.get("status") == "completed", f"sync {run_id[:8]} reached 'completed'")
            check(status["channels_failed"] == 0, "sync run reports zero failed channels")
            check(status["channels_requested"] == 5, "sync run covered all five demo channels")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--ready-timeout", type=float, default=120)
    parser.add_argument("--sync-timeout", type=float, default=60)
    args = parser.parse_args()
    token = os.environ.get("MCP_AUTH_TOKEN", "")
    if not token:
        print("MCP_AUTH_TOKEN is required", file=sys.stderr)
        return 2
    base_url = args.base_url.rstrip("/")
    try:
        print("readiness")
        wait_until_ready(base_url, args.ready_timeout)
        print("unauthorised access")
        check_unauthorised_http(base_url)
        asyncio.run(check_unauthorised_mcp_client(base_url))
        print("MCP protocol (initialize, tools/list, tools/call)")
        asyncio.run(
            asyncio.wait_for(run_protocol_checks(base_url, token, args.sync_timeout), timeout=240)
        )
    except SmokeFailure as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1
    except TimeoutError:
        print("FAILED: overall MCP protocol run timed out", file=sys.stderr)
        return 1
    print("MCP end-to-end smoke test passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
