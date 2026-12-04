/**
 * Typed API client.
 *
 * One place owns the base URL and error shaping, so every screen gets the same
 * "what actually went wrong" message instead of inventing its own handling.
 */

import { signIn, storedToken } from './platformAuth'

export const BASE = import.meta.env.VITE_API_URL ?? '/api/v1'

export class ApiError extends Error {
  status: number
  kind?: string
  /** Structured detail, when the API sent an object rather than a sentence. */
  data?: Record<string, any>
  constructor(message: string, status: number, kind?: string, data?: Record<string, any>) {
    super(message)
    this.status = status
    this.kind = kind
    this.data = data
  }
  /** The API itself is unreachable or still starting — worth retrying. */
  get isApiDown() {
    return this.status === 0 || this.kind === 'api_down'
  }
}

type Options = { method?: string; body?: unknown; form?: FormData; signal?: AbortSignal }

/** Paths under /api/auth are absolute; everything else is relative to BASE. */
const url = (path: string) => (path.startsWith('/api/') ? path : `${BASE}${path}`)

/** Dev mode only: act as another person (the API ignores it in platform mode). */
export const DEV_USER_KEY = 'crm_dev_user'
export function devUser(): string {
  try { return localStorage.getItem(DEV_USER_KEY) ?? '' } catch { return '' }
}

function headers(json: boolean): Record<string, string> {
  const h: Record<string, string> = {}
  // A FormData body must set its own multipart boundary header.
  if (json) h['Content-Type'] = 'application/json'
  const token = storedToken()
  if (token) h.Authorization = `Bearer ${token}`
  const actAs = devUser()
  if (actAs) h['X-Dev-User'] = actAs
  return h
}

/** fetch() with the session token. After a 401 it re-signs in once and retries. */
async function send(path: string, init: RequestInit & { json?: boolean }): Promise<Response> {
  const go = () => fetch(url(path), { ...init, headers: headers(init.json ?? false) })
  let res: Response
  try {
    res = await go()
    if (res.status === 401 && !path.startsWith('/api/auth/')) {
      // Expired or replaced token: pick up the platform's current one, once.
      if ((await signIn({ force: true })) === 'ready' && storedToken()) res = await go()
    }
  } catch (e) {
    if ((e as Error).name === 'AbortError') throw e
    throw new ApiError('Cannot reach the API. Is the backend running?', 0)
  }
  return res
}

async function request<T>(path: string, opts: Options = {}): Promise<T> {
  const res = await send(path, {
    method: opts.method ?? 'GET',
    signal: opts.signal,
    json: !opts.form,
    body: opts.form ?? (opts.body !== undefined ? JSON.stringify(opts.body) : undefined),
  })

  if (res.status === 204) return undefined as T

  const text = await res.text()
  let data: any = null
  try {
    data = text ? JSON.parse(text) : null
  } catch {
    /* non-JSON body: a proxy error page */
  }

  if (!res.ok) {
    // A gateway status with no JSON body came from the proxy, not the API:
    // the API process is down or still starting.
    const apiDown = res.status >= 500 && data == null
    const detail = data?.detail
    const message = apiDown
      ? 'The API is not responding — it may still be starting up.'
      : typeof detail === 'string'
        ? detail
        : Array.isArray(detail)
          ? detail.map((d: any) => `${(d.loc ?? []).slice(1).join('.') || 'input'}: ${d.msg}`).join('; ')
          : (detail?.message ?? `Request failed (${res.status})`)
    throw new ApiError(
      message, res.status, apiDown ? 'api_down' : undefined,
      detail && typeof detail === 'object' && !Array.isArray(detail) ? detail : undefined,
    )
  }
  return data as T
}

export const api = {
  get: <T,>(p: string, signal?: AbortSignal) => request<T>(p, { signal }),
  post: <T,>(p: string, body?: unknown) => request<T>(p, { method: 'POST', body }),
  patch: <T,>(p: string, body?: unknown) => request<T>(p, { method: 'PATCH', body }),
  del: <T,>(p: string) => request<T>(p, { method: 'DELETE' }),
  upload: <T,>(p: string, file: File) => {
    const form = new FormData()
    form.append('file', file)
    return request<T>(p, { method: 'POST', form })
  },
  /** Fetch a file with the session token and hand it to the browser to save.
   *  A plain link cannot carry the Authorization header. */
  download: async (p: string, fallbackName: string) => {
    const res = await send(p, { method: 'GET' })
    if (!res.ok) {
      const data = await res.json().catch(() => null)
      throw new ApiError(typeof data?.detail === 'string' ? data.detail : `Download failed (${res.status})`, res.status)
    }
    const name = /filename="([^"]+)"/.exec(res.headers.get('Content-Disposition') ?? '')?.[1] ?? fallbackName
    const href = URL.createObjectURL(await res.blob())
    const a = Object.assign(document.createElement('a'), { href, download: name })
    document.body.appendChild(a)
    a.click()
    a.remove()
    setTimeout(() => URL.revokeObjectURL(href), 1000)
  },
}

