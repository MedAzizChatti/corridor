import { type FormEvent, useState } from 'react'

import { demoLogIn, logIn, type Role, type Session } from './api/auth'
import type { Posted } from './api/http'

const DEMO: { role: Role; label: string; can: string }[] = [
  { role: 'dispatcher', label: 'Enter as a dispatcher', can: 'Ask questions and prepare reroutes' },
  { role: 'manager', label: 'Enter as a manager', can: 'Also approve them' },
]

type Props = { demo: boolean; onLogin: (session: Session) => void }

export function LoginPage({ demo, onLogin }: Props) {
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [sending, setSending] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function enter(request: Promise<Posted<Session>>) {
    setSending(true)
    setError(null)
    const answer = await request
    setSending(false)
    if (answer.ok) onLogin(answer.body)
    else setError(answer.error)
  }

  function submit(event: FormEvent) {
    event.preventDefault()
    void enter(logIn(username, password))
  }

  return (
    <main className="flex min-h-dvh items-center justify-center bg-gray-50 p-4 text-base text-gray-900">
      <div className="w-full max-w-sm space-y-6 rounded-lg border border-gray-200 bg-white p-6">
        <div>
          <h1 className="text-2xl font-semibold">Corridor</h1>
          <p className="mt-1 text-gray-600">
            Ask an assistant about your trucks. Nothing moves until a manager approves.
          </p>
        </div>

        {demo && (
          <div className="space-y-2">
            {DEMO.map(({ role, label, can }) => (
              <button
                key={role}
                type="button"
                disabled={sending}
                onClick={() => void enter(demoLogIn(role))}
                className="block w-full cursor-pointer rounded border border-gray-300 px-4 py-3 text-left transition-colors hover:border-gray-900 hover:bg-gray-50 disabled:cursor-wait disabled:opacity-60"
              >
                <span className="block font-medium">{label}</span>
                <span className="block text-sm text-gray-600">{can}</span>
              </button>
            ))}
            <p className="text-sm text-gray-600">Demo: fictional company, no password needed.</p>
          </div>
        )}

        <form onSubmit={submit} className="space-y-3">
          {demo && <h2 className="font-medium">Or use your account</h2>}
          <label className="block space-y-1">
            <span className="text-sm">Username</span>
            <input
              value={username}
              onChange={(event) => setUsername(event.target.value)}
              autoComplete="username"
              required
              className="w-full rounded border border-gray-400 px-3 py-2"
            />
          </label>
          <label className="block space-y-1">
            <span className="text-sm">Password</span>
            <input
              type="password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              autoComplete="current-password"
              required
              aria-describedby={error ? 'login-error' : undefined}
              className="w-full rounded border border-gray-400 px-3 py-2"
            />
          </label>
          {error && (
            <p
              id="login-error"
              role="alert"
              className="rounded bg-red-50 px-3 py-2 text-sm text-red-800"
            >
              {error}
            </p>
          )}
          <button
            type="submit"
            disabled={sending}
            className="min-h-11 w-full cursor-pointer rounded bg-gray-900 px-4 py-2 font-medium text-white transition-colors hover:bg-gray-700 disabled:cursor-wait disabled:opacity-60"
          >
            {sending ? 'Logging in…' : 'Log in'}
          </button>
        </form>
      </div>
    </main>
  )
}
