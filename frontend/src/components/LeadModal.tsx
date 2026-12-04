import { useEffect, useRef, useState } from 'react'
import {
  ArrowRightLeft, BadgeCheck, Ban, CalendarClock, Eraser, FileDown, Mail, MessageCircle, MessageSquare, Pencil, Phone,
  Plus, RotateCcw, Sparkles, StickyNote, Trash2, Users, XCircle,
} from 'lucide-react'
import { api, type Activity, type Consent, type LeadDetail, type LeadStatus } from '../lib/api'
import { useApi } from '../lib/useApi'
import { useAuth } from '../lib/auth'
import { usePeople } from '../lib/people'
import { CURRENCY, SOURCE_LABELS, STATUS_META, dateTime, relativeTime } from '../lib/format'
import {
  DueChip, ErrorState, InlineNotice, LoadingBlock, Modal, PlatformBadge, ScoreBar,
  Spinner, StatusChip, useToast,
} from './ui'
import AiPanel from './AiPanel'

const ACTIVITY_ICON: Record<string, any> = {
  note: StickyNote, call: Phone, email: Mail, meeting: Users, message: MessageCircle,
  created: Plus, status: ArrowRightLeft, updated: Pencil, merged: MessageSquare, ai: Sparkles,
}
const LOG_KINDS = [
  { key: 'note', label: 'Note' }, { key: 'call', label: 'Call' },
  { key: 'email', label: 'Email' }, { key: 'message', label: 'Message' }, { key: 'meeting', label: 'Meeting' },
]

/** The obvious next step from each stage. */
const NEXT: Partial<Record<LeadStatus, { to: LeadStatus; label: string }>> = {
  new: { to: 'qualified', label: 'Qualify' },
  qualified: { to: 'contacted', label: 'Mark contacted' },
  contacted: { to: 'converted', label: 'Mark converted' },
}

type Fields = {
  name: string; email: string; phone: string; company: string; location: string; owner_id: string
  next_action: string; next_action_due: string; value_estimate: string; score: string; notes: string
  consent: Consent; consent_note: string
}

const toFields = (l: LeadDetail): Fields => ({
  name: l.name, email: l.email, phone: l.phone, company: l.company, location: l.location,
  owner_id: l.owner_id?.toString() ?? '', next_action: l.next_action, next_action_due: l.next_action_due ?? '',
  value_estimate: l.value_estimate?.toString() ?? '', score: String(Math.round(l.score)), notes: l.notes,
  consent: l.consent, consent_note: l.consent_note,
})

const CONSENT_OPTIONS: { key: Consent; label: string }[] = [
  { key: 'unknown', label: 'Not recorded' },
  { key: 'granted', label: 'Granted' },
  { key: 'withdrawn', label: 'Withdrawn: do not contact' },
]

