"""PostGIS lab exercises: replace each None with one SQL query (a string).

The tables are the lab world from postgis_lab.py (warehouses, routes, hazards,
trucks, exits). Check yourself with:  python -m pytest tests/test_exercises.py -v
Unanswered exercises show as "skipped".
"""

# E1. Which warehouses are within 50 km of STORM-1? Sorted by name.
#     Columns: name
E1_WAREHOUSES_NEAR_STORM = """
SELECT w.name
FROM warehouses w
JOIN hazards h ON ST_DWithin(w.geom::geography, h.geom::geography, 50000)
WHERE h.name = 'STORM-1'
ORDER BY w.name
"""

# E2. Every route that crosses any hazard, with the km of route inside the hazard,
#     rounded to 1 decimal. Sorted by route.
#     Columns: route, km
E2_KM_INSIDE_STORM = """
SELECT r.name AS route,
       round((ST_Length(ST_Intersection(r.geom, h.geom)::geography) / 1000)::numeric, 1) AS km
FROM routes r
JOIN hazards h ON ST_Intersects(r.geom, h.geom)
ORDER BY r.name
"""

# E3. Has truck T7 passed EXIT-TTN on its route R1? And the exact metres along
#     R1 from T7 to the exit (0 if it already passed).
#     Columns: passed, metres_to_exit
E3_T7_STATUS = """
WITH place AS (
  SELECT r.geom AS road,
         ST_LineLocatePoint(r.geom, t.geom) AS truck_at,
         ST_LineLocatePoint(r.geom, e.geom) AS exit_at
  FROM routes r, trucks t, exits e
  WHERE r.name = 'R1' AND t.name = 'T7' AND e.name = 'EXIT-TTN'
)
SELECT truck_at > exit_at AS passed,
       CASE WHEN truck_at > exit_at THEN 0
            ELSE ST_Length(ST_LineSubstring(road, truck_at, exit_at)::geography)
       END AS metres_to_exit
FROM place
"""

# E4. The warehouse nearest to T7. Order with the KNN operator `<->`, and return
#     the real distance in metres.
#     Columns: name, metres
E4_NEAREST_WAREHOUSE = """
SELECT w.name,
       ST_Distance(w.geom::geography, t.geom::geography) AS metres
FROM warehouses w, trucks t
WHERE t.name = 'T7'
ORDER BY w.geom::geography <-> t.geom::geography
LIMIT 1
"""

# E5. This query is meant to return the warehouses within 60 km of T7. It's wrong.
#     Run it, explain why, then write the correct version.
#       SELECT w.name FROM warehouses w, trucks t
#       WHERE t.name = 'T7' AND ST_DWithin(w.geom, t.geom, 60000)
#     Columns: name
E5_FIX_THE_BUG = """
SELECT w.name
FROM warehouses w, trucks t
WHERE t.name = 'T7'
  AND ST_DWithin(w.geom::geography, t.geom::geography, 60000)
"""
