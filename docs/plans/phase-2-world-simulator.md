# Phase 2 — World + Simulator (S0: trucks move) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.
> **Executors (M1-plan.md, Phase 2; CLAUDE.md §6):**
> - Tasks 1–3 are **Tier 2**: the agent writes the tests listed in each task, then implements, and the teach-back for all of Phase 2 happens once, at the end (ADR 0028, 2026-12-26). One branch for the phase: `feat/world-models`. Steps below marked "developer" for writing tests are now the agent's.
> - Task 4 is a **walkthrough** (ADR 0026): the agent writes code *and* tests, then takes the developer through it section by section, then 3 teach-back questions. Not merged before that.
> - Task 5 is **Tier 3**: the agent builds it and explains it briefly.
> **Git:** one branch + one PR per task (names given per task). The developer runs every git command. "Commit" steps mean: stop and hand over the message. Before Task 1: merge `feat/postgis-lab` and the stray commit `70664f0` into `main` (STATUS.md), then branch from `main`.

**Goal:** A seeded US East Coast world (Atlas Distribution) whose trucks drive real roads on a MapLibre map, moved by a single simulator leader on a sim clock. The same seed gives the same positions at the same sim time (test).

**Architecture:** SQLAlchemy/GeoAlchemy2 models in `backend/app/models/`, migration `0002`. A scenario YAML is parsed by Pydantic and turned into rows by a seeded world builder (CLI). Road geometry comes from the public OSRM server through a `Router` adapter and is cached in `routes`, so it's fetched once at world setup and never by a tick (ADR 0021). The simulator is an asyncio task in the FastAPI process. It ticks only while it holds a Postgres advisory lock. Each tick runs a fixed number of SQL statements in one transaction (move, arrive, depart) and persists the sim time in `sim_state`. An SSE endpoint polls `sim_state.tick` and streams positions. The frontend draws warehouses, routes and trucks with MapLibre.

**Tech Stack:** existing backend (FastAPI, SQLAlchemy 2 async + asyncpg, GeoAlchemy2, Alembic, pytest-asyncio) + `pyyaml`, `httpx` (moves from dev to main deps). Frontend: existing Vite/React/TS + `maplibre-gl`. Tiles: OpenFreeMap (no key). Routing: OSRM public demo server (no key).

**Spec:** `docs/milestones/M1-plan.md` (Phase 2), `docs/milestones/M1.md`, ADRs 0001, 0002, 0004, 0011, 0015, 0017, 0019, **0021**, 0026. Lab facts: `labs/postgis-lab` (experiments 1, 3, 4).

## Global Constraints
- **No `datetime.now()`** anywhere in `app/` (ADR 0021). All times are timezone-aware UTC `datetime` / `timestamptz` (ADR 0004).
- **SI units:** metres, seconds, m/s. Column names carry the unit (`length_m`, `duration_s`, `speed_mps`, `progress_m`).
- **SRID 4326, (lon, lat) order** everywhere: YAML, Python tuples, WKT, GeoJSON. Metres come from `::geography`.
- **Async only, no lazy loading** (ADR 0015): relationships declared `lazy="raise"`; load with `selectinload`/`joinedload`.
- **Racy state** (truck/shipment status) changes only via `update(...).where(<expected status>)` (ADR 0011). The tick never loads trucks into Python.
- **Tests never touch the network** (CI has none): routing in tests uses a `FakeRouter`, and the OSRM parser uses `httpx.MockTransport` with a committed sample response.
- **Tests never wipe the dev world:** every DB test uses the `db_session` fixture (Task 1), which rolls back at the end. Tests create their own company (slug starting `test-`).
- PowerShell commands in docs; backend commands run from `backend/` with `uv run ...`.
- Fixed sim step **`TICK_S = 60`** sim seconds. Clock speeds: `0` (paused), `1` (1 real s = 60 sim s → 1 tick/s), `10` (10 ticks/s).
- Advisory lock key: **`SIM_LOCK_KEY = 21_0021`** (a constant in `app/sim/leader.py`).

