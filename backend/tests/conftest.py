"""Shared pytest fixtures. pytest loads this file automatically."""

import os
from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

os.environ["DEMO_LOGIN"] = "true"  # before the settings are read, whatever .env says

from app.main import app  # noqa: E402
from app.settings import get_settings  # noqa: E402


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    # ASGITransport calls the FastAPI app directly in memory: no server, no port.
    # https: the login cookie is `Secure`. The header is what our own page always sends.
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="https://test", headers={"X-Corridor-CSRF": "1"}
    ) as c:
        yield c  # the test runs here
    # Cleanup after the test: undo any dependency override a test installed.
    app.dependency_overrides.clear()


@pytest.fixture
async def db_session() -> AsyncIterator[AsyncSession]:
    """A real database session whose changes all disappear after the test."""
    # NullPool: each test opens its own connection, because each test has its own event loop.
    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    async with engine.connect() as conn:
        outer = await conn.begin()
        # create_savepoint: session.commit() / rollback() only end a SAVEPOINT inside
        # `outer`, so even code that commits leaves nothing behind.
        async with AsyncSession(
            bind=conn, expire_on_commit=False, join_transaction_mode="create_savepoint"
        ) as session:
            yield session
        await outer.rollback()
    await engine.dispose()
