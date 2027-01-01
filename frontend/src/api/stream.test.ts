import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { openStream } from './stream'

class FakeSource {
  static CLOSED = 2
  static all: FakeSource[] = []
  readyState = 1
  onopen = () => {}
  onerror = () => {}
  close = vi.fn()
  constructor() {
    FakeSource.all.push(this)
  }
}

describe('openStream', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    FakeSource.all = []
    vi.stubGlobal('EventSource', FakeSource)
  })
  afterEach(() => {
    vi.useRealTimers()
    vi.unstubAllGlobals()
  })

  it('opens again after the browser gave up, and not while it still retries', () => {
    const connection = vi.fn()
    const close = openStream('/x', () => {}, connection)
    FakeSource.all[0].onerror() // readyState is not CLOSED: the browser retries by itself
    vi.runAllTimers()
    expect(FakeSource.all).toHaveLength(1)

    FakeSource.all[0].readyState = FakeSource.CLOSED
    FakeSource.all[0].onerror()
    vi.runAllTimers()
    expect(FakeSource.all).toHaveLength(2)
    expect(connection).toHaveBeenLastCalledWith(false)

    FakeSource.all[1].readyState = FakeSource.CLOSED
    FakeSource.all[1].onerror()
    close()
    vi.runAllTimers()
    expect(FakeSource.all).toHaveLength(2)
  })
})
