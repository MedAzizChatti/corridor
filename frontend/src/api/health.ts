export type Health = {
  status: 'ok' | 'error'
  postgis_version?: string
  detail?: string
}

/** Never throws: any failure becomes `{status: "error"}` so the UI can always render. */
export async function fetchHealth(): Promise<Health> {
  try {
    const res = await fetch('/api/health')
    // 200 and 503 both carry our JSON body; anything else (e.g. a proxy 502) does not.
    if (res.ok || res.status === 503) {
      return (await res.json()) as Health
    }
    return { status: 'error', detail: `backend unreachable (HTTP ${res.status})` }
  } catch {
    return { status: 'error', detail: 'backend unreachable' }
  }
}
