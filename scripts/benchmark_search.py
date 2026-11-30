"""Measure ingest and FTS search at 10k/50k/100k/500k synthetic messages.

Results are printed as JSON. Never invent numbers — run this script.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import platform
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import insert, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tgjob.db.engine import create_engine, session_factory
from tgjob.db.models import Base, Message
from tgjob.registry.models import ChannelInput
from tgjob.registry.service import RegistryService
from tgjob.search.models import SearchQuery
from tgjob.search.service import SearchService

SIZES = (10_000, 50_000, 100_000, 500_000)


def _hardware() -> dict[str, object]:
    cpu = platform.processor() or platform.machine()
    ram_gb: float | None = None
    try:
        import ctypes

        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        stat = MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))
        ram_gb = round(stat.ullTotalPhys / (1024**3), 1)
    except Exception:
        ram_gb = None
    return {
        "os": f"{platform.system()} {platform.release()}",
        "python": platform.python_version(),
        "cpu": cpu,
        "ram_gb": ram_gb,
        "machine": platform.machine(),
    }


async def _prepare(
    path: Path,
) -> tuple[object, async_sessionmaker[AsyncSession], SearchService]:
    url = f"sqlite+aiosqlite:///{path.as_posix()}"
    engine = create_engine(url)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
        await connection.execute(
            text(
                "CREATE VIRTUAL TABLE messages_fts USING fts5("
                "normalized_text, content='messages', content_rowid='id', tokenize='unicode61')"
            )
        )
        await connection.execute(
            text(
                "CREATE TRIGGER messages_ai AFTER INSERT ON messages BEGIN "
                "INSERT INTO messages_fts(rowid, normalized_text) "
                "VALUES (new.id, new.normalized_text); END"
            )
        )
    sessions = session_factory(engine)
    return engine, sessions, SearchService(sessions, b"benchmark-secret")


async def _ingest(sessions: async_sessionmaker[AsyncSession], count: int) -> dict[str, float]:
    registry = RegistryService(sessions)
    channel = await registry.add(ChannelInput(username="benchfeed"))
    now = datetime.now(UTC)
    started = time.perf_counter()
    async with sessions() as session:
        for start in range(0, count, 5_000):
            chunk = min(5_000, count - start)
            await session.execute(
                insert(Message),
                [
                    {
                        "channel_id": channel.id,
                        "telegram_message_id": index + 1,
                        "date_utc": now - timedelta(seconds=index),
                        "text": f"Angular developer vacancy {index} NestJS Python",
                        "normalized_text": f"angular developer vacancy {index} nestjs python",
                        "content_hash": f"{index:064x}",
                        "has_media": False,
                    }
                    for index in range(start, start + chunk)
                ],
            )
            await session.commit()
    elapsed = time.perf_counter() - started
    return {"seconds": elapsed, "messages_per_second": count / elapsed}


async def _search_latencies(search: SearchService, samples: int) -> dict[str, float]:
    times: list[float] = []
    for i in range(samples):
        started = time.perf_counter()
        page = await search.search(SearchQuery(query="Angular NestJS", limit=20))
        times.append((time.perf_counter() - started) * 1000)
        assert page.items
        _ = i
    times.sort()
    return {
        "p50_ms": times[len(times) // 2],
        "p95_ms": times[max(0, int(len(times) * 0.95) - 1)],
        "mean_ms": sum(times) / len(times),
        "samples": float(samples),
    }


def _db_size_mb(path: Path) -> float:
    total = path.stat().st_size
    for suffix in ("-wal", "-shm"):
        extra = Path(str(path) + suffix)
        if extra.exists():
            total += extra.stat().st_size
    return round(total / (1024 * 1024), 3)


async def run(sizes: tuple[int, ...], samples: int) -> dict[str, object]:
    results: list[dict[str, object]] = []
    for count in sizes:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "bench.db"
            engine, sessions, search = await _prepare(db_path)
            ingest = await _ingest(sessions, count)
            latencies = await _search_latencies(search, samples)
            size_mb = _db_size_mb(db_path)
            await engine.dispose()
            results.append(
                {
                    "messages": count,
                    "ingest": ingest,
                    "search": latencies,
                    "sqlite_mb": size_mb,
                }
            )
    return {"hardware": _hardware(), "results": results}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sizes", default="10000,50000,100000,500000")
    parser.add_argument("--samples", type=int, default=40)
    parser.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args()
    sizes = tuple(int(part) for part in args.sizes.split(",") if part.strip())
    payload = asyncio.run(run(sizes, args.samples))
    text = json.dumps(payload, indent=2)
    print(text)
    if args.json_out:
        args.json_out.write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
