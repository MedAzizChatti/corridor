import { describe, expect, it } from 'vitest'

import type { Artifact, RerouteRow } from '../api/agent'
import { minutesLeft, planOf, proposalFocus } from './proposal'

describe('minutesLeft', () => {
  it('counts simulated minutes and stops at zero', () => {
    expect(minutesLeft('2026-10-29T15:45:00Z', '2026-10-29T15:00:00+00:00')).toBe(45)
    expect(minutesLeft('2026-10-29T15:45:00Z', '2026-10-29T16:00:00Z')).toBe(0)
  })
})

describe('proposalFocus', () => {
  it('points at the trucks, their new roads and the warehouse', () => {
    const line = { shipment: 'S1', pallets: 6, old_destination: 'A', passed_exit: false }
    expect(
      proposalFocus({
        id: 1,
        status: 'pending',
        destination: 'C',
        pallets: 6,
        exit_by: '',
        decided_by: null,
        reason: null,
        transfer_order: null,
        lines: [{ ...line, truck: 'T1', route_id: 7 }],
      }),
    ).toEqual({ trucks: ['T1'], routes: [7], warehouses: ['C'], hazards: [] })
  })
})

describe('planOf', () => {
  it('ignores an older plan for the same shipment', () => {
    const plan = (route_id: number) =>
      ({
        type: 'reroute_plan',
        data: { rows: [{ code: 'S1', route_id } as RerouteRow] },
      }) as Artifact
    const line = { shipment: 'S1', truck: 'T1', pallets: 6, old_destination: 'A' }
    const found = planOf({ ...line, route_id: 8, passed_exit: false }, [plan(7), plan(8)])
    expect(found?.route_id).toBe(8)
  })
})
