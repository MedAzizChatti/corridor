"""When will a truck arrive? The same rule as the simulator, played forward without moving it.

Only hazards that exist now are known. A future storm is a surprise, for us as for a dispatcher.
"""

from collections import defaultdict
from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Hazard, Route
from app.sim.clock import TICK_S
from app.sim.tick import STORM_SPEED
from app.world.queries import active_hazards

TICK = timedelta(seconds=TICK_S)


@dataclass(frozen=True)
class Stretch:
    """A part of a road inside a hazard, in metres from its start."""

    from_m: float
    to_m: float
    ends_at: datetime  # when the hazard ends


def arrival(
    now: datetime,
    progress_m: float,
    length_m: float,
    speed_mps: float,
    storm: Collection[Stretch] = (),
    departs_at: datetime | None = None,
) -> datetime:
    """Step by step, like `tick`. `departs_at` is for a truck that has not left yet."""
    time = now
    while departs_at is not None and time < departs_at:
        time += TICK
    while progress_m < length_m:
        time += TICK
        slow = any(s.from_m <= progress_m <= s.to_m and time < s.ends_at for s in storm)
        progress_m += speed_mps * TICK_S * (STORM_SPEED if slow else 1)
    return time


async def storm_on_roads(
    session: AsyncSession, company_id: int, now: datetime, route_ids: Collection[int]
) -> dict[int, list[Stretch]]:
    """Where each road goes through a hazard that is active now."""
    inside = func.ST_CollectionExtract(func.ST_Intersection(Route.geom, Hazard.geom), 2)
    pieces = (
        select(Route.id, Route.geom, Hazard.ends_at, func.ST_Dump(inside).geom.label("piece"))
        .join(Hazard, func.ST_Intersects(Route.geom, Hazard.geom))
        .where(Route.id.in_(route_ids), active_hazards(company_id, now))
        .subquery()
    )

    def metres_to(point):
        # LineLocatePoint answers in a fraction of degrees, and progress_m counts metres.
        share = func.ST_LineLocatePoint(pieces.c.geom, point)
        return func.ST_Length(func.geography(func.ST_LineSubstring(pieces.c.geom, 0.0, share)))

    found: defaultdict[int, list[Stretch]] = defaultdict(list)
    for route_id, ends_at, start, end in await session.execute(
        select(
            pieces.c.id,
            pieces.c.ends_at,
            metres_to(func.ST_StartPoint(pieces.c.piece)),
            metres_to(func.ST_EndPoint(pieces.c.piece)),
        )
    ):
        found[route_id].append(Stretch(min(start, end), max(start, end), ends_at))
    return found
