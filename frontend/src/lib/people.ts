import { useAuth } from './auth'
import type { Person } from './api'
import { useApi } from './useApi'

/**
 * People a lead can be assigned to: everyone who has signed in at least once.
 * Admin only — a user cannot assign, so never asks.
 */
export function usePeople() {
  const { isAdmin } = useAuth()
  const { data } = useApi<Person[]>(isAdmin ? '/users' : null)
  return (data ?? []).filter((p) => p.is_active)
}
