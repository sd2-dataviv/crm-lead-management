import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from './api'

/** GET with loading/error/refetch. Aborts in-flight requests on unmount. */
export function useApi<T>(path: string | null, deps: unknown[] = []) {
  const [data, setData] = useState<T | null>(null)
  const [loading, setLoading] = useState(!!path)
  const [error, setError] = useState<unknown>(null)
  const ctrl = useRef<AbortController | null>(null)

  const load = useCallback(async () => {
    if (!path) {
      setLoading(false)
      return
    }
    ctrl.current?.abort()
    const controller = new AbortController()
    ctrl.current = controller

    setLoading(true)
    setError(null)
    try {
      setData(await api.get<T>(path, controller.signal))
    } catch (e) {
      if ((e as Error).name !== 'AbortError') setError(e)
    } finally {
      if (!controller.signal.aborted) setLoading(false)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path])

  useEffect(() => {
    load()
    return () => ctrl.current?.abort()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path, ...deps])

  return { data, loading, error, refetch: load, setData }
}

/** Wraps a mutating call with a pending flag, so buttons can show progress. */
export function useAction() {
  const [pending, setPending] = useState<string | null>(null)

  const run = useCallback(
    async <T,>(key: string, fn: () => Promise<T>): Promise<T | undefined> => {
      setPending(key)
      try {
        return await fn()
      } finally {
        setPending(null)
      }
    },
    [],
  )

  return { pending, run, isPending: (key: string) => pending === key, busy: pending !== null }
}