/* ------------------------------------------------------------------ types */
export type Role = 'admin' | 'user'

export interface User {
  id: number
  email: string | null
  full_name: string
  role: Role
  organization_id: number
}
export interface Organization { id: number; name: string; slug: string }
export interface SessionInfo {
  user: User
  organization: Organization
  auth_mode: 'platform' | 'dev'
  /** False when CRM_ADMIN_EMAILS is empty — nobody can assign or delete. */
  admin_configured: boolean
}

/** A person who can own leads (admin-only list). */
export interface Person {
  id: number
  full_name: string
  email: string | null
  role: Role
  is_active: boolean
  last_seen_at: string | null
}

export type LeadStatus = 'new' | 'qualified' | 'contacted' | 'converted' | 'disqualified' | 'lost'

export interface Lead {
  id: number
  external_ref: string | null
  name: string
  handle: string
  email: string
  phone: string
  company: string
  location: string
  platform: string
  source: string
  message: string
  interest: string
  status: LeadStatus
  score: number
  score_reason: string
  /** 'ai', 'person', or '' (the sender or an import). */
  score_source: '' | 'ai' | 'person'
  ai_scored_at: string | null
  qualified_by: string
  qualified_at: string | null
  disqualified_reason: string
  lost_reason: string
  converted_at: string | null
  owner_id: number | null
  owner_name: string
  created_by_id: number | null
  notes: string
  next_action: string
  next_action_due: string | null
  last_contacted_at: string | null
  value_estimate: number | null
  consent: Consent
  consent_note: string
  consent_at: string | null
  created_at: string
  updated_at: string
}

export type Consent = 'unknown' | 'granted' | 'withdrawn'

export interface Activity {
  id: number
  lead_id: number
  kind: string
  body: string
  actor_label: string
  meta: Record<string, any>
  occurred_at: string
}

export interface LeadDetail extends Lead { activities: Activity[] }
export interface LeadPage { items: Lead[]; total: number; limit: number; offset: number }

export interface Summary {
  total: number
  by_status: Record<string, number>
  by_platform: Record<string, number>
  by_source: Record<string, number>
  by_owner: Record<string, number>
  new: number
  qualified: number
  contacted: number
  converted: number
  disqualified: number
  lost: number
  /** null until something has been reviewed — "not yet", not 0%. */
  qualification_rate: number | null
  conversion_rate: number | null
  open_pipeline_value: number
  won_value: number
  average_score: number
  followups_overdue: number
  followups_today: number
  unassigned_open: number
}

export type Board = Record<LeadStatus, { total: number; value: number; items: Lead[] }>

export interface ImportResult {
  created: number
  skipped_duplicates: number
  errors: { row: number; error: string }[]
  error_count: number
  ignored_columns: string[]
  unknown_owners: string[]
  ai_scoring_queued?: number
}

/* ------------------------------------------------------------ admin types */
export interface Settings {
  organization_name: string
  promote_threshold: number
  promote_threshold_default: number
  promote_threshold_overridden: boolean
  admin_emails: string[]
  auth_mode: 'platform' | 'dev'
  legacy_intake_token_set: boolean
  intake_rate_per_minute: number
  audit_retention_days: number
  blocked_identifiers: number
  version: string
}

export interface IntakeKey {
  id: number
  name: string
  prefix: string
  state: 'active' | 'expiring' | 'expired' | 'revoked'
  created_at: string
  last_used_at: string | null
  use_count: number
  expires_at: string | null
  revoked_at: string | null
}
export interface IntakeKeyCreated extends IntakeKey { key: string }

export interface AuditEvent {
  id: number
  occurred_at: string
  actor_id: number | null
  actor_label: string
  action: string
  target_type: string
  target_id: number | null
  summary: string
  detail: Record<string, any>
  ip: string
  request_id: string
}
export interface AuditPage { items: AuditEvent[]; total: number; limit: number; offset: number }

export interface Check { ok: boolean; ms?: number; error?: string; skipped?: string; [k: string]: any }
export interface SystemInfo {
  status: 'ok' | 'degraded' | 'down'
  version: string
  auth_mode: string
  checks: Record<'database' | 'schema' | 'auth_service' | 'backups' | 'ai', Check>
  recent_errors: { at: string; logger: string; message: string; request_id: string; error?: string; where?: string }[]
}

