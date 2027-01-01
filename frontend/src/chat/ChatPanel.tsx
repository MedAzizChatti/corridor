import { type FormEvent, useEffect, useRef, useState } from 'react'

import { type Artifact, ask, followRun, type Proposal, type Run, type Step } from '../api/agent'
import type { User } from '../api/auth'
import type { World } from '../api/world'
import { type Focus, toFocus } from '../map/focus'
import { proposalFocus } from './proposal'
import { ProposalCard } from './ProposalCard'
import { toTable } from './table'
import { WaitingList } from './WaitingList'

type Turn = {
  question: string
  steps: Step[]
  working: boolean
  run: Run | null // the last known state, kept on screen while the agent continues
  error: string | null
}

const TOOL_LABELS: Record<string, string> = {
  get_hazards: 'Checked the weather hazards',
  find_affected_shipments: 'Searched the affected shipments',
  get_fleet_status: 'Checked the fleet',
  list_warehouses: 'Listed the warehouses',
  plan_reroute: 'Calculated new roads',
  draft_transfer_order: 'Prepared a transfer order',
  approve_transfer_order: 'Looked at the waiting transfer orders',
}

const EXAMPLES = [
  'Which deliveries are affected by the storm?',
  'Quelles livraisons sont touchées ?',
]

function ResultTable({ artifact, company }: { artifact: Artifact; company: World['company'] }) {
  const { headers, rows } = toTable(artifact, company)
  if (rows.length === 0) return <p className="text-gray-600">Nothing to list.</p>
  return (
    <div className="max-h-72 overflow-auto rounded border border-gray-200" tabIndex={0}>
      <table className="w-full text-left text-xs">
        <thead className="sticky top-0 bg-gray-100">
          <tr>
            {headers.map((header) => (
              <th key={header} scope="col" className="px-2 py-1.5 font-semibold">
                {header}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row[0]} className="border-t border-gray-200 align-top">
              {row.map((cell, i) => (
                <td key={headers[i]} className="px-2 py-1.5">
                  {cell}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

type Props = {
  user: User
  company: World['company']
  simTime: string | undefined
  onFocus: (focus: Focus | null) => void
  onRoutesChanged: () => Promise<void>
}

export function ChatPanel({ user, company, simTime, onFocus, onRoutesChanged }: Props) {
  const [turns, setTurns] = useState<Turn[]>([])
  const [draft, setDraft] = useState('')
  const [threadId, setThreadId] = useState<number | null>(null)
  const stopFollowing = useRef<() => void>(undefined)
  const end = useRef<HTMLDivElement>(null)

  const last = turns.at(-1)
  const waiting = last?.run?.status === 'awaiting_approval'
  const busy = last !== undefined && (last.working || waiting)

  useEffect(() => () => stopFollowing.current?.(), [])
  useEffect(() => {
    // Braces matter: new browsers return a Promise here, and React would call it as a cleanup.
    end.current?.scrollIntoView({ block: 'nearest' })
  }, [turns])

  /** Only one question runs at a time, so an update always belongs to the last turn. */
  function updateLast(change: (turn: Turn) => Turn) {
    setTurns((all) => all.map((turn, i) => (i === all.length - 1 ? change(turn) : turn)))
  }

  function showOnMap(run: Run) {
    const last = run.proposals.at(-1)
    if (last && (last.status === 'pending' || last.status === 'executed')) {
      onFocus(proposalFocus(last))
      return
    }
    const ids = run.views.filter((v) => v.type === 'map').flatMap((v) => v.artifacts)
    if (ids.length > 0) onFocus(toFocus(run.artifacts.filter((a) => ids.includes(a.id))))
  }

  async function send(question: string) {
    if (busy || question.trim() === '') return
    setDraft('')
    setTurns((all) => [...all, { question, steps: [], working: true, run: null, error: null }])
    const asked = await ask(question, threadId)
    if (!asked.ok) {
      updateLast((turn) => ({ ...turn, working: false, error: asked.error }))
      return
    }
    setThreadId(asked.thread_id)
    follow(asked.id)
  }

  /** The run waits for a decision, or it is finished. */
  async function show(run: Run) {
    updateLast((turn) => ({ ...turn, working: false, run }))
    if (run.proposals.length > 0) await onRoutesChanged() // before the map zooms to them
    showOnMap(run)
  }

  function follow(runId: number) {
    stopFollowing.current = followRun(
      runId,
      (step) => updateLast((turn) => ({ ...turn, working: true, steps: [...turn.steps, step] })),
      show,
      show,
    )
  }

  /** Show the decision at once. The agent's next steps come through the open stream. */
  function decided(proposalId: number, status: Proposal['status']) {
    if (!last?.run) return
    const { run } = last
    updateLast((turn) => ({
      ...turn,
      working: true,
      run: {
        ...run,
        status: 'running',
        proposals: run.proposals.map((p) => (p.id === proposalId ? { ...p, status } : p)),
      },
    }))
  }

  async function showWaiting(proposal: Proposal) {
    await onRoutesChanged()
    onFocus(proposalFocus(proposal))
  }

  function submit(event: FormEvent) {
    event.preventDefault()
    void send(draft)
  }

  function startOver() {
    stopFollowing.current?.()
    setTurns([])
    setThreadId(null)
    onFocus(null)
  }

  return (
    <section aria-label="Dispatch assistant" className="flex h-full flex-col">
      <div className="flex items-center justify-between border-b border-gray-200 px-4 py-2">
        <h2 className="font-semibold">Dispatch assistant</h2>
        {turns.length > 0 && (
          <button type="button" onClick={startOver} className="text-blue-700 hover:underline">
            New conversation
          </button>
        )}
      </div>

      <WaitingList
        user={user}
        units={company.display_units}
        simTime={simTime}
        hiddenRun={last?.run?.id}
        onShow={(proposal) => void showWaiting(proposal)}
        onDecided={() => void onRoutesChanged()}
      />

      <div className="flex-1 space-y-5 overflow-y-auto p-4" aria-live="polite">
        {turns.length === 0 && (
          <div className="space-y-2">
            <p className="text-gray-600">Ask about the fleet, the warehouses or the weather.</p>
            {EXAMPLES.map((example) => (
              <button
                key={example}
                type="button"
                onClick={() => void send(example)}
                className="block w-full rounded border border-gray-300 px-3 py-2 text-left hover:bg-gray-100"
              >
                {example}
              </button>
            ))}
          </div>
        )}
        {turns.map((turn, i) => (
          <TurnView
            key={i}
            turn={turn}
            user={user}
            company={company}
            simTime={simTime}
            onDecided={decided}
            onShowMap={() => turn.run && showOnMap(turn.run)}
          />
        ))}
        <div ref={end} />
      </div>

      <form onSubmit={submit} className="flex gap-2 border-t border-gray-200 p-3">
        <input
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
          maxLength={2000}
          aria-label="Your question"
          placeholder={waiting ? 'The plan waits for a decision' : 'Ask a question'}
          className="min-w-0 flex-1 rounded border border-gray-300 px-3 py-2"
        />
        <button
          type="submit"
          disabled={busy || draft.trim() === ''}
          className="rounded bg-gray-900 px-4 py-2 text-white disabled:bg-gray-300"
        >
          Ask
        </button>
      </form>
    </section>
  )
}

type TurnProps = {
  turn: Turn
  user: User
  company: World['company']
  simTime: string | undefined
  onDecided: (proposalId: number, status: Proposal['status']) => void
  onShowMap: () => void
}

function TurnView({ turn, user, company, simTime, onDecided, onShowMap }: TurnProps) {
  const { question, steps, run } = turn
  const error =
    turn.error ??
    (run && ['failed', 'cancelled'].includes(run.status)
      ? (run.error ?? `Run ${run.status}`)
      : null)
  return (
    <article className="space-y-2">
      <p className="ml-8 rounded-lg bg-gray-100 px-3 py-2 whitespace-pre-wrap">{question}</p>
      <ul className="space-y-0.5 text-xs text-gray-600">
        {steps
          .filter((step) => step.kind === 'tool')
          .map((step, i) => (
            <li key={i}>
              {TOOL_LABELS[step.tool_name ?? ''] ?? step.tool_name}
              {step.failed && ' (the model made a mistake and was told why)'}
            </li>
          ))}
      </ul>
      {run?.proposals.map((proposal) => (
        <ProposalCard
          key={proposal.id}
          proposal={proposal}
          user={user}
          units={company.display_units}
          simTime={simTime}
          onDecided={onDecided}
        />
      ))}
      {turn.working && <p className="text-gray-600">Working…</p>}
      {/* Plain text on purpose: model output is never treated as HTML (ADR 0025). */}
      {run?.answer && <p className="whitespace-pre-wrap">{run.answer}</p>}
      {error && <p className="rounded bg-red-50 px-3 py-2 break-words text-red-800">{error}</p>}
      {run?.views.map((view, i) => {
        if (view.type === 'map') {
          return (
            <button
              key={i}
              type="button"
              onClick={onShowMap}
              className="rounded border border-gray-300 px-3 py-1 hover:bg-gray-100"
            >
              Show on map
            </button>
          )
        }
        const artifact = run.artifacts.find((a) => a.id === view.artifacts[0])
        return artifact && <ResultTable key={i} artifact={artifact} company={company} />
      })}
    </article>
  )
}
