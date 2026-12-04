import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { api, ApiError, type Organization, type SessionInfo, type User } from './api'
import { passwordLogin, signIn, signOut } from './platformAuth'

/**
 * Who is signed in, and what they may do.
 *
 * On load: take the WorkflowHub identity (if any), exchange it with the
 * backend, then ask /auth/me. No identity → the sign-in form. In dev mode the
 * backend answers /auth/me without one.
 *
 * While the API is down or still starting (nginx answers 502/503/504, or the
 * network fails) it keeps retrying on its own, so a restart of the backend
 * never strands the UI on an error screen.
 */
interface AuthState {
  user: User | null
  org: Organization | null
  session: SessionInfo | null
  isAdmin: boolean
  loading: boolean
  /** No usable identity: show the sign-in form. */
  needsLogin: boolean
  error: string
  /** True while waiting for the API to come up. */
  starting: boolean
  /** Seconds spent waiting so far. */
  waited: number
  retry: () => void
  login: (email: string, password: string) => Promise<void>
  logout: () => void
}

const Ctx = createContext<AuthState | null>(null)
const RETRY_MS = [2000, 3000, 5000, 8000, 10000]

export function AuthProvider({ children }: { children: ReactNode }) {
  const [session, setSession] = useState<SessionInfo | null>(null)
  const [loading, setLoading] = useState(true)
  const [needsLogin, setNeedsLogin] = useState(false)
  const [error, setError] = useState('')
  const [starting, setStarting] = useState(false)
  const [waited, setWaited] = useState(0)
  const attempt = useRef(0)
  const startedAt = useRef<number | null>(null)
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null)

  const load = useCallback(async () => {
    if (timer.current) { clearTimeout(timer.current); timer.current = null }
    try {
      if ((await signIn()) === 'needs-login') {
        setSession(null)
        setNeedsLogin(true)
        setStarting(false)
        setLoading(false)
        return
      }
      const s = await api.get<SessionInfo>('/api/auth/me')
      setSession(s)
      setNeedsLogin(false)
      setError('')
      setStarting(false)
      setLoading(false)
      attempt.current = 0
      startedAt.current = null
    } catch (e) {
      if (e instanceof ApiError && e.isApiDown) {
        startedAt.current ??= Date.now()
        setStarting(true)
        setLoading(false)
        const delay = RETRY_MS[Math.min(attempt.current, RETRY_MS.length - 1)]
        attempt.current += 1
        timer.current = setTimeout(load, delay)
        return
      }
      setStarting(false)
      setLoading(false)
      if (e instanceof ApiError && e.status === 401) {
        setSession(null)
        setNeedsLogin(true)
        return
      }
      setError((e as Error).message)
    }
  }, [])

  useEffect(() => {
    load()
    return () => { if (timer.current) clearTimeout(timer.current) }
  }, [load])

  // Tick the "waiting for" counter while starting.
  useEffect(() => {
    if (!starting) { setWaited(0); return }
    const t = setInterval(() => {
      if (startedAt.current) setWaited(Math.round((Date.now() - startedAt.current) / 1000))
    }, 1000)
    return () => clearInterval(t)
  }, [starting])

  const retry = useCallback(() => {
    attempt.current = 0
    setError('')
    setLoading(true)
    load()
  }, [load])

  const login = useCallback(async (email: string, password: string) => {
    await passwordLogin(email, password)
    setLoading(true)
    await load()
  }, [load])

  const value = useMemo<AuthState>(
    () => ({
      user: session?.user ?? null,
      org: session?.organization ?? null,
      session,
      isAdmin: session?.user.role === 'admin',
      loading, needsLogin, error, starting, waited, retry, login,
      logout: () => { void signOut() },
    }),
    [session, loading, needsLogin, error, starting, waited, retry, login],
  )
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>
}

export function useAuth() {
  const ctx = useContext(Ctx)
  if (!ctx) throw new Error('useAuth must be used inside AuthProvider')
  return ctx
}
