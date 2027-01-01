import type { Metric, ScheduleRow } from '../api/agent'

export const METRICS: Record<Metric, string> = {
  on_time_rate: 'On-time rate',
  average_delay: 'Average delay',
  deliveries: 'Deliveries',
}
export const GROUPS = { warehouse: 'Warehouse', day: 'Day' } as const

export function delay(minutes: number): string {
  if (minutes === 0) return 'on time'
  return `${minutes > 0 ? '+' : '−'}${Math.abs(minutes)} min`
}

export function metricValue(value: number, metric: Metric): string {
  if (metric === 'on_time_rate') return `${Math.round(value * 100)}%`
  if (metric === 'average_delay') return `${Math.round(value)} min`
  return String(value)
}

/** A day comes as "2026-10-28": already the company's own date, so no time zone here. */
export function groupLabel(code: string, groupBy: 'warehouse' | 'day'): string {
  if (groupBy === 'warehouse') return code
  return new Intl.DateTimeFormat('en-US', {
    timeZone: 'UTC',
    weekday: 'short',
    month: 'short',
    day: 'numeric',
  }).format(new Date(`${code}T12:00:00Z`))
}

/** Bar lengths in percent. A rate is measured against 100%, other numbers against the largest. */
export function barLengths(values: number[], metric: Metric): number[] {
  const full = metric === 'on_time_rate' ? 1 : Math.max(...values, 0)
  // An early average is a negative delay: no bar, the number says it.
  return values.map((value) => (full > 0 ? (Math.max(value, 0) / full) * 100 : 0))
}

const HOUR = 3_600_000

export type Scale = { at: (iso: string) => number; ticks: string[] }

/** From time to percent of the width, over whole hours. */
export function timeScale(rows: ScheduleRow[], maxTicks = 5): Scale {
  const times = rows.flatMap((r) =>
    [r.planned_departure, r.departure, r.planned_arrival, r.expected_arrival].map(Date.parse),
  )
  const start = Math.floor(Math.min(...times) / HOUR) * HOUR
  const end = Math.ceil(Math.max(...times) / HOUR) * HOUR
  const step = Math.ceil((end - start) / HOUR / maxTicks) * HOUR
  const ticks: string[] = []
  for (let t = start; t < end; t += step) ticks.push(new Date(t).toISOString())
  return { at: (iso) => ((Date.parse(iso) - start) / (end - start)) * 100, ticks }
}
