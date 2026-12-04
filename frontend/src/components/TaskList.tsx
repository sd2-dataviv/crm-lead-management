import { useState } from 'react'
import { Check, ChevronDown, ChevronRight, ListTodo, Pencil, Plus, RotateCcw, Trash2, X } from 'lucide-react'
import { api, type LeadDetail, type Task } from '../lib/api'
import { useAuth } from '../lib/auth'
import { usePeople } from '../lib/people'
import { relativeTime } from '../lib/format'
import { DueChip, Spinner, useToast } from './ui'

/** Open tasks first, soonest due first; undated last. */
export function byDue(a: Task, b: Task) {
  if (!a.due !== !b.due) return a.due ? -1 : 1
  return (a.due ?? '').localeCompare(b.due ?? '') || a.id - b.id
}

type Choice = { id: number | null; label: string }

/** Who a task on this lead can go to: an admin may pick anyone who can see the
 *  lead; a user, themselves or the lead's owner. */
function useAssignees(lead: LeadDetail): Choice[] | null {
  const { user, isAdmin } = useAuth()
  const people = usePeople()
  if (isAdmin) {
    const can = people.filter((p) => p.role === 'admin' || p.id === lead.owner_id || p.id === lead.created_by_id)
    return [{ id: null, label: 'Nobody yet' }, ...can.map((p) => ({ id: p.id, label: p.full_name || p.email || `#${p.id}` }))]
  }
  if (!user || !lead.owner_id || lead.owner_id === user.id) return null // nothing to choose
  return [{ id: lead.owner_id, label: lead.owner_name }, { id: user.id, label: 'Me' }]
}

