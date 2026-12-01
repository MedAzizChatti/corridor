# PostGIS lab

The spatial SQL Corridor needs, each function shown next to the trap it prevents.
Companion to [ADR 0019](../../docs/decisions/0019-postgis-and-shapely.md) (PostGIS, SRID 4326, geography for metres).
Plain definitions are in [`concepts.md` → Geospatial](../../docs/learning/concepts.md).

| # | Experiment | Trap it shows |
|---|---|---|
| 1 | Points with `ST_MakePoint` | swap lon/lat and Philadelphia moves to Antarctica, with no error |
| 2 | `ST_Intersects`, `ST_Intersection` | `&&` only compares bounding boxes |
| 3 | `ST_LineLocatePoint`, `ST_LineInterpolatePoint`, `ST_LineSubstring` | a fraction along a line is measured in degrees, not metres |
| 4 | geometry vs geography | `ST_DWithin(geom, geom, 5000)` means 5000 **degrees**; mixed SRIDs raise an error |
| 5 | GiST index + `EXPLAIN ANALYZE` | a `::geography` cast in the query stops the index from being used |

The world: three warehouses (Newark, Philadelphia, Baltimore), two routes along I-95, one storm box over central New Jersey, and truck T7 heading for the Trenton exit. The coordinates are approximate, not real roads; real roads come in Phase 2.

## Run (Windows, PowerShell)

Requirements: Docker Desktop, Python 3.12.

**Step 1: start the project's PostGIS** (from the repo root; the same database as the app, port 5434)
```powershell
docker compose up -d db
```
The lab only works inside its own schema `postgis_lab`, which it drops and rebuilds on every run. It never touches the app's tables.

**Step 2: create the virtual environment** (first time only)
```powershell
cd labs\postgis-lab
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

**Step 3: run the lab**
```powershell
.venv\Scripts\python.exe postgis_lab.py
```

**Step 4: run the tests**
```powershell
.venv\Scripts\python.exe -m pytest -v
```
Expected before you start the exercises: `13 passed, 5 skipped`.

**Troubleshooting**
- `Cannot reach PostGIS at ... Start it with: docker compose up -d db` → the database isn't running. Check `docker ps` for `corridor-db-1`.
- A different database: `$env:DSN="postgresql://user:pass@host:port/db"; .venv\Scripts\python.exe postgis_lab.py`.

## Expected output

```
=== 1. SHAPES: build Philadelphia twice, once with lon/lat swapped ===
  ST_MakePoint(lon, lat): POINT(-75.17 39.95)      lat=39.95  -> Philadelphia
  ST_MakePoint(lat, lon): POINT(39.95 -75.17)      lat=-75.17 -> Antarctica
  the swap moved the warehouse 14,964 km. No error was raised.

=== 2. ST_INTERSECTS: which routes cross STORM-1? ===
  R1 crosses the storm: 52.5 km of it inside
  R2 (Philadelphia -> Baltimore) is not listed: it never touches the storm.
  a diagonal spur road passing the storm's corner: && = True (boxes overlap), ST_Intersects = False (the road misses)

=== 3. ALONG THE ROUTE: has T7 passed the Trenton exit? (the S3 'stale' check) ===
  ST_LineLocatePoint: T7 is at 0.376 of R1, the exit at 0.525 -> passed = False
  ST_LineInterpolatePoint snaps the GPS fix onto the road: it was 463 m off
  metres to the exit, (exit_frac - truck_frac) * length:   18,302 m
  metres to the exit, ST_Length(ST_LineSubstring(...)):    18,580 m
  difference: -279 m. Fractions are measured in flat degrees, not metres.

=== 4. GEOMETRY vs GEOGRAPHY: Newark -> Philadelphia ===
  ST_Distance(geometry):  1.268   <- degrees: not a useful unit
  ST_Distance(geography): 121,330 m
  warehouse pairs 'within 5000' as geometry:  3  <- 5000 DEGREES: everything matches
  warehouse pairs 'within 5000' as geography: 0  <- 5 km: correct
  4326 vs 3857 in one call: ERROR ST_Distance: Operation on mixed SRID geometries (Point, 4326) != (Point, 3857)

=== 5. GiST INDEX: 200,000 GPS pings, count those within 10 km of T7 ===
  stage                 rows       ms  plan
  no_index               570    262.0  Aggregate > Gather > Aggregate > Seq Scan
  geog_index             570      2.0  Aggregate > Bitmap Heap Scan > Bitmap Index Scan
  cast_on_geom_index     570    254.1  Aggregate > Gather > Aggregate > Seq Scan
  expr_index             570      1.6  Aggregate > Bitmap Heap Scan > Bitmap Index Scan
  cast_on_geom_index: the index is on geom, the query asks about geom::geography,
  a different expression, so the index can't be used. The expression index fixes it.
```
Your timings will differ; the plan types and row counts won't (the random points are seeded).

## Exercises

Write each answer as a SQL string in [`exercises.py`](exercises.py), then check:
```powershell
.venv\Scripts\python.exe -m pytest tests/test_exercises.py -v
```
Try queries by hand first in `docker compose exec db psql -U corridor -d corridor`, then `SET search_path = postgis_lab, public;`.

| # | Task | Hint |
|---|---|---|
| E1 | Warehouses within 50 km of STORM-1 | Experiment 4: which type gives metres? |
| E2 | Km of each route inside a hazard, 1 decimal | Experiment 2. `round()` needs `numeric` |
| E3 | Has T7 passed the exit, and the exact metres to it | Experiment 3: the exact way, not the fraction shortcut |
| E4 | Nearest warehouse to T7, with KNN `<->` | `ORDER BY a <-> b LIMIT 1`. `<->` orders; it isn't the distance you return |
| E5 | Fix the "within 60 km" bug | Run the buggy query first. How many rows, and why? |

When the 5 pass, explain these in your own words (this is the phase's teach-back): `ST_Intersects`, `ST_LineLocatePoint`, `ST_LineInterpolatePoint`, geometry vs geography, GiST, and why the cast turns the index off.
