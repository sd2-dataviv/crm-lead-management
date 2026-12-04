import { useState } from 'react'
import { Plus } from 'lucide-react'
import { api, ApiError, type LeadDetail } from '../lib/api'
import { CURRENCY, SOURCE_LABELS } from '../lib/format'
import { useAuth } from '../lib/auth'
import { usePeople } from '../lib/people'
import { InlineNotice, Modal, Spinner, useToast } from './ui'

const MANUAL_SOURCES = ['manual', 'referral', 'event', 'email', 'web_form']

export default function AddLeadModal({
  onClose, onCreated, onOpenExisting,
}: { onClose: () => void; onCreated: (lead: LeadDetail) => void; onOpenExisting: (id: number) => void }) {
  const toast = useToast()
  const { isAdmin } = useAuth()
  const people = usePeople()
  const [form, setForm] = useState({
    name: '', email: '', phone: '', company: '', location: '', platform: '', handle: '',
    source: 'manual', interest: '', message: '', owner_id: '', score: '50', value_estimate: '',
  })
  const [busy, setBusy] = useState(false)
  /** id is null when the existing lead belongs to someone else. */
  const [duplicate, setDuplicate] = useState<{ id: number | null; message: string } | null>(null)

  const set = (k: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>) => {
    setForm((f) => ({ ...f, [k]: e.target.value }))
    setDuplicate(null)
  }

  async function create(allowDuplicate = false) {
    if (!form.name.trim()) return
    setBusy(true)
    try {
      const { owner_id, ...rest } = form
      const lead = await api.post<LeadDetail>(`/leads${allowDuplicate ? '?allow_duplicate=true' : ''}`, {
        ...rest,
        // A user's new lead is theirs; only an admin picks someone else.
        owner_id: isAdmin && owner_id ? Number(owner_id) : null,
        score: Number(form.score) || 0,
        value_estimate: form.value_estimate === '' ? null : Number(form.value_estimate),
      })
      toast.push('success', 'Lead added.')
      onCreated(lead)
    } catch (e) {
      if (e instanceof ApiError && e.status === 409 && e.data) {
        setDuplicate({ id: e.data.duplicate_id ?? null, message: e.message })
      } else {
        toast.push('error', (e as Error).message)
      }
    } finally {
      setBusy(false)
    }
  }

  return (
    <Modal
      open onClose={onClose} title="Add a lead"
      subtitle="For someone who reached out off-platform — a call, an event, a referral."
      footer={
        <>
          <button onClick={onClose} className="btn-ghost">Cancel</button>
          <button onClick={() => create()} disabled={busy || !form.name.trim()} className="btn-primary">
            {busy ? <Spinner /> : <Plus className="h-4 w-4" />} Add lead
          </button>
        </>
      }
    >
      <form className="grid gap-4 sm:grid-cols-2" onSubmit={(e) => { e.preventDefault(); create() }}>
        {duplicate && (
          <div className="sm:col-span-2">
            <InlineNotice tone="warn">
              <p>{duplicate.message}</p>
              <div className="mt-2 flex gap-2">
                {duplicate.id !== null && (
                  <button type="button" onClick={() => onOpenExisting(duplicate.id!)} className="btn-ghost btn-sm">Open the existing lead</button>
                )}
                <button type="button" onClick={() => create(true)} disabled={busy} className="btn-ghost btn-sm">Add anyway</button>
              </div>
            </InlineNotice>
          </div>
        )}
        <div className="sm:col-span-2">
          <label className="label" htmlFor="n_name">Name *</label>
          <input id="n_name" autoFocus required maxLength={200} className="input" value={form.name} onChange={set('name')} />
        </div>
        <div>
          <label className="label" htmlFor="n_email">Email</label>
          <input id="n_email" type="email" className="input" value={form.email} onChange={set('email')} />
        </div>
        <div>
          <label className="label" htmlFor="n_phone">Phone</label>
          <input id="n_phone" className="input" value={form.phone} onChange={set('phone')} />
        </div>
        <div>
          <label className="label" htmlFor="n_company">Company</label>
          <input id="n_company" className="input" value={form.company} onChange={set('company')} />
        </div>
        <div>
          <label className="label" htmlFor="n_loc">Location</label>
          <input id="n_loc" className="input" value={form.location} onChange={set('location')} />
        </div>
        <div>
          <label className="label" htmlFor="n_source">How did they reach you?</label>
          <select id="n_source" className="input" value={form.source} onChange={set('source')}>
            {MANUAL_SOURCES.map((s) => <option key={s} value={s}>{SOURCE_LABELS[s]}</option>)}
          </select>
        </div>
        <div>
          <label className="label" htmlFor="n_plat">Platform</label>
          <select id="n_plat" className="input" value={form.platform} onChange={set('platform')}>
            <option value="">Off-platform</option>
            <option value="facebook">Facebook</option>
            <option value="instagram">Instagram</option>
            <option value="linkedin">LinkedIn</option>
          </select>
        </div>
        {form.platform && (
          <div className="sm:col-span-2">
            <label className="label" htmlFor="n_handle">Handle on {form.platform}</label>
            <input id="n_handle" className="input" placeholder="@username" value={form.handle} onChange={set('handle')} />
          </div>
        )}
        <div className="sm:col-span-2">
          <label className="label" htmlFor="n_interest">What are they interested in?</label>
          <input id="n_interest" maxLength={300} className="input" value={form.interest} onChange={set('interest')} />
        </div>
        <div className="sm:col-span-2">
          <label className="label" htmlFor="n_msg">What did they say?</label>
          <textarea id="n_msg" rows={3} className="input resize-y" value={form.message} onChange={set('message')} />
        </div>
        <div>
          <label className="label" htmlFor="n_score">Intent score (0–100)</label>
          <input id="n_score" type="number" min={0} max={100} className="input" value={form.score} onChange={set('score')} />
        </div>
        <div>
          <label className="label" htmlFor="n_value">Estimated value ({CURRENCY})</label>
          <input id="n_value" type="number" min={0} className="input" value={form.value_estimate} onChange={set('value_estimate')} />
        </div>
        {isAdmin && (
          <div className="sm:col-span-2">
            <label className="label" htmlFor="n_owner">Owner</label>
            <select id="n_owner" className="input" value={form.owner_id} onChange={set('owner_id')}>
              <option value="">Unassigned</option>
              {people.map((p) => <option key={p.id} value={p.id}>{p.full_name || p.email}</option>)}
            </select>
          </div>
        )}
        {/* Lets Enter submit from any field. */}
        <button type="submit" hidden />
      </form>
    </Modal>
  )
}
