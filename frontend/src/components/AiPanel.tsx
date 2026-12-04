import { useEffect, useRef, useState } from 'react'
import { Copy, FileText, GitMerge, Mail, MessageCircle, RefreshCw, Send, Sparkles, Trash2, Wand2 } from 'lucide-react'
import {
  api, type AIJob, type DraftOutput, type DuplicateCandidate, type LeadAI, type LeadDetail,
} from '../lib/api'
import { useApi } from '../lib/useApi'
import { useAuth } from '../lib/auth'
import { jobProblem, useAIStatus, waitForJob, waitingText } from '../lib/ai'
import { relativeTime } from '../lib/format'
import { InlineNotice, Spinner, useToast } from './ui'

/**
 * The AI assistant inside the lead window: a summary, drafted follow-ups,
 * re-scoring and likely duplicates. It suggests; the person decides and sends.
 */
export default function AiPanel({
  lead, onLeadChanged, onOpenLead,
}: { lead: LeadDetail; onLeadChanged: () => void; onOpenLead?: (id: number) => void }) {
  const status = useAIStatus()
  const info = useApi<LeadAI>(status?.enabled ? `/leads/${lead.id}/ai` : null)
  const dups = useApi<DuplicateCandidate[]>(`/leads/${lead.id}/duplicates`)
  const { isAdmin } = useAuth()
  const toast = useToast()
  const [busy, setBusy] = useState<string | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const [drafting, setDrafting] = useState(false)
  const stop = useRef(new AbortController())
  useEffect(() => () => stop.current.abort(), [])

  // Background work (e.g. scoring a lead just added): check back until it is
  // done, then reload the lead, whose score may have changed.
  const pendingCount = info.data?.pending.length ?? 0
  const hadPending = useRef(0)
  useEffect(() => {
    if (!pendingCount || busy) return
    const t = setInterval(() => info.refetch(), 2500)
    return () => clearInterval(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pendingCount, busy])
  useEffect(() => {
    if (hadPending.current > 0 && pendingCount === 0) onLeadChanged()
    hadPending.current = pendingCount
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pendingCount])

  async function start(key: string, path: string, body?: unknown) {
    setBusy(key)
    setProblem(null)
    try {
      const job = await api.post<AIJob>(path, body)
      info.refetch()
      const done = await waitForJob(job.id, { signal: stop.current.signal })
      const trouble = jobProblem(done)
      if (trouble) setProblem(trouble)
      info.refetch()
      if (done.kind === 'score') onLeadChanged()
      return done
    } catch (e) {
      if ((e as Error).name !== 'AbortError') setProblem((e as Error).message)
    } finally {
      setBusy(null)
    }
  }

  if (!status?.enabled) return null
  const data = info.data
  const pending = data?.pending ?? []
  const canDraft = data?.can_draft ?? lead.consent !== 'withdrawn'

  return (
    <section className="card-inset space-y-3 p-3" aria-label="AI assistant">
      <div className="flex items-center justify-between gap-2">
        <p className="flex items-center gap-1.5 text-sm font-semibold text-ink-800">
          <Sparkles className="h-4 w-4 text-brand-500" /> Assistant
        </p>
        <span className="text-caption text-ink-400" title="Runs on the company's own AI server. Contact details are left out of what it sees.">
          {status.model}
        </span>
      </div>

      <div className="flex flex-wrap gap-2">
        <button className="btn-ghost btn-sm" disabled={!!busy} onClick={() => start('summary', `/leads/${lead.id}/ai/summary`)}>
          {busy === 'summary' ? <Spinner className="h-3 w-3" /> : <FileText className="h-3.5 w-3.5" />} Summarise
        </button>
        <button
          className="btn-ghost btn-sm" disabled={!!busy || !canDraft} aria-expanded={drafting}
          title={canDraft ? 'Draft a follow-up for you to edit and send' : 'This person withdrew consent to be contacted'}
          onClick={() => setDrafting((d) => !d)}
        >
          <Wand2 className="h-3.5 w-3.5" /> Draft follow-up
        </button>
        <button className="btn-ghost btn-sm" disabled={!!busy} onClick={() => start('score', `/leads/${lead.id}/ai/score`)}
          title={lead.score_source === 'person' ? 'Replaces the score a person set' : 'Score again from everything on the timeline'}>
          {busy === 'score' ? <Spinner className="h-3 w-3" /> : <RefreshCw className="h-3.5 w-3.5" />} Re-score
        </button>
      </div>

      {(busy || pending.length > 0) && (
        <p className="flex items-center gap-1.5 text-xs text-ink-500" role="status">
          <Spinner className="h-3 w-3" /> {pending[0] ? waitingText(pending[0]) : 'Working…'}
          <span className="text-ink-400">Usually a few seconds; longer if the AI server is busy.</span>
        </p>
      )}
      {problem && <InlineNotice tone="warn">{problem}</InlineNotice>}
      {!canDraft && <p className="text-caption text-ink-500">No drafts: this person withdrew consent to be contacted.</p>}

      {drafting && canDraft && (
        <DraftForm
          languages={status.languages} busy={busy === 'draft'}
          onDraft={async (body) => { const job = await start('draft', `/leads/${lead.id}/ai/draft`, body); if (job?.status === 'done') setDrafting(false) }}
        />
      )}

      {data?.drafts.map((d) => (
        <DraftCard
          key={d.id} job={d} lead={lead}
          onReviewed={(sent) => { info.refetch(); if (sent) onLeadChanged() }}
          onError={(m) => toast.push('error', m)}
        />
      ))}

      {data?.summary && (
        <div className="space-y-1.5 text-sm" data-testid="ai-summary">
          <p className="text-ink-800">{data.summary.output.summary}</p>
          {data.summary.output.since_last_contact && (
            <p className="text-ink-700"><span className="font-medium">Since the last contact:</span> {data.summary.output.since_last_contact}</p>
          )}
          {data.summary.output.next_step && (
            <p className="text-ink-700"><span className="font-medium">Suggested next step:</span> {data.summary.output.next_step}</p>
          )}
          <p className="text-caption text-ink-400">
            Summary · {relativeTime(data.summary.finished_at)}
            {data.summary_stale && (
              <> · <span className="text-amber-700">out of date: there is new activity</span>{' '}
                <button className="underline hover:text-ink-700" disabled={!!busy} onClick={() => start('summary', `/leads/${lead.id}/ai/summary`)}>Refresh</button>
              </>
            )}
          </p>
        </div>
      )}

      {!!dups.data?.length && (
        <div>
          <p className="mb-1.5 text-xs font-semibold text-ink-700">Possibly the same person</p>
          <ul className="space-y-1.5">
            {dups.data.map((c) => (
              <li key={c.lead.id} className="flex items-start justify-between gap-2 text-sm">
                <div className="min-w-0">
                  {onOpenLead
                    ? <button className="font-medium text-ink-900 hover:underline" onClick={() => onOpenLead(c.lead.id)}>{c.lead.name || `Lead #${c.lead.id}`}</button>
                    : <span className="font-medium text-ink-900">{c.lead.name || `Lead #${c.lead.id}`}</span>}
                  <span className="text-ink-500"> · {Math.round(c.confidence * 100)}% · {c.reasons.join('; ')}</span>
                </div>
                {isAdmin && (
                  <button
                    className="btn-ghost btn-sm shrink-0" disabled={!!busy}
                    title={`Move ${c.lead.name || 'that lead'}'s timeline into this lead and delete it`}
                    onClick={async () => {
                      if (!window.confirm(`Merge ${c.lead.name || `lead #${c.lead.id}`} into this lead? Its timeline moves here and it is deleted.`)) return
                      setBusy('merge')
                      try {
                        await api.post(`/leads/${lead.id}/merge`, { other_id: c.lead.id })
                        toast.push('success', 'Merged.')
                        dups.refetch()
                        onLeadChanged()
                      } catch (e) {
                        toast.push('error', (e as Error).message)
                      } finally {
                        setBusy(null)
                      }
                    }}
                  >
                    <GitMerge className="h-3.5 w-3.5" /> Merge here
                  </button>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  )
}

function DraftForm({
  languages, busy, onDraft,
}: { languages: string[]; busy: boolean; onDraft: (body: { channel: string; language: string; goal: string }) => void }) {
  const [channel, setChannel] = useState<'email' | 'whatsapp'>('email')
  const [language, setLanguage] = useState('auto')
  const [goal, setGoal] = useState('')
  return (
    <div className="space-y-2 rounded-lg border border-hairline p-2.5">
      <div className="flex flex-wrap items-center gap-2">
        <div className="segment">
          {(['email', 'whatsapp'] as const).map((c) => (
            <button key={c} className="segment-item" aria-pressed={channel === c} onClick={() => setChannel(c)}>
              {c === 'email' ? 'Email' : 'WhatsApp'}
            </button>
          ))}
        </div>
        <select className="input w-auto" aria-label="Language" value={language} onChange={(e) => setLanguage(e.target.value)}>
          {languages.map((l) => <option key={l} value={l}>{l === 'auto' ? 'Their language' : l}</option>)}
        </select>
      </div>
      <input
        className="input" maxLength={300} aria-label="What the message should do"
        placeholder="What should it do? e.g. offer a call on Friday (optional)"
        value={goal} onChange={(e) => setGoal(e.target.value)}
      />
      <button className="btn-primary btn-sm" disabled={busy} onClick={() => onDraft({ channel, language, goal: goal.trim() })}>
        {busy ? <Spinner className="h-3 w-3" /> : <Wand2 className="h-3.5 w-3.5" />} Write draft
      </button>
    </div>
  )
}

function DraftCard({
  job, lead, onReviewed, onError,
}: { job: AIJob<DraftOutput>; lead: LeadDetail; onReviewed: (sent: boolean) => void; onError: (m: string) => void }) {
  const toast = useToast()
  const [subject, setSubject] = useState(job.output.subject)
  const [body, setBody] = useState(job.output.body)
  const [busy, setBusy] = useState(false)
  const email = job.output.channel === 'email'
  const phoneDigits = lead.phone.replace(/\D/g, '')

  async function review(action: 'sent' | 'discarded') {
    setBusy(true)
    try {
      await api.post(`/ai/jobs/${job.id}/review`, { action, subject, body })
      toast.push('success', action === 'sent' ? 'Added to the timeline as sent.' : 'Draft discarded.')
      onReviewed(action === 'sent')
    } catch (e) {
      onError((e as Error).message)
      setBusy(false)
    }
  }

  return (
    <div className="space-y-2 rounded-lg border border-brand-200 bg-surface p-2.5" data-testid="ai-draft">
      <p className="flex items-center gap-1.5 text-xs font-semibold text-ink-700">
        {email ? <Mail className="h-3.5 w-3.5" /> : <MessageCircle className="h-3.5 w-3.5" />}
        Draft {email ? 'email' : 'WhatsApp message'}{job.output.language ? ` · ${job.output.language}` : ''}
      </p>
      {email && <input className="input" aria-label="Subject" value={subject} onChange={(e) => setSubject(e.target.value)} />}
      <textarea className="input resize-y" rows={6} aria-label="Message" value={body} onChange={(e) => setBody(e.target.value)} />
      <p className="text-caption text-ink-500">
        Check it before sending: fill any [placeholders] and correct anything wrong. The CRM sends nothing; send it yourself, then mark it sent.
      </p>
      <div className="flex flex-wrap gap-2">
        <button className="btn-ghost btn-sm" onClick={async () => {
          try { await navigator.clipboard.writeText(email && subject ? `${subject}\n\n${body}` : body); toast.push('success', 'Copied.') } catch { onError('Copying is blocked in this browser.') }
        }}><Copy className="h-3.5 w-3.5" /> Copy</button>
        {email && lead.email && (
          <a className="btn-ghost btn-sm" href={`mailto:${encodeURIComponent(lead.email)}?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(body)}`}>
            <Mail className="h-3.5 w-3.5" /> Open in email
          </a>
        )}
        {!email && phoneDigits.length >= 8 && (
          <a className="btn-ghost btn-sm" target="_blank" rel="noreferrer" href={`https://wa.me/${phoneDigits}?text=${encodeURIComponent(body)}`}>
            <MessageCircle className="h-3.5 w-3.5" /> Open WhatsApp
          </a>
        )}
        <button className="btn-primary btn-sm" disabled={busy || !body.trim()} onClick={() => review('sent')}>
          {busy ? <Spinner className="h-3 w-3" /> : <Send className="h-3.5 w-3.5" />} Mark as sent
        </button>
        <button className="btn-ghost btn-sm" disabled={busy} onClick={() => review('discarded')}>
          <Trash2 className="h-3.5 w-3.5" /> Discard
        </button>
      </div>
      <p className="text-caption text-ink-400">{job.model} · {job.prompt_version} · {relativeTime(job.finished_at)}</p>
    </div>
  )
}
