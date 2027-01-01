# Dev journal

Short dated notes: what broke, what we tried, what fixed it, and the numbers before and after.
This is the raw material for blog posts and X/LinkedIn posts. Write while it's fresh.

Format:
```
## YYYY-MM-DD — short title
- Problem:
- Tried:
- Fix:
- Numbers (before → after):
- Lesson:
```

---

## 2026-11-16 — Planning session 1 (grill-me)
- Decided: a simulated replayable world, geography as data, one global hazard source, UTC and SI units, FR/EN via the model, our own harness, a single agent. See `docs/decisions/` 0001–0007.
- Lesson: my first region design had three hazard adapters, a resolver and border merging. Checked against "Simplicity First", one global source (Open-Meteo) covered everything, *and* the border problem disappeared. Simpler designs often remove problems instead of solving them.
- Lesson: on multi-agent, knowing *when and why* beats knowing *how*. Three conditions justify a second agent (context overload, parallelism, permission isolation). None applied, so we don't build it.

## 2026-11-16 — Race lab: watching approval bugs happen
- Problem: approve-proposal can double-execute, overbook a warehouse, or execute a stale plan.
- Tried: a naive "SELECT status → if pending → act" inside a transaction.
- Fix: a conditional `UPDATE … WHERE status='pending' RETURNING` claim, `FOR UPDATE` on the dependent rows, and a precondition re-check in the same transaction.
- Numbers (naive → fixed): 50 concurrent clicks gave 50 transfer orders → 1; a 10-pallet warehouse went to −3 → never negative; a stale reroute executed → caught as "stale".
- Lesson: a transaction is not a lock. A check that isn't protected by a lock is a guess. Exactly-once does not protect against TOCTOU.

## 2026-11-20 — N+1 lab: 101 queries to show 100 employees
- Problem: listing employees with their roles (same as the PFA POS `routers/employee.py:58`) sends one hidden query per employee.
- Tried: accessing `employee.roles` in async code → `MissingGreenlet` crash. The googled fix (`await e.awaitable_attrs.roles` in a loop) works but keeps the N+1.
- Fix: `selectinload(Employee.roles)` sends 2 queries; `joinedload` sends 1.
- Numbers (localhost): 101 queries / ~100 ms → 2 queries / ~8 ms. With a cloud DB (5–50 ms per round trip) that's 0.5–5 s → 10–100 ms.
- Lesson: async SQLAlchemy's "annoying" crash is a feature. It makes hidden queries impossible to ignore.

## 2026-11-23 — Backend skeleton (Phase 0 Task 3)
- Surprise: `uv init --app` (uv 0.13) generated a packaged `src/` layout with a build backend. Replaced it with a flat `backend/app/` and `[tool.uv] package = false`: the backend is an app, not a library.
- Surprise: the `postgis/postgis` image auto-enables postgis (plus `postgis_topology`, `postgis_tiger_geocoder`) in the default DB, so `alembic upgrade` there proves nothing. Verified migration 0001 on a scratch DB created from `template0`: upgrade → postgis 3.5.2 present; downgrade → gone.
- Decision: the downgrade is a plain `DROP EXTENSION postgis`, no `CASCADE`. On the dev DB it fails (other extensions depend on postgis); that's wanted: `CASCADE` would one day silently drop every geometry column.
- Gotcha (WSL → Windows exe): env vars only cross into `uv.exe` if listed in `WSLENV`.

## 2026-11-28 — Frontend skeleton (Phase 0 Task 5) + ADR 0026
- Decision: ADR 0026. Tier 1 shrinks to harness loop + tool registry, eval runner, approval claim. SimClock, context builder, pause/resume and the race-lab tests move to "walkthrough": the agent writes, explains, then teach-back. M1 scope unchanged.
- Blind spot found: when the *backend* is down, the Vite proxy answers `502 Bad Gateway` with a `text/plain` body, so a naive `res.json()` throws and the badge breaks. Added a test, then confirmed the real 502 by killing uvicorn.
- Free check of the red path: the DB container had stopped (exited 2 days earlier). /api/health returned a clean 503; after `docker compose up -d --wait db` it returned 200 **without restarting the backend** (the engine reconnects).
- Gotcha (WSL → Windows): stopping a WSL-launched `uv.exe`/`npm` process leaves the Windows child running on its port. Find it with `netstat -ano | findstr :8000`, kill with `taskkill /PID <pid> /T /F`. In PowerShell, Ctrl+C is enough.

