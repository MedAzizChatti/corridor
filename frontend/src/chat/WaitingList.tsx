import { useCallback, useEffect, useState } from 'react'

import { fetchWaiting, type Proposal } from '../api/agent'
import type { User } from '../api/auth'
import type { World } from '../api/world'
import { ProposalCard } from './ProposalCard'

const REFRESH_MS = 5000

type Props = {
  user: User
  units: World['company']['display_units']
  simTime: string | undefined
  /** The run in the chat shows its own card: do not show it twice. */
  hiddenRun: number | undefined
  onShow: (proposal: Proposal) => void
  onDecided: () => void
}

/** Proposals made in other conversations: a manager sees all of them, a dispatcher their own. */
export function WaitingList({ user, units, simTime, hiddenRun, onShow, onDecided }: Props) {
  const [waiting, setWaiting] = useState<Proposal[]>([])

  const refresh = useCallback(async () => {
    const next = await fetchWaiting()
    if (next) setWaiting(next) // on a network error, keep what we have
  }, [])

  useEffect(() => {
    const first = setTimeout(refresh, 0)
    const timer = setInterval(refresh, REFRESH_MS)
    return () => {
      clearTimeout(first)
      clearInterval(timer)
    }
  }, [refresh])

  const shown = waiting.filter(
    (p) => p.run_id !== hiddenRun && (user.role === 'manager' || p.asked_by === user.username),
  )
  if (shown.length === 0) return null
  return (
    <section
      aria-label="Waiting for a decision"
      className="max-h-1/2 shrink-0 space-y-2 overflow-y-auto border-b border-gray-200 bg-gray-50 p-4"
    >
      <h3 className="font-semibold" role="status">
        Waiting for a decision ({shown.length})
      </h3>
      {shown.map((proposal) => (
        <ProposalCard
          key={proposal.id}
          proposal={proposal}
          user={user}
          units={units}
          simTime={simTime}
          onShow={() => onShow(proposal)}
          onDecided={() => {
            void refresh()
            onDecided()
          }}
        />
      ))}
    </section>
  )
}
