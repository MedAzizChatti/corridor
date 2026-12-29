import 'maplibre-gl/dist/maplibre-gl.css'

import type { FeatureCollection, Point } from 'geojson'
import {
  type GeoJSONSource,
  Map as MapLibreMap,
  NavigationControl,
  setWorkerUrl,
} from 'maplibre-gl'
import workerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url'
import { useEffect, useRef, useState } from 'react'

import type { TruckPosition } from '../api/sim'
import type { World } from '../api/world'
import { STATUS_COLORS } from './colors'

// MapLibre looks for its worker next to its own file, but Vite moves that file.
setWorkerUrl(workerUrl)

const STYLE_URL = 'https://tiles.openfreemap.org/styles/liberty'

function truckFeatures(trucks: TruckPosition[]): FeatureCollection<Point> {
  return {
    type: 'FeatureCollection',
    features: trucks.map(({ code, status, lon, lat }) => ({
      type: 'Feature',
      geometry: { type: 'Point', coordinates: [lon, lat] },
      properties: { code, status },
    })),
  }
}

export function FleetMap({ world, trucks }: { world: World; trucks: TruckPosition[] }) {
  const container = useRef<HTMLDivElement>(null)
  const mapRef = useRef<MapLibreMap | null>(null)
  const [ready, setReady] = useState(false)

  // MapLibre owns its own DOM: create it once per world, then only push data into it.
  useEffect(() => {
    if (!container.current) return
    const map = new MapLibreMap({
      container: container.current,
      style: STYLE_URL,
      bounds: world.company.bbox,
    })
    mapRef.current = map
    map.addControl(new NavigationControl(), 'bottom-right')

    map.on('load', () => {
      map.addSource('routes', { type: 'geojson', data: world.routes })
      map.addLayer({
        id: 'routes',
        type: 'line',
        source: 'routes',
        paint: { 'line-color': '#475569', 'line-width': 2, 'line-opacity': 0.5 },
      })

      map.addSource('warehouses', { type: 'geojson', data: world.warehouses })
      map.addLayer({
        id: 'warehouses',
        type: 'symbol',
        source: 'warehouses',
        layout: {
          'text-field': ['concat', '■\n', ['get', 'name']],
          'text-font': ['Noto Sans Bold'],
          'text-size': 13,
          'text-allow-overlap': true,
        },
        paint: { 'text-color': '#0f172a', 'text-halo-color': '#ffffff', 'text-halo-width': 2 },
      })

      map.addSource('trucks', { type: 'geojson', data: truckFeatures([]) })
      map.addLayer({
        id: 'trucks',
        type: 'circle',
        source: 'trucks',
        paint: {
          'circle-radius': 6,
          'circle-color': [
            'match',
            ['get', 'status'],
            'in_transit',
            STATUS_COLORS.in_transit,
            'arrived',
            STATUS_COLORS.arrived,
            STATUS_COLORS.idle,
          ],
          'circle-stroke-color': '#ffffff',
          'circle-stroke-width': 2,
        },
      })
      setReady(true)
    })

    return () => {
      setReady(false)
      mapRef.current = null
      map.remove()
    }
  }, [world])

  useEffect(() => {
    if (!ready) return
    mapRef.current?.getSource<GeoJSONSource>('trucks')?.setData(truckFeatures(trucks))
  }, [ready, trucks])

  return <div ref={container} className="h-full w-full" />
}
