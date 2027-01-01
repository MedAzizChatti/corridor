# CLAUDE.md

Behavioral guidelines to reduce common LLM coding mistakes. Merge with project-specific instructions as needed.

**Tradeoff:** These guidelines bias toward caution over speed. For trivial tasks, use judgment.

## 1. Think Before Coding

**Don't assume. Don't hide confusion. Surface tradeoffs.**

Before implementing:
- State your assumptions explicitly. If uncertain, ask.
- If multiple interpretations exist, present them - don't pick silently.
- If a simpler approach exists, say so. Push back when warranted.
- If something is unclear, stop. Name what's confusing. Ask.

## 2. Simplicity First

**Minimum code that solves the problem. Nothing speculative.**

- No features beyond what was asked.
- No abstractions for single-use code.
- No "flexibility" or "configurability" that wasn't requested.
- No error handling for impossible scenarios.
- If you write 200 lines and it could be 50, rewrite it.

Ask yourself: "Would a senior engineer say this is overcomplicated?" If yes, simplify.

## 3. Surgical Changes

**Touch only what you must. Clean up only your own mess.**

When editing existing code:
- Don't "improve" adjacent code, comments, or formatting.
- Don't refactor things that aren't broken.
- Match existing style, even if you'd do it differently.
- If you notice unrelated dead code, mention it - don't delete it.

When your changes create orphans:
- Remove imports/variables/functions that YOUR changes made unused.
- Don't remove pre-existing dead code unless asked.

The test: Every changed line should trace directly to the user's request.

## 4. Goal-Driven Execution

**Define success criteria. Loop until verified.**

Transform tasks into verifiable goals:
- "Add validation" → "Write tests for invalid inputs, then make them pass"
- "Fix the bug" → "Write a test that reproduces it, then make it pass"
- "Refactor X" → "Ensure tests pass before and after"

For multi-step tasks, state a brief plan:
```
1. [Step] → verify: [check]
2. [Step] → verify: [check]
3. [Step] → verify: [check]
```

Strong success criteria let you loop independently. Weak criteria ("make it work") require constant clarification.

---

**These guidelines are working if:** fewer unnecessary changes in diffs, fewer rewrites due to overcomplication, and clarifying questions come before implementation rather than after mistakes.

<!-- ======================================================================
     ADDED 2026-11-23: Corridor project rules (everything below this line).
     Everything above is the original generic CLAUDE.md, left unchanged.
     ====================================================================== -->

---

# Corridor project rules (added)

Corridor (local folder: `flowstate/`) is an AI dispatcher for logistics: a simulated fleet, a tool-using agent, human-approved actions, and evals.
It's a **learning and portfolio project**: the developer must understand and defend every line.

