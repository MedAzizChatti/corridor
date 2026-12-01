# Status

_Update this at the end of every session (CLAUDE.md §11). The repo is the memory, not the chat._

**Last updated:** 2026-12-02
**Current phase:** Phase 1 lab built (exercises deferred) → Phase 2 (world + simulator) next

## Done
- Design session (grill-me): 25 ADRs in `docs/decisions/`, M1 definition of done (`docs/milestones/M1.md`), roadmap (`docs/milestones/M1-plan.md`), Phase 0 plan (`docs/plans/phase-0-setup.md`).
- Labs: `labs/race-lab` (exactly-once, capacity race, TOCTOU, simulator vs lock + 3 pytest tests), `labs/n-plus-one-lab`.
- Learning docs: `docs/learning/concepts.md` (glossary), `docs/learning/post-ideas.md`, `docs/learning/design-session-1.md` (reading guide to the design conversation).
- CLAUDE.md: Corridor rules added below the original generic rules.
- ADR 0026 (2026-11-28): Tier 1 = harness loop + tool registry, eval runner, approval claim. SimClock, context builder, pause/resume, race-lab tests → "walkthrough" (agent writes, explains, teach-back). M1 scope unchanged (the developer chose to keep it whole).
- **Phase 0 done (2026-11-28):** public repo + gitleaks; PostGIS compose on 5434; backend skeleton (uv, settings, Alembic 0001); async DB session + `/api/health` (200 / 503); frontend (Vite + React + TS + Tailwind, `/api` proxy, health badge, `fetchHealth` never throws); CI green on GitHub (backend on a real PostGIS service, frontend lint/format/typecheck/tests/build).
- How to run locally (Windows): `docker compose up -d db`; `cd backend; uv run uvicorn app.main:app --reload`; `cd frontend; npm run dev` → http://localhost:5173.

- **Phase 1 lab built (2026-12-02):** `labs/postgis-lab` (5 experiments, 13 tests green, 5 exercise checks skipped), plan `docs/plans/phase-1-postgis-lab.md`, new Geospatial entries in `concepts.md`.

## In progress
- Branch `feat/postgis-lab`: the developer commits the lab and opens the PR. First merge the stray local commit `70664f0` (on `docs/status-phase-0-done`, missing from main).

## Next
1. **Phase 2 (new session):** write `docs/plans/phase-2-world-simulator.md` against the current code, then build (roadmap in `docs/milestones/M1-plan.md`).
2. **Lab exercises, just in time (decision 2026-12-02: time pressure, build the app first):**
   - before Phase 3 (hazards): PostGIS lab E1 + E2
   - before Phase 6 (approval claim, Tier 1): PostGIS lab E3 + E5. **A gate:** the approval's stale check is experiment 3.
   - anytime / optional: E4, race-lab and n-plus-one exercises, POS `add_order` race + N+1 fix.
   - The PostGIS teach-back (explain each function in your own words) happens before Phase 3.

## Open questions
- None blocking. Deferred: deployment (M2).
