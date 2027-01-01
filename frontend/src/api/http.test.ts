import { afterEach, describe, expect, it, vi } from 'vitest'

import { post } from './http'

describe('post', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('always sends the header that other websites cannot send', async () => {
    const fetch = vi.fn().mockResolvedValue(new Response(null, { status: 204 }))
    vi.stubGlobal('fetch', fetch)
    expect(await post('/api/auth/logout')).toEqual({ ok: true, body: null })
    expect(fetch.mock.calls[0][1].headers).toMatchObject({ 'X-Corridor-CSRF': '1' })
  })
})
