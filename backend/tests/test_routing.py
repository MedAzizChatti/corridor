import json
from pathlib import Path

import httpx
import pytest
from geoalchemy2 import Geography
from sqlalchemy import cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Route
from app.world.routing import (
    FakeRouter,
    OsrmRouter,
    RoutingError,
    cache_key,
    get_or_fetch_route,
)

NEWARK = (-74.17, 40.73)
PHILADELPHIA = (-75.17, 39.95)
RECORDED = json.loads(
    (Path(__file__).parent / "fixtures/osrm_newark_philadelphia.json").read_text()
)


def osrm(status: int, body: object, seen: list[httpx.Request] | None = None) -> OsrmRouter:
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        return httpx.Response(status, json=body)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return OsrmRouter(client, "https://osrm.test")


async def test_osrm_response_is_parsed() -> None:
    seen: list[httpx.Request] = []

    result = await osrm(200, RECORDED, seen).route(NEWARK, PHILADELPHIA)

    assert result.coords[0] == pytest.approx(NEWARK, abs=0.01)
    assert result.coords[-1] == pytest.approx(PHILADELPHIA, abs=0.01)
    assert result.duration_s > 3600
    assert seen[0].url.path.endswith("/-74.17,40.73;-75.17,39.95")  # lon first


@pytest.mark.parametrize(
    ("status", "body"), [(200, {"code": "NoRoute", "routes": []}), (429, {}), (503, {})]
)
async def test_osrm_failure_raises_routing_error(status: int, body: object) -> None:
    with pytest.raises(RoutingError, match=r"-74.17.*-75.17"):
        await osrm(status, body).route(NEWARK, PHILADELPHIA)


async def test_network_failure_raises_routing_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no network")

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    with pytest.raises(RoutingError):
        await OsrmRouter(client, "https://osrm.test").route(NEWARK, PHILADELPHIA)


async def test_second_call_hits_the_cache(db_session: AsyncSession) -> None:
    router = FakeRouter()
    first = await get_or_fetch_route(db_session, router, NEWARK, PHILADELPHIA)
    second = await get_or_fetch_route(db_session, router, NEWARK, PHILADELPHIA)

    assert first.id == second.id
    assert router.calls == 1


def test_cache_key_ignores_sub_metre_noise() -> None:
    a = cache_key("osrm", (-75.170001, 39.95), NEWARK)
    b = cache_key("osrm", (-75.170004, 39.95), NEWARK)
    assert a == b


async def test_stored_length_matches_the_stored_line(db_session: AsyncSession) -> None:
    route = await get_or_fetch_route(db_session, FakeRouter(), NEWARK, PHILADELPHIA)

    measured = await db_session.scalar(
        select(func.ST_Length(cast(Route.geom, Geography))).where(Route.id == route.id)
    )
    assert route.length_m == pytest.approx(measured, rel=1e-9)
    assert 115_000 < route.length_m < 125_000  # the straight line is about 121 km
