import { post } from './http'
import { openStream } from './stream'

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

/** Follows the live stream. It reconnects by itself. Returns an unsubscribe function. */
export function subscribeSim(
  onSnapshot: (snapshot: SimSnapshot) => void,
  onConnection: (connected: boolean) => void,
): () => void {
  return openStream(
    '/api/sim/stream',
    (source) => {
      source.onmessage = (event: MessageEvent<string>) => {
        const snapshot = parseSnapshot(event.data)
        if (snapshot) onSnapshot(snapshot)
      }
    },
    onConnection,
  )
}

/** Never throws. The new speed comes back through the stream. */
export const setSpeed = async (speed: Speed) => (await post('/api/sim/speed', { speed })).ok
