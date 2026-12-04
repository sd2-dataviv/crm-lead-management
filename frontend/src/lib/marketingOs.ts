/** Leads from the ai-marketing-os app (admins only). The server does the work;
 *  this file holds the types, the wording of a result, and the quiet sync an
 *  admin's app makes on opening when the last one is older than the interval. */

import { useEffect, useRef } from 'react'
import { api } from './api'
import { useAuth } from './auth'
import { useToast } from '../components/ui'

export interface MarketingOsSyncResult {
  found: number
  created: number
  already_imported: number
  linked: number
  suppressed: number
  skipped_invalid: number
  unmatched_owners: string[]
  capped: boolean
  auto_assigned: number
  ai_scoring_queued: number
}
export type MarketingOsSyncReply =
  | MarketingOsSyncResult
  | { skipped: 'running' | 'recent' | 'not_connected' }
  | { error: string }

export interface MarketingOsStatus {
  connected: boolean
  auto_sync_minutes: number
  due: boolean
  last: null | {
    at: string
    by: string
    summary: string
    detail: (Partial<MarketingOsSyncResult> & { error?: string; auto?: boolean }) | null
  }
}

/** Pages that show leads listen for this and reload. */
export const LEADS_CHANGED = 'crm:leads-changed'

const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`

/** One line saying what a sync did. */
export function describeSync(r: Partial<MarketingOsSyncResult>): string {
  const parts = [`${plural(r.created ?? 0, 'new lead')} from ${plural(r.found ?? 0, 'checked', 'checked')}`]
  if (r.linked) parts.push(`${r.linked} already here (linked)`)
  if (r.suppressed) parts.push(`${r.suppressed} on the block list (skipped)`)
  if (r.skipped_invalid) parts.push(`${r.skipped_invalid} without a name, handle or email (skipped)`)
  if (r.auto_assigned) parts.push(`${r.auto_assigned} assigned`)
  if (r.capped) parts.push('some were cut off: ai-marketing-os sent its 500-lead limit for one stage')
  return parts.join(' · ')
}

export function syncMarketingOs(auto = false) {
  return api.post<MarketingOsSyncReply>(`/marketing-os/sync${auto ? '?auto=true' : ''}`)
}

/** "Sync now": run it, say what happened, and refresh any page showing leads. */
export async function syncNowWithToast(push: (tone: 'success' | 'error' | 'info', message: string) => void) {
  try {
    const r = await syncMarketingOs()
    if ('skipped' in r) push('info', 'A sync is already running. Try again in a moment.')
    else if ('error' in r) push('error', r.error)
    else {
      push('success', `ai-marketing-os: ${describeSync(r)}.`)
      if (r.created || r.linked) window.dispatchEvent(new Event(LEADS_CHANGED))
    }
  } catch (e) {
    push('error', (e as Error).message)
  }
}

/** Once per app load, for admins: sync if due, and say so only if something arrived. */
export function useMarketingOsAutoSync() {
  const { isAdmin } = useAuth()
  const toast = useToast()
  const done = useRef(false)
  useEffect(() => {
    if (!isAdmin || done.current) return
    done.current = true
    syncMarketingOs(true)
      .then((r) => {
        if ('created' in r && r.created > 0) {
          toast.push('success', `ai-marketing-os: ${describeSync(r)}.`)
          window.dispatchEvent(new Event(LEADS_CHANGED))
        }
      })
      .catch(() => { /* quiet: Settings shows the last result, failures included */ })
  }, [isAdmin, toast])
}

/** Run `reload` when leads arrive from elsewhere, so the page shows them without a manual refresh. */
export function useOnLeadsChanged(reload: () => void) {
  const latest = useRef(reload)
  latest.current = reload
  useEffect(() => {
    const on = () => latest.current()
    window.addEventListener(LEADS_CHANGED, on)
    return () => window.removeEventListener(LEADS_CHANGED, on)
  }, [])
}
