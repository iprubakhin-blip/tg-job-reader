import httpx
import pytest
from pydantic import SecretStr

from tgjob.common.errors import AppError
from tgjob.mcp_gateway.reader_client import ReaderClient
from tgjob.settings import GatewaySettings


def _client(handler: httpx.MockTransport) -> ReaderClient:
    settings = GatewaySettings(
        app_env="test",
        reader_base_url="http://reader.internal",
        reader_internal_token=SecretStr("reader-secret"),
        _env_file=None,
    )
    return ReaderClient(settings, transport=handler)


@pytest.mark.asyncio
async def test_sends_internal_bearer_and_returns_json() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"items": []})

    client = _client(httpx.MockTransport(handler))
    assert await client.get("/v1/channels", {"limit": 1}) == {"items": []}
    assert await client.post("/v1/sync", {"since": "x"}) == {"items": []}
    await client.close()
    assert all(r.headers["authorization"] == "Bearer reader-secret" for r in seen)
    assert [r.method for r in seen] == ["GET", "POST"]


@pytest.mark.asyncio
async def test_reader_error_body_is_mapped_without_leaking_transport_details() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            404, json={"error": {"code": "CHANNEL_NOT_FOUND", "message": "not found"}}
        )

    with pytest.raises(AppError) as caught:
        await _client(httpx.MockTransport(handler)).get("/v1/channels/none")
    assert (caught.value.code, caught.value.status_code) == ("CHANNEL_NOT_FOUND", 404)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, content=b"<html>proxy error</html>"),
        httpx.Response(200, json=["not", "an", "object"]),
    ],
)
async def test_invalid_reader_payloads_become_502(response: httpx.Response) -> None:
    client = _client(httpx.MockTransport(lambda request: response))
    with pytest.raises(AppError) as caught:
        await client.get("/v1/channels")
    assert (caught.value.code, caught.value.status_code) == ("READER_INVALID_RESPONSE", 502)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("exc", "code"),
    [
        (httpx.ReadTimeout("slow"), "READER_TIMEOUT"),
        (httpx.ConnectError("connection refused at 10.0.0.5"), "READER_UNAVAILABLE"),
    ],
)
async def test_transport_failures_are_sanitised(exc: Exception, code: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise exc

    with pytest.raises(AppError) as caught:
        await _client(httpx.MockTransport(handler)).get("/v1/channels")
    assert caught.value.code == code
    assert caught.value.status_code == 503
    assert "10.0.0.5" not in caught.value.message