export default function LeadModal({
  leadId, onClose, onChanged, onOpenLead,
}: { leadId: number; onClose: () => void; onChanged: () => void; onOpenLead?: (id: number) => void }) {
  const { data: lead, loading, error, refetch, setData } = useApi<LeadDetail>(`/leads/${leadId}`)
  const toast = useToast()
  const { isAdmin } = useAuth()
  const people = usePeople()
  const [fields, setFields] = useState<Fields | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [closing, setClosing] = useState<LeadStatus | null>(null)
  const [reason, setReason] = useState('')
  const [logKind, setLogKind] = useState('note')
  const [logBody, setLogBody] = useState('')
  const [erasing, setErasing] = useState(false)

  // Seed the form once (callers remount per lead via `key`). When the lead is
  // reloaded (e.g. the AI re-scored it), take the new value of every field the
  // person has not touched; never clobber what they are halfway through typing.
  const shown = useRef<LeadDetail | null>(null)
  useEffect(() => {
    if (!lead) return
    if (!fields) setFields(toFields(lead))
    else if (shown.current && shown.current !== lead) {
      const before = toFields(shown.current), after = toFields(lead)
      setFields((f) => {
        if (!f) return f
        const next = { ...f }
        for (const k of Object.keys(after) as (keyof Fields)[]) if (f[k] === before[k]) (next as any)[k] = after[k]
        return next
      })
    }
    shown.current = lead
  }, [lead, fields])

  const dirty = !!lead && !!fields && JSON.stringify(fields) !== JSON.stringify(toFields(lead))

  async function run(key: string, fn: () => Promise<LeadDetail>, done: string, resetForm = false) {
    setBusy(key)
    try {
      const updated = await fn()
      setData(updated)
      if (resetForm) setFields(toFields(updated))
      toast.push('success', done)
      onChanged()
      return true
    } catch (e) {
      toast.push('error', (e as Error).message)
      return false
    } finally {
      setBusy(null)
    }
  }

  const move = async (status: LeadStatus, why = '') => {
    const ok = await run(status, () => api.post(`/leads/${leadId}/status`, { status, reason: why }),
      `Moved to ${STATUS_META[status].label}.`)
    if (ok) { setClosing(null); setReason('') }
  }

  const save = () => {
    if (!fields) return
    const score = Number(fields.score)
    const { owner_id, ...rest } = fields
    return run('save', () => api.patch(`/leads/${leadId}`, {
      ...rest,
      // Only an admin assigns; a user's form never sends an owner.
      ...(isAdmin ? { owner_id: owner_id ? Number(owner_id) : null } : {}),
      next_action_due: fields.next_action_due || null,
      value_estimate: fields.value_estimate === '' ? null : Number(fields.value_estimate),
      // Only when changed: a score a person sets stops the AI re-scoring on its own.
      score: Number.isFinite(score) && lead && fields.score !== toFields(lead).score ? score : undefined,
    }), 'Saved.', true)
  }

  const logActivity = async () => {
    const ok = await run('log', () => api.post(`/leads/${leadId}/activities`, { kind: logKind, body: logBody }), 'Added to the timeline.')
    if (ok) setLogBody('')
  }

  async function remove() {
    if (!window.confirm(`Delete ${lead?.name || 'this lead'} and its whole timeline? This cannot be undone.`)) return
    setBusy('delete')
    try {
      await api.del(`/leads/${leadId}`)
      toast.push('success', 'Lead deleted.')
      onChanged()
      onClose()
    } catch (e) {
      toast.push('error', (e as Error).message)
      setBusy(null)
    }
  }

  async function downloadData() {
    setBusy('data')
    try {
      await api.download(`/leads/${leadId}/personal-data`, `lead-${leadId}-personal-data.json`)
    } catch (e) {
      toast.push('error', (e as Error).message)
    } finally {
      setBusy(null)
    }
  }

  const tryClose = () => {
    if (dirty && !window.confirm('Discard your unsaved changes?')) return
    onClose()
  }

  const set = (k: keyof Fields) => (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) =>
    setFields((f) => (f ? { ...f, [k]: e.target.value } : f))

  const next = lead ? NEXT[lead.status] : undefined
  const isClosed = lead ? ['disqualified', 'lost', 'converted'].includes(lead.status) : false

  return (
    <Modal
      open wide onClose={tryClose}
      title={lead ? lead.name || lead.handle || 'Lead' : 'Lead'}
      subtitle={lead && (
        <span>
          {[lead.company, SOURCE_LABELS[lead.source] ?? lead.source, `added ${dateTime(lead.created_at)}`].filter(Boolean).join(' · ')}
        </span>
      )}
      footer={lead && fields && (
        <>
          {isAdmin ? (
            <div className="mr-auto flex flex-wrap gap-2">
              <button onClick={remove} disabled={!!busy} className="btn-danger" title="Remove a lead added by mistake">
                {busy === 'delete' ? <Spinner /> : <Trash2 className="h-4 w-4" />} Delete
              </button>
              <button onClick={() => setErasing(true)} disabled={!!busy} className="btn-ghost"
                title="The person asked for their data to be erased">
                <Eraser className="h-4 w-4" /> Erase…
              </button>
              <button onClick={downloadData} disabled={!!busy} className="btn-ghost"
                title="Everything held about this person, as a file (their right of access)">
                {busy === 'data' ? <Spinner /> : <FileDown className="h-4 w-4" />} Personal data
              </button>
            </div>
          ) : <span className="mr-auto" />}
          <button onClick={save} disabled={!!busy || !dirty || !fields.name.trim()} className={dirty ? 'btn-primary' : 'btn-ghost'}>
            {busy === 'save' ? <Spinner /> : null} {dirty ? 'Save changes' : 'Saved'}
          </button>
        </>
      )}
    >
      {loading && !lead && <LoadingBlock label="Loading lead…" rows={4} />}
      {error ? <ErrorState error={error} onRetry={refetch} /> : null}

      {lead && fields && (
        <div className="grid gap-6 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
          {/* ------------------------------------------------ left: the lead */}
          <div className="space-y-4">
            {lead.consent === 'withdrawn' && (
              <InlineNotice tone="error">
                <span className="font-semibold">Do not contact.</span> This person withdrew consent
                {lead.consent_at ? ` on ${dateTime(lead.consent_at)}` : ''}{lead.consent_note ? `: ${lead.consent_note}` : '.'}
              </InlineNotice>
            )}
            <div className="flex flex-wrap items-center gap-2">
              <StatusChip status={lead.status} />
              {lead.platform && <PlatformBadge platform={lead.platform} />}
              <ScoreBar score={lead.score} />
              <DueChip date={isClosed ? null : lead.next_action_due} />
              {lead.qualified_by && (
                <span className="text-xs text-ink-500">
                  {lead.status === 'disqualified' ? 'Disqualified' : 'Qualified'} by {lead.qualified_by}
                  {lead.qualified_at && ` · ${dateTime(lead.qualified_at)}`}
                </span>
              )}
            </div>

            {/* Stage actions */}
            <div className="card-inset space-y-3 p-3">
              <div className="flex flex-wrap gap-2">
                {next && (
                  <button onClick={() => move(next.to)} disabled={!!busy} className="btn-primary btn-sm">
                    {busy === next.to ? <Spinner className="h-3 w-3" /> : <BadgeCheck className="h-3.5 w-3.5" />} {next.label}
                  </button>
                )}
                {lead.status === 'new' && (
                  <button onClick={() => setClosing('disqualified')} disabled={!!busy} className="btn-ghost btn-sm">
                    <Ban className="h-3.5 w-3.5" /> Not qualified
                  </button>
                )}
                {(lead.status === 'qualified' || lead.status === 'contacted') && (
                  <button onClick={() => setClosing('lost')} disabled={!!busy} className="btn-ghost btn-sm">
                    <XCircle className="h-3.5 w-3.5" /> Mark lost
                  </button>
                )}
                {isClosed && (
                  <button onClick={() => move(lead.status === 'disqualified' ? 'new' : 'contacted')} disabled={!!busy} className="btn-ghost btn-sm">
                    <RotateCcw className="h-3.5 w-3.5" /> Reopen
                  </button>
                )}
              </div>
              {closing && (
                <div>
                  <label className="label" htmlFor="l_reason">
                    Why is this lead {closing === 'lost' ? 'lost' : 'not a fit'}?
                  </label>
                  <div className="flex gap-2">
                    <input
                      id="l_reason" autoFocus className="input"
                      placeholder={closing === 'lost' ? 'Chose a competitor / budget / went quiet' : 'Out of budget / not our audience / spam'}
                      value={reason} onChange={(e) => setReason(e.target.value)}
                      onKeyDown={(e) => e.key === 'Enter' && reason.trim() && move(closing, reason)}
                    />
                    <button onClick={() => move(closing, reason)} disabled={!!busy || !reason.trim()} className="btn-primary btn-sm shrink-0">
                      {busy === closing ? <Spinner className="h-3 w-3" /> : null} Confirm
                    </button>
                    <button onClick={() => { setClosing(null); setReason('') }} className="btn-ghost btn-sm shrink-0">Cancel</button>
                  </div>
                  <p className="mt-1.5 text-caption text-ink-500">The reason is what makes the funnel reviewable later.</p>
                </div>
              )}
            </div>

            {lead.message && (
              <div>
                <p className="label">What they said</p>
                <blockquote className="whitespace-pre-wrap rounded-lg border-l-4 border-brand-300 bg-ink-50 p-3 text-sm italic leading-relaxed text-ink-800">
                  {lead.message}
                </blockquote>
              </div>
            )}
            {lead.score_reason && (
              <InlineNotice tone="info">
                <span className="font-semibold">Why it scored {Math.round(lead.score)}:</span> {lead.score_reason}
                {lead.score_source && (
                  <span className="ml-1 text-xs opacity-70">
                    ({lead.score_source === 'ai' ? `AI${lead.ai_scored_at ? `, ${relativeTime(lead.ai_scored_at)}` : ''}` : 'set by a person'})
                  </span>
                )}
              </InlineNotice>
            )}
            {lead.disqualified_reason && (
              <InlineNotice tone="warn"><span className="font-semibold">Not qualified because:</span> {lead.disqualified_reason}</InlineNotice>
            )}
            {lead.lost_reason && (
              <InlineNotice tone="warn"><span className="font-semibold">Lost because:</span> {lead.lost_reason}</InlineNotice>
            )}

            <div className="grid gap-4 sm:grid-cols-2">
              <Field id="l_name" label="Name" value={fields.name} onChange={set('name')} />
              <Field id="l_company" label="Company" value={fields.company} onChange={set('company')} />
              <Field id="l_email" label="Email" type="email" value={fields.email} onChange={set('email')} />
              <Field id="l_phone" label="Phone" value={fields.phone} onChange={set('phone')} />
              <Field id="l_loc" label="Location" placeholder="City / state" value={fields.location} onChange={set('location')} />
              {isAdmin ? (
                <div>
                  <label className="label" htmlFor="l_owner">Owner</label>
                  <select id="l_owner" className="input" value={fields.owner_id}
                    onChange={(e) => setFields((f) => (f ? { ...f, owner_id: e.target.value } : f))}>
                    <option value="">Unassigned</option>
                    {/* Keep the current owner listed even if they are no longer active. */}
                    {lead.owner_id && !people.some((p) => p.id === lead.owner_id) && (
                      <option value={lead.owner_id}>{lead.owner_name}</option>
                    )}
                    {people.map((p) => <option key={p.id} value={p.id}>{p.full_name || p.email}</option>)}
                  </select>
                </div>
              ) : (
                <div>
                  <p className="label">Owner</p>
                  <p className="input flex items-center bg-transparent text-ink-600" aria-readonly>
                    {lead.owner_name || 'Unassigned'}
                  </p>
                </div>
              )}
              <Field id="l_next" label="Next action" placeholder="Send the brochure" value={fields.next_action} onChange={set('next_action')} />
              <Field id="l_due" label="Due" type="date" value={fields.next_action_due} onChange={set('next_action_due')} />
              <Field id="l_value" label={`Estimated value (${CURRENCY})`} type="number" min={0} value={fields.value_estimate} onChange={set('value_estimate')} />
              <Field id="l_score" label="Intent score (0–100)" type="number" min={0} max={100} value={fields.score} onChange={set('score')} />
            </div>
            <div>
              <label className="label" htmlFor="l_notes">Notes</label>
              <textarea id="l_notes" rows={3} className="input resize-y" value={fields.notes} onChange={set('notes')} />
            </div>
            <div className="grid gap-4 sm:grid-cols-[minmax(0,1fr)_minmax(0,2fr)]">
              <div>
                <label className="label" htmlFor="l_consent">Consent</label>
                <select id="l_consent" className="input" value={fields.consent}
                  onChange={(e) => setFields((f) => (f ? { ...f, consent: e.target.value as Consent } : f))}>
                  {CONSENT_OPTIONS.map((o) => <option key={o.key} value={o.key}>{o.label}</option>)}
                </select>
              </div>
              <Field id="l_consent_note" label="How consent was given or withdrawn" maxLength={300}
                placeholder="Ticked the box on the website form" value={fields.consent_note} onChange={set('consent_note')} />
            </div>
          </div>

          {/* -------------------------------------------- right: the timeline */}
          <div className="space-y-4">
            <AiPanel lead={lead} onLeadChanged={() => { refetch(); onChanged() }} onOpenLead={onOpenLead} />
            <div>
              <p className="label">Log an activity</p>
              <div className="segment mb-2">
                {LOG_KINDS.map((k) => (
                  <button key={k.key} className="segment-item" aria-pressed={logKind === k.key} onClick={() => setLogKind(k.key)}>
                    {k.label}
                  </button>
                ))}
              </div>
              <textarea
                rows={2} className="input resize-y" aria-label="Activity details"
                placeholder={logKind === 'note' ? 'Anything worth remembering…' : `What happened on the ${logKind}?`}
                value={logBody} onChange={(e) => setLogBody(e.target.value)}
              />
              <button onClick={logActivity} disabled={!!busy || !logBody.trim()} className="btn-ghost btn-sm mt-2">
                {busy === 'log' ? <Spinner className="h-3 w-3" /> : <Plus className="h-3.5 w-3.5" />} Add to timeline
              </button>
            </div>

            <div>
              <p className="label flex items-center gap-1.5"><CalendarClock className="h-3.5 w-3.5" /> Timeline</p>
              <ol className="space-y-3">
                {lead.activities.map((a) => <TimelineEntry key={a.id} activity={a} />)}
              </ol>
            </div>
          </div>
        </div>
      )}
      {erasing && lead && (
        <EraseDialog leadId={leadId} name={lead.name || lead.handle || 'this person'}
          onClose={() => setErasing(false)} onErased={() => { onChanged(); onClose() }} />
      )}
    </Modal>
  )
}