## Review Focus
1. **(lat, lon) swapped in the YAML** → loading fails with a message naming the warehouse, instead of a truck driving to Antarctica (lab experiment 1). *Test in Task 3:* `test_warehouse_outside_operating_area_is_rejected`.
2. **OSRM down, rate-limited, or no route** → the build stops with a `RoutingError` naming the pair, and **nothing** of the world is committed (one transaction). *Tests in Task 2:* `test_osrm_error_code_raises_routing_error`; *Task 3:* `test_routing_failure_leaves_no_partial_world`.
3. **Backend restarted mid-simulation** → sim time and positions continue from `sim_state`; they don't jump back to the scenario start. *Test in Task 4:* `test_new_leader_resumes_from_persisted_state`.
4. **Two backend processes** (`--workers 2`, or a stray old process, see the Phase 0 recap) → exactly one ticks. *Test in Task 4:* `test_only_one_leader_at_a_time` + `test_lock_is_released_when_leader_connection_closes`.
5. **Browser opens/reconnects between ticks, or while paused** → the map shows the trucks at once: the stream sends a snapshot on connect. *Test in Task 5:* `test_stream_sends_snapshot_immediately`.

---

### Task 1: World models + migration 0002 + test DB fixture (Tier 2) — branch `feat/world-models`

**Files:**
- Create: `backend/app/models/__init__.py` (re-exports), `backend/app/models/base.py`, `backend/app/models/world.py`, `backend/alembic/versions/0002_world.py`, `backend/tests/test_models.py`
- Modify: `backend/alembic/env.py` (`target_metadata = Base.metadata` + GeoAlchemy2 `alembic_helpers`), `backend/tests/conftest.py` (add `db_session`)

**Interfaces (Produces):**
- `Base(DeclarativeBase)`.
- Tables (all `id: int` PK; FKs `ON DELETE CASCADE` from company down; `CHECK` constraints on status columns):

| Table | Columns |
|---|---|
| `companies` | `slug text unique`, `name`, `timezone text` (IANA, display only), `display_units text CHECK IN ('metric','imperial')`, `operating_area geometry(Polygon,4326)` |
| `warehouses` | `company_id`, `code text` (unique with company), `name`, `capacity_pallets int CHECK >= 0`, `geom geometry(Point,4326)` |
| `routes` | `cache_key text unique`, `provider text`, `geom geometry(LineString,4326)`, `length_m float`, `duration_s float` (no company: shared cache) |
| `trucks` | `company_id`, `code text` (unique with company), `home_warehouse_id`, `status text CHECK IN ('idle','in_transit','arrived')` default `idle`, `speed_mps float CHECK > 0`, `route_id` nullable, `progress_m float` default 0, `position geometry(Point,4326)` |
| `shipments` | `company_id`, `code`, `truck_id`, `route_id`, `origin_warehouse_id`, `destination_warehouse_id`, `status text CHECK IN ('planned','in_transit','delivered')` default `planned`, `planned_departure_at`, `planned_arrival_at` (timestamptz), `departed_at`, `delivered_at` (nullable timestamptz) |
| `orders` | `company_id`, `code`, `shipment_id`, `customer text`, `pallets int CHECK > 0`, `due_at timestamptz` |
| `sim_state` | `company_id` PK, `tick int`, `sim_time timestamptz`, `speed int CHECK IN (0,1,10)` |

- Why movement lives on `trucks` and the plan on `shipments`: the tick's move is one `UPDATE trucks ... FROM routes` (ADR 0021). Phase 6 reroutes change `trucks.route_id`, and the shipment keeps the original plan for the Gantt (S5).
- Fixture `db_session` (agent writes it **before** the developer writes the tests, Tier 3 plumbing): one connection, `begin()`, an `AsyncSession(bind=conn, join_transaction_mode="create_savepoint")`, rollback after the test. Plus a helper `make_company(session, slug="test-co") -> Company` (a 1°×1° box around Philadelphia).

- [ ] **Step 1 (agent):** `db_session` + `make_company` in `conftest.py`, and `env.py` wired to `Base.metadata` with `alembic_helpers.include_object / render_item / writer`. Commit `test: transactional db_session fixture`.
- [ ] **Step 2 (developer): write the failing tests** in `tests/test_models.py`:
  - `test_point_round_trips_as_lon_lat`: insert a warehouse at `(-75.17, 39.95)`; `SELECT ST_X(geom), ST_Y(geom)` → `(-75.17, 39.95)`.
  - `test_wrong_srid_is_rejected`: inserting a warehouse whose geom is `ST_Transform(..., 3857)` raises `DBAPIError` (the typed column enforces 4326).
  - `test_truck_status_check_constraint`: inserting a truck with `status="flying"` raises `IntegrityError`.
  - `test_warehouse_code_unique_per_company`: the same code twice in one company → `IntegrityError`; the same code in a second company → OK.
  - `test_lazy_load_raises`: loading a truck without options and touching `truck.home_warehouse` raises `InvalidRequestError` (`lazy="raise"`); with `selectinload` it works.
