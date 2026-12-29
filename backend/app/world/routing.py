"""Road routes: ask a routing service once, then keep the answer in the `routes` table."""

import math
from dataclasses import dataclass
from typing import Protocol

import httpx
from geoalchemy2 import WKTElement
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Route

LonLat = tuple[float, float]


class RoutingError(Exception):
    def __init__(self, origin: LonLat, dest: LonLat, reason: str) -> None:
        super().__init__(f"no route from {origin} to {dest}: {reason}")


@dataclass(frozen=True)
class RouteResult:
    coords: list[LonLat]
    duration_s: float


class Router(Protocol):
    provider: str

    async def route(self, origin: LonLat, dest: LonLat) -> RouteResult: ...


class OsrmRouter:
    provider = "osrm"

    def __init__(self, client: httpx.AsyncClient, base_url: str) -> None:
        self._client = client
        self._base_url = base_url

    async def route(self, origin: LonLat, dest: LonLat) -> RouteResult:
        path = f"{origin[0]},{origin[1]};{dest[0]},{dest[1]}"
        try:
            response = await self._client.get(
                f"{self._base_url}/route/v1/driving/{path}",
                params={"overview": "full", "geometries": "geojson"},
                timeout=30,
            )
        except httpx.HTTPError as exc:
            raise RoutingError(origin, dest, repr(exc)) from exc
        if response.status_code != 200:
            raise RoutingError(origin, dest, f"HTTP {response.status_code}")
        body = response.json()
        if body["code"] != "Ok" or not body["routes"]:
            raise RoutingError(origin, dest, body["code"])
        best = body["routes"][0]
        coords = [(lon, lat) for lon, lat in best["geometry"]["coordinates"]]
        return RouteResult(coords=coords, duration_s=best["duration"])


class FakeRouter:
    """Straight lines, no network. For tests and offline work."""

    provider = "fake"

    def __init__(self) -> None:
        self.calls = 0

    async def route(self, origin: LonLat, dest: LonLat) -> RouteResult:
        self.calls += 1
        steps = 9
        coords = [
            (
                origin[0] + (dest[0] - origin[0]) * i / steps,
                origin[1] + (dest[1] - origin[1]) * i / steps,
            )
            for i in range(steps + 1)
        ]
        # Rough is fine: nothing computes with this number.
        metres = 111_000 * math.dist(origin, dest)
        return RouteResult(coords=coords, duration_s=metres / 25)


def cache_key(provider: str, origin: LonLat, dest: LonLat) -> str:
    # 5 decimals is about 1 m: tiny differences must not cause a second download.
    return f"{provider}:{origin[0]:.5f},{origin[1]:.5f};{dest[0]:.5f},{dest[1]:.5f}"


async def get_or_fetch_route(
    session: AsyncSession, router: Router, origin: LonLat, dest: LonLat
) -> Route:
    key = cache_key(router.provider, origin, dest)
    find = select(Route).where(Route.cache_key == key)
    cached = await session.scalar(find)
    if cached is not None:
        return cached

    result = await router.route(origin, dest)
    wkt = "LINESTRING(" + ", ".join(f"{lon} {lat}" for lon, lat in result.coords) + ")"
    await session.execute(
        insert(Route)
        .values(
            cache_key=key,
            provider=router.provider,
            geom=WKTElement(wkt, srid=4326),
            # Measured by PostGIS on the line we store. The simulator divides by it, so it
            # must match the stored line, not the service's own rounded distance.
            length_m=func.ST_Length(func.ST_GeogFromText(wkt)),
            duration_s=result.duration_s,
        )
        .on_conflict_do_nothing(index_elements=[Route.cache_key])
    )
    return (await session.scalars(find)).one()
