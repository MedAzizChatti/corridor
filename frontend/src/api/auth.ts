import { post } from './http'

export type Role = 'dispatcher' | 'manager'
export type User = { username: string; role: Role }
export type Session = { user: User | null; demo_login: boolean }

/** Never throws: null means the backend does not answer. */
export async function fetchSession(): Promise<Session | null> {
  try {
    const res = await fetch('/api/auth/session')
    return res.ok ? ((await res.json()) as Session) : null
  } catch {
    return null
  }
}

export const logIn = (username: string, password: string) =>
  post<Session>('/api/auth/login', { username, password })
export const demoLogIn = (role: Role) => post<Session>('/api/auth/demo', { role })
export const logOut = () => post<null>('/api/auth/logout')
