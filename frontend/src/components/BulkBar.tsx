import { useState } from 'react'
import { ArrowRightLeft, ListPlus, Trash2, UserPlus, X } from 'lucide-react'
import { api, type BulkResult, type LeadStatus, type Person } from '../lib/api'
import { NEEDS_REASON, STATUSES } from '../lib/format'
import { Spinner, useToast } from './ui'

type Mode = 'assign' | 'status' | 'task' | 'delete' | null

/** Admin: act on every selected lead at once. All or nothing on the server. */
export default function BulkBar({
  ids, people, onDone, onClear,
}: { ids: number[]; people: Person[]; onDone: () => void; onClear: () => void }) {
  const toast = useToast()
  const [mode, setMode] = useState<Mode>(null)
  const [busy, setBusy] = useState(false)
  const [owner, setOwner] = useState('__pick__')
  const [status, setStatus] = useState<LeadStatus | ''>('')
  const [reason, setReason] = useState('')
  const [title, setTitle] = useState('')
  const [due, setDue] = useState('')
  const [confirmText, setConfirmText] = useState('')
  const n = ids.length
  const leads = (k: number) => `${k} lead${k === 1 ? '' : 's'}`

  async function go(body: Record<string, unknown>, describe: (r: BulkResult) => string) {
    setBusy(true)
    try {
      const result = await api.post<BulkResult>('/leads/bulk', { ids, ...body })
      toast.push('success', describe(result))
      setMode(null)
      onDone()
    } catch (e) {
      toast.push('error', (e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const unchanged = (r: BulkResult) => (r.unchanged ? ` ${leads(r.unchanged)} already were.` : '')
  const submit = () => {
    if (mode === 'assign') {
      if (owner === 'auto') {
        return go({ action: 'auto_assign' }, (r) =>
          `Assigned ${leads(r.changed)}: ${Object.entries(r.by_person ?? {}).map(([p, k]) => `${p} ${k}`).join(', ') || 'none'}.`
          + (r.unchanged ? ` ${leads(r.unchanged)} already had an owner.` : ''))
      }
      return go({ action: 'assign', owner_id: owner ? Number(owner) : null },
        (r) => `${owner ? 'Assigned' : 'Unassigned'} ${leads(r.changed)}.${unchanged(r)}`)
    }
    if (mode === 'status' && status) {
      const label = STATUSES.find((s) => s.key === status)?.label ?? status
      return go({ action: 'status', status, reason }, (r) => `Moved ${leads(r.changed)} to ${label}.${unchanged(r)}`)
    }
    if (mode === 'task') return go({ action: 'task', title, due: due || null }, (r) => `Added the task to ${leads(r.changed)}.`)
    if (mode === 'delete') return go({ action: 'delete', confirm: true }, (r) => `Deleted ${leads(r.changed)}.`)
  }
  const ready =
    (mode === 'assign' && owner !== '__pick__') ||
    (mode === 'status' && !!status && (!NEEDS_REASON.includes(status) || reason.trim().length > 0)) ||
    (mode === 'task' && title.trim().length > 0) ||
    (mode === 'delete' && confirmText.trim() === String(n))

  const tab = (m: Mode, label: string, Icon: any, danger = false) => (
    <button onClick={() => setMode(mode === m ? null : m)} aria-pressed={mode === m}
      className={`btn-sm ${mode === m ? (danger ? 'btn-danger' : 'btn-primary') : 'btn-ghost'}`}>
      <Icon className="h-3.5 w-3.5" /> {label}
    </button>
  )

  return (
    <div className="card mb-3 border-brand-300 p-3" role="region" aria-label="Bulk actions" data-testid="bulk-bar">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-sm font-semibold text-ink-900">{leads(n)} selected</span>
        <span className="mx-1 h-5 w-px bg-hairline" />
        {tab('assign', 'Assign', UserPlus)}
        {tab('status', 'Move to stage', ArrowRightLeft)}
        {tab('task', 'Add task', ListPlus)}
        {tab('delete', 'Delete', Trash2, true)}
        <button onClick={onClear} className="btn-ghost btn-sm ml-auto"><X className="h-3.5 w-3.5" /> Clear selection</button>
      </div>

      {mode && (
        <div className="mt-3 flex flex-wrap items-end gap-2 border-t border-hairline pt-3">
          {mode === 'assign' && (
            <div>
              <label className="label" htmlFor="b_owner">Assign to</label>
              <select id="b_owner" className="input w-64" value={owner} onChange={(e) => setOwner(e.target.value)}>
                <option value="__pick__">Choose…</option>
                <option value="auto">Automatically (fewest open leads)</option>
                <option value="">Nobody (unassign)</option>
                {people.map((p) => <option key={p.id} value={p.id}>{p.full_name || p.email}</option>)}
              </select>
            </div>
          )}
          {mode === 'status' && (
            <>
              <div>
                <label className="label" htmlFor="b_status">Move to</label>
                <select id="b_status" className="input w-48" value={status} onChange={(e) => setStatus(e.target.value as LeadStatus)}>
                  <option value="">Choose a stage…</option>
                  {STATUSES.map((s) => <option key={s.key} value={s.key}>{s.label}</option>)}
                </select>
              </div>
              {status && NEEDS_REASON.includes(status) && (
                <div className="min-w-[16rem] flex-1">
                  <label className="label" htmlFor="b_reason">Reason (applies to all {n})</label>
                  <input id="b_reason" className="input" maxLength={2000} value={reason} onChange={(e) => setReason(e.target.value)}
                    placeholder={status === 'lost' ? 'Season ended / chose a competitor' : 'Spam / not our audience'} />
                </div>
              )}
            </>
          )}
          {mode === 'task' && (
            <>
              <div className="min-w-[16rem] flex-1">
                <label className="label" htmlFor="b_title">Task</label>
                <input id="b_title" className="input" maxLength={300} placeholder="Send the new brochure"
                  value={title} onChange={(e) => setTitle(e.target.value)} />
              </div>
              <div>
                <label className="label" htmlFor="b_due">Due</label>
                <input id="b_due" type="date" className="input" value={due} onChange={(e) => setDue(e.target.value)} />
              </div>
              <p className="w-full text-caption text-ink-500 sm:order-last">Each task goes to that lead's owner.</p>
            </>
          )}
          {mode === 'delete' && (
            <div className="min-w-[16rem] flex-1">
              <label className="label" htmlFor="b_confirm">
                Deletes {leads(n)} and their timelines for good. Type <strong>{n}</strong> to confirm.
              </label>
              <input id="b_confirm" className="input w-40" inputMode="numeric" value={confirmText}
                onChange={(e) => setConfirmText(e.target.value)} />
            </div>
          )}
          <button onClick={submit} disabled={busy || !ready} className={mode === 'delete' ? 'btn-danger' : 'btn-primary'}>
            {busy ? <Spinner /> : null} {mode === 'delete' ? `Delete ${leads(n)}` : `Apply to ${leads(n)}`}
          </button>
        </div>
      )}
    </div>
  )
}
