import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { api, ApiError, type Organization, type SessionInfo, type User } from './api'

/**
 * There is no login: the backend acts as the user configured in `.env`.
 * This just loads who that is, for display.
 *
 * While the API is down or still starting (nginx answers 502/503/504, or the
 * network fails) it keeps retrying on its own, so a restart of the backend
 * never strands the UI on an error screen.
 */
interface AuthState {
  user: User | null
  org: Organization | null
  loading: boolean
  error: string
  /** True while waiting for the API to come up. */
  starting: boolean
  /** Seconds spent waiting so far. */
  waited: number
  retry: () => void
}

const Ctx = createContext<AuthState | null>(null)
const RETRY_MS = [2000, 3000, 5000, 8000, 10000]

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null)
  const [org, setOrg] = useState<Organization | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [starting, setStarting] = useState(false)
  const [waited, setWaited] = useState(0)
  const attempt = useRef(0)
  const startedAt = useRef<number | null>(null)
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null)

  const load = useCallback(() => {
    if (timer.current) { clearTimeout(timer.current); timer.current = null }
    api
      .get<SessionInfo>('/auth/me')
      .then((s) => {
        setUser(s.user)
        setOrg(s.organization)
        setError('')
        setStarting(false)
        setLoading(false)
        attempt.current = 0
        startedAt.current = null
      })
      .catch((e) => {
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
        setError((e as Error).message)
        setLoading(false)
      })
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

  const value = useMemo(
    () => ({ user, org, loading, error, starting, waited, retry }),
    [user, org, loading, error, starting, waited, retry],
  )
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>
}

export function useAuth() {
  const ctx = useContext(Ctx)
  if (!ctx) throw new Error('useAuth must be used inside AuthProvider')
  return ctx
}
