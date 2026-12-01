"""Checks your answers in exercises.py against the lab world.

Only the expected results are here, never the answer queries.
"""

import asyncio

import pytest

import exercises
from postgis_lab import connect, setup


def fetch(sql):
    """Skip if unanswered, otherwise run the query on a fresh world and return rows as tuples."""
    if sql is None:
        pytest.skip("not answered yet")

    async def main():
        conn = await connect()
        try:
            await setup(conn)
            return [tuple(r) for r in await conn.fetch(sql)]
        finally:
            await conn.close()

    return asyncio.run(main())


def test_e1_warehouses_near_storm():
    assert fetch(exercises.E1_WAREHOUSES_NEAR_STORM) == [("WH-NWK",), ("WH-PHL",)]


def test_e2_km_inside_storm():
    rows = fetch(exercises.E2_KM_INSIDE_STORM)
    assert [(route, float(km)) for route, km in rows] == [("R1", 52.5)]


def test_e3_t7_status():
    rows = fetch(exercises.E3_T7_STATUS)
    assert len(rows) == 1
    passed, metres = rows[0]
    assert passed is False
    assert float(metres) == pytest.approx(18_580, rel=0.01)


def test_e4_nearest_warehouse_uses_knn():
    assert exercises.E4_NEAREST_WAREHOUSE is None or "<->" in exercises.E4_NEAREST_WAREHOUSE
    rows = fetch(exercises.E4_NEAREST_WAREHOUSE)
    assert len(rows) == 1
    name, metres = rows[0]
    assert name == "WH-NWK"
    assert float(metres) == pytest.approx(47_132, rel=0.01)


def test_e5_fix_the_bug():
    assert sorted(fetch(exercises.E5_FIX_THE_BUG)) == [("WH-NWK",)]
