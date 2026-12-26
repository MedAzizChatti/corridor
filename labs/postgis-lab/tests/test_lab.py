"""Tests that pin the lab's facts, against a real PostGIS.

Why a real database: the facts under test (index choice, SRID errors,
geography maths) are PostGIS behaviour. A mock would only test the mock.
"""

import asyncio

import pytest

from postgis_lab import (
    connect,
    exp1_shapes,
    exp2_intersects,
    exp3_along_route,
    exp4_geometry_vs_geography,
    exp5_gist,
    setup,
)


def run(scenario):
    """Connect, rebuild the lab world, run one async scenario, close."""

    async def main():
        conn = await connect()
        try:
            await setup(conn)
            return await scenario(conn)
        finally:
            await conn.close()

    return asyncio.run(main())


# --- plumbing ---------------------------------------------------------------


def test_connect_with_dead_port_exits_with_hint():
    with pytest.raises(SystemExit) as exc:
        asyncio.run(connect("postgresql://x:x@localhost:1/x"))
    assert "docker compose up -d db" in str(exc.value)


def test_setup_is_idempotent():
    async def scenario(conn):
        await setup(conn)  # second time, on top of run()'s setup
        return await conn.fetchval("SELECT count(*) FROM routes")

    assert run(scenario) == 2


def test_setup_creates_nothing_in_public():
    count_public = "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public'"

    async def scenario(conn):
        before = await conn.fetchval(count_public)
        await setup(conn)
        after = await conn.fetchval(count_public)
        return before, after

    before, after = run(scenario)
    assert before == after


# --- experiments 1-4 ----------------------------------------------------------


def test_swapped_coordinates_land_in_antarctica():
    r = run(exp1_shapes)
    assert r["correct_lat"] == pytest.approx(39.95)
    assert r["swapped_lat"] < -60
    assert r["swap_error_km"] > 5000


def test_only_r1_crosses_the_storm():
    r = run(exp2_intersects)
    assert r["crossing"] == ["R1"]
    assert 0 < r["km_inside"]["R1"] < 80


def test_t7_has_not_passed_the_trenton_exit():
    r = run(exp3_along_route)
    assert 0 < r["truck_frac"] < r["exit_frac"] < 1
    assert r["passed"] is False
    assert r["gps_offset_m"] < 3000


def test_fraction_estimate_differs_from_exact_length():
    r = run(exp3_along_route)
    exact, approx = r["remaining_exact_m"], r["remaining_approx_m"]
    assert exact > 0
    assert abs(approx - exact) > 1  # the trap is real...
    assert abs(approx - exact) < 0.05 * exact  # ...but small


def test_geometry_distance_is_degrees_geography_is_metres():
    r = run(exp4_geometry_vs_geography)
    assert 1 < r["deg"] < 2
    assert 110_000 < r["metres"] < 135_000
    assert r["pairs_within_geom"] == 3
    assert r["pairs_within_geog"] == 0
    assert "mixed srid" in r["mixed_srid_error"].lower()


# --- experiment 5: GiST -----------------------------------------------------

N_TEST = 50_000


@pytest.fixture(scope="module")
def gist():
    return run(lambda conn: exp5_gist(conn, n=N_TEST))


def test_seq_scan_without_index(gist):
    assert "Seq Scan" in gist["no_index"]


def test_geography_gist_index_is_used(gist):
    assert "Index" in gist["geog_index"]


def test_cast_defeats_geometry_index(gist):
    assert "Seq Scan" in gist["cast_on_geom_index"]


def test_expression_index_fixes_the_cast(gist):
    assert "Index" in gist["expr_index"]


def test_same_row_count_in_every_stage(gist):
    assert len(set(gist["rows"].values())) == 1
