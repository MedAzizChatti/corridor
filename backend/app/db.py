from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.settings import get_settings

# One engine per process: it owns the connection pool (reusable open connections).
engine = create_async_engine(get_settings().database_url, pool_pre_ping=True)

# A factory that makes sessions. expire_on_commit=False: after commit, objects keep their
# loaded values instead of being "expired" (re-reading them in async code would crash).
SessionLocal = async_sessionmaker(engine, expire_on_commit=False)


async def get_db() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency: one session per request, always closed afterwards."""
    async with SessionLocal() as session:
        yield session
