# Status

_Update this at the end of every session (CLAUDE.md §11). The repo is the memory, not the chat._

**Last updated:** 2026-11-28
**Current phase:** Phase 0 (setup), Task 6 (CI) written, waiting for the first green run → then Phase 1

## Done
- Design session (grill-me): 25 ADRs in `docs/decisions/`, M1 definition of done (`docs/milestones/M1.md`), roadmap (`docs/milestones/M1-plan.md`), Phase 0 plan (`docs/plans/phase-0-setup.md`).
- Labs: `labs/race-lab` (exactly-once, capacity race, TOCTOU, simulator vs lock + 3 pytest tests), `labs/n-plus-one-lab`.
- Learning docs: `docs/learning/concepts.md` (glossary), `docs/learning/post-ideas.md`, `docs/learning/design-session-1.md` (reading guide to the design conversation).
- CLAUDE.md: Corridor rules added below the original generic rules.
- Phase 0 Tasks 1–4 merged: public repo + gitleaks, PostGIS compose on 5434, backend skeleton (uv, settings, Alembic 0001), async DB session + `/api/health` (200 / 503).
- ADR 0026 (2026-11-28): Tier 1 = harness loop + tool registry, eval runner, approval claim. SimClock, context builder, pause/resume, race-lab tests → "walkthrough" (agent writes, explains, teach-back). M1 scope unchanged (the developer chose to keep it whole).

## In progress
- Phase 0 Task 5 merged: Vite 8 + React 19 + TS + Tailwind 4 + ESLint + Prettier + Vitest; `/api` proxy (single origin); `fetchHealth()` never throws (4 tests, incl. the proxy's non-JSON 502); badge green/red. Verified end to end: 200 ok, 503 with DB stopped, 502 with backend stopped. Run frontend commands from Windows (`cd frontend; npm ...`), Node 22 via nvm4w.

## Next
1. Phase 0 Task 6: `.github/workflows/ci.yml` (backend on a real PostGIS service + frontend). Done when the PR is green and a deliberately broken test turns it red.
2. Phase 1: PostGIS lab.
3. Developer's homework (optional): race-lab and n-plus-one-lab exercises; POS `add_order` race + N+1 fix.

## Open questions
- None blocking. Deferred: deployment (M2).