- [ ] **Step 3:** `uv run pytest tests/test_models.py -v` → FAIL (import error).
- [ ] **Step 4 (agent):** implement the models. `uv run alembic revision --autogenerate -m world`, rename to `0002_world.py` (`revision = "0002"`), **read it**: one GiST index per geometry column, no duplicate index, CHECKs present (add them by hand if autogenerate missed them).
- [ ] **Step 5:** `uv run alembic upgrade head`, `downgrade -1`, `upgrade head` → no errors. `uv run pytest -v` → all pass. `ruff check`, `ruff format --check`, `pyright` clean.
- [ ] **Step 6:** concepts.md: *transactional test fixture (savepoint rollback)*, *`lazy="raise"`*, *CHECK constraint*. Teach-back (3 questions), then hand over the commit `feat: world models and migration 0002`.

### Task 2: Routing adapter + `routes` cache (Tier 2) — branch `feat/routing`

**Files:**
- Create: `backend/app/world/__init__.py`, `backend/app/world/routing.py`, `backend/tests/test_routing.py`, `backend/tests/fixtures/osrm_newark_philadelphia.json` (a real OSRM response, recorded once by the agent, trimmed to ≤ 50 coordinates)
- Modify: `backend/pyproject.toml` (move `httpx` to main deps), `backend/app/settings.py` (`osrm_url: str = "https://router.project-osrm.org"`)

