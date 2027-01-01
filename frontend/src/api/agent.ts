import { post } from './http'
import { openStream } from './stream'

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

export type RerouteRow = {
  code: string
  truck: string
  pallets: number
  old_destination: string
  destination: string
  exit_by: string
  arrival: string
  extra_km: number
  storm_km_old: number
  storm_km_new: number
  lon: number
  lat: number
  route_id: number
}

export type ScheduleRow = {
  code: string
  truck: string
  status: 'planned' | 'in_transit' | 'delivered'
  origin: string
  destination: string
  diverted: boolean
  planned_departure: string
  departure: string
  planned_arrival: string
  expected_arrival: string
  delay_min: number
  late: boolean
}
export type OrderNoteRow = {
  code: string
  shipment: string
  customer: string
  pallets: number
  due_at: string
  note: string | null
}
export type Metric = 'on_time_rate' | 'average_delay' | 'deliveries'
export type MetricRow = { code: string; value: number; deliveries: number }

type Saved<T extends string, Row, More = unknown> = {
  id: string
  type: T
  summary: string
  sim_time: string
  data: { rows: Row[] } & More
}
export type Artifact =
  | Saved<'shipments', ShipmentRow>
  | Saved<'trucks', TruckRow>
  | Saved<'warehouses', WarehouseRow>
  | Saved<'hazards', HazardRow>
  | Saved<'reroute_plan', RerouteRow>
  | Saved<'schedule', ScheduleRow>
  | Saved<'orders', OrderNoteRow>
  | Saved<'metrics', MetricRow, { metric: Metric; group_by: 'warehouse' | 'day' }>

export type View = { type: 'map' | 'table' | 'chart' | 'gantt'; artifacts: string[] }

export type Proposal = {
  id: number
  run_id: number
  asked_by: string | null
  status: 'pending' | 'executed' | 'rejected' | 'stale' | 'expired'
  destination: string
  pallets: number
  exit_by: string
  decided_by: string | null
  reason: string | null
  transfer_order: string | null
  lines: {
    shipment: string
    truck: string
    pallets: number
    old_destination: string
    route_id: number
    passed_exit: boolean
    storm_km_old: number | null
    storm_km_new: number | null
  }[]
}

export type Run = {
  id: number
  thread_id: number
  status: string
  answer: string | null
  error: string | null
  views: View[]
  artifacts: Artifact[]
  proposals: Proposal[]
}

export type Step = { kind: string; tool_name: string | null; failed: boolean }

export type Asked = { ok: true; id: number; thread_id: number } | { ok: false; error: string }

/** Never throws. */
export async function ask(message: string, threadId: number | null): Promise<Asked> {
  const sent = await post<{ id: number; thread_id: number }>(
    '/api/runs',
    { message, thread_id: threadId },
    'The question was refused.',
  )
  return sent.ok ? { ok: true, ...sent.body } : { ok: false, error: sent.error }
}

/** Every proposal that waits for a decision. Never throws: null means it could not be loaded. */
export async function fetchWaiting(): Promise<Proposal[] | null> {
  try {
    const res = await fetch('/api/proposals')
    return res.ok ? ((await res.json()) as Proposal[]) : null
  } catch {
    return null
  }
}

export type Decided =
  { ok: true; run_id: number; status: Proposal['status'] } | { ok: false; error: string }

/** Never throws. */
export async function decide(
  proposalId: number,
  action: 'approve' | 'reject',
  reason: string,
): Promise<Decided> {
  const sent = await post<{ run_id: number; status: Proposal['status'] }>(
    `/api/proposals/${proposalId}/${action}`,
    action === 'reject' ? { reason } : undefined,
    'The decision was refused.',
  )
  return sent.ok ? { ok: true, ...sent.body } : { ok: false, error: sent.error }
}

/**
 * Follows one run until it ends. Closing it stops the view, not the run.
 *
 * While a proposal waits, `onWaiting` shows it and the stream stays open: the next steps
 * arrive when somebody decides, on this page or on another one.
 */
export function followRun(
  runId: number,
  onStep: (step: Step) => void,
  onWaiting: (run: Run) => void,
  onDone: (run: Run) => void,
): () => void {
  let seen = 0 // a new connection sends every step again
  const stop = openStream(`/api/runs/${runId}/stream`, (source) => {
    source.addEventListener('step', (event) => {
      if (Number(event.lastEventId) <= seen) return
      seen = Number(event.lastEventId)
      onStep(JSON.parse(event.data) as Step)
    })
    source.addEventListener('waiting', (event) => onWaiting(JSON.parse(event.data) as Run))
    source.addEventListener('done', (event) => {
      stop() // otherwise the browser would reconnect and ask again
      onDone(JSON.parse(event.data) as Run)
    })
  })
  return stop
}