function EraseDialog({
  leadId, name, onClose, onErased,
}: { leadId: number; name: string; onClose: () => void; onErased: () => void }) {
  const toast = useToast()
  const [reason, setReason] = useState('')
  const [block, setBlock] = useState(true)
  const [busy, setBusy] = useState(false)
  const go = async () => {
    setBusy(true)
    try {
      await api.post(`/leads/${leadId}/erase`, { reason: reason.trim(), block_future: block })
      toast.push('success', `${name}'s data was erased.`)
      onErased()
    } catch (e) {
      toast.push('error', (e as Error).message)
      setBusy(false)
    }
  }
  return (
    <Modal open title={`Erase ${name}?`} onClose={onClose}
      footer={<>
        <button className="btn-ghost" onClick={onClose}>Cancel</button>
        <button className="btn-danger" disabled={busy || reason.trim().length < 3} onClick={go}>
          {busy ? <Spinner /> : <Eraser className="h-4 w-4" />} Erase
        </button>
      </>}>
      <p className="text-sm text-ink-700">
        For a request to be forgotten. The lead and its whole timeline are deleted and cannot be recovered
        (except from a backup made before today). The audit log keeps <em>that</em> it was erased and why, but
        nothing about the person.
      </p>
      <label className="label mt-4" htmlFor="e_reason">Request details</label>
      <input id="e_reason" className="input" autoFocus maxLength={300} placeholder="Asked by email on 4 Dec"
        value={reason} onChange={(e) => setReason(e.target.value)} />
      <label className="mt-3 flex items-start gap-2 text-sm text-ink-700">
        <input type="checkbox" className="mt-1" checked={block} onChange={(e) => setBlock(e.target.checked)} />
        <span>Don't let them be added again by intake, import or by hand. Only a fingerprint of their email, phone and
          handle is kept; an admin can lift it in Settings.</span>
      </label>
    </Modal>
  )
}

function Field({
  id, label, ...input
}: { id: string; label: string } & React.InputHTMLAttributes<HTMLInputElement>) {
  return (
    <div>
      <label className="label" htmlFor={id}>{label}</label>
      <input id={id} className="input" {...input} />
    </div>
  )
}

function TimelineEntry({ activity: a }: { activity: Activity }) {
  const Icon = ACTIVITY_ICON[a.kind] ?? StickyNote
  const human = ['note', 'call', 'email', 'meeting', 'message'].includes(a.kind)
  return (
    <li className="flex gap-2.5">
      <span className={`mt-0.5 grid h-6 w-6 shrink-0 place-items-center rounded-full ${human ? 'bg-brand-100 text-brand-800' : 'bg-ink-100 text-ink-500'}`}>
        <Icon className="h-3 w-3" />
      </span>
      <div className="min-w-0 flex-1">
        <p className="whitespace-pre-wrap break-words text-sm text-ink-800">{a.body}</p>
        <p className="text-caption text-ink-400" title={dateTime(a.occurred_at)}>
          {a.actor_label} · {relativeTime(a.occurred_at)}
        </p>
      </div>
    </li>
  )
}
