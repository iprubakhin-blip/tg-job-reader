import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from time import monotonic
from typing import Literal

import structlog
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tgjob.common.datetime_utils import utc_now
from tgjob.common.errors import AppError, NotFoundError
from tgjob.common.metrics import (
    CHANNEL_SYNC_ERRORS,
    CHANNELS_SYNCED,
    FLOOD_WAIT_SECONDS,
    MESSAGES_FETCHED,
    MESSAGES_INSERTED,
    MESSAGES_UPDATED,
    SYNC_DURATION,
    SYNC_RUNS,
)
from tgjob.db.models import Channel, ChannelSyncResult, SyncRun
from tgjob.db.repositories import upsert_message
from tgjob.settings import ReaderSettings
from tgjob.telegram.channel_ref import normalize_channel_ref
from tgjob.telegram.errors import FloodWaitDeferred
from tgjob.telegram.readonly_client import PublicTelegramReader


class SyncRequest(BaseModel):
    since: datetime
    until: datetime | None = None
    categories: list[str] = Field(default_factory=list, max_length=200)
    regions: list[str] = Field(default_factory=list, max_length=200)
    channels: list[str] = Field(default_factory=list, max_length=200)
    mode: Literal["bootstrap", "full", "incremental", "adhoc"] = "full"

    @field_validator("categories", "regions", "channels", mode="before")
    @classmethod
    def none_as_empty_list(cls, value: object) -> object:
        return [] if value is None else value

    @field_validator("channels")
    @classmethod
    def normalized_channels(cls, values: list[str]) -> list[str]:
        try:
            return [normalize_channel_ref(value) for value in values]
        except AppError as exc:
            raise ValueError(exc.message) from exc

    @field_validator("categories", "regions")
    @classmethod
    def bounded_tags(cls, values: list[str]) -> list[str]:
        result = []
        for value in values:
            value = value.strip().casefold()
            if not value or len(value) > 64:
                raise ValueError("Sync tags must contain 1-64 characters")
            result.append(value)
        return result

    @field_validator("since", "until")
    @classmethod
    def require_aware(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.tzinfo is None:
            raise ValueError("Timezone-aware UTC timestamps are required")
        return value.astimezone(UTC) if value else value

    @model_validator(mode="after")
    def valid_range(self) -> "SyncRequest":
        if self.until and self.since >= self.until:
            raise ValueError("since must be before until")
        return self


@dataclass(slots=True)
class SyncJob:
    run_id: str
    request: SyncRequest
    channel_ids: list[int]


class SyncService:
    def __init__(
        self,
        reader: PublicTelegramReader | None,
        sessions: async_sessionmaker[AsyncSession],
        settings: ReaderSettings,
        sleeper: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._reader = reader
        self._sessions = sessions
        self._settings = settings
        self._sleeper = sleeper
        self._queue: asyncio.Queue[SyncJob | None] = asyncio.Queue(settings.sync_queue_max_size)
        self._enqueue_lock = asyncio.Lock()
        self._task: asyncio.Task[None] | None = None
        self._accepting = True
        self.current_channel: str | None = None
        self.active_run_id: str | None = None

    @property
    def state(self) -> str:
        return "running" if self.active_run_id else "idle"

    async def recover_interrupted(self) -> int:
        now = utc_now()
        async with self._sessions() as session:
            result = await session.execute(
                update(SyncRun)
                .where(SyncRun.status.in_(["running", "queued"]))
                .values(status="interrupted", finished_at=now)
            )
            await session.commit()
            return int(result.rowcount or 0)  # type: ignore[attr-defined]

    def start_worker(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._worker(), name="telegram-sync-worker")

    async def shutdown(self) -> None:
        async with self._enqueue_lock:
            self._accepting = False
            task = self._task
            if task is not None:
                # Admission is now closed, so the sentinel is guaranteed to be
                # queued after every successfully persisted job.
                await self._queue.put(None)
        if task is not None:
            await task
            self._task = None

    async def enqueue(self, request: SyncRequest) -> SyncRun:
        if self._reader is None:
            raise AppError("SYNC_UNAVAILABLE", "This process has no Telegram reader.", 503)
        # Selection and persistence contain await points. Serialize admission so two
        # concurrent requests cannot both observe free queue capacity and create an
        # orphaned queued run before one of their put_nowait calls fails.
        async with self._enqueue_lock:
            if not self._accepting:
                raise AppError("SYNC_UNAVAILABLE", "Sync worker is shutting down.", 503)
            range_end = request.until or utc_now()
            if range_end - request.since > timedelta(days=self._settings.max_sync_days):
                raise AppError(
                    "SYNC_RANGE_TOO_LARGE", "Requested sync range exceeds the configured limit."
                )
            if self._queue.full():
                raise AppError("SYNC_QUEUE_FULL", "The sync queue is full.", 429)
            channels = await self._select_channels(request)
            if not channels:
                raise AppError("NO_CHANNELS", "No enabled registry channels match the request.")
            if len(channels) > self._settings.max_channels_per_sync:
                raise AppError("RESULT_LIMIT_EXCEEDED", "Too many channels requested.")
            run = SyncRun(
                requested_since=request.since,
                requested_until=request.until,
                mode=request.mode,
                channels_requested=len(channels),
            )
            async with self._sessions() as session:
                session.add(run)
                await session.commit()
                await session.refresh(run)
            self._queue.put_nowait(SyncJob(run.id, request, [channel.id for channel in channels]))
            return run

    async def run_now(self, request: SyncRequest) -> SyncRun:
        run = await self.enqueue(request)
        if self._task is None:
            job = await self._queue.get()
            if job is not None:
                await self._execute(job)
                self._queue.task_done()
        else:
            await self._queue.join()
        return await self.get_run(run.id)

    async def get_run(self, run_id: str) -> SyncRun:
        async with self._sessions() as session:
            run = await session.scalar(select(SyncRun).where(SyncRun.id == run_id))
            if run is None:
                raise NotFoundError("SYNC_NOT_FOUND", "Sync run was not found.")
            return run

    async def list_runs(
        self,
        limit: int = 20,
        after: tuple[datetime, str] | None = None,
    ) -> list[SyncRun]:
        statement = (
            select(SyncRun)
            .order_by(SyncRun.created_at.desc(), SyncRun.id.desc())
            .limit(min(limit, 100) + 1)
        )
        if after:
            after_date, after_id = after
            statement = statement.where(
                (SyncRun.created_at < after_date)
                | ((SyncRun.created_at == after_date) & (SyncRun.id < after_id))
            )
        async with self._sessions() as session:
            return list((await session.scalars(statement)).all())

    async def _select_channels(self, request: SyncRequest) -> list[Channel]:
        statement = select(Channel).where(Channel.enabled.is_(True)).order_by(Channel.id)
        async with self._sessions() as session:
            channels = list((await session.scalars(statement)).all())
        wanted = {value.casefold().lstrip("@") for value in request.channels}
        if wanted:
            known = {channel.username for channel in channels}
            unknown = wanted - known
            if unknown:
                raise AppError(
                    "CHANNEL_NOT_FOUND", f"Unknown registry channel: {sorted(unknown)[0]}"
                )
            channels = [channel for channel in channels if channel.username in wanted]
        if request.categories:
            tags = {tag.casefold() for tag in request.categories}
            channels = [channel for channel in channels if tags.intersection(channel.categories)]
        if request.regions:
            tags = {tag.casefold() for tag in request.regions}
            channels = [channel for channel in channels if tags.intersection(channel.regions)]
        return channels

    async def _worker(self) -> None:
        while True:
            job = await self._queue.get()
            try:
                if job is None:
                    return
                try:
                    await self._execute(job)
                except Exception as exc:
                    await self._mark_run_failed(job.run_id, exc)
            finally:
                self._queue.task_done()

    async def _mark_run_failed(self, run_id: str, exc: Exception) -> None:
        async with self._sessions() as session:
            run = await session.get(SyncRun, run_id)
            if run is not None:
                run.status = "failed"
                run.finished_at = utc_now()
                run.error_summary = type(exc).__name__
                await session.commit()
        self.active_run_id = None
        self.current_channel = None

    async def _execute(self, job: SyncJob) -> None:
        started = monotonic()
        SYNC_RUNS.inc()
        self.active_run_id = job.run_id
        async with self._sessions() as session:
            run = await session.get(SyncRun, job.run_id)
            assert run is not None
            run.status = "running"
            run.started_at = utc_now()
            await session.commit()
        structlog.get_logger().info(
            "sync_started", sync_run_id=job.run_id, channel_count=len(job.channel_ids)
        )
        for channel_id in job.channel_ids:
            await self._sync_channel(job, channel_id)
        async with self._sessions() as session:
            run = await session.get(SyncRun, job.run_id)
            assert run is not None
            run.finished_at = utc_now()
            if run.channels_completed == 0 and run.channels_failed > 0:
                run.status = "failed"
            elif (
                run.channels_failed
                or run.channels_deferred
                or await self._has_truncation(session, run.id)
            ):
                run.status = "partial"
            else:
                run.status = "completed"
            await session.commit()
            structlog.get_logger().info(
                "sync_finished",
                sync_run_id=job.run_id,
                duration_ms=round((monotonic() - started) * 1000, 2),
                message_count=run.messages_fetched,
                channels_completed=run.channels_completed,
                channels_failed=run.channels_failed,
                channels_deferred=run.channels_deferred,
                status=run.status,
            )
        self.active_run_id = None
        self.current_channel = None
        SYNC_DURATION.observe(monotonic() - started)

    async def _sync_channel(self, job: SyncJob, channel_id: int) -> None:
        assert self._reader is not None
        async with self._sessions() as session:
            channel = await session.get(Channel, channel_id)
            assert channel is not None
            self.current_channel = channel.username
            result = ChannelSyncResult(
                sync_run_id=job.run_id, channel_id=channel.id, status="running"
            )
            session.add(result)
            await session.flush()
            try:
                public = await self._reader.resolve_public_channel(channel.username)
                channel.telegram_id = public.telegram_id
                channel.title = public.title
                channel.broadcast = public.broadcast
                channel.megagroup = public.megagroup
                channel.verified = public.verified
                channel.scam = public.scam
                channel.fake = public.fake
                channel.last_resolved_at = utc_now()
                effective_since = job.request.since
                if job.request.mode == "incremental" and channel.last_synced_at:
                    effective_since = max(
                        job.request.since,
                        channel.last_synced_at - timedelta(hours=self._settings.sync_overlap_hours),
                    )
                await self._sync_channel_history(
                    session, channel, public, result, job, effective_since
                )
                result.status = "completed"
                channel.sync_error = None
                channel.sync_error_at = None
            except FloodWaitDeferred as exc:
                result.status = "deferred"
                result.flood_wait_seconds = exc.seconds
                result.error_type = exc.code
                result.error_message = exc.message[:500]
                channel.sync_error = exc.code
                channel.sync_error_at = utc_now()
            except Exception as exc:
                result.status = "failed"
                result.error_type = exc.code if isinstance(exc, AppError) else type(exc).__name__
                result.error_message = (
                    exc.message[:500]
                    if isinstance(exc, AppError)
                    else "Unexpected channel sync failure."
                )
                channel.sync_error = result.error_type
                channel.sync_error_at = utc_now()
            result.finished_at = utc_now()
            await session.commit()
            structlog.get_logger().info(
                "channel_sync_finished",
                sync_run_id=job.run_id,
                channel_username=channel.username,
                message_count=result.messages_fetched,
                error_code=result.error_type,
                status=result.status,
            )
            await self._update_run_totals(job.run_id, result)

    async def _sync_channel_history(
        self,
        session: AsyncSession,
        channel: Channel,
        public: object,
        result: ChannelSyncResult,
        job: SyncJob,
        effective_since: datetime,
    ) -> None:
        """Fetch newest-first, then continue older history if a previous run truncated.

        last_synced_at is the forward high-water mark (newest side covered).
        history_checkpoint_at is the oldest ingested timestamp of a truncated run so
        the next sync can resume toward `since` without skipping the gap after `until`.
        """
        limit = self._settings.max_messages_per_channel_per_sync
        coverage_high = job.request.until or utc_now()
        if channel.history_checkpoint_at is not None:
            oldest, _newest = await self._consume_messages(
                session,
                channel,
                public,
                result,
                job.request.since,
                channel.history_checkpoint_at,
            )
            if result.truncated:
                if oldest is not None:
                    channel.history_checkpoint_at = oldest
                return
            channel.history_checkpoint_at = None
            if result.messages_fetched >= limit:
                channel.last_synced_at = coverage_high
                return
        oldest, _newest = await self._consume_messages(
            session, channel, public, result, effective_since, job.request.until
        )
        if result.truncated:
            if oldest is not None:
                channel.history_checkpoint_at = oldest
            return
        channel.history_checkpoint_at = None
        channel.last_synced_at = coverage_high

    async def _consume_messages(
        self,
        session: AsyncSession,
        channel: Channel,
        public: object,
        result: ChannelSyncResult,
        since: datetime,
        until: datetime | None,
    ) -> tuple[datetime | None, datetime | None]:
        assert self._reader is not None
        limit = self._settings.max_messages_per_channel_per_sync
        attempts = 0
        oldest: datetime | None = None
        newest: datetime | None = None
        while True:
            try:
                async for message in self._reader.fetch_public_messages(
                    public,  # type: ignore[arg-type]
                    since,
                    until,
                    limit + 1,
                ):
                    if result.messages_fetched >= limit:
                        result.truncated = True
                        break
                    outcome = await upsert_message(session, channel, message)
                    result.messages_fetched += 1
                    result.messages_inserted += outcome.inserted
                    result.messages_updated += outcome.updated
                    channel.last_message_id = max(channel.last_message_id or 0, message.message_id)
                    oldest = message.date_utc if oldest is None else min(oldest, message.date_utc)
                    newest = message.date_utc if newest is None else max(newest, message.date_utc)
                return oldest, newest
            except FloodWaitDeferred as exc:
                if exc.seconds > self._settings.telegram_flood_sleep_threshold or attempts >= 1:
                    raise
                attempts += 1
                await self._sleeper(exc.seconds)

    async def _update_run_totals(self, run_id: str, result: ChannelSyncResult) -> None:
        async with self._sessions() as session:
            run = await session.get(SyncRun, run_id)
            assert run is not None
            run.messages_fetched += result.messages_fetched
            run.messages_inserted += result.messages_inserted
            run.messages_updated += result.messages_updated
            run.flood_wait_seconds += result.flood_wait_seconds
            if result.status == "completed":
                run.channels_completed += 1
                CHANNELS_SYNCED.inc()
            elif result.status == "deferred":
                run.channels_deferred += 1
                CHANNEL_SYNC_ERRORS.inc()
            else:
                run.channels_failed += 1
                CHANNEL_SYNC_ERRORS.inc()
            MESSAGES_FETCHED.inc(result.messages_fetched)
            MESSAGES_INSERTED.inc(result.messages_inserted)
            MESSAGES_UPDATED.inc(result.messages_updated)
            FLOOD_WAIT_SECONDS.inc(result.flood_wait_seconds)
            await session.commit()

    @staticmethod
    async def _has_truncation(session: AsyncSession, run_id: str) -> bool:
        return (
            await session.scalar(
                select(ChannelSyncResult.id).where(
                    ChannelSyncResult.sync_run_id == run_id,
                    ChannelSyncResult.truncated.is_(True),
                )
            )
        ) is not None
