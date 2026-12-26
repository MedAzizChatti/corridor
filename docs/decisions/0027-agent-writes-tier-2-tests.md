# 0027. The agent writes the Tier 2 tests

- **Date:** 2026-12-26
- **Status:** Accepted (supersedes the Tier 2 rule of [0012](0012-three-tier-ai-assisted-workflow.md); Tier 1 and the walkthroughs of [0026](0026-narrower-hand-built-tier.md) stay)

## Context
In ADR 0012 the developer writes the tests for Tier 2 code (tools, simulator logic, API endpoints, models) and the agent implements. M1 now has a short deadline, and the developer's time is the bottleneck. The M1 scope stays as it is.

## Decision
For Tier 2, the agent writes the tests first, then the code. The developer reviews the tests and the code, then answers the 3 teach-back questions.

Tier 1 is unchanged: the developer writes the harness loop + tool registry (and its harness tests), the eval runner, and the approval claim.

## Alternatives considered
- **Keep ADR 0012's rule:** better practice at writing tests, but too slow for the deadline.
- **Cut the M1 scope:** already rejected in ADR 0026.
- **Drop the teach-backs too:** faster, but the developer couldn't defend the code.

## Consequences
- The developer's time goes into the three Tier 1 pieces and into reviews.
- Risk: the same author writes the tests and the code, so both can share one wrong assumption. The developer's review starts with the tests: "what would break without failing any of these?"
