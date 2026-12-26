# Phase 1 — PostGIS Lab Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.
> **Executor (M1-plan.md, Phase 1):** Tasks 1–4 are **Sub** (an agent builds the lab). Task 5 is **You**: the developer does the exercises. Agents never fill in `exercises.py`.
> **Git:** the developer runs git (branch `feat/postgis-lab`, one PR). "Commit" steps below mean: stop and hand the developer the message.

**Goal:** A runnable lab, `labs/postgis-lab`, that shows each spatial idea Corridor needs (shapes, `ST_Intersects`, along-route position, geometry vs geography, GiST), each next to the trap it prevents. It also has exercises the developer solves and pytest checks.

**Architecture:** A standalone Python lab in the race-lab style: one script (`postgis_lab.py`) with numbered experiments that print what happens, raw SQL through `asyncpg`, tests in `tests/`. It uses the **existing compose PostGIS** (`localhost:5434`) in its own schema `postgis_lab`, which is dropped and rebuilt on every run, so it never touches the app's `public` tables. No ORM: GeoAlchemy2 arrives in Phase 2. Here we learn the SQL it will emit.

**Tech Stack:** Python 3.12, asyncpg, pytest, PostGIS 3.5 (compose service `db`).

**Spec:** `docs/milestones/M1-plan.md` (Phase 1), ADR 0019 (PostGIS + Shapely, SRID 4326, geography for metres), ADR 0004 (SI units), `docs/learning/concepts.md` → Geospatial, `CLAUDE.md` §7 (teaching) and §9 (real PostGIS, invariants).

## Global Constraints
- DSN env var `DSN`, default `postgresql://corridor:corridor@localhost:5434/corridor`. All lab objects live in schema `postgis_lab`. Every connection sets `search_path = postgis_lab, public` (PostGIS functions live in `public`).
- SRID **4326** everywhere unless an experiment is deliberately showing a mismatch. Coordinates are written **(lon, lat)**.
- Distances are reported in **metres** (ADR 0004), and in km only when printed.
- Windows/PowerShell commands in the README, calling `.venv\Scripts\python.exe` directly (same as race-lab).
- Tests assert **plan node types and geometric facts, never timings** (timings are printed, not asserted).
- Random data is seeded (`SELECT setseed(0.42)`) so every run builds the same rows.

## The world (fixed lab data, approximate real coordinates)
| Name | Kind | Coordinates (lon lat) |
|---|---|---|
| `WH-NWK` Newark | warehouse point | -74.17 40.73 |
| `WH-PHL` Philadelphia | warehouse point | -75.17 39.95 |
| `WH-BAL` Baltimore | warehouse point | -76.61 39.29 |
| `R1` Newark → Philadelphia (I-95 / NJ Turnpike) | route line | -74.17 40.73, -74.40 40.50, -74.66 40.27, -74.85 40.10, -75.17 39.95 |
| `R2` Philadelphia → Baltimore | route line | -75.17 39.95, -75.55 39.74, -76.00 39.55, -76.61 39.29 |
| `STORM-1` central NJ | hazard polygon | box lon -74.75…-74.30, lat 40.15…40.55 |
| `T7` truck GPS fix on R1 (slightly off the line, like real GPS) | point | -74.52 40.40 |
| `EXIT-TTN` Trenton exit on R1 | point (= R1 vertex 3) | -74.66 40.27 |

Tables (all in `postgis_lab`): `warehouses(name text pk, geom geometry(Point,4326))`, `routes(name text pk, geom geometry(LineString,4326))`, `hazards(name text pk, geom geometry(Polygon,4326))`, `trucks(name text pk, route text, geom geometry(Point,4326))`, `exits(name text pk, route text, geom geometry(Point,4326))`, and for experiment 5 `pings(id bigserial pk, geom geometry(Point,4326), geog geography(Point,4326))`.

## File structure
```
labs/postgis-lab/
  README.md            run steps, expected output, the exercises
  requirements.txt     asyncpg>=0.29, pytest>=8
  pytest.ini           pythonpath = . ; testpaths = tests
  postgis_lab.py       connect(), setup(), experiments 1–5, main()
  exercises.py         the developer's SQL answers (constants start as None)
  tests/test_lab.py        pins the lab's facts (agent-written)
  tests/test_exercises.py  checks the developer's answers (skips unanswered ones)
```

