import { describe, expect, it } from 'vitest'

import type { Artifact } from '../api/agent'
import { boxAround, toFocus } from './focus'

describe('toFocus', () => {
  it('collects everything the artifacts point at', () => {
    const base = { summary: '', sim_time: '' }
    const artifacts = [
      { ...base, id: 'a_1', type: 'hazards', data: { rows: [{ code: 'STORM' }] } },
      {
        ...base,
        id: 'a_2',
        type: 'shipments',
        data: { rows: [{ code: 'S1', truck: 'T1', route_id: 7 }] },
      },
    ] as Artifact[]
    expect(toFocus(artifacts)).toEqual({
      trucks: ['T1'],
      routes: [7],
      warehouses: [],
      hazards: ['STORM'],
    })
  })
})

describe('boxAround', () => {
  it('finds the corners, and null for nothing', () => {
    expect(
      boxAround([
        [-75, 40],
        [-71, 42],
        [-73, 39],
      ]),
    ).toEqual([-75, 39, -71, 42])
    expect(boxAround([])).toBeNull()
  })
})
