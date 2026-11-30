import shutil
import uuid
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from tgjob.db.engine import create_engine, session_factory
from tgjob.db.models import Base


@pytest.fixture
def tmp_path() -> Iterator[Path]:
    """Workspace-local temp path also works inside restricted Windows sandboxes."""
    root = Path("test-artifacts")
    root.mkdir(exist_ok=True)
    path = root / str(uuid.uuid4())
    path.mkdir()
    yield path
    shutil.rmtree(path, ignore_errors=True)


@pytest_asyncio.fixture
async def db_runtime(
    tmp_path: Path,
) -> AsyncIterator[tuple[str, AsyncEngine, async_sessionmaker[AsyncSession]]]:
    path = (tmp_path / "test.db").as_posix()
    url = f"sqlite+aiosqlite:///{path}"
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
                "INSERT INTO messages_fts(rowid, normalized_text) VALUES (new.id, new.normalized_text); END"
            )
        )
        await connection.execute(
            text(
                "CREATE TRIGGER messages_ad AFTER DELETE ON messages BEGIN "
                "INSERT INTO messages_fts(messages_fts, rowid, normalized_text) "
                "VALUES ('delete', old.id, old.normalized_text); END"
            )
        )
        await connection.execute(
            text(
                "CREATE TRIGGER messages_au AFTER UPDATE OF normalized_text ON messages BEGIN "
                "INSERT INTO messages_fts(messages_fts, rowid, normalized_text) "
                "VALUES ('delete', old.id, old.normalized_text); "
                "INSERT INTO messages_fts(rowid, normalized_text) VALUES (new.id, new.normalized_text); END"
            )
        )
    yield url, engine, session_factory(engine)
    await engine.dispose()
