import asyncio
import contextlib
from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends, FastAPI
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.logs import configure_logging
from app.routers import auth, health, proposals, runs, sim, traces, world
from app.routers.auth import current_user, require_csrf
from app.settings import get_settings
from app.sim.leader import run_leader


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Code before `yield` runs at startup, code after it at shutdown."""
    configure_logging()
    settings = get_settings()
    if settings.sim_company_slug is None:
        yield
        return
    # Its own engine: the leader's connection must really close (see run_leader).
    engine = create_async_engine(settings.database_url, poolclass=NullPool)
    leader = asyncio.create_task(run_leader(engine, settings.sim_company_slug))
    await runs.resume_interrupted(settings.sim_company_slug)
    yield
    leader.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await leader
    await engine.dispose()


def create_app() -> FastAPI:
    app = FastAPI(title="Corridor", lifespan=lifespan)

    api = APIRouter(prefix="/api", dependencies=[Depends(require_csrf)])
    api.include_router(health.router)
    api.include_router(auth.router)
    for module in (sim, world, runs, proposals, traces):  # everything else needs a login
        api.include_router(module.router, dependencies=[Depends(current_user)])
    app.include_router(api)

    return app


app = create_app()