## Review Focus
1. **Compose DB not running** → `connect()` exits with one clear line (`Start it with: docker compose up -d db`), not an asyncpg traceback. *Test in Task 1:* `test_connect_with_dead_port_exits_with_hint`.
2. **Running the lab twice / after a crash** → `setup()` is idempotent (`DROP SCHEMA IF EXISTS postgis_lab CASCADE` first). *Test in Task 1:* `test_setup_is_idempotent`.
3. **Lab leaks into the app DB** → nothing is created in `public`. *Test in Task 1:* `test_setup_creates_nothing_in_public`.
4. **Planner flakiness in the index experiment** → assert node types (`Seq Scan` vs `Index`), run `ANALYZE` after the bulk insert, never assert milliseconds. *Tests in Task 2.*
5. **Unanswered exercises** → `pytest` shows them as **skipped**, so the suite stays green before the developer starts. *Test in Task 3:* the skip itself (`pytest -v` lists 5 skipped).

---

### Task 1: Lab scaffold, world data, experiments 1–4 (Sub)

**Files:**
- Create: `labs/postgis-lab/requirements.txt`, `pytest.ini`, `postgis_lab.py`, `tests/test_lab.py`

**Interfaces (Produces):**
- `DSN: str`
- `async def connect(dsn: str = DSN) -> asyncpg.Connection`: sets `search_path`. On `OSError`/`ConnectionRefusedError` → `SystemExit("Cannot reach PostGIS at <dsn>. Start it with: docker compose up -d db")`.
- `async def setup(conn) -> None`: `CREATE EXTENSION IF NOT EXISTS postgis`, drop/recreate the schema, create the tables, insert the world above.
- `async def exp1_shapes(conn) -> dict`, `exp2_intersects(conn) -> dict`, `exp3_along_route(conn) -> dict`, `exp4_geometry_vs_geography(conn) -> dict`: each prints its section and **returns the numbers it printed**, so tests reuse it.
- `async def main() -> None` runs all experiments in order.

**What each experiment shows (the content the subagent must get right):**
1. **Shapes and the lon/lat trap.** Build WH-PHL with `ST_SetSRID(ST_MakePoint(lon, lat), 4326)` and again with the arguments swapped. Print `ST_AsText`, `ST_X`, `ST_Y`; the swapped one has lat −75.17 (Antarctica). Print the geography distance between the two in km. Returns `{"correct_lat", "swapped_lat", "swap_error_km"}`.
2. **ST_Intersects.** Which routes cross STORM-1, plus km of each route inside the storm (`ST_Length(ST_Intersection(r.geom, h.geom)::geography)`). Also show the bounding-box operator `&&` (true for any overlap of boxes) next to `ST_Intersects` (exact). Returns `{"crossing": ["R1"], "km_inside": {"R1": float}}`.
3. **Along-route position (the S3 "stale" check).** `ST_LineLocatePoint(R1, T7)` → fraction; `ST_LineInterpolatePoint(R1, fraction)` → snapped point; GPS offset in m (`ST_Distance` geography between fix and snapped point); exit fraction; `passed = truck_frac > exit_frac`. Remaining metres two ways: (a) `(exit_frac - truck_frac) * ST_Length(R1::geography)`, (b) exact `ST_Length(ST_LineSubstring(R1, truck_frac, exit_frac)::geography)`. Print both and the difference. The lesson: fractions are measured in planar degrees, not metres. Returns `{"truck_frac", "exit_frac", "passed", "gps_offset_m", "remaining_approx_m", "remaining_exact_m"}`.
4. **geometry vs geography.** Newark→Philadelphia `ST_Distance` as geometry (≈1.3 "degrees") vs geography (≈126 km). The 5000-degree bug: `ST_DWithin(a.geom, b.geom, 5000)` counts **every** warehouse pair, while `ST_DWithin(a.geom::geography, b.geom::geography, 5000)` counts none. The SRID-mismatch error: `ST_Distance` of a 4326 point and an `ST_Transform(..., 3857)` point raises; catch and print the message. Returns `{"deg", "metres", "pairs_within_geom", "pairs_within_geog", "mixed_srid_error": str}`.

