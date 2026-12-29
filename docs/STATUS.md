# Status

_Update this at the end of every session (CLAUDE.md §11). The repo is the memory, not the chat._

**Last updated:** 2026-12-29
**Current phase:** Phase 4, walkthrough of the harness (ADR 0029)

## Done
- Design session (grill-me): 25 ADRs in `docs/decisions/`, M1 definition of done (`docs/milestones/M1.md`), roadmap (`docs/milestones/M1-plan.md`), Phase 0 plan (`docs/plans/phase-0-setup.md`).
- Labs: `labs/race-lab` (exactly-once, capacity race, TOCTOU, simulator vs lock + 3 pytest tests), `labs/n-plus-one-lab`.
- Learning docs: `docs/learning/concepts.md` (glossary), `docs/learning/post-ideas.md`, `docs/learning/design-session-1.md` (reading guide to the design conversation).
- CLAUDE.md: Corridor rules added below the original generic rules.
- ADR 0026 (2026-11-28): Tier 1 = harness loop + tool registry, eval runner, approval claim. SimClock, context builder, pause/resume, race-lab tests → "walkthrough" (agent writes, explains, teach-back). M1 scope unchanged (the developer chose to keep it whole).
- **Phase 0 done (2026-11-28):** public repo + gitleaks; PostGIS compose on 5434; backend skeleton (uv, settings, Alembic 0001); async DB session + `/api/health` (200 / 503); frontend (Vite + React + TS + Tailwind, `/api` proxy, health badge, `fetchHealth` never throws); CI green on GitHub (backend on a real PostGIS service, frontend lint/format/typecheck/tests/build).
- How to run locally (Windows): `docker compose up -d db`; `cd backend; uv run uvicorn app.main:app --reload`; `cd frontend; npm run dev` → http://localhost:5173.

- **Phase 1 lab built (2026-12-02):** `labs/postgis-lab` (5 experiments, 13 tests green, 5 exercise checks skipped), plan `docs/plans/phase-1-postgis-lab.md`, new Geospatial entries in `concepts.md`.

- **Phase 2 built (2026-12-26):** world models + migration 0002, OSRM routes with a cache, seeded world builder (`uv run python -m app.world scenarios/us_east.yaml`), tick-driven simulator with one advisory-lock leader, live map over SSE. 41 backend + 9 frontend tests. Checked by hand: two backends → one clock; killing the leader → the other continues.

- **Phase 3 built (2026-12-26):** the real Hurricane Sandy weather (Open-Meteo archive, 2012) recorded and replayed as a hazard polygon, on the map from 14:00 to 19:00 simulated UTC.
- **Phase 4, the agent's part (2026-12-26):** model adapter + `ScriptedModel`, context builder, tables `threads` / `runs` / `run_steps` (migration 0004). 58 backend + 9 frontend tests in total.
- **Phase 4 harness (2026-12-29):** tool registry + agent loop, written by the agent (ADR 0029). 81 backend tests.

## In progress
- **Stop 2:** walkthrough of `registry.py` and `harness.py`, then the teach-back questions.
- To commit: the harness, on `feat/hazards`.
- Known limits: a killed process leaves its run `running` (resume, Phase 6); no retries or fallback model yet (Phase 8).

## Next
1. **Phase 5 (S1: ask, get a map and a table):** read tools, artifacts and views, chat panel. Then stop 3: the developer writes the eval runner. Day-1 check there: the real daily limits of the free models.
2. **Lab exercises, just in time (decision 2026-12-02: time pressure, build the app first):**
   - optional: PostGIS lab E1 + E2 (was: before Phase 3; not a stop point in ADR 0028)
   - before Phase 6 (approval claim, Tier 1): PostGIS lab E3 + E5. **A gate:** the approval's stale check is experiment 3.
   - anytime / optional: E4, race-lab and n-plus-one exercises, POS `add_order` race + N+1 fix.
   - The PostGIS teach-back is part of stop 5 (final review).

## Open questions
- None blocking. Deferred: deployment (M2).
