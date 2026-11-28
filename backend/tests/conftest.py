"""Shared pytest fixtures. pytest loads this file automatically."""

from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    # ASGITransport calls the FastAPI app directly in memory: no server, no port.
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c  # the test runs here
    # Cleanup after the test: undo any dependency override a test installed.
    app.dependency_overrides.clear()
