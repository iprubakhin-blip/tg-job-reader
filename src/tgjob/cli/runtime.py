from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from tgjob.db.engine import create_engine, session_factory
from tgjob.settings import ReaderSettings, get_reader_settings


def database_runtime() -> tuple[ReaderSettings, AsyncEngine, async_sessionmaker[AsyncSession]]:
    settings = get_reader_settings()
    engine = create_engine(settings.database_url)
    return settings, engine, session_factory(engine)
