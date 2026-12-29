export type OrderRow = { code: string; customer: string; pallets: number; due_at: string }

export type ShipmentRow = {
  code: string
  truck: string
  status: 'planned' | 'in_transit'
  origin: string
  destination: string
  planned_departure_at: string
  planned_arrival_at: string
  inside_now: boolean
  route_id: number
  lon: number
  lat: number
  orders: OrderRow[]
}
export type TruckRow = { code: string; status: string; home: string; lon: number; lat: number }
export type WarehouseRow = {
  code: string
  name: string
  capacity_pallets: number
  hazards: string[]
  lon: number
  lat: number
}
export type HazardRow = {
  code: string
  name: string
  kind: 'wind' | 'rain'
  threshold: number
  peak: number
  issued_at: string
  ends_at: string
}

type Saved<T extends string, Row> = {
  id: string
  type: T
  summary: string
  sim_time: string
  data: { rows: Row[] }
}
export type Artifact =
  | Saved<'shipments', ShipmentRow>
  | Saved<'trucks', TruckRow>
  | Saved<'warehouses', WarehouseRow>
  | Saved<'hazards', HazardRow>

export type View = { type: 'map' | 'table'; artifacts: string[] }

export type Run = {
  id: number
  thread_id: number
  status: string
  answer: string | null
  error: string | null
  views: View[]
  artifacts: Artifact[]
}

export type Step = { kind: string; tool_name: string | null; failed: boolean }

export type Asked = { ok: true; id: number; thread_id: number } | { ok: false; error: string }

/** Never throws. */
export async function ask(message: string, threadId: number | null): Promise<Asked> {
  try {
    const res = await fetch('/api/runs', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ message, thread_id: threadId }),
    })
    const body = await res.json()
    if (res.ok) return { ok: true, id: body.id, thread_id: body.thread_id }
    // FastAPI sends a string for our own errors and a list for invalid input.
    const error = typeof body.detail === 'string' ? body.detail : 'The question was refused.'
    return { ok: false, error }
  } catch {
    return { ok: false, error: 'The backend does not answer.' }
  }
}

/** Follows one run until it ends. Closing it stops the view, not the run. */
export function followRun(
  runId: number,
  onStep: (step: Step) => void,
  onDone: (run: Run) => void,
): () => void {
  const source = new EventSource(`/api/runs/${runId}/stream`)
  source.addEventListener('step', (event) => onStep(JSON.parse(event.data) as Step))
  source.addEventListener('done', (event) => {
    source.close() // otherwise the browser would reconnect and ask again
    onDone(JSON.parse(event.data) as Run)
  })
  return () => source.close()
}
