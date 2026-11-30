import re
import uuid
from contextvars import ContextVar
from time import monotonic

import structlog
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
request_id_var: ContextVar[str] = ContextVar("request_id", default="")


class RequestContextMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        started = monotonic()
        incoming = request.headers.get("x-request-id", "")
        request_id = incoming if REQUEST_ID_RE.fullmatch(incoming) else str(uuid.uuid4())
        token = request_id_var.set(request_id)
        structlog.contextvars.bind_contextvars(request_id=request_id)
        try:
            content_length = request.headers.get("content-length")
            if content_length and content_length.isdigit() and int(content_length) > 2_000_000:
                return JSONResponse(
                    {
                        "error": {
                            "code": "RESULT_LIMIT_EXCEEDED",
                            "message": "Request body is too large.",
                            "request_id": request_id,
                        }
                    },
                    status_code=413,
                )
            response = await call_next(request)
            response.headers["X-Request-ID"] = request_id
            structlog.get_logger().info(
                "http_request",
                method=request.method,
                path=request.url.path,
                status_code=response.status_code,
                duration_ms=round((monotonic() - started) * 1000, 2),
            )
            return response
        finally:
            request_id_var.reset(token)
            structlog.contextvars.unbind_contextvars("request_id")
