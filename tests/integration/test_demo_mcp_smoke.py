import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from tgjob.mcp_gateway.server import create_mcp
from tgjob.reader_api.app import create_app
from tgjob.settings import ReaderSettings


class ASGIReaderClient:
    def __init__(self, client: httpx.AsyncClient, token: str) -> None:
        self._client = client
        self._token = token

    async def get(self, path: str, params: dict[str, object] | None = None) -> dict[str, object]:
        response = await self._client.get(
            path, params=params, headers={"Authorization": f"Bearer {self._token}"}
        )
        response.raise_for_status()
        return response.json()

    async def post(self, path: str, payload: object) -> dict[str, object]:
        response = await self._client.post(
            path, json=payload, headers={"Authorization": f"Bearer {self._token}"}
        )
        response.raise_for_status()
        return response.json()

    async def close(self) -> None:
        await self._client.aclose()


@pytest.mark.asyncio
async def test_demo_mode_seeds_synthetic_data_and_mcp_tools(
    db_runtime: tuple[str, AsyncEngine, async_sessionmaker[AsyncSession]],
) -> None:
    url, _, _sessions = db_runtime
    settings = ReaderSettings(
        app_env="demo",
        database_url=url,
        reader_internal_token=SecretStr("demo-internal"),
        cursor_signing_secret=SecretStr("demo-cursor"),
        trusted_hosts=["testserver"],
        _env_file=None,
    )
    app = create_app(settings)
    transport = httpx.ASGITransport(app=app)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            live = await client.get("/health", headers={"Authorization": "Bearer demo-internal"})
            assert live.status_code == 200
            assert live.json()["status"] == "ok"
            ready = await client.get("/ready", headers={"Authorization": "Bearer demo-internal"})
            assert ready.status_code == 200
            assert ready.json()["demo_mode"] is True
            assert ready.json()["database"] == "ok"

            adapter = ASGIReaderClient(client, "demo-internal")
            mcp = create_mcp(adapter)  # type: ignore[arg-type]
            tools = await mcp.list_tools()
            assert {tool.name for tool in tools} >= {
                "telegram_search_messages",
                "telegram_find_exact_reposts",
                "telegram_list_channels",
                "telegram_start_sync",
                "telegram_health",
            }

            health = await mcp.call_tool("telegram_health", {})
            assert health

            channels = await adapter.get("/v1/channels")
            assert len(channels["items"]) == 5
            search = await adapter.post(
                "/v1/messages/search",
                {"phrases": ["Remote Angular and Node.js developer role"], "limit": 10},
            )
            assert len(search["items"]) == 2
            content_hash = search["items"][0]["content_hash"]
            reposts = await adapter.get(f"/v1/messages/reposts/{content_hash}")
            assert len(reposts["items"]) == 2

            filtered = await adapter.post(
                "/v1/messages/search",
                {"keywords_any": ["Python"], "categories": ["python"], "limit": 1},
            )
            assert filtered["items"]
            assert filtered["has_more"] is True
            second = await adapter.post(
                "/v1/messages/search",
                {
                    "keywords_any": ["Python"],
                    "categories": ["python"],
                    "limit": 1,
                    "cursor": filtered["next_cursor"],
                },
            )
            assert second["items"]
            assert (
                second["items"][0]["message_id"],
                second["items"][0]["channel"]["username"],
            ) != (
                filtered["items"][0]["message_id"],
                filtered["items"][0]["channel"]["username"],
            )


def test_demo_settings_do_not_require_telegram_secrets() -> None:
    settings = ReaderSettings(
        app_env="demo",
        reader_internal_token=SecretStr("demo-internal"),
        cursor_signing_secret=SecretStr("demo-cursor"),
        _env_file=None,
    )
    assert settings.telegram_api_id is None
    assert settings.telegram_api_hash is None


def test_demo_settings_fail_closed_without_service_tokens(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in ("READER_INTERNAL_TOKEN", "CURSOR_SIGNING_SECRET"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(ValueError, match="Missing demo secrets"):
        ReaderSettings(app_env="demo", _env_file=None)
