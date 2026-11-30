from datetime import UTC, datetime, timedelta

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from tests.fakes.telegram import FakePublicTelegramReader
from tgjob.common.errors import AppError
from tgjob.db.models import SyncRun
from tgjob.mcp_gateway.reader_client import ReaderClient
from tgjob.reader_api.app import create_app
from tgjob.registry.models import ChannelInput
from tgjob.registry.service import RegistryService
from tgjob.settings import GatewaySettings, ReaderSettings
from tgjob.telegram.entities import PublicChannel, PublicMessage
from tgjob.telegram.sync_service import SyncRequest, SyncService


@pytest.mark.asyncio
async def test_reader_bearer_auth_and_search_api(
    db_runtime: tuple[str, AsyncEngine, async_sessionmaker[AsyncSession]],
) -> None:
    url, _, sessions = db_runtime
    await RegistryService(sessions).add(ChannelInput(username="publicfeed"))
    now = datetime.now(UTC)
    fake = FakePublicTelegramReader(
        [PublicChannel(1, "publicfeed", "Public Feed", True, False)],
        {"publicfeed": [PublicMessage(1, now, "Angular разработчик")]},
    )
    settings = ReaderSettings(
        app_env="test",
        database_url=url,
        reader_internal_token=SecretStr("internal-secret"),
        trusted_hosts=["testserver"],
        _env_file=None,
    )
    sync = SyncService(fake, sessions, settings)
    await sync.run_now(SyncRequest(since=now - timedelta(days=1)))
    await sync.run_now(SyncRequest(since=now - timedelta(hours=12)))
    app = create_app(settings, fake)
    transport = httpx.ASGITransport(app=app)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            denied = await client.get("/health", headers={"Authorization": "Bearer wrong"})
            assert denied.status_code == 401
            response = await client.post(
                "/v1/messages/search",
                headers={"Authorization": "Bearer internal-secret", "X-Request-ID": "test-123"},
                json={"keywords_any": ["Angular"], "limit": 10},
            )
            assert response.status_code == 200
            assert response.headers["x-request-id"] == "test-123"
            assert response.json()["items"][0]["channel"]["username"] == "publicfeed"
            assert response.json()["items"][0]["date_utc"].endswith("Z")

            batch = await client.post(
                "/v1/messages/search/batch",
                headers={"Authorization": "Bearer internal-secret"},
                json={
                    "searches": [
                        {"id": "one", "keywords_any": ["Angular"], "limit": 200},
                        {"id": "two", "keywords_any": ["Angular"], "limit": 200},
                    ]
                },
            )
            assert batch.status_code == 200
            assert sum(len(group["items"]) for group in batch.json()["results"]) <= 200

            first_page = await client.get(
                "/v1/sync",
                headers={"Authorization": "Bearer internal-secret"},
                params={"limit": 1},
            )
            assert first_page.json()["has_more"] is True
            second_page = await client.get(
                "/v1/sync",
                headers={"Authorization": "Bearer internal-secret"},
                params={"limit": 1, "cursor": first_page.json()["next_cursor"]},
            )
            assert second_page.status_code == 200, second_page.text
            assert (
                second_page.json()["items"][0]["run_id"] != first_page.json()["items"][0]["run_id"]
            )


@pytest.mark.asyncio
async def test_restart_marks_stale_runs_interrupted(
    db_runtime: tuple[str, AsyncEngine, async_sessionmaker[AsyncSession]],
) -> None:
    url, _, sessions = db_runtime
    now = datetime.now(UTC)
    async with sessions() as session:
        stale = SyncRun(status="running", requested_since=now, mode="full")
        session.add(stale)
        await session.commit()
        stale_id = stale.id
    settings = ReaderSettings(app_env="test", database_url=url, _env_file=None)
    service = SyncService(FakePublicTelegramReader([], {}), sessions, settings)
    assert await service.recover_interrupted() == 1
    assert (await service.get_run(stale_id)).status == "interrupted"


@pytest.mark.asyncio
async def test_gateway_client_forwards_internal_token_and_sanitizes_errors() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer reader-token"
        if request.url.path == "/ok":
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(
            400,
            json={"error": {"code": "INVALID_CHANNEL_REF", "message": "Public channels only."}},
        )

    settings = GatewaySettings(
        app_env="test",
        reader_base_url="http://reader",
        reader_internal_token=SecretStr("reader-token"),
        _env_file=None,
    )
    client = ReaderClient(settings, httpx.MockTransport(handler))
    try:
        assert await client.get("/ok") == {"ok": True}
        with pytest.raises(AppError) as caught:
            await client.get("/error")
        assert caught.value.code == "INVALID_CHANNEL_REF"
        assert "reader-token" not in str(caught.value)
    finally:
        await client.close()
