# 0029. The agent writes the harness, then walks the developer through it

- **Date:** 2026-12-29
- **Status:** Accepted (supersedes stop 2 of [0028](0028-five-stop-points.md) and item 1 of the Tier 1 list in [0026](0026-narrower-hand-built-tier.md))

## Context
The tool registry and the harness loop were Tier 1: the developer writes them. The deadline is close, and the developer prefers to learn this part from finished, good code.

## Decision
The agent writes the registry, the loop and their tests. The developer then gets a section-by-section walkthrough and answers teach-back questions. The eval runner and the approval claim stay in Tier 1.

## Alternatives considered
- **Keep it hand-built:** deeper learning, but it blocks every later phase.
- **Move all of Tier 1 to the agent now:** not needed yet; each stop can be decided when we reach it.

## Consequences
- Phase 5 can start earlier.
- Risk: reading feels like understanding. The check is to explain the loop without looking at the file, because it is the most likely interview topic.
- The developer must describe the authorship honestly: designed and reviewed with an AI agent, not typed by hand.