## 5. Start of every session
`notes/` is local only (gitignored): status, plans and study notes. Everything else is public, so keep private or personal details out of it.
1. Read `notes/STATUS.md` (where we are, what's next).
2. Read `docs/milestones/M1.md` (definition of done) and the current phase plan in `notes/plans/`.
3. Before touching an area, read its ADRs (`docs/decisions/README.md` is the index). Don't contradict an accepted ADR. Propose a new ADR that supersedes it instead.

## 6. Who writes the code (ADR 0012, changed by ADR 0026, 0029, 0030 and 0032)
- **Tier 1 is empty (ADR 0032):** the agent writes everything. For the core pieces, give the developer a way to rebuild them alone (delete the body, make the tests pass, `git restore`), then review their version like a PR.
- **Walkthrough, the agent writes it, then explains it:** tool registry + harness loop (ADR 0029), eval runner (ADR 0030), approval claim and locks (ADR 0032), SimClock + tick loop + leader, context builder, run pause/resume, race-lab tests moved into the suite. Explained at the next stop point (ADR 0028).
- **Tier 2, the agent writes the tests first, then the code (ADR 0027):** tools, simulator logic, API endpoints, models. Teach-back at the next stop point.
- **Tier 3, the agent writes it:** tooling, CI, Docker, scaffolding, styling. Explain briefly.

## 7. Teaching
- When explaining a new concept, show it in code the developer **already wrote** before using a generic example. Their own code is the most familiar starting point, so the new idea attaches to something they know. Sources: Corridor's own code once it exists; before that, their earlier PFA POS project (`desktop/projects/PFA/POS-back`), e.g. the race in `crud/order.py` `add_order`, the N+1 in `routers/employee.py:58`, the JWT in `localStorage`. The POS is only a source of examples; it is not part of Corridor.
- Add every new concept to `notes/learning/concepts.md` (plain definition + example). Add a row to `notes/learning/post-ideas.md` if it could make a post.
- Whenever ORM code appears in an explanation, show the SQL it emits next to it.
- When the developer asks you to choose, choose and explain why.

## 8. Backend rules
- **Async everywhere** (ADR 0015). No blocking calls in async code (`time.sleep`, `requests`, sync drivers). CPU-heavy work goes through `asyncio.to_thread`.
- **No lazy loading.** Use `selectinload` (one-to-many) or `joinedload` (many-to-one).
- **State that can race** (statuses, stock, capacity, claims): `update(...).where(condition).returning(...)` and `select(...).with_for_update()`. Never load → modify in Python → commit (ADR 0011, 0010).
- **Never call `datetime.now()`**: use the injected `SimClock` (ADR 0021). Store UTC and SI units; convert only at the edges (ADR 0004).
- Geometry in PostGIS, SRID 4326, `geography` for metres. Shapely only for building hazard polygons (ADR 0019).
- LLM access only through the single OpenAI-compatible adapter (ADR 0008). Retries, timeouts and the fallback model live there (ADR 0023).
- **Tools:** validate arguments with Pydantic, return precise errors, enforce the *user's* permissions in code (ADR 0014), return artifact references, not copied data (ADR 0009).
- **Write tools only create proposals**, idempotent on `(run_id, tool_call_id)`. Execution happens only on human approval (ADR 0010, 0023).
- Model output is rendered as safe text/Markdown: no raw HTML, no remote images (ADR 0025).

## 9. Testing
- Tests first. Concurrency and spatial tests run against **real PostGIS**, never SQLite or mocks.
- Harness tests use `ScriptedModel`, with no network.
- Every bug becomes a failing test or eval case **before** it's fixed.
- Assert invariants ("never overbooked"), not incidental outcomes ("P2 wins").

## UI/UX
- **For any UI or UX work, always use the `ui-ux-pro-max` skill** (developer's choice, 2026-12-30, until they pick another). It replaces other design skills.
- Installed for the developer's whole account in `~/.claude/skills/ui-ux-pro-max/`. If it is missing, copy `.claude/skills/ui-ux-pro-max/` from https://github.com/nextlevelbuilder/ui-ux-pro-max-skill (reviewed at commit `c5bf3c9`).
- Stack for its searches: `--stack react` or `--stack html-tailwind`. Its results are advice: ADRs and the rules above win (for example ADR 0025, safe text only).

## 10. Process
- **Stop only at the five points in ADR 0028.** Between them, keep building.
- **One branch and one PR per phase**, merged only when the phase is finished. Small fixes and docs are commits inside it, never their own PR.
- **The PR title says what the project can do now**, never the branch name.
- **Every PR has a short description:** what changed, one interesting problem, how it was tested, and a screenshot if the page changed. The agent drafts it.
- Commit messages: `feat:`, `fix:`, `test:`, `docs:`, `chore:`.
- A new design decision gets a new ADR (copy `docs/decisions/template.md`). Accepted ADRs are never edited, only superseded.
- Failures, fixes and numbers go in `docs/journal.md`.
- **The M1 scope is closed.** New ideas go to the M2 list in `docs/milestones/M1.md`.
- Never commit secrets. `.env` is gitignored; `.env.example` holds fake values.

## 11. Context hygiene
- One session per phase or task. Start fresh rather than carrying an old conversation.
- At a task boundary, run `/compact` with a focus hint, or start a new session.
- Use subagents for work whose output you only need the conclusion of (research, Tier 3 tasks).
- **Before ending a session, update `notes/STATUS.md`** (done / in progress / next / open questions). The files are the memory, not the chat.
- **Before ending a session, also update the phase recap** `notes/learning/recaps/phase-N.md` (`phase-0.md` is the model): what we built, decisions, concepts learned, important details and traps, the developer's questions with answers, teach-back Q&A, mistakes and how they were caught. When the developer asks "what did we learn in phase N", answer from that file.
