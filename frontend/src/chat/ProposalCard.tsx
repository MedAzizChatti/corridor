import { useState } from 'react'

import { type Artifact, decide, type Proposal } from '../api/agent'
import type { World } from '../api/world'
import { minutesLeft, planOf } from './proposal'
import { distance } from './table'

const RESULT: Record<Exclude<Proposal['status'], 'pending'>, { label: string; style: string }> = {
  executed: { label: 'Approved', style: 'bg-green-100 text-green-900' },
  rejected: { label: 'Rejected', style: 'bg-gray-200 text-gray-800' },
  stale: { label: 'Out of date', style: 'bg-amber-100 text-amber-900' },
  expired: { label: 'Expired', style: 'bg-amber-100 text-amber-900' },
}

const BUTTON = 'min-h-11 rounded px-4 py-2 font-medium disabled:cursor-wait disabled:opacity-60'

type Props = {
  proposal: Proposal
  artifacts: Artifact[]
  units: World['company']['display_units']
  simTime: string | undefined
  onDecided: (proposalId: number, status: Proposal['status']) => void
}

/** The card is the confirmation step: it says what will happen, then asks. */
export function ProposalCard({ proposal, artifacts, units, simTime, onDecided }: Props) {
  const [sending, setSending] = useState<'approve' | 'reject' | null>(null)
  const [rejecting, setRejecting] = useState(false)
  const [reason, setReason] = useState('')
  const [error, setError] = useState<string | null>(null)

  const { lines, destination, pallets, status } = proposal
  const trucks = `${lines.length} ${lines.length === 1 ? 'truck' : 'trucks'}`

  async function send(action: 'approve' | 'reject') {
    setSending(action)
    setError(null)
    const answer = await decide(proposal.id, action, reason)
    setSending(null)
    if (answer.ok) onDecided(proposal.id, answer.status)
    else setError(answer.error)
  }

  return (
    <section
      aria-label={`Transfer order to ${destination}`}
      className="space-y-3 rounded-lg border border-gray-300 p-3"
    >
      <header className="flex items-start justify-between gap-3">
        <div>
          <h3 className="font-semibold">
            Send {trucks} to {destination}
          </h3>
          <p className="text-gray-600">{pallets} pallets to unload there</p>
        </div>
        {status !== 'pending' && (
          <span
            role="status"
            className={`shrink-0 rounded px-2 py-1 text-xs font-medium ${RESULT[status].style}`}
          >
            {RESULT[status].label}
          </span>
        )}
      </header>

      <ul className="max-h-48 divide-y divide-gray-200 overflow-y-auto text-xs" tabIndex={0}>
        {lines.map((line) => {
          const plan = planOf(line, artifacts)
          return (
            <li key={line.shipment} className="space-y-0.5 py-1.5">
              <div className="flex justify-between gap-3">
                <span>
                  {line.shipment} · {line.truck}
                </span>
                <span className="text-gray-600">
                  {line.old_destination} → {destination}
                </span>
                <span className="tabular-nums">{line.pallets} pallets</span>
              </div>
              {plan && (
                <p
                  className={`tabular-nums ${plan.storm_km_new > plan.storm_km_old ? 'font-medium text-amber-900' : 'text-gray-600'}`}
                >
                  Road in the storm: {distance(plan.storm_km_old, units)} →{' '}
                  {distance(plan.storm_km_new, units)}
                  {plan.storm_km_new > plan.storm_km_old && ' (more than now)'}
                </p>
              )}
            </li>
          )
        })}
      </ul>

      {proposal.transfer_order && (
        <p>
          {proposal.transfer_order}, approved by {proposal.decided_by}.
        </p>
      )}
      {proposal.reason && <p className="text-gray-700">Reason: {proposal.reason}</p>}

      {status === 'pending' && (
        <>
          <Deadline proposal={proposal} simTime={simTime} />
          {rejecting && (
            <label className="block space-y-1">
              <span>Why? The assistant will read this. (optional)</span>
              <input
                value={reason}
                onChange={(event) => setReason(event.target.value)}
                maxLength={500}
                className="w-full rounded border border-gray-300 px-3 py-2"
                autoFocus
              />
            </label>
          )}
          <div className="flex flex-wrap gap-2">
            {rejecting ? (
              <>
                <button
                  type="button"
                  disabled={sending !== null}
                  onClick={() => void send('reject')}
                  className={`${BUTTON} bg-gray-900 text-white hover:bg-gray-700`}
                >
                  {sending === 'reject' ? 'Rejecting…' : 'Reject the plan'}
                </button>
                <button
                  type="button"
                  disabled={sending !== null}
                  onClick={() => setRejecting(false)}
                  className={`${BUTTON} border border-gray-300 hover:bg-gray-100`}
                >
                  Back
                </button>
              </>
            ) : (
              <>
                <button
                  type="button"
                  disabled={sending !== null}
                  onClick={() => void send('approve')}
                  className={`${BUTTON} bg-green-700 text-white hover:bg-green-800`}
                >
                  {sending === 'approve' ? 'Approving…' : `Approve and turn ${trucks}`}
                </button>
                <button
                  type="button"
                  disabled={sending !== null}
                  onClick={() => setRejecting(true)}
                  className={`${BUTTON} border border-gray-300 hover:bg-gray-100`}
                >
                  Reject
                </button>
              </>
            )}
          </div>
        </>
      )}
      {error && (
        <p role="alert" className="rounded bg-red-50 px-3 py-2 text-red-800">
          {error}
        </p>
      )}
    </section>
  )
}

function Deadline({ proposal, simTime }: { proposal: Proposal; simTime: string | undefined }) {
  const left = simTime === undefined ? null : minutesLeft(proposal.exit_by, simTime)
  if (left === null) return null
  return left > 0 ? (
    <p>
      The trucks reach their exit in <strong className="tabular-nums">{left} min</strong> of
      simulated time.
    </p>
  ) : (
    <p className="font-medium text-amber-900">
      The trucks have reached their exit. If you approve, the assistant will probably have to plan
      again.
    </p>
  )
}
