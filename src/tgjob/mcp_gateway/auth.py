from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send

from tgjob.common.security import constant_time_token_match
from tgjob.settings import GatewaySettings


class MCPBearerAuth:
    def __init__(self, app: ASGIApp, settings: GatewaySettings) -> None:
        self.app = app
        self.settings = settings

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("path") in {"/health", "/ready", "/version"}:
            await self.app(scope, receive, send)
            return
        expected = self.settings.mcp_auth_token
        if expected is None and self.settings.app_env in {"development", "test"}:
            await self.app(scope, receive, send)
            return
        scheme, _, value = Headers(scope=scope).get("authorization", "").partition(" ")
        if scheme.casefold() == "bearer" and constant_time_token_match(expected, value):
            await self.app(scope, receive, send)
            return
        body = b'{"error":{"code":"UNAUTHORIZED","message":"Invalid bearer token."}}'
        await send(
            {
                "type": "http.response.start",
                "status": 401,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})
