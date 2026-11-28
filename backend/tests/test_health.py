from collections.abc import AsyncIterator

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db import get_db
from app.main import app


async def test_health_ok(client: AsyncClient) -> None:
    # Uses the REAL database from .env (docker compose must be running).
    response = await client.get("/api/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["postgis_version"].startswith("3.")


async def test_health_db_down_returns_503(client: AsyncClient) -> None:
    # Port 1 has no database: every connection attempt is refused.
    dead_engine = create_async_engine("postgresql+asyncpg://corridor:corridor@localhost:1/corridor")
    dead_sessions = async_sessionmaker(dead_engine)

    async def get_dead_db() -> AsyncIterator[AsyncSession]:
        async with dead_sessions() as session:
            yield session

    # Tell FastAPI: wherever an endpoint asks for get_db, give it get_dead_db instead.
    app.dependency_overrides[get_db] = get_dead_db

    response = await client.get("/api/health")
    await dead_engine.dispose()

    assert response.status_code == 503
    assert response.json() == {"status": "error", "detail": "database unavailable"}
