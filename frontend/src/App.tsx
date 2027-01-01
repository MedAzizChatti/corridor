import { useEffect, useRef, useState, useSyncExternalStore } from 'react'

import { fetchSession, logOut, type Session, type User } from './api/auth'
import { fetchHealth, type Health } from './api/health'
import { setSpeed, type SimSnapshot, type Speed, subscribeSim, type TruckPosition } from './api/sim'
import { fetchHazards, fetchWorld, type Hazards, type World } from './api/world'
import { ChatPanel } from './chat/ChatPanel'
import { RunInspector } from './inspector/RunInspector'
import { runInHash } from './inspector/trace'
import { LoginPage } from './LoginPage'
import { HAZARD_COLOR, STATUS_COLORS } from './map/colors'
import { FleetMap } from './map/FleetMap'
import type { Focus } from './map/focus'

const NO_TRUCKS: TruckPosition[] = []

/** Says nothing while all is well. */
function HealthBadge({ health }: { health: Health | null }) {
  if (health === null || health.status === 'ok') return null
  return (
    // detail says which part failed: "database unavailable" (503) or "backend unreachable".
    <span className="rounded-full bg-red-100 px-3 py-1 text-red-800">
      Error · {health.detail ?? 'unknown'}
    </span>
  )
}

const SPEEDS: { value: Speed; label: string }[] = [
  { value: 0, label: 'Pause' },
  { value: 1, label: '×1' },
  { value: 10, label: '×10' },
]

const STATUS_LABELS = { idle: 'Waiting', in_transit: 'On the road', arrived: 'Arrived' } as const
const STATUSES = ['idle', 'in_transit', 'arrived'] as const

function localTime(iso: string, timeZone: string): string {
  return new Intl.DateTimeFormat('en-US', {
    timeZone,
    dateStyle: 'medium',
    timeStyle: 'short',
  }).format(new Date(iso))
}

function clock(iso: string, timeZone: string): string {
  return new Intl.DateTimeFormat('en-US', { timeZone, hour: 'numeric', minute: '2-digit' }).format(
    new Date(iso),
  )
}

/** Decides which page to show: loading, login, or the dispatch page. */
export default function App() {
  const [session, setSession] = useState<Session | null | undefined>(undefined) // undefined = loading

  useEffect(() => {
    fetchSession().then(setSession)
  }, [])

  /** Back to the login page, but only when the backend really says that nobody is logged in. */
  async function checkSession() {
    const next = await fetchSession()
    if (next && !next.user) setSession(next)
  }

  if (session === undefined) return null
  if (session?.user) {
    return (
      <Dashboard
        key={session.user.username} // another person starts with an empty page
        user={session.user}
        onSessionEnd={() => void checkSession()}
      />
    )
  }
  if (session) return <LoginPage demo={session.demo_login} onLogin={setSession} />
  return <p className="p-8">The backend does not answer. Start it, then reload the page.</p>
}

/** The part of the address after "#". It keeps the Back button and links to one run working. */
function useHash(): string {
  return useSyncExternalStore(
    (changed) => {
      window.addEventListener('hashchange', changed)
      return () => window.removeEventListener('hashchange', changed)
    },
    () => window.location.hash,
  )
}

type Props = { user: User; onSessionEnd: () => void }

