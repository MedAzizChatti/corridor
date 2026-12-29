import type { FeatureCollection, LineString, Point } from 'geojson'

export type World = {
  company: {
    slug: string
    name: string
    timezone: string
    display_units: 'metric' | 'imperial'
    bbox: [number, number, number, number]
  }
  warehouses: FeatureCollection<Point, { code: string; name: string }>
  routes: FeatureCollection<LineString, { route_id: number; length_m: number }>
}

/** Never throws: null means the world could not be loaded. */
export async function fetchWorld(): Promise<World | null> {
  try {
    const res = await fetch('/api/world')
    return res.ok ? ((await res.json()) as World) : null
  } catch {
    return null
  }
}
