import type { Proposal } from '../api/agent'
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