export default function TaskList({
  lead, closed, onChanged,
}: { lead: LeadDetail; closed: boolean; onChanged: (updated: LeadDetail) => void }) {
  const toast = useToast()
  const assignees = useAssignees(lead)
  const [busy, setBusy] = useState<string | null>(null)
  const [adding, setAdding] = useState(false)
  const [editing, setEditing] = useState<number | null>(null)
  const [showDone, setShowDone] = useState(false)

  const open = lead.tasks.filter((t) => !t.done_at).sort(byDue)
  const done = lead.tasks.filter((t) => t.done_at).sort((a, b) => (b.done_at ?? '').localeCompare(a.done_at ?? ''))

  async function call(key: string, fn: () => Promise<LeadDetail>, message?: string) {
    setBusy(key)
    try {
      onChanged(await fn())
      if (message) toast.push('success', message)
      return true
    } catch (e) {
      toast.push('error', (e as Error).message)
      return false
    } finally {
      setBusy(null)
    }
  }

  const base = `/leads/${lead.id}/tasks`
  const tick = (t: Task, value: boolean) =>
    call(`done-${t.id}`, () => api.patch(`${base}/${t.id}`, { done: value }), value ? 'Task done.' : 'Task reopened.')
  const remove = (t: Task) =>
    window.confirm(`Remove the task "${t.title}"?`) && call(`del-${t.id}`, () => api.del(`${base}/${t.id}`), 'Task removed.')

  return (
    <section aria-labelledby="tasks-heading" data-testid="lead-tasks">
      <div className="mb-2 flex items-center justify-between gap-2">
        <p id="tasks-heading" className="label mb-0 flex items-center gap-1.5">
          <ListTodo className="h-3.5 w-3.5" /> Tasks {open.length > 0 && <span className="text-ink-400">({open.length})</span>}
        </p>
        {!adding && (
          <button className="btn-ghost btn-sm" onClick={() => setAdding(true)}>
            <Plus className="h-3.5 w-3.5" /> Add task
          </button>
        )}
      </div>
      {closed && open.length > 0 && (
        <p className="mb-2 text-caption text-ink-500">This lead is closed, so its open tasks are not counted as due.</p>
      )}

      {adding && (
        <TaskForm assignees={assignees} busy={busy === 'add'} submitLabel="Add"
          onCancel={() => setAdding(false)}
          onSubmit={async (body) => {
            if (await call('add', () => api.post(base, body), 'Task added.')) setAdding(false)
          }} />
      )}

      {open.length === 0 && !adding ? (
        <p className="rounded-lg border border-dashed border-hairline px-3 py-3 text-sm text-ink-500">
          Nothing to do yet. Add a task to set the next follow-up.
        </p>
      ) : (
        <ul className="divide-y divide-hairline rounded-lg border border-hairline">
          {open.map((t, i) => editing === t.id ? (
            <li key={t.id} className="p-2">
              <TaskForm task={t} assignees={assignees} busy={busy === `edit-${t.id}`} submitLabel="Save"
                onCancel={() => setEditing(null)}
                onSubmit={async (body) => {
                  if (await call(`edit-${t.id}`, () => api.patch(`${base}/${t.id}`, body), 'Task saved.')) setEditing(null)
                }} />
            </li>
          ) : (
            <li key={t.id} className="flex items-start gap-2.5 px-3 py-2">
              <button onClick={() => tick(t, true)} disabled={!!busy} aria-label={`Mark "${t.title}" done`}
                className="mt-0.5 grid h-4 w-4 shrink-0 place-items-center rounded border border-ink-300 text-transparent transition-colors hover:border-emerald-500 hover:text-emerald-500">
                {busy === `done-${t.id}` ? <Spinner className="h-3 w-3" /> : <Check className="h-3 w-3" />}
              </button>
              <div className="min-w-0 flex-1">
                <p className="break-words text-sm text-ink-800">
                  {t.title}
                  {i === 0 && <span className="ml-1.5 text-caption text-ink-400">next</span>}
                </p>
                <div className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-caption text-ink-500">
                  {t.due ? <DueChip date={t.due} /> : <span>No due date</span>}
                  <span>{t.assignee_name ? `for ${t.assignee_name}` : 'nobody yet'}</span>
                </div>
              </div>
              <button className="rounded p-1 text-ink-400 hover:bg-ink-100 hover:text-ink-700" onClick={() => setEditing(t.id)}
                aria-label={`Edit "${t.title}"`}><Pencil className="h-3.5 w-3.5" /></button>
              <button className="rounded p-1 text-ink-400 hover:bg-ink-100 hover:text-red-600" onClick={() => remove(t)}
                disabled={!!busy} aria-label={`Remove "${t.title}"`}><Trash2 className="h-3.5 w-3.5" /></button>
            </li>
          ))}
        </ul>
      )}

      {done.length > 0 && (
        <div className="mt-2">
          <button className="flex items-center gap-1 text-caption text-ink-500 hover:text-ink-800" onClick={() => setShowDone((v) => !v)}
            aria-expanded={showDone}>
            {showDone ? <ChevronDown className="h-3 w-3" /> : <ChevronRight className="h-3 w-3" />} {done.length} done
          </button>
          {showDone && (
            <ul className="mt-1 space-y-1">
              {done.map((t) => (
                <li key={t.id} className="flex items-center gap-2 px-1 text-sm text-ink-500">
                  <Check className="h-3.5 w-3.5 shrink-0 text-emerald-500" />
                  <span className="min-w-0 flex-1 truncate line-through">{t.title}</span>
                  <span className="shrink-0 text-caption">{t.done_by_label} · {relativeTime(t.done_at)}</span>
                  <button className="rounded p-1 text-ink-400 hover:bg-ink-100 hover:text-ink-700" onClick={() => tick(t, false)}
                    disabled={!!busy} aria-label={`Reopen "${t.title}"`}><RotateCcw className="h-3 w-3" /></button>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </section>
  )
}

function TaskForm({
  task, assignees, busy, submitLabel, onSubmit, onCancel,
}: {
  task?: Task; assignees: Choice[] | null; busy: boolean; submitLabel: string
  onSubmit: (body: Record<string, unknown>) => void; onCancel: () => void
}) {
  const [title, setTitle] = useState(task?.title ?? '')
  const [due, setDue] = useState(task?.due ?? '')
  const [assignee, setAssignee] = useState<string>(task ? String(task.assignee_id ?? '') : 'default')
  const submit = () => {
    if (!title.trim()) return
    const body: Record<string, unknown> = { title: title.trim(), due: due || null }
    if (assignee !== 'default') body.assignee_id = assignee === '' ? null : Number(assignee)
    onSubmit(body)
  }
  return (
    <div className="card-inset mb-2 space-y-2 p-2.5">
      <input className="input" autoFocus aria-label="Task" placeholder="Send the brochure" maxLength={300}
        value={title} onChange={(e) => setTitle(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && submit()} />
      <div className="flex flex-wrap items-center gap-2">
        <input type="date" className="input h-8 w-auto py-0 text-sm" aria-label="Due date" value={due}
          onChange={(e) => setDue(e.target.value)} />
        {assignees && (
          <select className="input h-8 w-auto py-0 text-sm" aria-label="For" value={assignee}
            onChange={(e) => setAssignee(e.target.value)}>
            {!task && <option value="default">For the lead's owner</option>}
            {assignees.map((a) => <option key={a.id ?? 'none'} value={a.id ?? ''}>{a.label}</option>)}
          </select>
        )}
        <span className="ml-auto flex gap-1.5">
          <button className="btn-ghost btn-sm" onClick={onCancel}><X className="h-3.5 w-3.5" /> Cancel</button>
          <button className="btn-primary btn-sm" disabled={busy || !title.trim()} onClick={submit}>
            {busy ? <Spinner className="h-3 w-3" /> : null} {submitLabel}
          </button>
        </span>
      </div>
    </div>
  )
}
