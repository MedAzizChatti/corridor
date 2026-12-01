"""PostGIS lab: the spatial SQL Corridor needs, each idea next to the trap it prevents.

Run:  python postgis_lab.py      (needs the compose PostGIS: docker compose up -d db)

Everything lives in the schema `postgis_lab`, rebuilt on every run, so the app's
tables in `public` are never touched. Coordinates are always (lon, lat), SRID 4326.
"""

import asyncio
import json
import os

import asyncpg

DSN = os.environ.get("DSN", "postgresql://corridor:corridor@localhost:5434/corridor")


def p(lon: float, lat: float) -> str:
    """SQL for a 4326 point. Note the order: longitude first (x), then latitude (y)."""
    return f"ST_SetSRID(ST_MakePoint({lon}, {lat}), 4326)"


# --- connection + world -------------------------------------------------------


async def connect(dsn: str = DSN) -> asyncpg.Connection:
    try:
        conn = await asyncpg.connect(dsn, timeout=5)
    except (OSError, asyncio.TimeoutError) as e:
        raise SystemExit(
            f"Cannot reach PostGIS at {dsn} ({e.__class__.__name__}). "
            "Start it with: docker compose up -d db"
        ) from None
    # PostGIS functions live in `public`; our tables live in `postgis_lab`.
    await conn.execute("SET search_path = postgis_lab, public")
    return conn


WORLD = f"""
CREATE EXTENSION IF NOT EXISTS postgis;
DROP SCHEMA IF EXISTS postgis_lab CASCADE;
CREATE SCHEMA postgis_lab;

CREATE TABLE warehouses (name text PRIMARY KEY, geom geometry(Point, 4326));
CREATE TABLE routes     (name text PRIMARY KEY, geom geometry(LineString, 4326));
CREATE TABLE hazards    (name text PRIMARY KEY, geom geometry(Polygon, 4326));
CREATE TABLE trucks     (name text PRIMARY KEY, route text, geom geometry(Point, 4326));
CREATE TABLE exits      (name text PRIMARY KEY, route text, geom geometry(Point, 4326));

INSERT INTO warehouses VALUES
  ('WH-NWK', {p(-74.17, 40.73)}),
  ('WH-PHL', {p(-75.17, 39.95)}),
  ('WH-BAL', {p(-76.61, 39.29)});

-- WKT is also (lon lat): 'x y', comma between points.
INSERT INTO routes VALUES
  ('R1', ST_GeomFromText('LINESTRING(-74.17 40.73, -74.40 40.50, -74.66 40.27, -74.85 40.10, -75.17 39.95)', 4326)),
  ('R2', ST_GeomFromText('LINESTRING(-75.17 39.95, -75.55 39.74, -76.00 39.55, -76.61 39.29)', 4326));

-- ST_MakeEnvelope(xmin, ymin, xmax, ymax, srid): a box polygon.
INSERT INTO hazards VALUES ('STORM-1', ST_MakeEnvelope(-74.75, 40.15, -74.30, 40.55, 4326));

-- T7's GPS fix is a little off the road, like real GPS.
INSERT INTO trucks VALUES ('T7', 'R1', {p(-74.52, 40.40)});
INSERT INTO exits  VALUES ('EXIT-TTN', 'R1', {p(-74.66, 40.27)});
"""


async def setup(conn: asyncpg.Connection) -> None:
    await conn.execute(WORLD)


# --- 1. shapes and the lon/lat trap -------------------------------------------


async def exp1_shapes(conn: asyncpg.Connection) -> dict:
    print("\n=== 1. SHAPES: build Philadelphia twice, once with lon/lat swapped ===")
    row = await conn.fetchrow(f"""
        SELECT ST_AsText(a) AS a_wkt, ST_Y(a) AS a_lat,
               ST_AsText(b) AS b_wkt, ST_Y(b) AS b_lat,
               ST_Distance(a::geography, b::geography) / 1000 AS err_km
        FROM (SELECT {p(-75.17, 39.95)} AS a,
                     {p(39.95, -75.17)} AS b) s   -- b: (lat, lon) by mistake
    """)
    print(f"  ST_MakePoint(lon, lat): {row['a_wkt']:<24} lat={row['a_lat']:.2f}  -> Philadelphia")
    print(f"  ST_MakePoint(lat, lon): {row['b_wkt']:<24} lat={row['b_lat']:.2f} -> Antarctica")
    print(f"  the swap moved the warehouse {row['err_km']:,.0f} km. No error was raised.")
    return {
        "correct_lat": row["a_lat"],
        "swapped_lat": row["b_lat"],
        "swap_error_km": row["err_km"],
    }


