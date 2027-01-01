import { useEffect, useState } from 'react'

import { fetchRuns, fetchTrace, type RunSummary, type Trace, type TraceStep } from '../api/traces'
import { SafeText } from '../chat/SafeText'
import { duration, prettyArguments, stepTitle } from './trace'

const REFRESH_MS = 2000

const RUN_STATUS: Record<string, string> = {
  running: 'Working',
  awaiting_approval: 'Waiting for a decision',
  completed: 'Finished',
  failed: 'Failed',
  cancelled: 'Cancelled',
}

const KINDS: Record<TraceStep['kind'], { label: string; badge: string; bar: string }> = {
  model: { label: 'Model', badge: 'bg-blue-100 text-blue-900', bar: 'bg-blue-600' },
  tool: { label: 'Tool', badge: 'bg-gray-200 text-gray-900', bar: 'bg-gray-500' },
  approval: { label: 'Person', badge: 'bg-green-100 text-green-900', bar: 'bg-green-700' },
  error: { label: 'Error', badge: 'bg-red-100 text-red-900', bar: 'bg-red-700' },
  retry: { label: 'Retry', badge: 'bg-amber-100 text-amber-900', bar: 'bg-amber-600' },
}

type Props = { runId: number | null; timeZone: string }

/** Every step of a run: what the model asked, what the tools answered, and what it cost. */
export function RunInspector({ runId, timeZone }: Props) {
  const [runs, setRuns] = useState<RunSummary[] | null | undefined>(undefined) // undefined = loading
  const [trace, setTrace] = useState<Trace | null | undefined>(undefined)
  const shown = runId ?? runs?.[0]?.id

  useEffect(() => {
    fetchRuns().then(setRuns)
  }, [runId])

  useEffect(() => {
    if (shown === undefined) return
    let timer: number | undefined
    let left = false
    async function load(id: number) {
      const next = await fetchTrace(id)
      if (left) return
      setTrace(next)
      const open = next && ['running', 'awaiting_approval'].includes(next.run.status)
      if (open) timer = window.setTimeout(() => void load(id), REFRESH_MS)
    }
    void load(shown)
    return () => {
      left = true
      window.clearTimeout(timer)
    }
  }, [shown])

  const time = (iso: string) =>
    new Intl.DateTimeFormat('en-US', { timeZone, hour: 'numeric', minute: '2-digit' }).format(
      new Date(iso),
    )

  return (
    <div className="flex min-h-0 flex-1 flex-col md:flex-row">
      <nav
        aria-label="Runs"
        className="max-h-48 shrink-0 overflow-y-auto border-b border-gray-200 md:max-h-none md:w-80 md:border-r md:border-b-0"
      >
        {runs === null && <p className="p-4 text-red-800">The runs could not be loaded.</p>}
        {runs?.length === 0 && <p className="p-4 text-gray-600">No questions yet.</p>}
        <ul>
          {runs?.map((run) => (
            <li key={run.id} className="border-b border-gray-200">
              <a
                href={`#runs/${run.id}`}
                aria-current={run.id === shown ? 'page' : undefined}
                className="block px-4 py-2.5 transition-colors hover:bg-gray-100 aria-[current=page]:bg-gray-100 aria-[current=page]:shadow-[inset_3px_0_0_var(--color-gray-900)]"
              >
                <span className="line-clamp-2">{run.question}</span>
                <span className="text-xs text-gray-600">
                  {time(run.sim_time)} · {RUN_STATUS[run.status] ?? run.status}
                  {run.asked_by && ` · ${run.asked_by}`}
                </span>
              </a>
            </li>
          ))}
        </ul>
      </nav>

      <div className="min-w-0 flex-1 overflow-y-auto p-4 md:p-6">
        {trace === null && <p className="text-red-800">This run could not be loaded.</p>}
        {trace && <TraceView trace={trace} />}
      </div>
    </div>
  )
}

