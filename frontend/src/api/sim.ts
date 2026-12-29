export type Speed = 0 | 1 | 10

export type TruckPosition = {
  code: string
  lon: number
  lat: number
  status: 'idle' | 'in_transit' | 'arrived'
}

export type SimSnapshot = {
  tick: number
  sim_time: string
  speed: Speed
  trucks: TruckPosition[]
  /** Codes of the hazards that exist now. Their shapes come from /api/hazards. */
  hazards: string[]
}

/** null for anything that is not a snapshot, so one bad event cannot break the page. */
export function parseSnapshot(data: string): SimSnapshot | null {
  try {
    const value = JSON.parse(data) as SimSnapshot | null
    return Array.isArray(value?.trucks) ? value : null
  } catch {
    return null
  }
}

/** Follows the live stream. The browser reconnects by itself. Returns an unsubscribe function. */
export function subscribeSim(
  onSnapshot: (snapshot: SimSnapshot) => void,
  onConnection: (connected: boolean) => void,
): () => void {
  const source = new EventSource('/api/sim/stream')
  source.onopen = () => onConnection(true)
  source.onerror = () => onConnection(false)
  source.onmessage = (event: MessageEvent<string>) => {
    const snapshot = parseSnapshot(event.data)
    if (snapshot) onSnapshot(snapshot)
  }
  return () => source.close()
}

/** Never throws. The new speed comes back through the stream. */
export async function setSpeed(speed: Speed): Promise<boolean> {
  try {
    const res = await fetch('/api/sim/speed', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ speed }),
    })
    return res.ok
  } catch {
    return false
  }
}
