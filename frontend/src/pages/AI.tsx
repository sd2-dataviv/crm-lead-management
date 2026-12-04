import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { CheckCircle2, GitMerge, Gauge, Layers, ListChecks, Sparkles, XCircle } from 'lucide-react'
import {
  api, type AIJob, type AISettings, type Calibration, type DuplicatePair, type ThemesOutput,
} from '../lib/api'
import { useApi } from '../lib/useApi'
import { forgetAIStatus, jobProblem, waitForJob } from '../lib/ai'
import { dateTime, relativeTime } from '../lib/format'
import { EmptyState, ErrorState, InlineNotice, LoadingBlock, PageHeader, Spinner, useToast } from '../components/ui'

const KIND_LABELS: Record<string, string> = {
  score: 'Score', summary: 'Summary', draft: 'Draft', ask: 'Question', themes: 'Themes',
}
const STATUS_CLS: Record<string, string> = {
  done: 'bg-emerald-500/15 text-emerald-700 dark:text-emerald-300',
  failed: 'bg-red-100 text-red-800',
  skipped: 'bg-ink-100 text-ink-500',
  queued: 'bg-amber-500/15 text-amber-700 dark:text-amber-300',
  running: 'bg-brand-500/15 text-brand-700 dark:text-brand-300',
}

export default function AIPage() {
  const settings = useApi<AISettings>('/ai/settings')
  return (
    <div className="space-y-6">
      <PageHeader
        title="AI assistant"
        subtitle="Scores, summaries, drafts and search, on the company's own AI server. It suggests; people decide and send."
      />
      {settings.loading && !settings.data && <LoadingBlock rows={3} />}
      {settings.error ? <ErrorState error={settings.error} onRetry={settings.refetch} /> : null}
      {settings.data && <Status data={settings.data} onSaved={settings.setData} onRefresh={settings.refetch} />}
      <CalibrationCard />
      <Themes />
      <Duplicates />
      <RecentJobs />
    </div>
  )
}

