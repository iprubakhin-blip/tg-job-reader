import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from urllib.parse import unquote

from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from tgjob.common.datetime_utils import utc_now
from tgjob.common.security import harden_file_permissions
from tgjob.db.models import Message


@dataclass(frozen=True, slots=True)
class BackupInfo:
    path: Path
    timestamp: str
    size: int


async def cleanup_messages(
    sessions: async_sessionmaker[AsyncSession], retention_days: int, *, dry_run: bool
) -> int:
    cutoff = utc_now() - timedelta(days=retention_days)
    async with sessions() as session:
        count = int(
            await session.scalar(select(func.count(Message.id)).where(Message.date_utc < cutoff))
            or 0
        )
        if not dry_run:
            await session.execute(delete(Message).where(Message.date_utc < cutoff))
            await session.commit()
            await session.execute(text("PRAGMA optimize"))
    return count


async def check_integrity(sessions: async_sessionmaker[AsyncSession]) -> list[str]:
    failures: list[str] = []
    async with sessions() as session:
        integrity = list((await session.execute(text("PRAGMA integrity_check"))).scalars())
        if integrity != ["ok"]:
            failures.extend(str(item) for item in integrity)
        orphan = await session.scalar(
            text(
                "SELECT count(*) FROM messages m "
                "LEFT JOIN channels c ON c.id=m.channel_id WHERE c.id IS NULL"
            )
        )
        if orphan:
            failures.append(f"orphan messages: {orphan}")
        message_count = int(await session.scalar(text("SELECT count(*) FROM messages")) or 0)
        fts_count = int(await session.scalar(text("SELECT count(*) FROM messages_fts")) or 0)
        if message_count != fts_count:
            failures.append(f"FTS row mismatch: messages={message_count}, fts={fts_count}")
        try:
            await session.execute(
                text("INSERT INTO messages_fts(messages_fts) VALUES ('integrity-check')")
            )
        except Exception as exc:
            failures.append(f"FTS: {type(exc).__name__}")
    return failures


async def checkpoint(engine: AsyncEngine) -> list[object]:
    async with engine.begin() as connection:
        result = await connection.execute(text("PRAGMA wal_checkpoint(TRUNCATE)"))
        return list(result.fetchall())


async def optimize(engine: AsyncEngine) -> None:
    async with engine.begin() as connection:
        await connection.execute(text("PRAGMA optimize"))


def backup_database(source_path: Path, directory: Path) -> BackupInfo:
    if not source_path.is_file():
        raise FileNotFoundError(source_path)
    directory.mkdir(parents=True, exist_ok=True)
    stamp = utc_now().strftime("%Y%m%dT%H%M%SZ")
    target = directory / f"telegram_jobs-{stamp}.db"
    sequence = 1
    while target.exists():
        target = directory / f"telegram_jobs-{stamp}-{sequence}.db"
        sequence += 1
    with (
        closing(sqlite3.connect(source_path)) as source,
        closing(sqlite3.connect(target)) as destination,
    ):
        source.backup(destination)
    harden_file_permissions(target)
    return BackupInfo(path=target, timestamp=stamp, size=target.stat().st_size)


def sqlite_path_from_url(url: str) -> Path:
    prefix = "sqlite+aiosqlite:///"
    if not url.startswith(prefix):
        raise ValueError("Only SQLite database URLs are supported")
    return Path(unquote(url.removeprefix(prefix)))
