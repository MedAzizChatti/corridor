import { afterEach, describe, expect, it, vi } from 'vitest'

import { fetchWorld } from './world'

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('fetchWorld', () => {
  it('returns the world', async () => {
    const world = { company: { slug: 'atlas' } }
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(Response.json(world)))
    await expect(fetchWorld()).resolves.toEqual(world)
  })

  it('returns null on a non-JSON 502 and on a 404', async () => {
    for (const status of [502, 404]) {
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('Bad Gateway', { status })))
      await expect(fetchWorld()).resolves.toBeNull()
    }
  })

  it('returns null when the network request fails', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')))
    await expect(fetchWorld()).resolves.toBeNull()
  })
})
