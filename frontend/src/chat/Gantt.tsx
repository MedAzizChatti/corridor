import { type KeyboardEvent, useState } from 'react'

import type { Artifact } from '../api/agent'
import { delay, timeScale } from './charts'

type Props = { artifact: Extract<Artifact, { type: 'schedule' }>; timeZone: string }

/** Planned against expected, one row per delivery. The delay is the amber end of the bar. */
export function Gantt({ artifact, timeZone }: Props) {
  const { rows } = artifact.data
  const [active, setActive] = useState<number | null>(null)
  if (rows.length === 0) return <p className="text-gray-600">No deliveries today.</p>

  const scale = timeScale(rows)
  const hour = (iso: string) =>
    new Intl.DateTimeFormat('en-US', { timeZone, hour: 'numeric' }).format(new Date(iso))
  const time = (iso: string) =>
    new Intl.DateTimeFormat('en-US', { timeZone, hour: 'numeric', minute: '2-digit' }).format(
      new Date(iso),
    )
  const now = scale.at(artifact.sim_time)
  const row = active === null ? null : rows[active]

  function move(event: KeyboardEvent) {
    const step = { ArrowDown: 1, ArrowUp: -1 }[event.key]
    if (step === undefined) return
    event.preventDefault()
    setActive((i) => Math.min(Math.max((i ?? -1) + step, 0), rows.length - 1))
  }

  return (
    <figure className="rounded border border-gray-200 p-3 text-xs">
      <figcaption className="mb-2">
        <span className="text-sm font-semibold">Planned and expected arrival</span>
        <span className="mt-1 flex gap-4 text-gray-700">
          <Key className="h-1 bg-gray-400" label="Planned" />
          <Key className="h-2 bg-blue-600" label="Expected" />
          <Key className="h-2 bg-amber-600" label="Delay" />
        </span>
      </figcaption>

      <div
        tabIndex={0}
        role="group"
        aria-label="Schedule. Use the up and down arrows to read each delivery."
        onKeyDown={move}
        onPointerLeave={() => setActive(null)}
      >
        <Line label="" value="">
          <div className="relative h-4 text-gray-600">
            {scale.ticks.map((tick) => (
              <span
                key={tick}
                className="absolute whitespace-nowrap"
                style={{ left: `${scale.at(tick)}%` }}
              >
                {hour(tick)}
              </span>
            ))}
          </div>
        </Line>
        {rows.map((r, i) => {
          const start = scale.at(r.departure)
          const planned = scale.at(r.planned_arrival)
          const expected = scale.at(r.expected_arrival)
          const onTime = Math.min(planned, expected)
          return (
            <div
              key={r.code}
              onPointerEnter={() => setActive(i)}
              className={i === active ? 'bg-gray-100' : undefined}
            >
              <Line label={r.code} value={delay(r.delay_min)} strong={r.late}>
                <div className="relative h-5">
                  {scale.ticks.map((tick) => (
                    <span
                      key={tick}
                      className="absolute inset-y-0 w-px bg-gray-200"
                      style={{ left: `${scale.at(tick)}%` }}
                    />
                  ))}
                  <Bar
                    from={scale.at(r.planned_departure)}
                    to={planned}
                    className="top-1 h-1 bg-gray-400"
                  />
                  <Bar from={start} to={onTime} className="top-2.5 h-2 bg-blue-600" />
                  {expected > planned && (
                    <Bar
                      from={planned}
                      to={expected}
                      className="top-2.5 ml-0.5 h-2 rounded-r bg-amber-600"
                    />
                  )}
                  {now >= 0 && now <= 100 && (
                    <span
                      className="absolute inset-y-0 w-0.5 bg-gray-900"
                      style={{ left: `${now}%` }}
                    />
                  )}
                </div>
              </Line>
            </div>
          )
        })}
      </div>

      {/* Always two lines high, so that nothing jumps when a row is pointed at. */}
      <p className="mt-2 min-h-8 text-gray-700" aria-live="polite">
        {row ? (
          <>
            <strong>
              {row.code}, {row.truck}
            </strong>{' '}
            {row.origin} → {row.destination}
            {row.diverted && ' (changed)'}: planned {time(row.planned_arrival)},{' '}
            {row.status === 'delivered' ? 'arrived' : 'expected'} {time(row.expected_arrival)} (
            {delay(row.delay_min)})
          </>
        ) : (
          `The dark line is the time of the answer: ${time(artifact.sim_time)}.`
        )}
      </p>
    </figure>
  )
}

function Line(props: {
  label: string
  value: string
  strong?: boolean
  children: React.ReactNode
}) {
  return (
    <div className="grid grid-cols-[2.5rem_1fr_4rem] items-center gap-2">
      <span className="text-gray-700 tabular-nums">{props.label}</span>
      {props.children}
      <span
        className={`text-right tabular-nums ${props.strong ? 'font-semibold' : 'text-gray-600'}`}
      >
        {props.value}
      </span>
    </div>
  )
}

function Bar({ from, to, className }: { from: number; to: number; className: string }) {
  return (
    <span
      className={`absolute ${className}`}
      style={{ left: `${from}%`, width: `${Math.max(to - from, 0)}%` }}
    />
  )
}

function Key({ className, label }: { className: string; label: string }) {
  return (
    <span className="flex items-center gap-1.5">
      <span className={`w-4 ${className}`} />
      {label}
    </span>
  )
}
