import { useEffect, useMemo, useState } from 'react'
import { ScrollText } from 'lucide-react'
import { type AuditPage } from '../lib/api'
import { useApi } from '../lib/useApi'
import { usePeople } from '../lib/people'
import { dateTime, relativeTime } from '../lib/format'
import { EmptyState, ErrorState, LoadingBlock, PageHeader } from '../components/ui'

const PAGE_SIZE = 50

/** Plain words for the dotted action names. Unknown ones show as they are. */
const ACTION_LABELS: Record<string, string> = {
  'lead.view': 'Viewed a lead',
  'lead.export': 'Exported leads',
  'lead.import': 'Imported leads',
  'lead.delete': 'Deleted a lead',
  'lead.erase': 'Erased a lead (request)',
  'lead.personal_data_export': 'Downloaded personal data',
  'lead.assign': 'Assigned a lead',
  'lead.consent': 'Changed consent',
  'intake.batch': 'Intake',
  'intake_key.create': 'Created an intake key',
  'intake_key.rotate': 'Rotated an intake key',
  'intake_key.revoke': 'Revoked an intake key',
  'settings.update': 'Changed settings',
  'privacy.unblock': 'Lifted an erasure block',
  'auth.sign_in': 'Signed in',
  'auth.forbidden': 'Refused (admin only)',
  'backup.request': 'Asked for a backup',
  'backup.download': 'Downloaded a backup',
  'backup.upload': 'Uploaded a backup',
  'backup.restore': 'Asked for a restore',
  'backup.restored': 'Restore finished',
}
const GROUPS = [
  { key: '', label: 'Everything' },
  { key: 'lead', label: 'Leads' },
  { key: 'auth', label: 'Sign-in & refusals' },
  { key: 'intake', label: 'Intake' },
  { key: 'intake_key', label: 'Intake keys' },
  { key: 'settings', label: 'Settings' },
  { key: 'privacy', label: 'Privacy' },
  { key: 'backup', label: 'Backups' },
]
const SENSITIVE = new Set(['lead.export', 'lead.delete', 'lead.erase', 'lead.personal_data_export', 'auth.forbidden',
  'intake_key.revoke', 'backup.download', 'backup.restore', 'backup.restored', 'privacy.unblock'])

export default function Audit() {
  const [group, setGroup] = useState('')
  const [action, setAction] = useState('')
  const [actor, setActor] = useState('')
  const [since, setSince] = useState('')
  const [page, setPage] = useState(0)
  const people = usePeople()
  const { data: actions } = useApi<string[]>('/audit/actions')

  useEffect(() => setPage(0), [group, action, actor, since])

  const qs = useMemo(() => {
    const q = new URLSearchParams({ limit: String(PAGE_SIZE), offset: String(page * PAGE_SIZE) })
    if (action || group) q.set('action', action || group)
    if (actor) q.set('actor_id', actor)
    if (since) q.set('since', `${since}T00:00:00`)
    return q.toString()
  }, [group, action, actor, since, page])
  const { data, loading, error, refetch } = useApi<AuditPage>(`/audit?${qs}`)

  const groupActions = (actions ?? []).filter((a) => !group || a.startsWith(`${group}.`))

  return (
    <div>
      <PageHeader title="Audit log"
        subtitle="Who viewed, exported, imported, deleted or erased what, and every admin change. It holds record numbers, never people's details." />

      <div className="mb-4 flex flex-wrap items-center gap-2">
        <select className="input w-auto" aria-label="Kind of event" value={group}
          onChange={(e) => { setGroup(e.target.value); setAction('') }}>
          {GROUPS.map((g) => <option key={g.key} value={g.key}>{g.label}</option>)}
        </select>
        <select className="input w-auto" aria-label="Action" value={action} onChange={(e) => setAction(e.target.value)}>
          <option value="">Any action</option>
          {groupActions.map((a) => <option key={a} value={a}>{ACTION_LABELS[a] ?? a}</option>)}
        </select>
        <select className="input w-auto" aria-label="Who" value={actor} onChange={(e) => setActor(e.target.value)}>
          <option value="">Anyone</option>
          {people.map((p) => <option key={p.id} value={p.id}>{p.full_name || p.email}</option>)}
        </select>
        <label className="flex items-center gap-2 text-sm text-ink-600">
          Since <input type="date" className="input w-auto" value={since} onChange={(e) => setSince(e.target.value)} />
        </label>
      </div>

      {loading && !data && <LoadingBlock rows={6} />}
      {error ? <ErrorState error={error} onRetry={refetch} /> : null}
      {data && data.items.length === 0 && (
        <EmptyState icon={ScrollText} title="Nothing recorded" body="No events match these filters." />
      )}
      {data && data.items.length > 0 && (
        <div className="card overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-hairline text-left text-caption text-ink-500">
                <th className="px-4 py-2.5 font-medium">When</th>
                <th className="px-4 py-2.5 font-medium">Who</th>
                <th className="px-4 py-2.5 font-medium">What</th>
                <th className="px-4 py-2.5 font-medium">Details</th>
                <th className="px-4 py-2.5 font-medium">Reference</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-hairline">
              {data.items.map((e) => (
                <tr key={e.id} className="align-top">
                  <td className="whitespace-nowrap px-4 py-2.5 text-ink-600" title={dateTime(e.occurred_at)}>
                    {relativeTime(e.occurred_at)}
                  </td>
                  <td className="px-4 py-2.5 text-ink-900">{e.actor_label}</td>
                  <td className="whitespace-nowrap px-4 py-2.5">
                    <span className={`chip ${SENSITIVE.has(e.action) ? 'bg-amber-500/15 text-amber-700 dark:text-amber-300' : 'bg-ink-100 text-ink-600'}`}>
                      {ACTION_LABELS[e.action] ?? e.action}
                    </span>
                  </td>
                  <td className="px-4 py-2.5 text-ink-700">
                    {e.summary || (e.target_type ? `${e.target_type} #${e.target_id ?? ''}` : '')}
                    {e.detail?.reason && <p className="text-caption text-ink-500">Reason: {e.detail.reason}</p>}
                  </td>
                  <td className="px-4 py-2.5 font-mono text-caption text-ink-400" title={e.ip ? `From ${e.ip}` : undefined}>
                    {e.request_id}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <div className="flex items-center justify-between border-t border-hairline px-4 py-2.5 text-sm text-ink-500">
            <span>{data.offset + 1}–{data.offset + data.items.length} of {data.total}</span>
            <div className="flex gap-2">
              <button className="btn-ghost btn-sm" disabled={page === 0} onClick={() => setPage((p) => p - 1)}>Newer</button>
              <button className="btn-ghost btn-sm" disabled={data.offset + data.items.length >= data.total}
                onClick={() => setPage((p) => p + 1)}>Older</button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
