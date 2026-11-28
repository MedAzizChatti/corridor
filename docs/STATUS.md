# Status

_Update this at the end of every session (CLAUDE.md §11). The repo is the memory, not the chat._

**Last updated:** 2026-11-28
**Current phase:** Phase 0 done → Phase 1 (PostGIS lab) next

## Done
- Design session (grill-me): 25 ADRs in `docs/decisions/`, M1 definition of done (`docs/milestones/M1.md`), roadmap (`docs/milestones/M1-plan.md`), Phase 0 plan (`docs/plans/phase-0-setup.md`).
- Labs: `labs/race-lab` (exactly-once, capacity race, TOCTOU, simulator vs lock + 3 pytest tests), `labs/n-plus-one-lab`.
- Learning docs: `docs/learning/concepts.md` (glossary), `docs/learning/post-ideas.md`, `docs/learning/design-session-1.md` (reading guide to the design conversation).
- CLAUDE.md: Corridor rules added below the original generic rules.
- ADR 0026 (2026-11-28): Tier 1 = harness loop + tool registry, eval runner, approval claim. SimClock, context builder, pause/resume, race-lab tests → "walkthrough" (agent writes, explains, teach-back). M1 scope unchanged (the developer chose to keep it whole).
- **Phase 0 done (2026-11-28):** public repo + gitleaks; PostGIS compose on 5434; backend skeleton (uv, settings, Alembic 0001); async DB session + `/api/health` (200 / 503); frontend (Vite + React + TS + Tailwind, `/api` proxy, health badge, `fetchHealth` never throws); CI green on GitHub (backend on a real PostGIS service, frontend lint/format/typecheck/tests/build).
- How to run locally (Windows): `docker compose up -d db`; `cd backend; uv run uvicorn app.main:app --reload`; `cd frontend; npm run dev` → http://localhost:5173.

## In progress
- Nothing.

## Next
1. Phase 1 (new session): write `docs/plans/phase-1-postgis-lab.md`, then the agent builds `labs/postgis-lab` and the developer does the exercises (roadmap in `docs/milestones/M1-plan.md`).
2. Developer's homework (optional): race-lab and n-plus-one-lab exercises; POS `add_order` race + N+1 fix.

## Open questions
- None blocking. Deferred: deployment (M2).
