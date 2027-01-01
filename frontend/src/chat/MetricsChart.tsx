import type { Artifact } from '../api/agent'
import { barLengths, groupLabel, METRICS, metricValue } from './charts'

type Props = { data: Extract<Artifact, { type: 'metrics' }>['data'] }

/** One series, so one colour and no legend. Every bar carries its number. */
export function MetricsChart({ data }: Props) {
  const { metric, group_by, rows } = data
  const lengths = barLengths(
    rows.map((r) => r.value),
    metric,
  )
  return (
    <figure className="rounded border border-gray-200 p-3">
      <figcaption className="mb-2 font-semibold">
        {METRICS[metric]} by {group_by}
      </figcaption>
      <ul className="space-y-1">
        {rows.map((row, i) => (
          <li
            key={row.code}
            title={`${row.deliveries} finished deliveries`}
            className="grid grid-cols-[5.5rem_1fr] items-center gap-2 rounded px-1 py-0.5 text-xs hover:bg-gray-100"
          >
            <span className="text-gray-700">{groupLabel(row.code, group_by)}</span>
            <span className="flex items-center gap-2 border-l border-gray-300 pr-14">
              <span
                className="h-4 shrink-0 rounded-r bg-blue-600"
                style={{ width: `${lengths[i]}%` }}
              />
              <span className="font-medium whitespace-nowrap tabular-nums">
                {metricValue(row.value, metric)}
              </span>
            </span>
          </li>
        ))}
      </ul>
      {metric !== 'deliveries' && (
        <p className="mt-2 text-xs text-gray-600">
          From {rows.reduce((sum, r) => sum + r.deliveries, 0)} finished deliveries. On time = at
          most 15 minutes late.
        </p>
      )}
    </figure>
  )
}
