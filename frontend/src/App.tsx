import { useEffect, useState } from 'react'

import { fetchHealth, type Health } from './api/health'

function HealthBadge({ health }: { health: Health | null }) {
  if (health === null) {
    return <span className="rounded-full bg-gray-200 px-3 py-1 text-gray-700">Checking…</span>
  }
  if (health.status === 'ok') {
    // postgis_version() returns e.g. "3.5 USE_GEOS=1 USE_PROJ=1"; keep the number only.
    const version = health.postgis_version?.split(' ')[0]
    return (
      <span className="rounded-full bg-green-100 px-3 py-1 text-green-800">
        DB ok · PostGIS {version}
      </span>
    )
  }
  return (
    // detail says which part failed: "database unavailable" (503) or "backend unreachable".
    <span className="rounded-full bg-red-100 px-3 py-1 text-red-800">
      Error · {health.detail ?? 'unknown'}
    </span>
  )
}

export default function App() {
  const [health, setHealth] = useState<Health | null>(null)

  useEffect(() => {
    fetchHealth().then(setHealth)
  }, [])

  return (
    <main className="flex min-h-screen flex-col items-center justify-center gap-4 bg-white">
      <h1 className="text-3xl font-semibold text-gray-900">Corridor</h1>
      <HealthBadge health={health} />
    </main>
  )
}