/* ------------------------------------------------------------------ status */
function Status({ data, onSaved, onRefresh }: { data: AISettings; onSaved: (s: AISettings) => void; onRefresh: () => void }) {
  const toast = useToast()
  const [limit, setLimit] = useState(String(data.daily_limit))
  const [busy, setBusy] = useState<string | null>(null)
  useEffect(() => setLimit(String(data.daily_limit)), [data.daily_limit])

  async function patch(key: string, body: Record<string, unknown>, done: string) {
    setBusy(key)
    try {
      onSaved(await api.patch<AISettings>('/ai/settings', body))
      forgetAIStatus()
      toast.push('success', done)
    } catch (e) {
      toast.push('error', (e as Error).message)
    } finally {
      setBusy(null)
    }
  }
  async function backlog() {
    setBusy('backlog')
    try {
      const r = await api.post<{ queued: number; left: number }>('/ai/backlog')
      toast.push('success', `Queued ${r.queued} lead(s) for scoring${r.left ? `; ${r.left} left for tomorrow (daily limit)` : ''}.`)
      onRefresh()
    } catch (e) {
      toast.push('error', (e as Error).message)
    } finally {
      setBusy(null)
    }
  }

  const server = data.server
  const n = Number(limit)
  const limitValid = limit !== '' && Number.isInteger(n) && n >= 0 && n <= 100000
  return (
    <section className="card space-y-4 p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="t-title flex items-center gap-2"><Sparkles className="h-4 w-4 text-brand-500" /> Status</h2>
          <p className="t-muted text-sm">Model <code>{data.model}</code> at <code>{data.server_url}</code>, reasoning effort {data.reasoning}.</p>
        </div>
        {server && (
          server.ok
            ? <span className="chip bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"><CheckCircle2 className="h-3 w-3" /> Server reachable{server.loaded ? ' · model loaded' : ' · model not loaded yet'}</span>
            : <span className="chip bg-red-100 text-red-800"><XCircle className="h-3 w-3" /> {server.error ?? 'Server unreachable'}</span>
        )}
      </div>
      {!data.enabled_globally && (
        <InlineNotice tone="warn">AI is switched off for this deployment (<code>AI_ENABLED=false</code>). Nothing below runs until it is switched on.</InlineNotice>
      )}
      {data.paused && <InlineNotice tone="warn">The AI server did not answer, so the queue is paused for a few minutes and will retry on its own.</InlineNotice>}

      <div className="grid gap-3 sm:grid-cols-4">
        <Metric label="Jobs today" value={`${data.used_today} / ${data.daily_limit}`} />
        <Metric label="Waiting in queue" value={String(data.queue)} />
        <Metric label="Leads not yet scored by AI" value={String(data.unscored_leads)} />
        <Metric label="Scores, last 7 days" value={String(data.last_7_days.score?.done ?? 0)}
          hint={data.last_7_days.score?.avg_ms ? `${(data.last_7_days.score.avg_ms / 1000).toFixed(1)} s each` : undefined} />
      </div>

      <div className="flex flex-wrap items-end gap-x-6 gap-y-3">
        <Toggle label="AI assistant on" checked={data.enabled} busy={busy === 'enabled'}
          onChange={(v) => patch('enabled', { enabled: v }, v ? 'AI switched on.' : 'AI switched off.')} />
        <Toggle label="Score new leads and new activity automatically" checked={data.auto_score} busy={busy === 'auto'}
          onChange={(v) => patch('auto', { auto_score: v }, v ? 'Automatic scoring on.' : 'Automatic scoring off.')} />
        <div>
          <label className="label" htmlFor="ai_limit">Daily job limit</label>
          <div className="flex gap-2">
            <input id="ai_limit" className="input w-28" type="number" min={0} max={100000} value={limit} onChange={(e) => setLimit(e.target.value)} />
            <button className="btn-ghost btn-sm" disabled={!limitValid || n === data.daily_limit || !!busy}
              onClick={() => patch('limit', { daily_limit: n }, 'Daily limit saved.')}>Save</button>
            {data.daily_limit_overridden && (
              <button className="btn-ghost btn-sm" disabled={!!busy}
                onClick={() => patch('limit', { reset_daily_limit: true }, 'Back to the default limit.')}>Default ({data.daily_limit_default})</button>
            )}
          </div>
        </div>
        <button className="btn-ghost" disabled={!data.enabled || !data.unscored_leads || !!busy} onClick={backlog}
          title="Queue AI scoring for leads whose score came from the sender or an import">
          {busy === 'backlog' ? <Spinner /> : <Gauge className="h-4 w-4" />} Score {data.unscored_leads} unscored lead{data.unscored_leads === 1 ? '' : 's'}
        </button>
      </div>
      <p className="text-caption text-ink-500">
        The model sees no email addresses, phone numbers or handles, and names only as placeholders. Lead messages are treated as
        untrusted text. A score never moves a lead; drafts are sent by a person.
      </p>
    </section>
  )
}

function Metric({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="card-inset p-3">
      <p className="t-eyebrow">{label}</p>
      <p className="t-metric-sm nums mt-1">{value}</p>
      {hint && <p className="text-caption text-ink-500">{hint}</p>}
    </div>
  )
}

function Toggle({ label, checked, busy, onChange }: { label: string; checked: boolean; busy: boolean; onChange: (v: boolean) => void }) {
  return (
    <label className="flex items-center gap-2 text-sm text-ink-800">
      <input type="checkbox" checked={checked} disabled={busy} onChange={(e) => onChange(e.target.checked)} />
      {label} {busy && <Spinner className="h-3 w-3" />}
    </label>
  )
}

