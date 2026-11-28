# 0026. Narrower hand-built tier, plus guided walkthroughs

- **Date:** 2026-11-28
- **Status:** Accepted (supersedes the Tier 1 list of [0012](0012-three-tier-ai-assisted-workflow.md); the three-tier idea itself stays)

## Context
ADR 0012 put seven pieces in Tier 1 (hand-built). Time now matters: the goal is to finish M1 and get hired. The M1 scope stays as it is. What changes is how much code the developer types by hand. Interviewers for AI engineering roles mostly probe three things: how the agent loop and tools work, how the agent is evaluated, and how its actions are made safe.

## Decision
**Tier 1 (the developer writes it)** shrinks to three pieces:
1. Harness loop + tool registry (plus their `ScriptedModel` harness tests)
2. Eval runner (plus the eval cases and the confused-deputy trap)
3. Approval claim: claim + locks + precondition re-check in one transaction

**New gate, "walkthrough".** These pieces move from Tier 1 to the agent: SimClock + tick loop + advisory-lock leader, context builder, run pause/resume, and moving the race-lab tests into the suite. The agent writes them, then takes the developer through the code section by section. They discuss it, and the developer answers the 3 teach-back questions. Nothing is merged before that.

Tiers 2 and 3 are unchanged.

## Alternatives considered
- **Keep ADR 0012's list:** more hands-on learning, but slower, and the extra pieces matter less in interviews.
- **Cut M1 scope instead:** rejected by the developer; the M1 content is the point.
- **Agent writes everything:** fastest, but the developer couldn't defend the core in an interview.

## Consequences
- Less typing; the developer's time goes into the three pieces they'll be asked about.
- Risk: understanding from reading is shallower than from writing. The walkthrough and teach-back gates are the mitigation. If a teach-back answer is weak, that piece moves back to Tier 1.