function Dashboard({ user, onSessionEnd }: Props) {
  const inspected = runInHash(useHash()) // undefined = the map page
  const [health, setHealth] = useState<Health | null>(null)
  const [world, setWorld] = useState<World | null | undefined>(undefined) // undefined = loading
  const [routes, setRoutes] = useState<World['routes'] | null>(null) // newer than world.routes
  const [sim, setSim] = useState<SimSnapshot | null>(null)
  const [connected, setConnected] = useState(true)
  const [hazards, setHazards] = useState<Hazards | null>(null)
  const [focus, setFocus] = useState<Focus | null>(null)

  useEffect(() => {
    fetchHealth().then(setHealth)
    fetchWorld().then(setWorld)
    return subscribeSim(setSim, setConnected)
  }, [])

  // Losing the stream can also mean that the login ended.
  const sessionEnd = useRef(onSessionEnd)
  useEffect(() => {
    sessionEnd.current = onSessionEnd
  })
  useEffect(() => {
    if (!connected) sessionEnd.current()
  }, [connected])

  // The stream only says which hazards exist; download the shapes when that list changes.
  const hazardCodes = sim?.hazards.join() ?? ''
  useEffect(() => {
    let stale = false
    fetchHazards().then((next) => {
      if (!stale) setHazards(next)
    })
    return () => {
      stale = true
    }
  }, [hazardCodes])

  // Only the roads: a new `world` would rebuild the whole map.
  async function reloadRoutes() {
    const next = await fetchWorld()
    if (next) setRoutes(next.routes)
  }

  return (
    <div className="flex h-screen flex-col bg-white text-sm text-gray-900">
      <header className="flex flex-wrap items-center gap-x-5 gap-y-2 border-b border-gray-200 px-4 py-2">
        <h1 className="text-lg font-semibold">Corridor</h1>
        {world && <span className="text-gray-600">{world.company.name}</span>}
        {world && sim && (
          <span className="tabular-nums">{localTime(sim.sim_time, world.company.timezone)}</span>
        )}
        {sim && (
          <div className="flex gap-1" role="group" aria-label="Simulation speed">
            {SPEEDS.map(({ value, label }) => (
              <button
                key={value}
                type="button"
                aria-pressed={sim.speed === value}
                onClick={() => setSpeed(value)}
                className="rounded border border-gray-300 px-3 py-1 hover:bg-gray-100 aria-pressed:border-gray-900 aria-pressed:bg-gray-900 aria-pressed:text-white"
              >
                {label}
              </button>
            ))}
          </div>
        )}
        {sim && (
          <ul className="flex gap-4">
            {STATUSES.map((status) => (
              <li key={status} className="flex items-center gap-1.5">
                <span
                  className="size-2.5 rounded-full"
                  style={{ backgroundColor: STATUS_COLORS[status] }}
                />
                {STATUS_LABELS[status]}{' '}
                <span className="tabular-nums">
                  {sim.trucks.filter((truck) => truck.status === status).length}
                </span>
              </li>
            ))}
          </ul>
        )}
        {world &&
          hazards?.features.map(({ properties: hazard }) => (
            <span key={hazard.code} className="font-medium" style={{ color: HAZARD_COLOR }}>
              {hazard.name} until {clock(hazard.ends_at, world.company.timezone)}
            </span>
          ))}
        <div className="ml-auto flex items-center gap-2">
          {!connected && <span className="text-red-700">Live data lost, reconnecting…</span>}
          <HealthBadge health={health} />
          <a
            href={inspected === undefined ? '#runs' : '#'}
            className="rounded border border-gray-300 px-3 py-1 transition-colors hover:bg-gray-100"
          >
            {inspected === undefined ? 'Run Inspector' : 'Back to the map'}
          </a>
          <span>{user.username}</span>
          <button
            type="button"
            onClick={() => void logOut().then(onSessionEnd)}
            className="cursor-pointer rounded border border-gray-300 px-3 py-1 transition-colors hover:bg-gray-100"
          >
            Log out
          </button>
        </div>
      </header>
      {world && inspected !== undefined && (
        <RunInspector runId={inspected} timeZone={world.company.timezone} />
      )}
      {/* Hidden, not removed: the map and the conversation must still be there afterwards. */}
      <main
        className={`min-h-0 flex-1 flex-col md:flex-row ${inspected === undefined ? 'flex' : 'hidden'}`}
      >
        {world && (
          <>
            <div className="min-h-0 min-w-0 flex-1">
              <FleetMap
                world={world}
                routes={routes ?? world.routes}
                trucks={sim?.trucks ?? NO_TRUCKS}
                hazards={hazards}
                focus={focus}
              />
            </div>
            <aside className="h-1/2 border-t border-gray-200 md:h-full md:w-[28rem] md:border-t-0 md:border-l">
              <ChatPanel
                user={user}
                company={world.company}
                simTime={sim?.sim_time}
                onFocus={setFocus}
                onRoutesChanged={reloadRoutes}
              />
            </aside>
          </>
        )}
        {world === null && (
          <p className="p-8">
            No world to show. Build one with{' '}
            <code>uv run python -m app.world scenarios/us_east.yaml</code>, set{' '}
            <code>SIM_COMPANY_SLUG</code>, then reload.
          </p>
        )}
      </main>
    </div>
  )
}
