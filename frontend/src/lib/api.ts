/**
 * Typed API client.
 *
 * One place owns the base URL and error shaping, so every screen gets the same
 * "what actually went wrong" message instead of inventing its own handling.
 */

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

async function request<T>(path: string, opts: Options = {}): Promise<T> {
  let res: Response
  try {
    res = await fetch(`${BASE}${path}`, {
      method: opts.method ?? 'GET',
      signal: opts.signal,
      // A FormData body must set its own multipart boundary header.
      headers: opts.form ? undefined : { 'Content-Type': 'application/json' },
      body: opts.form ?? (opts.body !== undefined ? JSON.stringify(opts.body) : undefined),
    })
  } catch (e) {
    if ((e as Error).name === 'AbortError') throw e
    throw new ApiError('Cannot reach the API. Is the backend running?', 0)
  }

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
}

/* ------------------------------------------------------------------ types */
export interface User {
  id: number
  email: string
  full_name: string
  role: string
  organization_id: number
}
export interface Organization { id: number; name: string; slug: string }
export interface SessionInfo { user: User; organization: Organization }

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
  qualified_by: string
  qualified_at: string | null
  disqualified_reason: string
  lost_reason: string
  converted_at: string | null
  owner: string
  notes: string
  next_action: string
  next_action_due: string | null
  last_contacted_at: string | null
  value_estimate: number | null
  created_at: string
  updated_at: string
}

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
}
