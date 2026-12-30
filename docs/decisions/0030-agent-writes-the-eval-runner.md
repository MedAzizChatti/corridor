# 0030. The agent writes the eval runner, then walks the developer through it

- **Date:** 2026-12-30
- **Status:** Accepted (supersedes stop 3 of [0028](0028-five-stop-points.md) and item 2 of the Tier 1 list in [0026](0026-narrower-hand-built-tier.md))

## Context
The eval runner was Tier 1: the developer writes it. They answered the three design questions first (provider errors, a frozen world, where answers come from), then asked the agent to write the code to save time.

## Decision
The agent writes the runner, its tests and the first cases. The developer reads the result and gets a walkthrough. The approval claim stays in Tier 1.

## Alternatives considered
- **Keep it hand-built:** deeper learning, but Phases 6 to 9 would wait for it.

## Consequences
- Phase 6 can start earlier.
- Only one hand-built piece is left, so the approval claim matters more for learning and for interviews.
- The developer must describe the authorship honestly, as in 0029.
