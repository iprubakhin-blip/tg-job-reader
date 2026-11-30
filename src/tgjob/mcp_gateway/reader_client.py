from typing import Any

import httpx

from tgjob.common.errors import AppError
from tgjob.mcp_gateway.middleware import gateway_request_id
from tgjob.settings import GatewaySettings


class ReaderClient:
    def __init__(
        self, settings: GatewaySettings, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        headers: dict[str, str] = {}
        if settings.reader_internal_token:
            headers["Authorization"] = f"Bearer {settings.reader_internal_token.get_secret_value()}"
        self._client = httpx.AsyncClient(
            base_url=settings.reader_base_url,
            headers=headers,
            timeout=settings.http_client_timeout_seconds,
            transport=transport,
        )

    async def close(self) -> None:
        await self._client.aclose()

    async def get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        return await self._request("GET", path, params=params)

    async def post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._request("POST", path, json=payload)

    async def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        request_id = gateway_request_id.get()
        if request_id:
            kwargs.setdefault("headers", {})["X-Request-ID"] = request_id
        try:
            response = await self._client.request(method, path, **kwargs)
        except httpx.TimeoutException as exc:
            raise AppError("READER_TIMEOUT", "The private reader timed out.", 503) from exc
        except httpx.HTTPError as exc:
            raise AppError("READER_UNAVAILABLE", "The private reader is unavailable.", 503) from exc
        try:
            payload = response.json()
        except ValueError as exc:
            raise AppError(
                "READER_INVALID_RESPONSE", "The private reader returned invalid data.", 502
            ) from exc
        if response.is_error:
            error = payload.get("error", {}) if isinstance(payload, dict) else {}
            raise AppError(
                str(error.get("code", "READER_ERROR")),
                str(error.get("message", "The private reader rejected the request.")),
                response.status_code,
            )
        if not isinstance(payload, dict):
            raise AppError(
                "READER_INVALID_RESPONSE", "The private reader returned invalid data.", 502
            )
        return payload
