import { describe, expect, it } from 'vitest'

import { parseSnapshot } from './sim'

describe('parseSnapshot', () => {
  it('parses a snapshot', () => {
    const snapshot = {
      tick: 3,
      sim_time: '2026-10-29T12:03:00+00:00',
      speed: 1,
      trucks: [{ code: 'T01', lon: -75.1, lat: 40, status: 'idle' }],
      hazards: ['STORM'],
    }
    expect(parseSnapshot(JSON.stringify(snapshot))).toEqual(snapshot)
  })

  it('returns null for malformed or unexpected data', () => {
    for (const bad of ['{"tick": 1', 'null', '"hello"', '{"tick": 1}']) {
      expect(parseSnapshot(bad)).toBeNull()
    }
  })
})