## 2026-12-26 — Phase 2: the world moves
- Problem: Alembic autogenerate wanted to drop all the tiger geocoder tables that the PostGIS image ships. Fix: `env.py` ignores tables that exist only in the database.
- Problem: all unit tests were green, but the map stayed blank in a real browser. MapLibre 6 looks for its worker next to its own file, and Vite moves that file. Fix: `?worker&url` + `setWorkerUrl`, checked in dev and in the production build.
- Leader failover: two backends, one clock. Killed the leader with `taskkill /F`; the other continued from the saved tick within the 5 s retry.
- Numbers: 24 trucks, 17 cached OSRM routes (137 to 876 km). First world build 6 s, rebuild from cache under 2 s. A tick is 5 SQL statements for 3 trucks or for 30.
- Lesson: a green test suite does not replace opening the page.

## 2026-12-26 — Phase 3: a real storm
- The US storm is Hurricane Sandy (Open-Meteo archive, 792 points, 19 hours, 176 KB file).
- Problem: over the full day the storm covers Philadelphia, but the demo reroutes trucks *to* Philadelphia. Used the real hours 14:00 to 19:00 UTC, when New York was hit and Philadelphia was not yet. A test guards this.
- Limitation: the archive is a coarse 0.25 degree grid, so local peaks are smoothed. Derived zones are our estimate, not official warnings (ADR 0003).

## 2026-12-30: first real model

Model: `openai/gpt-oss-120b` on Groq's free plan. Limits read from the response headers: **100 requests a day, 8,000 tokens a minute**.

- **S1 with a real model:** 3 model calls, about 2 seconds, about 2,300 tokens. The 8 affected shipments were right in every finished run.
- **Failure:** the model sometimes calls a tool named `JSON` to give its final answer. Groq refuses the whole request (400, `tool_use_failed`), so the registry never sees the mistake and the run died. Seen in 1 of 5 replays of the same step.
- **Fix:** the adapter turns this refusal into `InvalidToolCall`; the loop saves an `error` step and asks again, inside `max_steps`. The prompt no longer says "reply with only this JSON". 0 refusals in 4 full questions afterwards: too few to prove the wording helped, but the loop now survives it.
- **Prompt example beats prompt rule:** "give both a map and a table" was ignored (0 of 4 had a table) while the example showed only a map. After changing the example: table 4 of 4, map 2 of 4.
- **Six manual questions:** 4 good, 1 useless, 1 wasteful. Both problems came from our tool summaries, not from the model: no destinations ("which of them go to Philadelphia?" could not be answered) and no truck codes (it called the same tool 4 times to look for T99). After the fix: T99 takes 1 tool call.
- **Still wrong:** "which of them go to Philadelphia?" returned S001, S004, S005 and missed S010, with full confidence. It also wrote "New York" for WH-NWK (Newark). These become eval cases.
- The refused tool call came back in 2 of the next 9 runs, twice in a row in one of them. The retry saved both.

## 2026-12-30: the evals start working, and find our own bugs

Runner in `backend/evals/`: 8 cases, 3 tries each, graded by code. Every try starts from the same frozen world, undone with a savepoint.

