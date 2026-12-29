import asyncio
import json
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import and_, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import SessionLocal, get_db
from app.models import Company, Hazard, SimState, Truck
from app.settings import get_settings

router = APIRouter(prefix="/sim")

POLL_S = 0.25
KEEPALIVE_S = 15


def get_company_slug() -> str:
    slug = get_settings().sim_company_slug
    if slug is None:
        raise HTTPException(404, "SIM_COMPANY_SLUG is not set")
    return slug


Db = Annotated[AsyncSession, Depends(get_db)]
Slug = Annotated[str, Depends(get_company_slug)]


class SimStatus(BaseModel):
    tick: int
    sim_time: datetime
    speed: int


class SpeedChange(BaseModel):
    speed: Literal[0, 1, 10]


def company_id_of(slug: str):
    return select(Company.id).where(Company.slug == slug).scalar_subquery()


@router.get("")
async def read_sim(db: Db, slug: Slug) -> SimStatus:
    state = await db.scalar(select(SimState).where(SimState.company_id == company_id_of(slug)))
    if state is None:
        raise HTTPException(404, f"no world '{slug}': build it first")
    return SimStatus(tick=state.tick, sim_time=state.sim_time, speed=state.speed)


@router.post("/speed")
async def set_speed(change: SpeedChange, db: Db, slug: Slug) -> SimStatus:
    # Only `speed` is written; the simulator only writes tick and sim_time. No lost update.
    row = (
        await db.execute(
            update(SimState)
            .where(SimState.company_id == company_id_of(slug))
            .values(speed=change.speed)
            .returning(SimState.tick, SimState.sim_time, SimState.speed)
        )
    ).one_or_none()
    if row is None:
        raise HTTPException(404, f"no world '{slug}': build it first")
    await db.commit()
    return SimStatus(tick=row.tick, sim_time=row.sim_time, speed=row.speed)


def active_hazards(company_id, sim_time):
    """The condition for "this hazard exists now". A future one stays hidden."""
    return and_(
        Hazard.company_id == company_id,
        Hazard.issued_at <= sim_time,
        Hazard.ends_at > sim_time,
    )


SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]


async def position_events(sessions: SessionFactory, slug: str) -> AsyncIterator[str]:
    """Server-Sent Events: a snapshot at once, then one event each time the world changes."""
    last: tuple[int, int, int] | None = None
    quiet_s = 0.0
    while True:
        # A short session per poll: an open browser tab must not hold a pool connection.
        async with sessions() as session:
            state = (
                await session.execute(
                    select(
                        SimState.company_id, SimState.tick, SimState.speed, SimState.sim_time
                    ).where(SimState.company_id == company_id_of(slug))
                )
            ).one_or_none()
            trucks = []
            hazards = []
            current = None if state is None else (state.company_id, state.tick, state.speed)
            if state is not None and current != last:
                rows = await session.execute(
                    select(
                        Truck.code,
                        func.ST_X(Truck.position).label("lon"),
                        func.ST_Y(Truck.position).label("lat"),
                        Truck.status,
                    )
                    .where(Truck.company_id == state.company_id)
                    .order_by(Truck.code)
                )
                trucks = [dict(row._mapping) for row in rows]
                hazards = list(
                    await session.scalars(
                        select(Hazard.code)
                        .where(active_hazards(state.company_id, state.sim_time))
                        .order_by(Hazard.code)
                    )
                )
        if state is not None and current != last:
            data = {
                "tick": state.tick,
                "sim_time": state.sim_time.isoformat(),
                "speed": state.speed,
                "trucks": trucks,
                "hazards": hazards,  # codes only: the page fetches shapes when this changes
            }
            yield f"id: {state.tick}\ndata: {json.dumps(data)}\n\n"
            last = current
            quiet_s = 0.0
        elif quiet_s >= KEEPALIVE_S:
            yield ": keepalive\n\n"  # a comment: proxies see traffic, the browser ignores it
            quiet_s = 0.0
        await asyncio.sleep(POLL_S)
        quiet_s += POLL_S


@router.get("/stream")
async def stream(slug: Slug) -> StreamingResponse:
    return StreamingResponse(
        position_events(SessionLocal, slug),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache"},
    )
