import { describe, expect, it } from 'vitest'

import { minutesLeft, proposalFocus } from './proposal'

describe('minutesLeft', () => {
  it('counts simulated minutes and stops at zero', () => {
    expect(minutesLeft('2026-10-29T15:45:00Z', '2026-10-29T15:00:00+00:00')).toBe(45)
    expect(minutesLeft('2026-10-29T15:45:00Z', '2026-10-29T16:00:00Z')).toBe(0)
  })
})

describe('proposalFocus', () => {
  it('points at the trucks, their new roads and the warehouse', () => {
    const line = {
      shipment: 'S1',
      pallets: 6,
      old_destination: 'A',
      passed_exit: false,
      storm_km_old: 1,
      storm_km_new: 2,
    }
    expect(
      proposalFocus({
        id: 1,
        run_id: 1,
        asked_by: null,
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
