from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from tgjob.common.security import constant_time_token_match
from tgjob.reader_api.middleware import request_id_var
from tgjob.settings import ReaderSettings


class ReaderAuthMiddleware(BaseHTTPMiddleware):
    def __init__(self, app: object, settings: ReaderSettings) -> None:
        super().__init__(app)  # type: ignore[arg-type]
        self._settings = settings

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        expected = self._settings.reader_internal_token
        if expected is None and self._settings.app_env in {"development", "test"}:
            return await call_next(request)
        scheme, _, value = request.headers.get("authorization", "").partition(" ")
        if scheme.casefold() != "bearer" or not constant_time_token_match(expected, value):
            return JSONResponse(
                {
                    "error": {
                        "code": "UNAUTHORIZED",
                        "message": "Invalid bearer token.",
                        "request_id": request_id_var.get(),
                    }
                },
                status_code=401,
            )
        return await call_next(request)