# --- 2. which routes cross the storm ------------------------------------------


async def exp2_intersects(conn: asyncpg.Connection) -> dict:
    print("\n=== 2. ST_INTERSECTS: which routes cross STORM-1? ===")
    rows = await conn.fetch("""
        SELECT r.name,
               ST_Length(ST_Intersection(r.geom, h.geom)::geography) / 1000 AS km
        FROM routes r
        JOIN hazards h ON ST_Intersects(r.geom, h.geom)
        WHERE h.name = 'STORM-1'
        ORDER BY r.name
    """)
    for r in rows:
        print(f"  {r['name']} crosses the storm: {r['km']:.1f} km of it inside")
    print("  R2 (Philadelphia -> Baltimore) is not listed: it never touches the storm.")

    # `&&` compares only bounding boxes: fast, used by the index, but approximate.
    spur = "ST_GeomFromText('LINESTRING(-74.40 40.70, -74.20 40.50)', 4326)"
    bb = await conn.fetchrow(f"""
        SELECT {spur} && h.geom AS boxes, ST_Intersects({spur}, h.geom) AS exact
        FROM hazards h WHERE h.name = 'STORM-1'
    """)
    print(f"  a diagonal spur road passing the storm's corner: "
          f"&& = {bb['boxes']} (boxes overlap), ST_Intersects = {bb['exact']} (the road misses)")
    return {"crossing": [r["name"] for r in rows], "km_inside": {r["name"]: r["km"] for r in rows}}


# --- 3. along-route position: has T7 passed the exit? -------------------------


async def exp3_along_route(conn: asyncpg.Connection) -> dict:
    print("\n=== 3. ALONG THE ROUTE: has T7 passed the Trenton exit? (the S3 'stale' check) ===")
    row = await conn.fetchrow("""
        SELECT ST_LineLocatePoint(r.geom, t.geom) AS truck_frac,
               ST_LineLocatePoint(r.geom, e.geom) AS exit_frac,
               ST_Length(r.geom::geography)       AS route_m,
               ST_Distance(t.geom::geography,
                           ST_LineInterpolatePoint(r.geom, ST_LineLocatePoint(r.geom, t.geom))::geography
               ) AS gps_offset_m
        FROM routes r, trucks t, exits e
        WHERE r.name = 'R1' AND t.name = 'T7' AND e.name = 'EXIT-TTN'
    """)
    tf, ef = row["truck_frac"], row["exit_frac"]
    passed = tf > ef
    approx = (ef - tf) * row["route_m"]
    exact = await conn.fetchval("""
        SELECT ST_Length(ST_LineSubstring(geom, $1, $2)::geography)
        FROM routes WHERE name = 'R1'
    """, tf, ef)
    print(f"  ST_LineLocatePoint: T7 is at {tf:.3f} of R1, the exit at {ef:.3f} -> passed = {passed}")
    print(f"  ST_LineInterpolatePoint snaps the GPS fix onto the road: it was {row['gps_offset_m']:.0f} m off")
    print(f"  metres to the exit, (exit_frac - truck_frac) * length:   {approx:,.0f} m")
    print(f"  metres to the exit, ST_Length(ST_LineSubstring(...)):    {exact:,.0f} m")
    print(f"  difference: {approx - exact:+,.0f} m. Fractions are measured in flat degrees, not metres.")
    return {
        "truck_frac": tf,
        "exit_frac": ef,
        "passed": passed,
        "gps_offset_m": row["gps_offset_m"],
        "remaining_approx_m": approx,
        "remaining_exact_m": exact,
    }


# --- 4. geometry (degrees) vs geography (metres) ------------------------------


