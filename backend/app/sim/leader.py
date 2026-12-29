"""Exactly one process moves the world, however many API workers are running."""

import asyncio
import logging

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession

from app.models import Company, SimState
from app.sim.clock import SimClock
from app.sim.tick import tick

log = logging.getLogger(__name__)

SIM_LOCK_KEY = 21_0021  # any constant works, as long as every process uses the same one
PAUSED_POLL_S = 0.5


async def try_lead(conn: AsyncConnection, key: int = SIM_LOCK_KEY) -> bool:
    """Try to take the lock, without waiting. It belongs to this connection until it closes."""
    got_it = await conn.scalar(select(func.pg_try_advisory_lock(key)))
    await conn.commit()  # ends the transaction; a session-level lock survives this
    return bool(got_it)


async def step(session: AsyncSession, company_slug: str) -> float | None:
    """Do one tick unless paused. Returns the real seconds to wait, None if nothing moved.

    The state is read again each time: speed changes, a restart and a rebuilt world all
    work with no extra code.
    """
    state = await session.scalar(
        select(SimState)
        .join(Company, Company.id == SimState.company_id)
        .where(Company.slug == company_slug)
        .execution_options(populate_existing=True)
    )
    if state is None:
        return None
    clock = SimClock(tick=state.tick, sim_time=state.sim_time, speed=state.speed)
    interval = clock.real_interval_s()
    if interval is not None:
        clock.advance()
        await tick(session, state.company_id, clock)
    return interval


async def run_leader(engine: AsyncEngine, company_slug: str, retry_s: float = 5.0) -> None:
    """Run forever: wait for the lock, then tick.

    `engine` must use NullPool. A pooled connection is not closed when we release it, so a
    crashed leader would keep the lock.
    """
    while True:
        try:
            async with engine.connect() as conn:
                if await try_lead(conn):
                    log.info("simulator: this process is the leader")
                    # Ticks use the connection that holds the lock. If it dies, we lose the
                    # lock and the ability to tick together: never two leaders.
                    while True:
                        async with AsyncSession(bind=conn) as session:
                            interval = await step(session, company_slug)
                            await session.commit()
                        await asyncio.sleep(PAUSED_POLL_S if interval is None else interval)
        except Exception:  # without this, one error would silently stop the world
            log.exception("simulator: stopped, retrying in %s s", retry_s)
        await asyncio.sleep(retry_s)