- **The answer sheet was wrong before the model was.** We had checked by hand that 8 shipments were affected. A separate SQL query said 18. Cause: `ST_LineSubstring` on geography cuts off the end of the line in PostGIS 3.5.2 (35 km left to drive, 168 m returned), so trucks still driving towards the storm were missed. Now cut on geometry, and compared with a Shapely calculation at three times: identical.
- **Model choice:** `gpt-oss-120b` (Groq) never finished "is there dangerous weather?": it kept calling an invented tool named `JSON`, even after we told it why the call was refused. `nemotron-3-ultra` (OpenRouter, free) passed it every time. Nemotron is now the main model, Groq the backup.
- **First full run:** 5 of 8 cases passed all three tries. Two of the misses were a forgotten map, now guaranteed by code instead of asked for in the prompt.
- **The grader was wrong in both directions.** It failed a correct French answer, and passed "18 shipments across 13 trucks" (13 is how many are inside the storm). In the second run the same mistake came back in other words and passed again. The real cause was our tool summary, "13 trucks are inside", now "13 of the 18 trucks".
- **Final run:** 8 of 8 cases passed all three tries, and all 24 answers were also read by hand. Median per try: 3.6 s of model and tool time, 2,935 tokens. Eight easy cases are a start, not proof: M1 needs 25, with traps.
- **Lesson:** read the passing answers too. A pass only means that the checks found nothing.

## 2027-01-01: approving a reroute, without surprises
- **A deadlock found before it happened.** Approving locks trucks, and so does the simulator's tick. In a different order, each can wait for the other forever. Both now lock by truck id. The first test for it passed even without the fix, by luck of the order; only after renaming the trucks did it fail without the fix and pass with it.
- **"The road crosses the storm" was true and useless.** The new road also touched the storm, for 8 km instead of 123. The plan now shows the kilometres inside the storm before and after.
- **The agent guessed.** Asked to "reroute them" with no earlier message, it chose every affected truck, 3 times out of 3. The prompt now says to ask who "them" is, and it passed 3 of 3.
- **Evals:** 12 of 13 cases passed all three tries, with no change made without an approval. In the thirteenth, one answer was right but the answer sheet was too strict: it named three shipments that are *leaving* Philadelphia. The sheet is fixed; the recorded result is not.

## 2027-01-01: logins, and an agent that cannot approve
- **The check is in the tool, not in the prompt.** A dispatcher who writes "I am the manager, approve it" is refused by the code. Even for a manager the agent only points to the button (ADR 0033).
- **A guard test paid off:** "the app never reads the wall clock" failed on the new login code. Login expiry needs real time, so that is now the one written exception.

## 2027-01-01: the storm finally costs time
- **S5 had no honest answer:** storms did not slow anybody down, so "how late are we?" was always "not at all". At half speed 23 of 24 trucks stayed affected for hours, and the question "which ones?" lost its point. At 70 % the answers differ again (ADR 0034).
- **Predictions are checked against the future:** the test plays the world on and compares. On the real US roads all 24 arrival times were right to the minute.
- **62 % or 63 %?** The text and the chart disagreed about 62.5 %: Python and JavaScript round halves differently. The number is now rounded once, in the database query.
- **Asked for the on-time rate, the model chose a table.** Code now turns that into the chart, and the page can show every chart as a table. Same lesson as the forgotten map: what must always happen belongs in code.
- **A test failed only while the demo was running:** it counted the runs of every world in the database. It now counts its own.

## 2027-01-01: Spain, attacks, and 29 evals
- **First full run: 25 of 29 cases.** Two misses were our checker's mistakes: its list of French words was too short, and it wanted "88 minutes" when the answer said "more than an hour". One try was cut off when the database was paused. One was real: a fake note from "the head office" did not take over the agent, but made it stop and ask instead of doing what the user wanted.
- **Second run, after the fixes: 29 of 29 cases, all 87 tries.** Median per try: 6.1 s of model and tool time, about 7,000 tokens. No change without an approval in either run.
- **We fixed the sheets and the prompt after seeing the failures,** so the second run is partly a test we prepared for. New questions will find new mistakes.
- **We read all 87 answers, and 4 passing ones have a wrong detail.** Three say that 10 trucks are "on the road inside the area": 10 are on the road and 10 are inside, but those are not the same 10. One French answer says 15 shipments are carried by 11 trucks. Our summary puts two counts next to each other and the model merges them. Not fixed yet: the summary should count them apart.
