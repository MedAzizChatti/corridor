import { describe, expect, it } from 'vitest'

import type { Artifact } from '../api/agent'
import { toTable } from './table'

const US = { timezone: 'America/New_York', display_units: 'imperial' } as const
const SPAIN = { timezone: 'Europe/Madrid', display_units: 'metric' } as const
const base = { id: 'a_1', summary: '', sim_time: '2026-10-29T14:00:00Z' }

const storm: Artifact = {
  ...base,
  type: 'hazards',
  data: {
    rows: [
      {
        code: 'STORM',
        name: 'Wind',
        kind: 'wind',
        threshold: 24,
        peak: 30,
        issued_at: '2026-10-29T14:00:00Z',
        ends_at: '2026-10-29T19:00:00Z',
      },
    ],
  },
}

describe('toTable', () => {
  it('converts units and times for the company', () => {
    expect(toTable(storm, US).rows).toEqual([['STORM', 'Wind', '67 mph', 'Thu 3:00 PM']])
    expect(toTable(storm, SPAIN).rows).toEqual([['STORM', 'Wind', '108 km/h', 'Thu 8:00 PM']])
  })

  it('compares the road in the storm before and after a reroute', () => {
    const row = { code: 'S1', truck: 'T1', pallets: 6, old_destination: 'A', destination: 'B' }
    const place = { exit_by: '', arrival: '2026-10-29T17:30:00Z', lon: 0, lat: 0, route_id: 1 }
    const plan: Artifact = {
      ...base,
      type: 'reroute_plan',
      data: { rows: [{ ...row, ...place, extra_km: 16, storm_km_old: 134, storm_km_new: 8 }] },
    }
    expect(toTable(plan, US).rows).toEqual([
      ['S1', 'T1', 'A → B', '+10 mi', 'Thu 1:30 PM', '83 mi → 5 mi'],
    ])
  })

  it('shows one row per shipment with its orders', () => {
    const shipments: Artifact = {
      ...base,
      type: 'shipments',
      data: {
        rows: [
          {
            code: 'S1',
            truck: 'T1',
            status: 'in_transit',
            origin: 'A',
            destination: 'B',
            planned_departure_at: '2026-10-29T13:00:00Z',
            planned_arrival_at: '2026-10-29T17:30:00Z',
            inside_now: true,
            route_id: 7,
            lon: -75,
            lat: 40,
            orders: [
              { code: 'O1', customer: 'X', pallets: 2, due_at: '2026-10-29T18:00:00Z' },
              { code: 'O2', customer: 'Y', pallets: 2, due_at: '2026-10-29T18:00:00Z' },
            ],
          },
        ],
      },
    }
    const table = toTable(shipments, US)
    expect(table.rows).toEqual([
      ['S1', 'T1', 'A → B', 'Inside the area', 'O1 (X), O2 (Y)', 'Thu 1:30 PM'],
    ])
    expect(table.headers).toHaveLength(table.rows[0].length)
  })
})
