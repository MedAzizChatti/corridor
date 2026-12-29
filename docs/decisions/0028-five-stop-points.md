# 0028. Work stops only at five points

- **Date:** 2026-12-26
- **Status:** Accepted (supersedes the per-task gates of [0026](0026-narrower-hand-built-tier.md) and [0027](0027-agent-writes-tier-2-tests.md); the Tier 1 list of 0026 and the test rule of 0027 stay)

## Context
Until now every Tier 2 or walkthrough task ended with a review and teach-back before merge. M1 now has a short deadline, and the developer's time is the bottleneck. The M1 scope stays as it is.

## Decision
1. The agent works without stopping between these points:
   1. End of Phase 2: demo, simulator walkthrough, teach-back.
   2. Phase 4: the developer writes the tool registry and harness loop.
   3. Phase 5: the developer writes the eval runner.
   4. Phase 6: the developer writes the approval claim (PostGIS lab E3 + E5 first).
   5. End of M1: one long teach-back over everything.
2. One PR per phase instead of one per task.

## Alternatives considered
- **Keep a stop per task:** better learning per piece, but too slow for the deadline.
- **Cut the M1 scope:** already rejected in ADR 0026.
- **No stops at all:** fastest, but the developer couldn't defend the code.

## Consequences
- The developer's time goes into the three Tier 1 pieces.
- Risk: the same author writes the tests and the code, so both can share one wrong assumption. Reviews start with the tests.
- Risk: understanding builds up late. Stop 5 is not optional: anything the developer can't explain there gets a walkthrough.
