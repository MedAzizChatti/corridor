export type Posted<T> = { ok: true; body: T } | { ok: false; status: number; error: string }

/** Every change goes through here: the server refuses a POST without the extra header. */
export async function post<T>(path: string, body?: unknown, refused?: string): Promise<Posted<T>> {
  try {
    const res = await fetch(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Corridor-CSRF': '1' },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
    const answer = res.status === 204 ? null : await res.json()
    if (res.ok) return { ok: true, body: answer as T }
    // FastAPI sends a string for our own errors and a list for invalid input.
    const error =
      typeof answer?.detail === 'string' ? answer.detail : (refused ?? 'The request was refused.')
    return { ok: false, status: res.status, error }
  } catch {
    return { ok: false, status: 0, error: 'The backend does not answer.' }
  }
}
