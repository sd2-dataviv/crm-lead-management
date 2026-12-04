import { useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { Check, CheckSquare, RotateCcw } from 'lucide-react'
import { api, type TaskPage, type TaskWithLead } from '../lib/api'
import { useAuth } from '../lib/auth'
import { usePeople } from '../lib/people'
import { useApi } from '../lib/useApi'
import { localToday, relativeTime } from '../lib/format'
import {
  DueChip, EmptyState, ErrorState, LoadingBlock, PageHeader, Spinner, StatusChip, useToast,
} from '../components/ui'
import LeadModal from '../components/LeadModal'

const VIEWS: { key: string; label: string; count?: string }[] = [
  { key: '', label: 'All open', count: 'all' },
  { key: 'overdue', label: 'Overdue', count: 'overdue' },
  { key: 'today', label: 'Today', count: 'today' },
  { key: 'week', label: 'Next 7 days', count: 'week' },
  { key: 'none', label: 'No date', count: 'none' },
  { key: 'done', label: 'Done lately' },
]
const EMPTY: Record<string, string> = {
  '': 'Nothing open. Tasks you add on a lead show up here.',
  overdue: 'Nothing overdue.',
  today: 'Nothing due today.',
  week: 'Nothing due in the next 7 days.',
  none: 'Every open task has a due date.',
  done: 'Nothing ticked off in the last 14 days.',
}

export default function Tasks() {
  const [params, setParams] = useSearchParams()
  const view = params.get('view') ?? ''
  const assignee = params.get('for') ?? 'me'
  const openId = Number(params.get('lead')) || null
  const { isAdmin } = useAuth()
  const people = usePeople()
  const toast = useToast()
  const [busy, setBusy] = useState<number | null>(null)

  const today = localToday()
  const qs = new URLSearchParams({ assignee, today })
  if (view === 'done') qs.set('done', 'true')
  else if (view) qs.set('due', view)
  const list = useApi<TaskPage>(`/tasks?${qs}`)
  // The counts come from the open list, whichever view is showing.
  const counts = useApi<TaskPage>(view ? `/tasks?assignee=${assignee}&today=${today}&limit=1` : null)
  const tally = (view ? counts.data : list.data)?.counts ?? {}
  const reload = () => { list.refetch(); counts.refetch() }

  const set = (key: string, value: string) => setParams((prev) => {
    const next = new URLSearchParams(prev)
    if (value) next.set(key, value); else next.delete(key)
    return next
  }, { replace: true })

  async function tick(t: TaskWithLead, done: boolean) {
    setBusy(t.id)
    try {
      await api.patch(`/leads/${t.lead_id}/tasks/${t.id}`, { done })
      toast.push('success', done ? `Done: ${t.title}` : `Reopened: ${t.title}`)
      reload()
    } catch (e) {
      toast.push('error', (e as Error).message)
    } finally {
      setBusy(null)
    }
  }

  const data = list.data
  const whose = assignee === 'me' ? 'yours' : assignee === 'all' ? "everyone's" : assignee === 'unassigned' ? "nobody's" : 'theirs'

  return (
    <>
      <PageHeader
        title="Tasks"
        subtitle="Follow-ups across your leads, soonest first. A lead's next action is its earliest open task."
        actions={isAdmin ? (
          <select className="input w-auto" aria-label="Whose tasks" value={assignee} onChange={(e) => set('for', e.target.value === 'me' ? '' : e.target.value)}>
            <option value="me">My tasks</option>
            <option value="all">Everyone's</option>
            <option value="unassigned">Nobody's yet</option>
            {people.map((p) => <option key={p.id} value={p.id}>{p.full_name || p.email}</option>)}
          </select>
        ) : undefined}
      />

      <div className="mb-4 flex flex-wrap gap-1 card-inset p-1" role="group" aria-label="Which tasks">
        {VIEWS.map((v) => {
          const n = v.count ? tally[v.count] : undefined
          return (
            <button key={v.key} onClick={() => set('view', v.key)} aria-pressed={view === v.key}
              className={`rounded-lg px-3 py-1.5 text-sm transition-colors ${
                view === v.key ? 'bg-brand-500 text-white' : 'text-ink-600 hover:bg-ink-100'
              }`}>
              {v.label}
              {n ? <span className={`nums ml-1.5 text-xs ${v.key === 'overdue' && view !== v.key ? 'font-semibold text-red-600' : 'opacity-70'}`}>{n}</span> : null}
            </button>
          )
        })}
      </div>

      {list.loading && !data && <div className="card"><LoadingBlock label="Loading tasks…" rows={4} /></div>}
      {list.error ? <ErrorState error={list.error} onRetry={list.refetch} /> : null}

      {data && data.items.length === 0 && (
        <div className="card">
          <EmptyState icon={CheckSquare} title={view === 'done' ? 'Nothing done lately' : 'All clear'} body={EMPTY[view] ?? ''} />
        </div>
      )}

      {data && data.items.length > 0 && (
        <div className={`card overflow-hidden transition-opacity ${list.loading ? 'opacity-60' : ''}`}>
          <ul className="divide-y divide-hairline" data-testid="task-list">
            {data.items.map((t) => (
              <li key={t.id} className="flex items-start gap-3 px-4 py-3">
                {view === 'done' ? (
                  <button onClick={() => tick(t, false)} disabled={busy !== null} aria-label={`Reopen "${t.title}"`}
                    className="mt-0.5 rounded p-0.5 text-ink-400 hover:bg-ink-100 hover:text-ink-700">
                    {busy === t.id ? <Spinner className="h-3.5 w-3.5" /> : <RotateCcw className="h-3.5 w-3.5" />}
                  </button>
                ) : (
                  <button onClick={() => tick(t, true)} disabled={busy !== null} aria-label={`Mark "${t.title}" done`}
                    className="mt-0.5 grid h-[18px] w-[18px] shrink-0 place-items-center rounded border border-ink-300 text-transparent transition-colors hover:border-emerald-500 hover:text-emerald-500">
                    {busy === t.id ? <Spinner className="h-3 w-3" /> : <Check className="h-3 w-3" />}
                  </button>
                )}
                <div className="min-w-0 flex-1">
                  <p className={`break-words text-sm ${view === 'done' ? 'text-ink-500 line-through' : 'text-ink-900'}`}>{t.title}</p>
                  <p className="mt-0.5 text-caption text-ink-500">
                    <button className="font-medium text-ink-700 hover:underline" onClick={() => set('lead', String(t.lead.id))}>
                      {t.lead.name || `Lead #${t.lead.id}`}
                    </button>
                    {t.lead.company && <> · {t.lead.company}</>}
                    {assignee !== 'me' && <> · {t.assignee_name ? `for ${t.assignee_name}` : 'nobody yet'}</>}
                    {view === 'done' && <> · done by {t.done_by_label} {relativeTime(t.done_at)}</>}
                  </p>
                </div>
                <div className="flex shrink-0 items-center gap-2">
                  <StatusChip status={t.lead.status} />
                  {view !== 'done' && (t.due ? <DueChip date={t.due} /> : <span className="text-caption text-ink-400">No date</span>)}
                </div>
              </li>
            ))}
          </ul>
          <p className="border-t border-hairline px-4 py-2.5 text-sm text-ink-500">
            {view === 'done'
              ? `${data.items.length} done in the last 14 days (${whose})`
              : `${data.items.length} of ${data.total} open task${data.total === 1 ? '' : 's'} (${whose}), on open leads`}
          </p>
        </div>
      )}

      {openId != null && (
        <LeadModal key={openId} leadId={openId} onClose={() => set('lead', '')} onChanged={reload}
          onOpenLead={(id) => set('lead', String(id))} />
      )}
    </>
  )
}
