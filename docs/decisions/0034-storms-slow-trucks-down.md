# 0034. Storms slow trucks down, and arrival times come from the simulator's own rule

- **Date:** 2027-01-01
- **Status:** Accepted (refines ADR 0021)

## Context
Scenario S5 asks "How does the storm delay today's deliveries?". Until now a storm had no effect on a truck, so the honest answer was "not at all". S4 asks for the on-time rate of the week, but the world only covers one day.

## Decision
1. **A truck inside an active hazard drives at 70 % of its speed.** The tick does it in the same single UPDATE as before.
2. **Expected arrival = the tick's rule played forward**, step by step, with the hazards that exist now. Future hazards stay unknown, as they are for a dispatcher.
3. **The week before is generated** from the scenario's seed (`past_deliveries`), with its own random numbers, so today's world did not change.
4. **`query_metrics` offers fixed choices** (three metrics, two groupings). The model never writes SQL.

## Alternatives considered
- **50 % speed**: tried first. 23 of 24 trucks were still affected hours later, so "which deliveries are affected?" had no interesting answer.
- **Distance divided by an average speed**: simpler, but it would disagree with what then happens on the map.
- **Text-to-SQL**: more flexible, but it needs its own safety layer and is harder to grade.

## Consequences
- The 70 % and the history are **invented numbers**, not measurements. The README must say so.
- The prediction can be tested: play the world on and compare. On the US world all 24 predictions were right to the minute.
- Trucks are in other places than before, so the eval answer sheets were calculated again, with PostGIS and with Shapely.
