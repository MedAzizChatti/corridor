import { afterEach, describe, expect, it, vi } from 'vitest'

import { fetchHealth } from './health'

function mockFetch(response: Response | Error) {
  const fn =
    response instanceof Error
      ? vi.fn().mockRejectedValue(response)
      : vi.fn().mockResolvedValue(response)
  vi.stubGlobal('fetch', fn)
  return fn
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('fetchHealth', () => {
  it('returns the body when the backend says ok', async () => {
    const fetchMock = mockFetch(Response.json({ status: 'ok', postgis_version: '3.5' }))

    await expect(fetchHealth()).resolves.toEqual({ status: 'ok', postgis_version: '3.5' })
    expect(fetchMock).toHaveBeenCalledWith('/api/health')
  })

  it('returns the error body on 503 instead of throwing', async () => {
    mockFetch(Response.json({ status: 'error', detail: 'database unavailable' }, { status: 503 }))

    await expect(fetchHealth()).resolves.toEqual({
      status: 'error',
      detail: 'database unavailable',
    })
  })

  it('returns an error when the backend is down (proxy sends a non-JSON 502)', async () => {
    mockFetch(new Response('Bad Gateway', { status: 502 }))

    await expect(fetchHealth()).resolves.toMatchObject({ status: 'error' })
  })

  it('returns an error when the network request itself fails', async () => {
    mockFetch(new TypeError('Failed to fetch'))

    await expect(fetchHealth()).resolves.toMatchObject({ status: 'error' })
  })
})
