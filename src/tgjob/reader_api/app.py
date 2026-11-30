from collections import defaultdict, deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from time import monotonic
from typing import Any

import structlog
import uvicorn
from fastapi import FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy import func, select, text
from starlette.middleware.trustedhost import TrustedHostMiddleware

from tgjob.common.datetime_utils import to_rfc3339
from tgjob.common.errors import AppError
from tgjob.common.logging import configure_logging
from tgjob.common.metrics import DISCOVERY_REQUESTS, SEARCH_DURATION, SEARCH_REQUESTS
from tgjob.common.pagination import decode_cursor, encode_cursor
from tgjob.common.security import harden_file_permissions
from tgjob.db.engine import create_engine, session_factory
from tgjob.db.maintenance import sqlite_path_from_url
from tgjob.db.models import Channel, ChannelSyncResult, Message, SchemaMetadata, SyncRun
from tgjob.reader_api.auth import ReaderAuthMiddleware
from tgjob.reader_api.middleware import RequestContextMiddleware, request_id_var
from tgjob.reader_api.schemas import BatchSearchRequest, PreviewRequest
from tgjob.registry.service import RegistryService
from tgjob.search.models import SearchQuery
from tgjob.search.service import SearchService
from tgjob.settings import ReaderSettings, get_reader_settings
from tgjob.telegram.discovery import DiscoveryService
from tgjob.telegram.normalizer import normalize_message
from tgjob.telegram.readonly_client import PublicTelegramReader
from tgjob.telegram.sync_service import SyncRequest, SyncService
from tgjob.version import API_VERSION, MCP_API_VERSION, __version__


class SlidingRateLimiter:
    def __init__(self) -> None:
        self._events: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str, limit: int, period: float = 60.0) -> None:
        now = monotonic()
        events = self._events[key]
        while events and events[0] <= now - period:
            events.popleft()
        if len(events) >= limit:
            raise AppError("RATE_LIMITED", "Too many requests; retry later.", 429)
        events.append(now)


