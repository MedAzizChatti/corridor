import type { Artifact } from '../api/agent'

/** What an answer points at on the map. */
export type Focus = { trucks: string[]; routes: number[]; warehouses: string[]; hazards: string[] }

export function toFocus(artifacts: Artifact[]): Focus {
  const focus: Focus = { trucks: [], routes: [], warehouses: [], hazards: [] }
  for (const artifact of artifacts) {
    switch (artifact.type) {
      case 'shipments':
      case 'reroute_plan':
        focus.trucks.push(...artifact.data.rows.map((r) => r.truck))
        focus.routes.push(...artifact.data.rows.map((r) => r.route_id))
        break
      case 'trucks':
        focus.trucks.push(...artifact.data.rows.map((r) => r.code))
        break
      case 'warehouses':
        focus.warehouses.push(...artifact.data.rows.map((r) => r.code))
        break
      case 'hazards':
        focus.hazards.push(...artifact.data.rows.map((r) => r.code))
        break
    }
  }
  return focus
}

type Position = number[]
export type Box = [number, number, number, number]

/** The smallest box around the positions, or null when there are none. */
export function boxAround(positions: Position[]): Box | null {
  if (positions.length === 0) return null
  const lons = positions.map(([lon]) => lon)
  const lats = positions.map(([, lat]) => lat)
  return [Math.min(...lons), Math.min(...lats), Math.max(...lons), Math.max(...lats)]
}
