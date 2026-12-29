import { afterEach, describe, expect, it, vi } from 'vitest'

import { ask } from './agent'

const answer = (status: number, body: unknown) =>
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify(body), { status })))

describe('ask', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('returns the new run', async () => {
    answer(202, { id: 5, thread_id: 2 })
    expect(await ask('hi', null)).toEqual({ ok: true, id: 5, thread_id: 2 })
  })

  it('passes on our own errors and hides validation details', async () => {
    answer(503, { detail: 'The agent is off' })
    expect(await ask('hi', null)).toEqual({ ok: false, error: 'The agent is off' })
    answer(422, { detail: [{ loc: ['body'], msg: 'too long' }] })
    expect(await ask('hi', null)).toEqual({ ok: false, error: 'The question was refused.' })
  })

  it('never throws when the backend is down', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('failed')))
    expect(await ask('hi', null)).toEqual({ ok: false, error: 'The backend does not answer.' })
  })
})