function TraceView({ trace }: { trace: Trace }) {
  const { run, steps } = trace
  const longest = Math.max(...steps.map((step) => step.latency_ms ?? 0), 1)
  return (
    <div className="max-w-4xl space-y-5">
      <div>
        <h2 className="text-lg font-semibold">{run.question}</h2>
        <p className="text-gray-600">
          Run {run.id} · {RUN_STATUS[run.status] ?? run.status}
        </p>
      </div>

      <dl className="grid grid-cols-2 gap-3 sm:grid-cols-5">
        <Stat label="Working time" value={duration(run.latency_ms)} />
        <Stat label="Model calls" value={String(run.model_calls)} />
        <Stat label="Tool calls" value={String(run.tool_calls)} />
        <Stat label="Tokens" value={run.tokens.toLocaleString('en-US')} />
        <Stat label="Retries" value={String(run.retries)} />
      </dl>

      <ol className="rounded border border-gray-200">
        {steps.map((step) => (
          <Step key={step.seq} step={step} longest={longest} />
        ))}
        {steps.length === 0 && <li className="p-4 text-gray-600">No steps yet.</li>}
      </ol>

      {trace.error && (
        <p className="rounded bg-red-50 px-3 py-2 break-words text-red-800">{trace.error}</p>
      )}
      {trace.answer && (
        <section>
          <h3 className="mb-1 font-semibold">Answer on the page</h3>
          <SafeText text={trace.answer} />
        </section>
      )}
    </div>
  )
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded border border-gray-200 px-3 py-2">
      <dt className="text-xs text-gray-600">{label}</dt>
      <dd className="text-lg font-semibold">{value}</dd>
    </div>
  )
}

function Step({ step, longest }: { step: TraceStep; longest: number }) {
  const kind = KINDS[step.kind]
  const tokens = (step.prompt_tokens ?? 0) + (step.completion_tokens ?? 0)
  return (
    <li className="border-b border-gray-200 last:border-b-0">
      <details className="group">
        <summary className="grid cursor-pointer grid-cols-[4.5rem_1fr_4rem] items-center gap-3 px-3 py-2.5 transition-colors hover:bg-gray-50 md:grid-cols-[4.5rem_1fr_8rem_4rem]">
          <span className={`rounded px-2 py-0.5 text-center text-xs font-medium ${kind.badge}`}>
            {kind.label}
          </span>
          <span className="min-w-0">
            <span className="break-words group-open:font-semibold">{stepTitle(step)}</span>
            {step.error && (
              <span className="block truncate text-xs text-gray-700 group-open:whitespace-normal">
                {step.error}
              </span>
            )}
          </span>
          <span className="hidden h-2 md:block" aria-hidden="true">
            <span
              className={`block h-2 rounded-r ${kind.bar}`}
              style={{ width: `${((step.latency_ms ?? 0) / longest) * 100}%` }}
            />
          </span>
          <span className="text-right text-xs text-gray-700 tabular-nums">
            {duration(step.latency_ms)}
          </span>
        </summary>
        <div className="space-y-3 bg-gray-50 px-3 py-3 text-xs">
          {step.model && (
            <p className="text-gray-700">
              {step.model}
              {tokens > 0 &&
                ` · ${(step.prompt_tokens ?? 0).toLocaleString('en-US')} tokens read, ${(step.completion_tokens ?? 0).toLocaleString('en-US')} written`}
            </p>
          )}
          {step.calls.map((call, i) => (
            <Code key={i} title={call.name} text={prettyArguments(call.arguments)} />
          ))}
          {step.text && <Code title="Text" text={step.text} />}
          {!step.model && !step.text && step.calls.length === 0 && <p>Nothing more was saved.</p>}
        </div>
      </details>
    </li>
  )
}

/** Plain text: a tool result or a model reply is never treated as HTML (ADR 0025). */
function Code({ title, text }: { title: string; text: string }) {
  return (
    <div>
      <p className="font-semibold">{title}</p>
      <pre className="mt-1 max-h-72 overflow-auto rounded border border-gray-200 bg-white p-2 break-words whitespace-pre-wrap">
        {text}
      </pre>
    </div>
  )
}
