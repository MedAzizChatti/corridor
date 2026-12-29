import type { FeatureCollection, LineString, MultiPolygon, Point } from 'geojson'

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

export type Hazards = FeatureCollection<
  MultiPolygon,
  {
    code: string
    name: string
    kind: 'wind' | 'rain'
    threshold: number
    peak: number
    issued_at: string
    ends_at: string
  }
>

/** Never throws: null means it could not be loaded. */
async function getJson<T>(path: string): Promise<T | null> {
  try {
    const res = await fetch(path)
    return res.ok ? ((await res.json()) as T) : null
  } catch {
    return null
  }
}

export const fetchWorld = () => getJson<World>('/api/world')
export const fetchHazards = () => getJson<Hazards>('/api/hazards')