export interface BackupFile { name: string; kind: 'scheduled' | 'pre-restore' | 'uploaded'; size: number; created_at: string }
export interface BackupResult { ok: boolean; finished_at: string; message: string; file: string; size?: number }
export type BackupStatus =
  | { available: false; reason: string }
  | {
      available: true
      service_alive: boolean
      heartbeat_at: string | null
      interval_hours: number
      keep: number
      last_backup: BackupResult | null
      overdue: boolean
      last_restore: BackupResult | null
      pending: { backup: boolean; restore: { file: string; requested_by: string; requested_at: string } | null }
      files: BackupFile[]
    }

/* --------------------------------------------------------------- AI types */
export type AIJobKind = 'score' | 'summary' | 'draft' | 'ask' | 'themes'
export type AIJobStatus = 'queued' | 'running' | 'done' | 'failed' | 'skipped'

export interface AIJob<O = Record<string, any>> {
  id: number
  kind: AIJobKind
  status: AIJobStatus
  trigger: string
  lead_id: number | null
  params: Record<string, any>
  requested_by_label: string
  created_at: string
  started_at: string | null
  finished_at: string | null
  attempts: number
  error: string
  model: string
  prompt_version: string
  input_hash: string
  output: O
  tokens_in: number
  tokens_out: number
  duration_ms: number
  review: '' | 'sent' | 'discarded'
  reviewed_by_label: string
  reviewed_at: string | null
}

export interface ScoreOutput { score: number; reason: string; signals: string[]; manipulation_attempt: boolean; applied?: boolean }
export interface SummaryOutput { summary: string; since_last_contact: string; next_step: string }
export interface DraftOutput { language: string; subject: string; body: string; channel: 'email' | 'whatsapp' }
export interface AskFilters {
  status?: LeadStatus; open?: boolean; platform?: string; source?: string; owner_id?: number; unassigned?: boolean
  min_score?: number; search?: string; due?: 'overdue' | 'today' | 'week'; sort?: string; order?: 'asc' | 'desc'
}
export interface AskOutput { understood: boolean; filters: AskFilters; explanation: string }
export interface Theme { group: 'lost' | 'disqualified' | 'won'; name: string; description: string; count: number; share: number; lead_ids: number[] }
export interface ThemesOutput { themes: Theme[]; summary: string; totals: Record<'lost' | 'disqualified' | 'won', number> }

export interface AIServer { ok: boolean; model: string; loaded?: boolean; error?: string; ms?: number }
export interface AIStatus {
  enabled: boolean
  auto_score: boolean
  model: string
  server: AIServer | null
  queue: number
  used_today: number
  daily_limit: number
  languages: string[]
  channels: string[]
}

export interface LeadAI {
  enabled: boolean
  score: AIJob<ScoreOutput> | null
  summary: AIJob<SummaryOutput> | null
  summary_stale: boolean
  drafts: AIJob<DraftOutput>[]
  pending: AIJob[]
  can_draft: boolean
}

export interface LeadBrief {
  id: number; name: string; email: string; phone: string; company: string; handle: string; platform: string
  status: LeadStatus; score: number; owner_name: string; created_at: string
}
export interface DuplicateCandidate { lead: LeadBrief; confidence: number; reasons: string[] }
export interface DuplicatePair { keep: LeadBrief; other: LeadBrief; confidence: number; reasons: string[] }

export interface AISettings {
  enabled: boolean
  enabled_globally: boolean
  auto_score: boolean
  daily_limit: number
  daily_limit_default: number
  daily_limit_overridden: boolean
  used_today: number
  queue: number
  paused: boolean
  model: string
  server_url: string
  reasoning: string
  server: AIServer | null
  last_7_days: Record<string, { done: number; failed: number; skipped: number; queued: number; running: number; avg_ms: number | null; tokens_in: number; tokens_out: number }>
  unscored_leads: number
}

export interface Calibration {
  decided: number
  passed: number
  disqualified: number
  won: number
  with_score_at_decision: number
  ai_scored: number
  auc: number | null
  current_threshold: number
  agreement_at_current: number | null
  bands: { band: string; from: number; to: number; decided: number; pass_rate: number | null; win_rate: number | null }[]
  months: { month: string; decided: number; auc: number | null; pass_rate: number }[]
  suggestion: { threshold: number; j: number; keeps_passed: number; lets_in_failed: number } | null
  needed_each_side: number
}
