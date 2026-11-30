"""Public HTTP surface: minimal readiness, fail-closed auth, diagnostics behind auth."""

import json
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from tgjob.mcp_gateway.server import create_app as create_gateway
from tgjob.reader_api.app import create_app as create_reader
from tgjob.settings import GatewaySettings, ReaderSettings

BEARER_VALUE = "gateway-BEARER_VALUE-for-tests"
DIAGNOSTICS = {
    "status": "ok",
    "database": "ok",
    "session_present": True,
    "authorized": True,
    "connected": True,
    "sync_worker": "running",
    "active_sync_run_id": "run-secret-id",
}


class StubReader:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail

    async def get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if self.fail:
            raise RuntimeError("tg-reader:8001 refused C:\\data\\telegram.session")
        return dict(DIAGNOSTICS)

    async def post(self, path: str, payload: object) -> dict[str, Any]:
        return {}

    async def close(self) -> None:
        return None


def _gateway(*, fail: bool = False, BEARER_VALUE: str | None = BEARER_VALUE) -> httpx.AsyncClient:
    settings = GatewaySettings(
        app_env="test",
        mcp_auth_token=SecretStr(BEARER_VALUE) if BEARER_VALUE else None,
        _env_file=None,
    )
    app = create_gateway(settings, StubReader(fail=fail))  # type: ignore[arg-type]
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


@pytest.mark.asyncio
async def test_gateway_ready_is_minimal_and_leaks_no_reader_diagnostics() -> None:
    async with _gateway() as client:
        response = await client.get("/ready")
    assert response.status_code == 200
    assert set(response.json()) == {"status", "service", "version"}
    assert "run-secret-id" not in response.text
    assert "session_present" not in response.text


@pytest.mark.asyncio
async def test_gateway_ready_degraded_hides_the_failure_reason() -> None:
    async with _gateway(fail=True) as client:
        response = await client.get("/ready")
    assert response.status_code == 503
    assert response.json()["status"] == "degraded"
    assert set(response.json()) == {"status", "service", "version"}
    assert "telegram.session" not in response.text
    assert "tg-reader" not in response.text


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/health", "/version"])
async def test_gateway_probe_endpoints_are_public_and_tiny(path: str) -> None:
    async with _gateway() as client:
        response = await client.get(path)
    assert response.status_code == 200
    assert set(response.json()) <= {"status", "service", "version"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "headers",
    [{}, {"Authorization": "Bearer wrong"}, {"Authorization": "Basic " + BEARER_VALUE}],
)
async def test_mcp_endpoint_rejects_missing_or_wrong_credentials(headers: dict[str, str]) -> None:
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    async with _gateway() as client:
        response = await client.post(
            "/mcp",
            content=json.dumps(body),
            headers={"content-type": "application/json", "accept": "application/json", **headers},
        )
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "UNAUTHORIZED"


@pytest.mark.asyncio
async def test_demo_gateway_without_a_token_is_not_open(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("READER_INTERNAL_TOKEN", "MCP_AUTH_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(ValueError, match="Missing demo secrets"):
        GatewaySettings(app_env="demo", _env_file=None)


@pytest.mark.asyncio
async def test_reader_diagnostics_require_authentication(
    db_runtime: tuple[str, AsyncEngine, async_sessionmaker[AsyncSession]],
) -> None:
    url, _, _ = db_runtime
    settings = ReaderSettings(
        app_env="demo",
        database_url=url,
        reader_internal_token=SecretStr("reader-internal"),
        cursor_signing_secret=SecretStr("cursor"),
        trusted_hosts=["testserver"],
        _env_file=None,
    )
    app = create_reader(settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            for path in ("/health", "/ready", "/v1/channels"):
                anonymous = await client.get(path)
                assert anonymous.status_code == 401, path
                assert "database" not in anonymous.text
            detailed = await client.get(
                "/ready", headers={"Authorization": "Bearer reader-internal"}
            )
    assert detailed.status_code == 200
    assert detailed.json()["database"] == "ok"