**Interfaces (Produces):**
- `LonLat = tuple[float, float]`
- `@dataclass(frozen=True) class RouteResult: coords: list[LonLat]; length_m: float; duration_s: float`
- `class RoutingError(Exception)`: message names origin and destination.
- `class Router(Protocol): provider: str; async def route(self, origin: LonLat, dest: LonLat) -> RouteResult`
- `class OsrmRouter`: `provider = "osrm"`, `__init__(self, client: httpx.AsyncClient, base_url: str)`. Calls `GET {base}/route/v1/driving/{lon},{lat};{lon},{lat}?overview=full&geometries=geojson`, 30 s timeout. Non-200, or `code != "Ok"`, or no routes → `RoutingError`.
- `class FakeRouter` (in `app/world/routing.py`, used by tests and offline dev): `provider = "fake"`; a straight line with 10 points; `length_m` = geography distance computed in Python (haversine); `duration_s = length_m / 25`; counts calls in `self.calls`.
- `def cache_key(provider: str, origin: LonLat, dest: LonLat) -> str`: `f"{provider}:{o_lon:.5f},{o_lat:.5f};{d_lon:.5f},{d_lat:.5f}"` (5 decimals ≈ 1 m).
- `async def get_or_fetch_route(session: AsyncSession, router: Router, origin: LonLat, dest: LonLat) -> Route`: look up by key; on a miss, call the router, `INSERT ... ON CONFLICT (cache_key) DO NOTHING`, then select. `length_m` is **recomputed by PostGIS** (`ST_Length(geom::geography)`) so it matches the stored line exactly (OSRM's `distance` can differ slightly). The tick divides by it.

- [ ] **Step 1 (developer): failing tests** in `tests/test_routing.py`:
  - `test_osrm_response_is_parsed`: `OsrmRouter` with `httpx.MockTransport` serving the fixture → `coords[0]` ≈ Newark and `coords[-1]` ≈ Philadelphia (within 0.01°), `length_m` between 120_000 and 160_000, and the request URL has `lon,lat` order (`-74.17` before `40.73`).
  - `test_osrm_error_code_raises_routing_error`: body `{"code": "NoRoute"}` → `RoutingError` containing both coordinates.
  - `test_osrm_http_429_raises_routing_error`.
  - `test_second_call_hits_the_cache`: `get_or_fetch_route` twice with a `FakeRouter` → same `Route.id`, `router.calls == 1`.
  - `test_cache_key_ignores_sub_metre_noise`: keys for `-75.170001` and `-75.170004` are equal.
  - `test_stored_length_matches_postgis`: `route.length_m == ST_Length(route.geom::geography)` (approx 1e-6).
- [ ] **Step 2:** run → FAIL. **Step 3 (agent):** implement. **Step 4:** run → PASS; lint/types clean.
- [ ] **Step 5:** concepts.md: *adapter / Protocol (structural typing)*, *cache key normalisation*, *recording a real response as a test fixture*. Teach-back, then commit `feat: OSRM routing adapter with routes cache`.

### Task 3: Scenario YAML + seeded world builder + CLI (Tier 2) — branch `feat/world-builder`

**Files:**
- Create: `backend/scenarios/us_east.yaml`, `backend/app/world/scenario.py`, `backend/app/world/builder.py`, `backend/app/world/__main__.py` (CLI), `backend/tests/test_world_builder.py`
- Modify: `backend/pyproject.toml` (`pyyaml`, dev `types-pyyaml`)

**Interfaces:**
- Consumes: models (Task 1), `Router`, `FakeRouter`, `OsrmRouter`, `get_or_fetch_route`, `RoutingError` (Task 2).
- Produces:
  - `class Scenario(BaseModel)`: `slug`, `name`, `seed: int`, `start_time: AwareDatetime` (must be UTC), `company: CompanySpec` (name, timezone, display_units, `operating_area: tuple[float, float, float, float]` as min_lon, min_lat, max_lon, max_lat), `warehouses: list[WarehouseSpec]` (code, name, `lon`, `lat`, capacity_pallets), `fleet: FleetSpec` (`trucks_per_warehouse: int`, `speed_mps: tuple[float, float]`), `shipments: ShipmentSpec` (`departure_window_s: tuple[int, int]`, `orders_per_shipment: tuple[int, int]`, `pallets: tuple[int, int]`, `due_slack_s: tuple[int, int]`), `events: list[dict] = []` (filled in Phase 3).
  - Validator: every warehouse lies inside `operating_area`, else `ValueError` naming the warehouse code and saying "check (lon, lat) order".
  - `def load_scenario(path: Path) -> Scenario`
  - `async def build_world(session: AsyncSession, scenario: Scenario, router: Router) -> Company`: deletes this slug's company (cascade; routes stay cached), then creates the company, warehouses, trucks, shipments, orders and `sim_state(tick=0, sim_time=start_time, speed=1)`. It **flushes, never commits** (the caller owns the transaction).
  - CLI: `uv run python -m app.world scenarios/us_east.yaml [--fake-router]`. One transaction, commits at the end, prints counts and the number of router calls.
- **Generation rules (determinism):** one `random.Random(scenario.seed)`, consumed in a fixed order: warehouses in YAML order → for each, `trucks_per_warehouse` trucks (`code = f"T{n:02d}"` in creation order, `speed_mps = uniform(*fleet.speed_mps)`, position = home warehouse) → for each truck, one shipment to `choice(other warehouses)`, departure `start_time + randint(*departure_window_s)` s, planned arrival `departure + route.length_m / speed_mps`, then `randint(*orders_per_shipment)` orders with `pallets = randint(*pallets)` and `due_at = planned_arrival + randint(*due_slack_s)`. Customer names come from a fixed list in the builder, chosen with the same RNG. Routes are fetched for distinct (origin, destination) pairs, in sorted order.
- **`us_east.yaml` (agent writes it):** slug `atlas-us-east`, Atlas Distribution, seed 42, start `2026-10-29T12:00:00Z`, timezone `America/New_York`, display `imperial`, area `(-78.5, 37.0, -70.5, 42.8)`. Six warehouses: WH-BOS Boston (-71.06 42.36), WH-HFD Hartford (-72.68 41.76), WH-NWK Newark (-74.17 40.73), WH-PHL Philadelphia (-75.17 39.95), WH-BAL Baltimore (-76.61 39.29), WH-RIC Richmond (-77.44 37.54). 4 trucks each (24), speeds 22–28 m/s, departures within 0–4 h, 1–4 orders of 2–8 pallets, due slack 0.5–2 h.

- [ ] **Step 1 (developer): failing tests** in `tests/test_world_builder.py` (a small inline scenario with 3 warehouses, `slug="test-world"`, `FakeRouter`):
  - `test_counts_match_the_scenario`: warehouses == 3, trucks == 3 × `trucks_per_warehouse`, shipments == trucks, every shipment has ≥ 1 order, `sim_state.tick == 0`.
  - `test_same_seed_same_world`: build, snapshot `(truck code, speed_mps, shipment destination, planned_departure_at)` sorted; build again (rebuild) → identical snapshot.
  - `test_different_seed_different_world`: seed 1 vs seed 2 → snapshots differ.
  - `test_no_shipment_goes_to_its_own_warehouse`.
  - `test_rebuild_reuses_cached_routes`: second build → `router.calls` unchanged.
  - `test_warehouse_outside_operating_area_is_rejected`: a warehouse with lon/lat swapped → `ValidationError` mentioning its code.
  - `test_routing_failure_leaves_no_partial_world`: a router that raises `RoutingError` on the 2nd pair → the error propagates, and after `rollback()` there's no `test-world` company.
  - `test_us_east_yaml_loads`: `load_scenario("scenarios/us_east.yaml")` succeeds; 6 warehouses.
- [ ] **Step 2:** run → FAIL. **Step 3 (agent):** implement. **Step 4:** run → PASS; lint/types clean.
- [ ] **Step 5 (developer, real network, once):** `uv run python -m app.world scenarios/us_east.yaml` → prints 6 warehouses, 24 trucks, 24 shipments, ≤ 30 router calls. Run it again → 0 router calls. Spot check: `SELECT round(length_m/1000) FROM routes` look like real road distances (Newark→Philadelphia ≈ 140 km, not the straight 121 km).
- [ ] **Step 6:** concepts.md: *Pydantic validation of config files*, *consuming a seeded RNG in a fixed order*, *who owns the transaction (flush vs commit)*. Teach-back, then commit `feat: scenario loader and seeded US East world builder`.

### Task 4: SimClock + tick + advisory-lock leader + sim endpoints (Walkthrough) — branch `feat/simulator`

**Files:**
- Create: `backend/app/sim/__init__.py`, `backend/app/sim/clock.py`, `backend/app/sim/tick.py`, `backend/app/sim/leader.py`, `backend/app/routers/sim.py`, `backend/tests/test_clock.py`, `backend/tests/test_tick.py`, `backend/tests/test_leader.py`, `backend/tests/test_sim_api.py`
- Modify: `backend/app/main.py` (lifespan starts the leader task when `sim_company_slug` is set), `backend/app/settings.py` (`sim_company_slug: str | None = None`), `.env.example` (`SIM_COMPANY_SLUG=atlas-us-east`)

**Interfaces:**
- Consumes: models, `sim_state` row (Tasks 1, 3).
- Produces:
  - `class SimClock`: `__init__(self, tick: int, sim_time: datetime, speed: int)`; `now() -> datetime`; `advance() -> datetime` (`tick += 1`, `sim_time += TICK_S`); `speed`; `real_interval_s() -> float | None` (`None` when paused, else `1 / speed`). Pure, no I/O. Sim time is **tick-driven**, not wall-clock-driven: that is what makes positions a pure function of (seed, scenario, tick).
  - `async def tick(session: AsyncSession, company_id: int, now: datetime) -> TickResult` in `tick.py`: exactly three statements, in this order. (1) **move**: `UPDATE trucks t SET progress_m = LEAST(t.progress_m + t.speed_mps * :dt, r.length_m), position = ST_LineInterpolatePoint(r.geom::geography, LEAST(...) / r.length_m)::geometry, status = CASE WHEN ... >= r.length_m THEN 'arrived' ELSE 'in_transit' END FROM routes r WHERE t.route_id = r.id AND t.company_id = :c AND t.status = 'in_transit' RETURNING t.id, t.status`. (2) **arrive**: shipments of the trucks that just arrived → `delivered`, `delivered_at = :now`, `WHERE status = 'in_transit'`. (3) **depart**: CTE `UPDATE shipments SET status='in_transit', departed_at=:now WHERE status='planned' AND planned_departure_at <= :now RETURNING truck_id, route_id`, then `UPDATE trucks SET status='in_transit', route_id=..., progress_m=0 WHERE status='idle'`. Then update `sim_state` (tick, sim_time). Caller commits. `TickResult(moved: int, arrived: int, departed: int)`.
    - Geography interpolation (PostGIS ≥ 3.4): the fraction is measured in **metres along the line**, which avoids lab experiment 3's planar-fraction trap.
  - `async def run_leader(engine: AsyncEngine, company_slug: str, *, retry_s: float = 5.0) -> None` in `leader.py`: keep one dedicated connection; loop `SELECT pg_try_advisory_lock(SIM_LOCK_KEY)`. While not leader, sleep `retry_s`. As leader: load `SimClock` from `sim_state`; loop: re-read `sim_state.speed` (so any worker's speed change applies); if paused, sleep 0.5 s; else `advance()`, `tick()`, commit, `await asyncio.sleep(clock.real_interval_s())`. No catch-up: a slow tick slows the sim, it never skips sim time. Exceptions in a tick are logged and the loop continues; a lost connection drops the lock and the loop goes back to "not leader".
  - `GET /api/sim` → `{"tick", "sim_time", "speed"}`; `POST /api/sim/speed {"speed": 0|1|10}` → 200, or 422 for other values. Conditional update, no load-modify-commit.
- **Tests (agent-written, walkthrough):**
  - `test_clock_advance_is_fixed_step`; `test_paused_clock_has_no_interval`; `test_clock_never_reads_wall_time` (grep-style check: `app/` contains no `datetime.now(`/`utcnow(`).
  - `test_truck_departs_at_planned_time`; `test_truck_moves_speed_times_dt`: after one move, `progress_m == speed_mps * 60`, and the geography distance from the start along the line equals `progress_m` within 1 m.
  - `test_truck_stops_exactly_at_destination`: never `progress_m > length_m`; position == route end; shipment `delivered`, `delivered_at` == that tick's time.
  - `test_tick_statement_count_is_constant`: count statements with a SQLAlchemy `before_cursor_execute` listener → same count with 3 trucks and with 30 (the N+1 lesson).
  - **`test_same_seed_same_positions_at_same_sim_time`** (the phase's done-when): build `test-world` with `FakeRouter`, run 120 ticks, snapshot `(code, ST_X, ST_Y, status)`; rebuild, run 120 ticks again → identical. Then 60 + 60 ticks (split) → identical as well.
  - `test_only_one_leader_at_a_time`: two connections try the lock → exactly one `True`.
  - `test_lock_is_released_when_leader_connection_closes`: close the first → the second now gets `True`.
  - `test_new_leader_resumes_from_persisted_state`: set `sim_state` to tick 500 → a freshly loaded `SimClock` starts at 500, not 0.
  - `test_speed_endpoint_rejects_other_values` (422 for `5`), `test_speed_endpoint_updates_state`.
- [ ] **Step 1 (agent):** write the tests above → run → FAIL.
- [ ] **Step 2 (agent):** implement `clock.py`, `tick.py`, `leader.py`, `routers/sim.py`, lifespan → tests PASS; lint/types clean.
- [ ] **Step 3 (agent, manual check):** `.env` with `SIM_COMPANY_SLUG=atlas-us-east`; start uvicorn twice (ports 8000 and 8001); `GET /api/sim` on either shows `tick` increasing about 1/s; stop the leader → the other takes over within `retry_s`, and `tick` continues from where it was.
- [ ] **Step 4: Walkthrough with the developer** (section by section: SimClock → the three tick statements with their SQL → the advisory lock → lifespan). Show the SQL emitted (`echo=True`). Then **3 teach-back questions** (draft: why is sim time tick-driven and not `start + elapsed real time`; what happens to the lock if the leader process is killed with `taskkill`; why `LEAST(...)` and what would break without it). A weak answer → ADR 0026 says this piece moves back to Tier 1.
- [ ] **Step 5:** concepts.md: *tick-driven time*, *UPDATE ... FROM (join in an update)*, *data-modifying CTE*, *session-level advisory lock held by a dedicated connection*, *FastAPI lifespan*, *`ST_LineInterpolatePoint` on geography*. post-ideas row: "How I made a fleet simulator replayable: time is a tick counter, not a clock". Commit `feat: sim clock, tick and advisory-lock leader`.

### Task 5: SSE positions + MapLibre map (Tier 3) — branch `feat/live-map`

**Files:**
- Create: `backend/app/routers/world.py` (`GET /api/world`), `backend/app/routers/stream.py` (`GET /api/sim/stream`), `backend/tests/test_world_api.py`, `backend/tests/test_stream.py`, `frontend/src/api/world.ts`, `frontend/src/api/world.test.ts`, `frontend/src/api/positions.ts`, `frontend/src/api/positions.test.ts`, `frontend/src/map/FleetMap.tsx`
- Modify: `backend/app/main.py` (routers), `frontend/package.json` (`maplibre-gl`), `frontend/src/App.tsx` (map full screen, health badge + sim time + Pause/×1/×10 buttons in a top bar)

**Interfaces:**
- `GET /api/world` → `{"company": {slug, name, timezone, display_units, bbox}, "warehouses": GeoJSON FeatureCollection (code, name), "routes": GeoJSON FeatureCollection (route_id, length_m)}` for routes used by this company's shipments. Built with `ST_AsGeoJSON` in SQL. 404 when `sim_company_slug` has no world.
- `GET /api/sim/stream` → `text/event-stream` (`StreamingResponse`, hand-written format, no extra dependency). **First event immediately** = a snapshot; then poll `sim_state.tick` every 0.25 s and send a new event when it changes. Event: `id: <tick>`, `data: {"tick", "sim_time", "trucks": [{"code", "lon", "lat", "status"}]}`. One query per event (no per-truck queries). A `: keepalive` comment every 15 s.
  - Server-side polling of `sim_state`, not `LISTEN/NOTIFY`: works with any number of workers and no extra connection type. NOTIFY is an M2 note.
- Frontend: `fetchWorld(): Promise<World | null>` never throws (same pattern as `fetchHealth`); `parsePositions(data: string): Positions | null` returns `null` on malformed JSON; `subscribePositions(onData): () => void` wraps `EventSource('/api/sim/stream')` and returns an unsubscribe function. `FleetMap` uses OpenFreeMap style `https://tiles.openfreemap.org/styles/liberty`, fits to `bbox`, draws routes (lines), warehouses (labelled squares), trucks (circles coloured by status) and calls `setData` per event. Truck positions jump once per tick; no animation (Simplicity First).
- [ ] **Step 1:** backend tests: `test_world_returns_geojson_lon_lat` (first warehouse coordinates are (lon, lat)); `test_stream_sends_snapshot_immediately` (read the first event from the streaming response without any tick, it contains all the company's trucks); `test_stream_event_has_id_and_data`. Frontend tests: `parsePositions` valid / malformed; `fetchWorld` returns `null` on 502 text body and on network error. Run → FAIL.
- [ ] **Step 2:** implement → PASS; backend lint/types; `npm run lint`, `format:check`, `npx tsc -b`, `npm test -- --run`, `npm run build`.
- [ ] **Step 3 (manual, done-when):** build the world (Task 3 Step 5), `uvicorn` with `SIM_COMPANY_SLUG`, `npm run dev` → trucks leave their warehouses and move along real roads; ×10 speeds them up; Pause freezes them; kill uvicorn and restart → the map reconnects and trucks continue from where they were.
- [ ] **Step 4:** concepts.md: *SSE wire format (`id:`/`data:`/blank line, comments as keepalive)*, *GeoJSON FeatureCollection*, *vector tiles + style URL*. Brief explanation to the developer. Commit `feat: live fleet map over SSE`.

---

**Phase done when:** all five PRs are merged with CI green; `test_same_seed_same_positions_at_same_sim_time` passes in CI; trucks visibly move on real roads in the browser; the three teach-backs (Tasks 1–3) and the walkthrough (Task 4) are passed. Then update `docs/STATUS.md`, `docs/learning/recaps/phase-2.md`, and journal entries only for real failures and numbers (e.g. tick duration in ms with 24 trucks, the OSRM vs straight-line distance difference).

## Calls made in this plan (review these)
1. **OSRM public server**, not ORS: no API key, so no secret to manage. It's called only by the world-builder CLI; tests use `FakeRouter` / a recorded response.
2. **Sim time is tick-driven** (`start + tick × 60 s`) and persisted in `sim_state`. This makes ADR 0021's "pure function of (seed, scenario, time)" literally true, and lets any worker read the time.
3. **Speed variation = a per-truck speed from the seeded RNG**, fixed for the trip. Per-tick noise adds nothing the demo or evals need.
4. **Movement on `trucks`, plan on `shipments`**; one truck = one shipment in Phase 2 (no return trips). The tick uses three fixed statements (move, arrive, depart), not one: still constant per tick, never per truck.
5. **One `warehouses` table** (depots are warehouses trucks start from), with `capacity_pallets` already there for Phase 6.
6. **Tests roll back inside a savepoint** on the dev DB, instead of a separate test database: no extra setup on Windows or in CI.
7. **SSE stream polls `sim_state` server-side** instead of LISTEN/NOTIFY; the sim speed endpoint has no CSRF header yet (auth arrives in Phase 7).