/* ------------------------------------------------------------- calibration */
function CalibrationCard() {
  const { data, error, refetch } = useApi<Calibration>('/ai/calibration')
  const toast = useToast()
  const [busy, setBusy] = useState(false)
  async function apply(threshold: number) {
    setBusy(true)
    try {
      await api.patch('/settings', { promote_threshold: threshold })
      toast.push('success', `Promotion threshold set to ${threshold}.`)
      refetch()
    } catch (e) {
      toast.push('error', (e as Error).message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <section className="card p-5">
      <h2 className="t-title mb-1 flex items-center gap-2"><Gauge className="h-4 w-4" /> Does the score predict decisions?</h2>
      <p className="t-muted mb-4 text-sm">
        Every lead someone qualified, disqualified or moved on, compared with the score it had at that moment.
      </p>
      {error ? <ErrorState error={error} onRetry={refetch} /> : null}
      {data && data.decided === 0 && <EmptyState title="No decisions yet" body="Once people qualify or disqualify leads, this shows how well the score predicted it." />}
      {data && data.decided > 0 && (
        <div className="space-y-4">
          <div className="grid gap-3 sm:grid-cols-4">
            <Metric label="Decisions" value={String(data.decided)} hint={`${data.passed} passed · ${data.disqualified} not a fit · ${data.won} won`} />
            <Metric label="Separation (AUC)" value={data.auc == null ? '—' : data.auc.toFixed(2)}
              hint={data.auc == null ? 'Needs both outcomes' : data.auc >= 0.8 ? 'Good' : data.auc >= 0.65 ? 'Fair' : 'Weak: little better than chance'} />
            <Metric label={`Agrees at threshold ${data.current_threshold}`} value={data.agreement_at_current == null ? '—' : `${data.agreement_at_current}%`} />
            <Metric label="Scored by the AI" value={`${data.ai_scored} of ${data.decided}`} />
          </div>
          <div className="overflow-x-auto">
            <table className="w-full min-w-[480px] text-sm">
              <thead className="t-eyebrow text-left"><tr><th className="py-1.5 pr-3">Score</th><th className="pr-3">Decided</th><th className="pr-3">Passed review</th><th>Won</th></tr></thead>
              <tbody className="divide-y divide-hairline">
                {data.bands.map((b) => (
                  <tr key={b.band}>
                    <td className="nums py-1.5 pr-3">{b.band}</td>
                    <td className="nums pr-3">{b.decided}</td>
                    <td className="pr-3"><Rate value={b.pass_rate} /></td>
                    <td><Rate value={b.win_rate} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {data.months.length > 1 && (
            <p className="text-sm text-ink-600">
              By month (AUC): {data.months.map((m) => `${m.month}: ${m.auc == null ? '—' : m.auc.toFixed(2)} (${m.decided})`).join(' · ')}
            </p>
          )}
          {data.suggestion ? (
            <InlineNotice tone="info">
              A threshold of <strong>{data.suggestion.threshold}</strong> would keep {data.suggestion.keeps_passed}% of the leads people
              passed and let in {data.suggestion.lets_in_failed}% of those they turned down
              {data.suggestion.threshold === data.current_threshold ? ', which is the current setting.' : '.'}
              {data.suggestion.threshold !== data.current_threshold && (
                <button className="btn-ghost btn-sm ml-2" disabled={busy} onClick={() => apply(data.suggestion!.threshold)}>
                  {busy ? <Spinner className="h-3 w-3" /> : null} Use {data.suggestion.threshold}
                </button>
              )}
            </InlineNotice>
          ) : (
            <p className="text-caption text-ink-500">
              A threshold suggestion needs at least {data.needed_each_side} passed and {data.needed_each_side} turned-down leads
              (now {data.passed} and {data.disqualified}).
            </p>
          )}
        </div>
      )}
    </section>
  )
}

function Rate({ value }: { value: number | null }) {
  if (value == null) return <span className="text-ink-400">—</span>
  return (
    <div className="flex items-center gap-2">
      <div className="h-1.5 w-20 overflow-hidden rounded-full bg-ink-100">
        <div className="h-full rounded-full bg-brand-500" style={{ width: `${Math.max(2, value)}%` }} />
      </div>
      <span className="nums text-xs text-ink-600">{value}%</span>
    </div>
  )
}

/* ------------------------------------------------------------------ themes */
const GROUP_LABELS = { lost: 'Why deals were lost', disqualified: 'Why leads were not a fit', won: 'What won leads wanted' }

function Themes() {
  const { data, refetch } = useApi<{ latest: AIJob<ThemesOutput> | null; pending: AIJob | null }>('/ai/themes')
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  async function run() {
    setBusy(true)
    setProblem(null)
    try {
      const job = await api.post<AIJob>('/ai/themes')
      const done = await waitForJob(job.id)
      setProblem(jobProblem(done))
      refetch()
    } catch (e) {
      setProblem((e as Error).message)
    } finally {
      setBusy(false)
    }
  }
  const out = data?.latest?.output
  return (
    <section className="card p-5">
      <div className="mb-3 flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="t-title flex items-center gap-2"><Layers className="h-4 w-4" /> Win and loss themes</h2>
          <p className="t-muted text-sm">Recurring reasons in the lost and not-a-fit reasons people wrote, and what won leads asked for. Counts are exact.</p>
        </div>
        <button className="btn-primary" disabled={busy} onClick={run}>
          {busy ? <Spinner /> : <Sparkles className="h-4 w-4" />} {data?.latest ? 'Find themes again' : 'Find themes'}
        </button>
      </div>
      {problem && <InlineNotice tone="warn">{problem}</InlineNotice>}
      {out && (
        <div className="space-y-4">
          {out.summary && <p className="text-sm text-ink-800">{out.summary}</p>}
          <div className="grid gap-4 md:grid-cols-3">
            {(['lost', 'disqualified', 'won'] as const).map((g) => {
              const themes = out.themes.filter((t) => t.group === g)
              return (
                <div key={g} className="card-inset p-3">
                  <p className="mb-2 text-sm font-semibold text-ink-800">{GROUP_LABELS[g]} <span className="font-normal text-ink-500">({out.totals[g]})</span></p>
                  {themes.length === 0 && <p className="text-caption text-ink-500">No recurring theme.</p>}
                  <ul className="space-y-2">
                    {themes.map((t) => (
                      <li key={t.name}>
                        <div className="flex items-center justify-between gap-2 text-sm">
                          <span className="font-medium text-ink-900">{t.name}</span>
                          <span className="nums text-xs text-ink-500">{t.count} · {t.share}%</span>
                        </div>
                        <Rate value={t.share} />
                        <p className="text-caption text-ink-600">{t.description}</p>
                        <p className="text-caption text-ink-400">
                          e.g. {t.lead_ids.slice(0, 3).map((id, i) => <span key={id}>{i ? ', ' : ''}<Link className="underline" to={`/leads?lead=${id}`}>#{id}</Link></span>)}
                        </p>
                      </li>
                    ))}
                  </ul>
                </div>
              )
            })}
          </div>
          <p className="text-caption text-ink-400">{data?.latest?.model} · {data?.latest?.prompt_version} · {dateTime(data?.latest?.finished_at ?? null)}</p>
        </div>
      )}
      {!out && !busy && <p className="text-caption text-ink-500">Not run yet.</p>}
    </section>
  )
}

/* -------------------------------------------------------------- duplicates */
function Duplicates() {
  const { data, error, refetch } = useApi<DuplicatePair[]>('/ai/duplicates')
  const toast = useToast()
  const [busy, setBusy] = useState<number | null>(null)
  async function merge(p: DuplicatePair) {
    if (!window.confirm(`Merge ${p.other.name || `lead #${p.other.id}`} into ${p.keep.name || `lead #${p.keep.id}`}? Its timeline moves across and it is deleted.`)) return
    setBusy(p.other.id)
    try {
      await api.post(`/leads/${p.keep.id}/merge`, { other_id: p.other.id })
      toast.push('success', 'Merged.')
      refetch()
    } catch (e) {
      toast.push('error', (e as Error).message)
    } finally {
      setBusy(null)
    }
  }
  const who = (l: DuplicatePair['keep']) => (
    <div className="min-w-0">
      <Link className="font-medium text-ink-900 hover:underline" to={`/leads?lead=${l.id}`}>{l.name || `Lead #${l.id}`}</Link>
      <p className="truncate text-caption text-ink-500">{[l.company, l.email, l.phone, l.handle && `@${l.handle}`].filter(Boolean).join(' · ') || '—'}</p>
    </div>
  )
  return (
    <section className="card p-5">
      <h2 className="t-title mb-1 flex items-center gap-2"><GitMerge className="h-4 w-4" /> Possible duplicates</h2>
      <p className="t-muted mb-3 text-sm">
        The same person added twice under different spellings or formats. Merging keeps the older lead and moves the newer one's timeline into it.
      </p>
      {error ? <ErrorState error={error} onRetry={refetch} /> : null}
      {data && data.length === 0 && <p className="text-caption text-ink-500">None found.</p>}
      {data && data.length > 0 && (
        <ul className="divide-y divide-hairline">
          {data.map((p) => (
            <li key={`${p.keep.id}-${p.other.id}`} className="grid items-center gap-3 py-2.5 md:grid-cols-[1fr_1fr_1.2fr_auto]">
              {who(p.keep)}
              {who(p.other)}
              <p className="text-sm text-ink-600"><span className="nums font-medium">{Math.round(p.confidence * 100)}%</span> · {p.reasons.join('; ')}</p>
              <button className="btn-ghost btn-sm" disabled={busy !== null} onClick={() => merge(p)}>
                {busy === p.other.id ? <Spinner className="h-3 w-3" /> : <GitMerge className="h-3.5 w-3.5" />} Merge
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

/* -------------------------------------------------------------- recent jobs */
function RecentJobs() {
  const [kind, setKind] = useState('')
  const { data, error, refetch } = useApi<AIJob[]>(`/ai/jobs?limit=50${kind ? `&kind=${kind}` : ''}`)
  return (
    <section className="card p-5">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="t-title flex items-center gap-2"><ListChecks className="h-4 w-4" /> Recent jobs</h2>
          <p className="t-muted text-sm">Every output is kept with the model and prompt version that produced it.</p>
        </div>
        <div className="flex gap-2">
          <select className="input w-auto" aria-label="Kind" value={kind} onChange={(e) => setKind(e.target.value)}>
            <option value="">All kinds</option>
            {Object.entries(KIND_LABELS).map(([k, l]) => <option key={k} value={k}>{l}</option>)}
          </select>
          <button className="btn-ghost btn-sm" onClick={refetch}>Refresh</button>
        </div>
      </div>
      {error ? <ErrorState error={error} onRetry={refetch} /> : null}
      {data && data.length === 0 && <p className="text-caption text-ink-500">No AI jobs yet.</p>}
      {data && data.length > 0 && (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[820px] text-sm">
            <thead className="t-eyebrow text-left">
              <tr><th className="py-1.5 pr-3">When</th><th className="pr-3">Kind</th><th className="pr-3">Lead</th><th className="pr-3">Status</th><th className="pr-3">Why</th><th className="pr-3">Model · prompt</th><th className="pr-3">Time</th><th>Note</th></tr>
            </thead>
            <tbody className="divide-y divide-hairline">
              {data.map((j) => (
                <tr key={j.id}>
                  <td className="whitespace-nowrap py-1.5 pr-3 text-ink-600" title={dateTime(j.created_at)}>{relativeTime(j.created_at)}</td>
                  <td className="pr-3">{KIND_LABELS[j.kind] ?? j.kind}</td>
                  <td className="pr-3">{j.lead_id ? <Link className="underline" to={`/leads?lead=${j.lead_id}`}>#{j.lead_id}</Link> : '—'}</td>
                  <td className="pr-3"><span className={`chip ${STATUS_CLS[j.status] ?? ''}`}>{j.status}</span></td>
                  <td className="pr-3 text-ink-600">{j.trigger}{j.requested_by_label !== 'system' ? ` · ${j.requested_by_label}` : ''}</td>
                  <td className="pr-3 text-ink-600">{j.model ? `${j.model} · ${j.prompt_version}` : '—'}</td>
                  <td className="nums whitespace-nowrap pr-3 text-ink-600">{j.duration_ms ? `${(j.duration_ms / 1000).toFixed(1)} s` : j.output?.reused_from ? 'reused' : '—'}</td>
                  <td className="max-w-[260px] truncate text-ink-600" title={j.error || summarize(j)}>{j.error || summarize(j)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}

function summarize(j: AIJob): string {
  const o = j.output ?? {}
  if (j.kind === 'score' && o.score != null) return `${o.score}: ${o.reason ?? ''}${o.applied === false ? ' (not applied: a person set the score)' : ''}`
  if (j.kind === 'ask') return `“${j.params.question ?? ''}” → ${o.explanation ?? ''}`
  if (j.kind === 'draft') return j.review ? `${j.review} by ${j.reviewed_by_label}` : 'not sent yet'
  if (j.kind === 'summary') return o.summary ?? ''
  if (j.kind === 'themes') return o.summary ?? ''
  return ''
}
