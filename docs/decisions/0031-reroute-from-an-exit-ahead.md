# 0031. A reroute leaves the road at an exit ahead, and is approved as a whole

- **Date:** 2026-12-30
- **Status:** Accepted (refines [0010](0010-durable-runs-proposals-exactly-once.md))

## Context
"Reroute them to Philadelphia" concerns several moving trucks. The world keeps moving while a person decides, so the plan must still be possible at the moment of approval, and we must be able to check that quickly under locks.

## Decision
1. **The exit is 45 simulated minutes ahead** of each truck on its present road. A truck that arrives sooner is left out, with the reason.
2. **The new route = the old road up to the exit + a new road from there.** So `progress_m` keeps its meaning and the truck never jumps. A plan is stale when the truck is past `exit_progress_m`, has left that road, or has stopped driving: three plain comparisons, no geometry under the lock.
3. **Two tools:** `plan_reroute` only computes and saves an artifact. `draft_transfer_order` takes the id of that artifact, so the model cannot change a number on the way.
4. **One proposal holds all the trucks, all or nothing.** If one truck is stale, the whole proposal is, and the agent plans again.
5. **Room at the warehouse:** `reserved_pallets` on the warehouse, with a CHECK constraint (`reserved_pallets <= capacity_pallets`). `capacity_pallets` is the room kept for diverted loads.
6. The shipment keeps its original destination. `diverted_to_id` holds the new one, so on-time numbers can still compare plan and reality.

## Alternatives considered
- **Turn at the current position:** always stale by the time someone clicks.
- **Exits at real motorway junctions:** more realistic, but needs road data we do not have.
- **One proposal per truck:** 14 clicks for one question, and partial results that are hard to explain.
- **An exit 15 or 60 minutes ahead:** measured on the storm world, 15 minutes saves almost no extra truck and leaves 15 real seconds to decide. 60 minutes loses 3 of 11 trucks at 15:00; 45 loses 1.

## Consequences
- A truck 45 minutes from the storm can still enter it. The plan gives, for each truck, the kilometres in the storm on the old and on the new road.
- With many trucks, one slow decision makes everything stale. The re-plan is cheap, and pausing the simulation is one click.