async def exp4_geometry_vs_geography(conn: asyncpg.Connection) -> dict:
    print("\n=== 4. GEOMETRY vs GEOGRAPHY: Newark -> Philadelphia ===")
    d = await conn.fetchrow("""
        SELECT ST_Distance(a.geom, b.geom)                       AS deg,
               ST_Distance(a.geom::geography, b.geom::geography) AS metres
        FROM warehouses a, warehouses b
        WHERE a.name = 'WH-NWK' AND b.name = 'WH-PHL'
    """)
    print(f"  ST_Distance(geometry):  {d['deg']:.3f}   <- degrees: not a useful unit")
    print(f"  ST_Distance(geography): {d['metres']:,.0f} m")

    pairs = "SELECT count(*) FROM warehouses a JOIN warehouses b ON a.name < b.name AND {cond}"
    geom_n = await conn.fetchval(pairs.format(cond="ST_DWithin(a.geom, b.geom, 5000)"))
    geog_n = await conn.fetchval(
        pairs.format(cond="ST_DWithin(a.geom::geography, b.geom::geography, 5000)"))
    print(f"  warehouse pairs 'within 5000' as geometry:  {geom_n}  <- 5000 DEGREES: everything matches")
    print(f"  warehouse pairs 'within 5000' as geography: {geog_n}  <- 5 km: correct")

    try:
        await conn.fetchval("""
            SELECT ST_Distance(a.geom, ST_Transform(b.geom, 3857))
            FROM warehouses a, warehouses b WHERE a.name = 'WH-NWK' AND b.name = 'WH-PHL'
        """)
        err = ""
    except asyncpg.PostgresError as e:
        err = str(e)
    print(f"  4326 vs 3857 in one call: ERROR {err}")
    return {
        "deg": d["deg"],
        "metres": d["metres"],
        "pairs_within_geom": geom_n,
        "pairs_within_geog": geog_n,
        "mixed_srid_error": err,
    }


# --- 5. GiST index, with and without ------------------------------------------

T7_GEOG = "'SRID=4326;POINT(-74.52 40.40)'::geography"
Q_GEOG = f"SELECT count(*) FROM pings WHERE ST_DWithin(geog, {T7_GEOG}, 10000)"
Q_CAST = f"SELECT count(*) FROM pings WHERE ST_DWithin(geom::geography, {T7_GEOG}, 10000)"


def _node_types(plan: dict) -> list[str]:
    """Every node type in an EXPLAIN (FORMAT JSON) plan tree, top to bottom."""
    out = [plan["Node Type"]]
    for child in plan.get("Plans", []):
        out += _node_types(child)
    return out


async def _explain(conn: asyncpg.Connection, query: str) -> tuple[str, float, int]:
    raw = await conn.fetchval(f"EXPLAIN (ANALYZE, FORMAT JSON) {query}")
    top = json.loads(raw)[0]
    rows = await conn.fetchval(query)
    return " > ".join(_node_types(top["Plan"])), top["Execution Time"], rows


async def exp5_gist(conn: asyncpg.Connection, n: int = 200_000) -> dict:
    print(f"\n=== 5. GiST INDEX: {n:,} GPS pings, count those within 10 km of T7 ===")
    await conn.execute("""
        DROP TABLE IF EXISTS pings;
        CREATE TABLE pings (id bigserial PRIMARY KEY,
                            geom geometry(Point, 4326),
                            geog geography(Point, 4326));
    """)
    await conn.execute("SELECT setseed(0.42)")  # same "random" rows every run
    await conn.execute("""
        INSERT INTO pings (geom, geog)
        SELECT pt, pt::geography
        FROM (SELECT ST_SetSRID(ST_MakePoint(-77 + 4 * random(), 38 + 3 * random()), 4326) AS pt
              FROM generate_series(1, $1)) s
    """, n)
    await conn.execute("ANALYZE pings")  # fresh statistics, or the planner guesses

    stages: list[tuple[str, str, str]] = [
        ("no_index", "", Q_GEOG),
        ("geog_index", "CREATE INDEX pings_geog_gist ON pings USING GIST (geog)", Q_GEOG),
        ("cast_on_geom_index",
         "DROP INDEX pings_geog_gist; CREATE INDEX pings_geom_gist ON pings USING GIST (geom)",
         Q_CAST),
        ("expr_index",
         "CREATE INDEX pings_geom_geog_gist ON pings USING GIST ((geom::geography))",
         Q_CAST),
    ]
    result: dict = {"rows": {}}
    print(f"  {'stage':<20} {'rows':>5} {'ms':>8}  plan")
    for name, ddl, query in stages:
        if ddl:
            await conn.execute(ddl)
            await conn.execute("ANALYZE pings")
        nodes, ms, rows = await _explain(conn, query)
        result[name] = nodes
        result["rows"][name] = rows
        print(f"  {name:<20} {rows:>5} {ms:>8.1f}  {nodes}")
    print("  cast_on_geom_index: the index is on geom, the query asks about geom::geography,")
    print("  a different expression, so the index can't be used. The expression index fixes it.")
    return result


async def main() -> None:
    conn = await connect()
    try:
        await setup(conn)
        await exp1_shapes(conn)
        await exp2_intersects(conn)
        await exp3_along_route(conn)
        await exp4_geometry_vs_geography(conn)
        await exp5_gist(conn)
    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(main())
