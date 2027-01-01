# 0032. The agent writes the approval, and the developer rebuilds it for practice

- **Date:** 2027-01-01
- **Status:** Accepted (supersedes stop 4 of [0028](0028-five-stop-points.md) and the rest of the Tier 1 list in [0026](0026-narrower-hand-built-tier.md))

## Context
The approval claim was the last piece the developer was to write by hand. It blocked every later phase, and the developer asked the agent to write it so that the work can continue.

## Decision
The agent writes `approve()`. The developer then deletes its body and writes it again until `tests/test_approve.py` passes, with the original one `git restore` away. Nothing is left in Tier 1. Walkthroughs and the final teach-back stay.

## Alternatives considered
- **Wait for the hand-written version:** the best way to learn, but every later phase would wait.

## Consequences
- The race tests become a training tool: they say which guarantee is missing.
- The developer must describe the authorship honestly, as in 0029.
