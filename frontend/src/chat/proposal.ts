import type { Artifact, Proposal, RerouteRow } from '../api/agent'
import type { Focus } from '../map/focus'

export function minutesLeft(exitBy: string, now: string): number {
  return Math.max(0, Math.round((Date.parse(exitBy) - Date.parse(now)) / 60_000))
}

export function proposalFocus(proposal: Proposal): Focus {
  return {
    trucks: proposal.lines.map((line) => line.truck),
    routes: proposal.lines.map((line) => line.route_id),
    warehouses: [proposal.destination],
    hazards: [],
  }
}

/** The calculated numbers for one truck. The road id is unique, so an old plan cannot match. */
export function planOf(
  line: Proposal['lines'][number],
  artifacts: Artifact[],
): RerouteRow | undefined {
  return artifacts
    .flatMap((a) => (a.type === 'reroute_plan' ? a.data.rows : []))
    .find((row) => row.code === line.shipment && row.route_id === line.route_id)
}
