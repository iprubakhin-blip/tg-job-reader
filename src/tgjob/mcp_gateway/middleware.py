import re
import uuid
from contextvars import ContextVar
from time import monotonic

import structlog
from starlette.types import ASGIApp, Message, Receive, Scope, Send

gateway_request_id: ContextVar[str] = ContextVar("gateway_request_id", default="")
VALID_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


class GatewayRequestContext:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        incoming = next(
            (
                value.decode()
                for key, value in scope.get("headers", [])
                if key.lower() == b"x-request-id"
            ),
            "",
        )
        request_id = incoming if VALID_REQUEST_ID.fullmatch(incoming) else str(uuid.uuid4())
        token = gateway_request_id.set(request_id)
        structlog.contextvars.bind_contextvars(request_id=request_id)
        started = monotonic()

        content_length = next(
            (value for key, value in scope.get("headers", []) if key.lower() == b"content-length"),
            b"0",
        )
        if content_length.isdigit() and int(content_length) > 2_000_000:
            body = (
                b'{"error":{"code":"RESULT_LIMIT_EXCEEDED","message":"Request body is too large."}}'
            )
            await send(
                {
                    "type": "http.response.start",
                    "status": 413,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"content-length", str(len(body)).encode()),
                        (b"x-request-id", request_id.encode()),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": body})
            gateway_request_id.reset(token)
            structlog.contextvars.unbind_contextvars("request_id")
            return

        async def send_with_id(message: Message) -> None:
            if message["type"] == "http.response.start":
                message.setdefault("headers", []).append((b"x-request-id", request_id.encode()))
                structlog.get_logger().info(
                    "http_request",
                    method=scope.get("method"),
                    path=scope.get("path"),
                    status_code=message.get("status"),
                    duration_ms=round((monotonic() - started) * 1000, 2),
                )
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        finally:
            gateway_request_id.reset(token)
            structlog.contextvars.unbind_contextvars("request_id")
