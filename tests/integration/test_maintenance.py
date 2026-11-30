from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from tgjob.db.maintenance import (
    backup_database,
    check_integrity,
    cleanup_messages,
    sqlite_path_from_url,
)
from tgjob.db.models import Message
from tgjob.db.repositories import upsert_message
from tgjob.registry.models import ChannelInput
from tgjob.registry.service import RegistryService
from tgjob.telegram.entities import PublicMessage


@pytest.mark.asyncio
async def test_retention_integrity_and_consistent_backup(
    db_runtime: tuple[str, AsyncEngine, async_sessionmaker[AsyncSession]], tmp_path: Path
) -> None:
    url, _, sessions = db_runtime
    channel = await RegistryService(sessions).add(ChannelInput(username="maintfeed"))
    now = datetime.now(UTC)
    async with sessions() as session:
        await upsert_message(
            session, channel, PublicMessage(1, now - timedelta(days=200), "old Angular job")
        )
        await upsert_message(session, channel, PublicMessage(2, now, "new Angular job"))
        await session.commit()

    assert await cleanup_messages(sessions, 120, dry_run=True) == 1
    assert await check_integrity(sessions) == []
    backup = backup_database(sqlite_path_from_url(url), tmp_path / "backups")
    assert backup.path.is_file()
    assert backup.size > 0

    assert await cleanup_messages(sessions, 120, dry_run=False) == 1
    async with sessions() as session:
        assert int(await session.scalar(select(func.count(Message.id))) or 0) == 1
    assert await check_integrity(sessions) == []
