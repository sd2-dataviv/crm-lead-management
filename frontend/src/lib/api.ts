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

export interface Task {
  id: number
  lead_id: number
  title: string
  due: string | null
  assignee_id: number | null
  assignee_name: string
  done_at: string | null
  done_by_label: string
  created_by_label: string
  created_at: string
}
export interface TaskWithLead extends Task {
  lead: { id: number; name: string; company: string; status: LeadStatus; score: number; owner_name: string }
}
export interface TaskPage {
  items: TaskWithLead[]
  /** overdue, today, week (overdue included), none (no date), all */
  counts: Record<string, number>
  total: number
}

export interface LeadDetail extends Lead { activities: Activity[]; tasks: Task[] }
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
  auto_assigned?: number
}

export type BulkAction = 'assign' | 'auto_assign' | 'status' | 'task' | 'delete'
export interface BulkResult {
  action: BulkAction
  selected: number
  changed: number
  unchanged: number
  not_found: number
  by_person?: Record<string, number>
}

/* ----------------------------------------------------------- assignment */
export interface PoolPerson {
  id: number
  name: string
  email: string | null
  is_active: boolean
  in_pool: boolean
  open_leads: number
  last_assigned_at: string | null
}
export interface Assignment { auto_assign: boolean; people: PoolPerson[]; unassigned_open: number }

/* --------------------------------------------------------------- reports */
export interface TrendRow {
  start: string; label: string; created: number; qualified: number; converted: number; lost: number
  disqualified: number; won_value: number; win_rate: number | null
}
export interface PerformanceRow {
  key: string; leads: number; open: number; converted: number; lost: number; conversion_rate: number | null
  won_value: number; average_deal: number | null; median_days_to_convert: number | null; open_value: number
}
export interface StageTime {
  stage: LeadStatus; moved_on: number; median_days: number | null; p75_days: number | null
  average_days: number | null; now_in_stage: number; now_median_days: number | null
  stuck_after_days: number; stuck_basis: 'history' | 'default'; stuck: number
}
export interface StuckLead { id: number; name: string; stage: LeadStatus; days: number; usual_days: number; owner_name: string }
export interface ForecastStage {
  stage: LeadStatus; leads: number; value: number; without_value: number; probability: number | null
  probability_basis: 'stage' | 'overall' | 'none'; closed_examples: number; weighted_value: number | null
}
export interface PersonRow {
  owner_id: number | null; name: string; open: number; new: number; converted: number; lost: number
  won_value: number; win_rate: number | null; overdue_tasks: number; not_contacted: number
  median_hours_to_first_contact: number | null
}
export interface Report {
  range: { since: string; until: string; days: number; period: 'week' | 'month' }
  scope: 'organisation' | 'yours'
  leads_in_scope: number
  trends: TrendRow[]
  by_source: PerformanceRow[]
  by_platform: PerformanceRow[]
  time_in_stage: { stages: StageTime[]; stuck_leads: StuckLead[]; stuck_total: number }
  forecast: {
    stages: ForecastStage[]; open_value: number; weighted_value: number; leads_without_value: number
    closed_history: number; overall_win_rate: number | null
  }
  people: PersonRow[]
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

/* ----------------------------------------------------------- lead finder */
export interface FinderOptions {
  enabled: boolean
  fetch_websites: boolean
  web_search: boolean
  max_results: number
  attribution: string
  categories: { key: string; label: string }[]
}
export interface RunCounts {
  area?: string; found?: number; new?: number; known?: number; in_crm?: number; blocked?: number
  lookups_total?: number; lookups_done?: number; websites_found?: number; web_search_error?: string
  websites_total?: number; websites_done?: number; fit_queued?: number
}
export interface ProspectSearch {
  id: number
  name: string
  category: string
  category_label: string
  tags: string[]
  area: string
  keywords: string
  fit_profile: string
  max_results: number
  created_by_label: string
  created_at: string
  run_status: 'idle' | 'running' | 'done' | 'failed'
  run_started_at: string | null
  run_finished_at: string | null
  run_by_label: string
  run_error: string
  run_counts: RunCounts
  waiting: number
}
export type ProspectStatus = 'new' | 'accepted' | 'dismissed' | 'in_crm' | 'blocked'
export interface Prospect {
  id: number
  search_id: number | null
  source_url: string
  name: string
  category: string
  address: string
  city: string
  website: string
  email: string
  phone: string
  website_status: '' | 'ok' | 'none' | 'robots' | 'unreachable' | 'refused'
  /** Where the website came from; '' when there is none. */
  website_source: '' | 'openstreetmap' | 'web search'
  web_searched: boolean
  about: string
  fit_score: number | null
  fit_reason: string
  industry: string
  status: ProspectStatus
  lead_id: number | null
  decided_by_label: string
  decided_at: string | null
  dismiss_reason: string
  created_at: string
}
export interface ProspectPage {
  items: Prospect[]; total: number; limit: number; offset: number
  counts: Record<ProspectStatus, number>
  rating_pending: number
}
export interface AcceptResult {
  accepted: number; already_in_crm: number; blocked: number; skipped: number; lead_ids: number[]; auto_assigned?: number
}