def create_app(
    settings: ReaderSettings | None = None,
    reader: PublicTelegramReader | None = None,
) -> FastAPI:
    config = settings or get_reader_settings()
    engine = create_engine(config.database_url)
    sessions = session_factory(engine)
    if reader is not None:
        telegram_reader = reader
    elif config.app_env == "demo":
        from tgjob.demo.dataset import build_demo_reader

        telegram_reader = build_demo_reader()
    else:
        # Imported lazily: the demo image deliberately ships without the Telethon `reader` extra.
        from tgjob.telegram.client import TelethonPublicReader

        telegram_reader = TelethonPublicReader(config)
    registry = RegistryService(sessions)
    search = SearchService(sessions, config.cursor_secret())
    sync = SyncService(telegram_reader, sessions, config)
    discovery = DiscoveryService(telegram_reader, sessions)
    limiter = SlidingRateLimiter()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        await _connect_reader(telegram_reader)
        await sync.recover_interrupted()
        _harden_runtime_files(config)
        sync.start_worker()
        if config.app_env == "demo":
            from tgjob.demo.seed import seed_demo_if_needed

            await seed_demo_if_needed(sessions, sync)
        yield
        await sync.shutdown()
        await _disconnect_reader(telegram_reader)
        try:
            async with engine.begin() as connection:
                await connection.execute(text("PRAGMA wal_checkpoint(TRUNCATE)"))
        finally:
            await engine.dispose()

    app = FastAPI(
        title="Telegram Job Reader",
        version=__version__,
        docs_url=None if config.app_env == "production" else "/docs",
        redoc_url=None,
        lifespan=lifespan,
    )
    app.state.engine = engine
    app.state.sessions = sessions
    app.state.reader = telegram_reader
    app.state.registry = registry
    app.state.search = search
    app.state.sync = sync
    app.add_middleware(ReaderAuthMiddleware, settings=config)
    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=config.trusted_hosts)

    @app.exception_handler(AppError)
    async def app_error(_: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            {
                "error": {
                    "code": exc.code,
                    "message": exc.message,
                    "request_id": request_id_var.get(),
                }
            },
            status_code=exc.status_code,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            {
                "error": {
                    "code": "VALIDATION_ERROR",
                    "message": "Request validation failed.",
                    "request_id": request_id_var.get(),
                }
            },
            status_code=422,
        )

    @app.exception_handler(Exception)
    async def unexpected_error(_: Request, exc: Exception) -> JSONResponse:
        structlog.get_logger().exception("unhandled_http_error", error_type=type(exc).__name__)
        return JSONResponse(
            {
                "error": {
                    "code": "INTERNAL_ERROR",
                    "message": "Internal service error.",
                    "request_id": request_id_var.get(),
                }
            },
            status_code=500,
        )

    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "service": "telegram-job-reader",
            "version": __version__,
        }

    @app.get("/ready")
    async def ready() -> JSONResponse:
        database = "ok"
        try:
            async with sessions() as session:
                await session.execute(select(1))
        except Exception:
            database = "error"
        payload = {
            "status": "ok" if database == "ok" else "degraded",
            "database": database,
            "telegram_session_present": config.telegram_session_path.is_file(),
            "telegram_authorized": telegram_reader.authorized,
            "telegram_connected": telegram_reader.connected,
            "sync_worker": sync.state,
            "active_sync_run_id": sync.active_run_id,
            "demo_mode": config.app_env == "demo",
            "version": __version__,
        }
        return JSONResponse(payload, status_code=200 if database == "ok" else 503)

    @app.get("/version")
    async def version() -> dict[str, str]:
        async with sessions() as session:
            schema = await session.get(SchemaMetadata, "schema_version")
        return {
            "service": "telegram-job-reader",
            "version": __version__,
            "api_version": API_VERSION,
            "db_schema_version": schema.value if schema else "unknown",
            "mcp_api_version": MCP_API_VERSION,
        }

    @app.get("/metrics")
    async def metrics() -> Response:
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    @app.get("/v1/channels")
    async def list_channels(
        category: str | None = None,
        region: str | None = None,
        enabled: bool | None = True,
        limit: int = Query(default=100, ge=1, le=200),
        cursor: str | None = Query(default=None, max_length=4096),
    ) -> dict[str, Any]:
        cursor_data = decode_cursor(cursor, config.cursor_secret()) if cursor else {}
        after_id = cursor_data.get("id")
        if cursor and (isinstance(after_id, bool) or not isinstance(after_id, int) or after_id < 1):
            raise AppError("MALFORMED_CURSOR", "The pagination cursor is invalid.")
        channels = await registry.list(
            category=category,
            region=region,
            enabled=enabled,
            limit=limit,
            after_id=after_id,
        )
        has_more = len(channels) > limit
        channels = channels[:limit]
        return {
            "items": [_channel_dto(channel) for channel in channels],
            "has_more": has_more,
            "next_cursor": encode_cursor({"id": channels[-1].id}, config.cursor_secret())
            if has_more
            else None,
        }

    @app.get("/v1/channels/{username}")
    async def get_channel(username: str) -> dict[str, Any]:
        return _channel_dto(await registry.get(username))

    @app.get("/v1/registry/stats")
    async def registry_stats() -> dict[str, Any]:
        stats = await registry.stats()
        now = datetime.now(UTC)
        async with sessions() as session:
            stats["messages_last_24h"] = int(
                await session.scalar(
                    select(func.count(Message.id)).where(
                        Message.date_utc >= now - timedelta(days=1)
                    )
                )
                or 0
            )
            stats["messages_last_7d"] = int(
                await session.scalar(
                    select(func.count(Message.id)).where(
                        Message.date_utc >= now - timedelta(days=7)
                    )
                )
                or 0
            )
            last_sync = await session.scalar(select(SyncRun).order_by(SyncRun.created_at.desc()))
        stats["last_sync"] = _sync_dto(last_sync, sync) if last_sync else None
        stats["channels_deferred"] = last_sync.channels_deferred if last_sync else 0
        return stats

    @app.get("/v1/messages/search")
    async def search_messages(
        query: str | None = Query(default=None, max_length=1000),
        keywords_any: list[str] = Query(default=[]),
        keywords_all: list[str] = Query(default=[]),
        phrases: list[str] = Query(default=[]),
        channels: list[str] = Query(default=[]),
        categories: list[str] = Query(default=[]),
        regions: list[str] = Query(default=[]),
        since: datetime | None = None,
        until: datetime | None = None,
        limit: int = Query(default=50, ge=1, le=200),
        cursor: str | None = Query(default=None, max_length=4096),
        sort: str = "newest",
    ) -> dict[str, Any]:
        request = SearchQuery(
            query=query,
            keywords_any=keywords_any,
            keywords_all=keywords_all,
            phrases=phrases,
            channels=channels,
            categories=categories,
            regions=regions,
            since=since,
            until=until,
            limit=limit,
            cursor=cursor,
            sort=sort,
        )
        return await _search_response(search, request, config.max_message_response_chars)

    @app.post("/v1/messages/search")
    async def search_messages_post(query: SearchQuery) -> dict[str, Any]:
        return await _search_response(search, query, config.max_message_response_chars)

    @app.post("/v1/messages/search/batch")
    async def batch_search(payload: BatchSearchRequest) -> dict[str, Any]:
        if len(payload.searches) > config.mcp_max_batch_searches:
            raise AppError("RESULT_LIMIT_EXCEEDED", "Too many batch search groups.")
        per_search_limit = max(1, config.mcp_max_search_results // len(payload.searches))
        results = []
        for item in payload.searches:
            query = SearchQuery.model_validate(
                {
                    **item.model_dump(exclude={"id"}),
                    "limit": min(item.limit, per_search_limit),
                }
            )
            results.append(
                {
                    "id": item.id,
                    **(await _search_response(search, query, config.max_message_response_chars)),
                }
            )
        return {"results": results}

    @app.get("/v1/channels/{username}/messages")
    async def channel_messages(
        username: str,
        since: datetime | None = None,
        until: datetime | None = None,
        limit: int = Query(default=50, ge=1, le=200),
        cursor: str | None = None,
    ) -> dict[str, Any]:
        channel = await registry.get(username)
        query = SearchQuery(
            channels=[channel.username], since=since, until=until, limit=limit, cursor=cursor
        )
        return await _search_response(search, query, config.max_message_response_chars)

    @app.get("/v1/messages/reposts/{content_hash}")
    async def exact_reposts(
        content_hash: str, limit: int = Query(default=50, ge=1, le=200)
    ) -> dict[str, Any]:
        return {"items": await search.exact_reposts(content_hash, limit)}

    @app.get("/v1/messages/{username}/{message_id}")
    async def get_message(username: str, message_id: int) -> dict[str, Any]:
        channel = await registry.get(username)
        async with sessions() as session:
            message = await session.scalar(
                select(Message).where(
                    Message.channel_id == channel.id,
                    Message.telegram_message_id == message_id,
                )
            )
            if message is None:
                raise AppError("MESSAGE_NOT_FOUND", "Cached message was not found.", 404)
            return _stored_message_dto(channel, message)

    @app.post("/v1/sync", status_code=202)
    async def start_sync(payload: SyncRequest) -> dict[str, str]:
        limiter.check("sync", config.sync_queue_max_size)
        run = await sync.enqueue(payload)
        return {"run_id": run.id, "status": run.status}

    @app.get("/v1/sync/{run_id}")
    async def get_sync(run_id: str) -> dict[str, Any]:
        run = await sync.get_run(run_id)
        async with sessions() as session:
            result_rows = list(
                (
                    await session.execute(
                        select(ChannelSyncResult, Channel.username)
                        .join(Channel, Channel.id == ChannelSyncResult.channel_id)
                        .where(ChannelSyncResult.sync_run_id == run_id)
                        .order_by(ChannelSyncResult.id)
                    )
                ).all()
            )
        results = [result for result, _ in result_rows]
        dto = _sync_dto(run, sync)
        dto["truncated_channels"] = sum(item.truncated for item in results)
        errors = [
            {
                "channel": username,
                "status": item.status,
                "type": item.error_type,
                "message": item.error_message,
                "flood_wait_seconds": item.flood_wait_seconds,
            }
            for item, username in result_rows
            if item.error_type
        ]
        dto["errors"] = errors[:20]
        dto["error_count"] = len(errors)
        dto["errors_truncated"] = len(errors) > 20
        return dto

    @app.get("/v1/sync")
    async def list_sync(
        limit: int = Query(default=20, ge=1, le=100),
        cursor: str | None = Query(default=None, max_length=4096),
    ) -> dict[str, Any]:
        cursor_data = decode_cursor(cursor, config.cursor_secret()) if cursor else None
        after = None
        if cursor_data:
            try:
                after = (
                    datetime.fromisoformat(str(cursor_data["date"]).replace("Z", "+00:00")),
                    str(cursor_data["id"]),
                )
            except (KeyError, ValueError) as exc:
                raise AppError("MALFORMED_CURSOR", "The pagination cursor is invalid.") from exc
        runs = await sync.list_runs(limit, after)
        has_more = len(runs) > limit
        runs = runs[:limit]
        next_cursor = None
        if has_more and runs:
            next_cursor = encode_cursor(
                {"date": to_rfc3339(runs[-1].created_at), "id": runs[-1].id},
                config.cursor_secret(),
            )
        return {
            "items": [_sync_dto(run, sync) for run in runs],
            "has_more": has_more,
            "next_cursor": next_cursor,
        }

    @app.get("/v1/discovery/channels")
    async def discover_channels(
        query: str = Query(min_length=1, max_length=200),
        limit: int = Query(default=20, ge=1, le=50),
    ) -> dict[str, Any]:
        limiter.check("discovery", 10)
        DISCOVERY_REQUESTS.inc()
        return {
            "items": [_public_channel_dto(item) for item in await discovery.search(query, limit)]
        }

    async def build_preview(username: str, payload: PreviewRequest) -> dict[str, Any]:
        limiter.check("preview", 10)
        public = await telegram_reader.resolve_public_channel(username)
        items = []
        async for message in telegram_reader.fetch_public_messages(
            public, payload.since, payload.until, payload.limit
        ):
            normalized = normalize_message(message)
            items.append(
                {
                    "channel": _public_channel_dto(public),
                    "message_id": message.message_id,
                    "date_utc": to_rfc3339(message.date_utc),
                    "text": normalized.text[: config.max_message_response_chars],
                    "text_truncated": len(normalized.text) > config.max_message_response_chars,
                    "urls": normalized.urls,
                    "mentions": normalized.mentions,
                    "hashtags": normalized.hashtags,
                    "content_hash": normalized.content_hash,
                }
            )
        return {"items": items, "cached": False}

    @app.post("/v1/preview/{username}")
    async def preview_channel(username: str, payload: PreviewRequest) -> dict[str, Any]:
        return await build_preview(username, payload)

    @app.get("/v1/preview/{username}")
    async def preview_channel_get(
        username: str,
        since: datetime,
        until: datetime | None = None,
        limit: int = Query(default=200, ge=1, le=200),
    ) -> dict[str, Any]:
        return await build_preview(
            username,
            PreviewRequest(since=since, until=until, limit=limit),
        )

    return app


async def _connect_reader(reader: PublicTelegramReader) -> None:
    method = getattr(reader, "connect", None)
    if method:
        await method()


async def _disconnect_reader(reader: PublicTelegramReader) -> None:
    method = getattr(reader, "disconnect", None)
    if method:
        await method()


def _harden_runtime_files(settings: ReaderSettings) -> None:
    directory = settings.telegram_session_path.parent
    targets = [(directory, True), (settings.telegram_session_path, False)]
    try:
        targets.append((sqlite_path_from_url(settings.database_url), False))
    except ValueError:
        pass
    for path, is_directory in targets:
        if path.exists() and not harden_file_permissions(path, directory=is_directory):
            structlog.get_logger().warning("file_permissions_not_hardened", path_kind="data")


async def _search_response(
    service: SearchService, query: SearchQuery, max_chars: int
) -> dict[str, Any]:
    SEARCH_REQUESTS.inc()
    with SEARCH_DURATION.time():
        page = await service.search(query)
    for item in page.items:
        text_value = item["text"]
        item["text"] = text_value[:max_chars]
        item["text_truncated"] = len(text_value) > max_chars
    return {"items": page.items, "next_cursor": page.next_cursor, "has_more": page.has_more}


def _channel_dto(channel: Channel) -> dict[str, Any]:
    return {
        "telegram_id": channel.telegram_id,
        "username": channel.username,
        "title": channel.title,
        "broadcast": channel.broadcast,
        "megagroup": channel.megagroup,
        "verified": channel.verified,
        "scam": channel.scam,
        "fake": channel.fake,
        "enabled": channel.enabled,
        "categories": channel.categories,
        "regions": channel.regions,
        "source_type": channel.source_type,
        "trust_label": channel.trust_label,
        "notes": channel.notes,
        "last_synced_at": to_rfc3339(channel.last_synced_at),
        "sync_error": channel.sync_error,
    }


def _public_channel_dto(channel: Any) -> dict[str, Any]:
    return {
        key: getattr(channel, key)
        for key in (
            "telegram_id",
            "username",
            "title",
            "broadcast",
            "megagroup",
            "verified",
            "scam",
            "fake",
        )
    }


def _stored_message_dto(channel: Channel, message: Message) -> dict[str, Any]:
    return {
        "channel": _channel_dto(channel),
        "message_id": message.telegram_message_id,
        "date_utc": to_rfc3339(message.date_utc),
        "edit_date_utc": to_rfc3339(message.edit_date_utc),
        "text": message.text,
        "text_truncated": False,
        "permalink": message.permalink,
        "views": message.views,
        "forwards": message.forwards,
        "replies_count": message.replies_count,
        "post_author": message.post_author,
        "forward_origin": {
            "name": message.forward_origin_name,
            "channel_id": message.forward_origin_channel_id,
        },
        "urls": message.urls,
        "mentions": message.mentions,
        "hashtags": message.hashtags,
        "has_media": message.has_media,
        "media_type": message.media_type,
        "content_hash": message.content_hash,
    }


def _sync_dto(run: SyncRun, service: SyncService) -> dict[str, Any]:
    return {
        "run_id": run.id,
        "status": run.status,
        "started_at": to_rfc3339(run.started_at),
        "finished_at": to_rfc3339(run.finished_at),
        "channels_requested": run.channels_requested,
        "channels_completed": run.channels_completed,
        "channels_failed": run.channels_failed,
        "channels_deferred": run.channels_deferred,
        "messages_fetched": run.messages_fetched,
        "messages_inserted": run.messages_inserted,
        "messages_updated": run.messages_updated,
        "flood_wait_seconds": run.flood_wait_seconds,
        "current_channel": service.current_channel if service.active_run_id == run.id else None,
    }


def run() -> None:
    settings = get_reader_settings()
    configure_logging(settings.log_level, "tg-reader")
    uvicorn.run(
        create_app(settings),
        host=settings.reader_host,
        port=settings.reader_port,
        log_config=None,
        access_log=False,
    )