- [ ] **Step 1: Write the failing tests** in `tests/test_lab.py` (race-lab pattern: a sync test wraps `asyncio.run`, fresh `setup()` per test):
  - `test_connect_with_dead_port_exits_with_hint`: `connect("postgresql://x:x@localhost:1/x")` raises `SystemExit`, and the message contains `docker compose up -d db`.
  - `test_setup_is_idempotent`: `setup()` twice, then `SELECT count(*) FROM routes` == 2.
  - `test_setup_creates_nothing_in_public`: the `information_schema.tables` count for `table_schema='public'` is equal before and after `setup()`.
  - `test_swapped_coordinates_land_in_antarctica`: `swapped_lat < -60` and `swap_error_km > 5000`.
  - `test_only_r1_crosses_the_storm`: `crossing == ["R1"]`, `0 < km_inside["R1"] < 80`.
  - `test_t7_has_not_passed_the_trenton_exit`: `0 < truck_frac < exit_frac < 1`, `passed is False`, `gps_offset_m < 3000`.
  - `test_fraction_estimate_differs_from_exact_length`: `remaining_exact_m > 0`, and `abs(remaining_approx_m - remaining_exact_m) > 1` (the trap is real), but `< 0.05 * remaining_exact_m` (it's small).
  - `test_geometry_distance_is_degrees_geography_is_metres`: `1 < deg < 2`, `110_000 < metres < 135_000`, `pairs_within_geom == 3` (unordered distinct pairs), `pairs_within_geog == 0`, `"mixed SRID" in mixed_srid_error` (case-insensitive).
- [ ] **Step 2:** `docker compose up -d db` (repo root), then `.venv\Scripts\python.exe -m pytest tests/test_lab.py -v` → all FAIL (import error).
- [ ] **Step 3:** Implement `postgis_lab.py` per the Interfaces above.
- [ ] **Step 4:** Run the tests → 8 passed. Run `python postgis_lab.py` → sections 1–4 print without errors.
- [ ] **Step 5:** Hand off the commit: `feat: postgis lab with shapes, intersects, along-route and geography experiments`.

### Task 2: Experiment 5, GiST index with and without (Sub)

**Files:** Modify `labs/postgis-lab/postgis_lab.py`, `tests/test_lab.py`

**Interfaces (Produces):** `async def exp5_gist(conn, n: int = 200_000) -> dict` returning `{"no_index": str, "geog_index": str, "cast_on_geom_index": str, "expr_index": str}` (the top scan node type found in each plan), plus printed timings.

**Content:** fill `pings` with `n` seeded random points in lon −77…−73, lat 38…41 (`setseed` then `generate_series`), filling both `geom` and `geog`, then `ANALYZE`. Query: count pings within 10 km of T7. For each stage run `EXPLAIN (ANALYZE, FORMAT JSON)`, extract the scan node types and the execution time:
  1. no index, `ST_DWithin(geog, T7::geography, 10000)` → Seq Scan
  2. `CREATE INDEX ... USING GIST (geog)` → index used
  3. trap: GiST on `geom` only, query `ST_DWithin(geom::geography, ...)` → **Seq Scan** (the cast hides the column from the index)
  4. fix: expression index `USING GIST ((geom::geography))` → index used

Print a 4-line table: stage, node type, ms, rows (rows must be equal in all 4).

- [ ] **Step 1: Failing tests:** `test_seq_scan_without_index`, `test_geography_gist_index_is_used` (node contains `"Index"`), `test_cast_defeats_geometry_index` (contains `"Seq Scan"`), `test_expression_index_fixes_the_cast` (contains `"Index"`), `test_same_row_count_in_every_stage`. Use `n=50_000` in tests to keep them fast. If the planner still picks a Seq Scan at 50k, raise `n` in the tests; never weaken the assertion.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → 13 passed in `test_lab.py`; `python postgis_lab.py` prints section 5.
- [ ] **Step 5:** Hand off the commit: `feat: postgis lab GiST experiment, including the cast-defeats-index trap`.

### Task 3: Exercises + checker + README (Sub)

**Files:** Create `labs/postgis-lab/exercises.py`, `tests/test_exercises.py`, `README.md`

**`exercises.py`**: five module-level constants, each `None` with a docstring-comment stating the task and the expected **columns** (never the answer):
- `E1_WAREHOUSES_NEAR_STORM`: names of warehouses within 50 km of STORM-1, sorted. Columns: `name`.
- `E2_KM_INSIDE_STORM`: each route that crosses any hazard, with km inside, rounded to 1 decimal. Columns: `route, km`.
- `E3_T7_STATUS`: has T7 passed EXIT-TTN, and the exact metres to it along R1 (0 if passed). Columns: `passed, metres_to_exit`.
- `E4_NEAREST_WAREHOUSE`: the warehouse nearest to T7 using the KNN operator `<->`, with the geography distance in metres. Columns: `name, metres`.
- `E5_FIX_THE_BUG`: a correct rewrite of the provided buggy query `SELECT name FROM warehouses w, trucks t WHERE t.name='T7' AND ST_DWithin(w.geom, t.geom, 60000)` (60 km). Columns: `name`.

**`tests/test_exercises.py`**: one test per exercise. `pytest.skip("not answered yet")` when the constant is `None`; otherwise run it on a fresh `setup()` and compare to the expected values. **The subagent derives the expected values by running its own reference queries locally and writes only the values into the test, never the reference SQL** (no answer key in the repo). Floats are compared with `pytest.approx(rel=0.01)`.

**`README.md`**: race-lab structure: what it teaches (ADR 0019 link), run steps for PowerShell (compose db, venv, `python postgis_lab.py`, `pytest -v`), the **real expected output** pasted from a run, troubleshooting (DB not up; `postgis` extension missing), then an **Exercises** section: the 5 tasks, a hint each, pointing to which experiment shows the needed function, and "How to check: `pytest tests/test_exercises.py -v`".

- [ ] **Step 1:** Write `exercises.py` + `test_exercises.py`. Run `pytest -v` → 13 passed, 5 skipped.
- [ ] **Step 2 (verification of the checker, then revert):** temporarily put the reference answers in `exercises.py` → 18 passed. Put a deliberately wrong E5 (the buggy query itself) → E5 fails. Restore all constants to `None`. `git diff exercises.py` shows only `None`s.
- [ ] **Step 3:** Write `README.md` with the real output of `python postgis_lab.py`.
- [ ] **Step 4:** Hand off the commit: `feat: postgis lab exercises with checker and README`.

### Task 4: Glossary + post ideas (Sub)

**Files:** Modify `docs/learning/concepts.md` (Geospatial section), `docs/learning/post-ideas.md`

- [ ] **Step 1:** Add plain-definition + example entries (Corridor wording, short like the existing ones): `ST_LineInterpolatePoint`, `ST_LineSubstring`, `&&` bounding-box operator, KNN `<->`, "(lon, lat) order", "a cast hides the column from the index (expression index)", "along-line fractions are planar, not metres", `EXPLAIN ANALYZE` (if not already present: check first). Don't rewrite existing entries.
- [ ] **Step 2:** Add post-ideas rows: "ST_DWithin(…, 5000) returned every warehouse: degrees vs metres"; "Swap lat/lon and Philadelphia moves to Antarctica"; "One `::geography` cast silently turned off my spatial index".
- [ ] **Step 3:** Hand off the commit: `docs: geospatial concepts and post ideas from the PostGIS lab`.

### Task 5: Exercises + teach-back (You)

- [ ] Run the lab and read each section's output against the code.
- [ ] Solve E1–E5 in `exercises.py` until `pytest tests/test_exercises.py -v` → 5 passed. Hints on request; no answers.
- [ ] Teach-back in the main session: explain in your own words `ST_Intersects`, `ST_LineLocatePoint`, `ST_LineInterpolatePoint`, geometry vs geography, GiST (+ why the cast defeats it). Then 3 questions from the main session.
- [ ] Commit your answers: `test: solve postgis lab exercises`. Open the PR.

**Phase done when:** 18 tests green locally, and the teach-back is passed. Then update `docs/STATUS.md` and `docs/learning/recaps/phase-1.md`.
