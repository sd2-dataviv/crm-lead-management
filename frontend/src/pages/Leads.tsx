import { useEffect, useMemo, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { ArrowDown, ArrowUp, Download, Plus, Search, Upload, Users, X } from 'lucide-react'
import { api, type LeadPage, type Summary } from '../lib/api'
import { useAuth } from '../lib/auth'
import { usePeople } from '../lib/people'
import { useApi } from '../lib/useApi'
import { SOURCE_LABELS, STATUSES, localToday, money, relativeTime } from '../lib/format'
import {
  DueChip, EmptyState, ErrorState, LoadingBlock, PageHeader, PlatformBadge, ScoreBar, StatusChip, Spinner, useToast,
} from '../components/ui'
import LeadModal from '../components/LeadModal'
import AddLeadModal from '../components/AddLeadModal'
import ImportModal from '../components/ImportModal'

const PAGE_SIZE = 50
const DUE_LABELS: Record<string, string> = { overdue: 'Overdue follow-ups', today: 'Due today', week: 'Due this week' }

type SortKey = 'score' | 'created_at' | 'name' | 'value_estimate' | 'next_action_due'
const COLUMNS: { label: string; sort?: SortKey; first?: 'asc' | 'desc' }[] = [
  { label: 'Name', sort: 'name', first: 'asc' },
  { label: 'From' },
  { label: 'Interest' },
  { label: 'Intent', sort: 'score', first: 'desc' },
  { label: 'Status' },
  { label: 'Owner' },
  { label: 'Next action', sort: 'next_action_due', first: 'asc' },
  { label: 'Value', sort: 'value_estimate', first: 'desc' },
  { label: 'Added', sort: 'created_at', first: 'desc' },
]

export default function Leads() {
  // Stage and follow-up filters live in the URL so the dashboard can link to them.
  const [params, setParams] = useSearchParams()
  const status = params.get('status') ?? ''
  const due = params.get('due') ?? ''
  // ...and so is the open lead, which makes a lead something you can link to.
  const openId = Number(params.get('lead')) || null

  const [searchText, setSearchText] = useState('')
  const [search, setSearch] = useState('')
  const [owner, setOwner] = useState('')
  const [sort, setSort] = useState<{ key: SortKey; order: 'asc' | 'desc' }>({ key: 'score', order: 'desc' })
  const [page, setPage] = useState(0)
  const [dialog, setDialog] = useState<'add' | 'import' | null>(null)
  const [exporting, setExporting] = useState(false)
  const { isAdmin } = useAuth()
  const people = usePeople()
  const toast = useToast()

  // Wait for a pause in typing before querying.
  useEffect(() => {
    const t = setTimeout(() => setSearch(searchText.trim()), 300)
    return () => clearTimeout(t)
  }, [searchText])
  useEffect(() => setPage(0), [status, due, search, owner, sort])

  const today = localToday()
  const filterQs = useMemo(() => {
    const qs = new URLSearchParams()
    if (status) qs.set('status', status)
    if (due) { qs.set('due', due); qs.set('today', today) }
    if (search) qs.set('search', search)
    if (owner === '__none__') qs.set('unassigned', 'true')
    else if (owner) qs.set('owner_id', owner)
    qs.set('sort', sort.key)
    qs.set('order', sort.order)
    return qs.toString()
  }, [status, due, today, search, owner, sort])

  const list = useApi<LeadPage>(`/leads?${filterQs}&limit=${PAGE_SIZE}&offset=${page * PAGE_SIZE}`)
  const summary = useApi<Summary>(`/leads/summary?today=${today}`)
  const reload = () => { list.refetch(); summary.refetch() }

  const setParam = (key: string, value: string) => {
    const next = new URLSearchParams(params)
    if (value) next.set(key, value); else next.delete(key)
    setParams(next, { replace: true })
  }
  const setOpenId = (id: number | null) => {
    const next = new URLSearchParams(params)
    if (id) next.set('lead', String(id)); else next.delete('lead')
    setParams(next)
  }
  const toggleSort = (key: SortKey, first: 'asc' | 'desc') =>
    setSort((s) => (s.key === key ? { key, order: s.order === 'asc' ? 'desc' : 'asc' } : { key, order: first }))

  async function exportCsv() {
    setExporting(true)
    try {
      await api.download(`/leads/export?${filterQs}`, `leads-${today}.csv`)
    } catch (e) {
      toast.push('error', (e as Error).message)
    } finally {
      setExporting(false)
    }
  }
  const filtered = !!(status || due || search || owner)
  const data = list.data
  const lastPage = data ? Math.max(0, Math.ceil(data.total / PAGE_SIZE) - 1) : 0

  return (
    <>
      <PageHeader
        title="Leads"
        subtitle="People who showed buying intent. The score is a machine's read; you decide who qualifies."
        actions={
          <>
            {isAdmin && (
              <>
                <button
                  onClick={exportCsv} className="btn-ghost" disabled={!data?.total || exporting}
                  title="Download every lead matching the current filters"
                >
                  {exporting ? <Spinner /> : <Download className="h-4 w-4" />} Export
                </button>
                <button onClick={() => setDialog('import')} className="btn-ghost"><Upload className="h-4 w-4" /> Import</button>
              </>
            )}
            <button onClick={() => setDialog('add')} className="btn-primary"><Plus className="h-4 w-4" /> Add lead</button>
          </>
        }
      />

      <div className="mb-4 flex flex-wrap items-center gap-2">
        <div className="flex flex-wrap gap-1 card-inset p-1" role="group" aria-label="Filter by stage">
          {[{ key: '', label: 'All' }, ...STATUSES].map((t) => {
            const count = t.key ? summary.data?.by_status[t.key] : summary.data?.total
            return (
              <button
                key={t.key} onClick={() => setParam('status', t.key)} aria-pressed={status === t.key}
                className={`rounded-lg px-3 py-1.5 text-sm transition-colors ${
                  status === t.key ? 'bg-brand-500 text-white' : 'text-ink-600 hover:bg-ink-100'
                }`}
              >
                {t.label}
                {count ? <span className="nums ml-1.5 text-xs opacity-70">{count}</span> : null}
              </button>
            )
          })}
        </div>

        <div className="ml-auto flex flex-wrap items-center gap-2">
          <select className="input w-auto" aria-label="Filter by follow-up" value={due} onChange={(e) => setParam('due', e.target.value)}>
            <option value="">Any follow-up</option>
            {Object.entries(DUE_LABELS).map(([k, label]) => <option key={k} value={k}>{label}</option>)}
          </select>
          {isAdmin && (
            <select className="input w-auto" aria-label="Filter by owner" value={owner} onChange={(e) => setOwner(e.target.value)}>
              <option value="">Any owner</option>
              <option value="__none__">Unassigned</option>
              {people.map((p) => <option key={p.id} value={p.id}>{p.full_name || p.email}</option>)}
            </select>
          )}
          <div className="relative">
            <Search className="pointer-events-none absolute left-2.5 top-1/2 z-10 h-4 w-4 -translate-y-1/2 text-ink-400" />
            <input
              className="input w-60 pl-8 pr-8" placeholder="Name, email, company, message…" aria-label="Search leads"
              value={searchText} onChange={(e) => setSearchText(e.target.value)}
            />
            {searchText && (
              <button onClick={() => setSearchText('')} className="absolute right-2 top-1/2 z-10 -translate-y-1/2 text-ink-400 hover:text-ink-700" aria-label="Clear search">
                <X className="h-4 w-4" />
              </button>
            )}
          </div>
        </div>
      </div>

      {list.loading && !data && <div className="card"><LoadingBlock label="Loading leads…" rows={4} /></div>}
      {list.error ? <ErrorState error={list.error} onRetry={list.refetch} /> : null}

      {data && data.total === 0 && (
        <div className="card">
          <EmptyState
            icon={Users}
            title={filtered ? 'No leads match' : 'No leads yet'}
            body={filtered
              ? 'Try clearing the filters or the search.'
              : 'Add someone by hand, import a CSV, or connect another system to the intake endpoint.'}
            action={filtered
              ? <button onClick={() => { setParams({}, { replace: true }); setSearchText(''); setOwner('') }} className="btn-ghost btn-sm">Clear filters</button>
              : <button onClick={() => setDialog('add')} className="btn-primary btn-sm"><Plus className="h-3 w-3" /> Add a lead</button>}
          />
        </div>
      )}

      {data && data.total > 0 && (
        <div className={`card overflow-hidden transition-opacity ${list.loading ? 'opacity-60' : ''}`}>
          <div className="overflow-x-auto">
            <table className="w-full min-w-[980px] text-sm">
              <thead className="border-b border-hairline bg-ink-50 text-left">
                <tr className="t-eyebrow">
                  {COLUMNS.map((c) => (
                    <th
                      key={c.label} className="whitespace-nowrap px-3 py-2.5 font-medium"
                      aria-sort={c.sort && sort.key === c.sort ? (sort.order === 'asc' ? 'ascending' : 'descending') : undefined}
                    >
                      {c.sort ? (
                        <button onClick={() => toggleSort(c.sort!, c.first!)} className="inline-flex items-center gap-1 hover:text-ink-900">
                          {c.label}
                          {sort.key === c.sort && (sort.order === 'asc' ? <ArrowUp className="h-3 w-3" /> : <ArrowDown className="h-3 w-3" />)}
                        </button>
                      ) : c.label}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-hairline">
                {data.items.map((lead) => (
                  <tr key={lead.id} onClick={() => setOpenId(lead.id)} className="cursor-pointer hover:bg-brand-50/50">
                    <td className="max-w-[190px] px-3 py-2.5">
                      {/* The button is what makes the row reachable by keyboard. */}
                      <button className="block max-w-full truncate text-left font-medium text-ink-900 hover:underline">{lead.name || '—'}</button>
                      <p className="truncate text-xs text-ink-500">
                        {lead.company || (lead.handle ? `@${lead.handle}` : lead.email)}
                      </p>
                    </td>
                    <td className="px-3 py-2.5">
                      {lead.platform
                        ? <PlatformBadge platform={lead.platform} />
                        : <span className="text-xs text-ink-500">{SOURCE_LABELS[lead.source] ?? lead.source}</span>}
                    </td>
                    <td className="max-w-[180px] truncate px-3 py-2.5 text-ink-600" title={lead.interest || lead.message}>
                      {lead.interest || lead.message || '—'}
                    </td>
                    <td className="px-3 py-2.5"><ScoreBar score={lead.score} /></td>
                    <td className="px-3 py-2.5"><StatusChip status={lead.status} /></td>
                    <td className="max-w-[130px] truncate px-3 py-2.5 text-ink-600">{lead.owner_name || <span className="text-ink-400">Unassigned</span>}</td>
                    <td className="max-w-[210px] px-3 py-2.5 text-ink-600">
                      <div className="flex items-center gap-2">
                        <span className="truncate">{lead.next_action || (lead.next_action_due ? 'Follow up' : '—')}</span>
                        {['new', 'qualified', 'contacted'].includes(lead.status) && <DueChip date={lead.next_action_due} />}
                      </div>
                    </td>
                    <td className="nums whitespace-nowrap px-3 py-2.5 text-ink-700">{money(lead.value_estimate)}</td>
                    <td className="whitespace-nowrap px-3 py-2.5 text-xs text-ink-500">{relativeTime(lead.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="flex items-center justify-between gap-3 border-t border-hairline px-4 py-2.5 text-sm text-ink-500">
            <span className="nums">
              {data.offset + 1}–{data.offset + data.items.length} of {data.total.toLocaleString()}
            </span>
            {lastPage > 0 && (
              <div className="flex gap-2">
                <button onClick={() => setPage((p) => p - 1)} disabled={page === 0} className="btn-ghost btn-sm">Previous</button>
                <button onClick={() => setPage((p) => p + 1)} disabled={page >= lastPage} className="btn-ghost btn-sm">Next</button>
              </div>
            )}
          </div>
        </div>
      )}

      {openId != null && (
        <LeadModal key={openId} leadId={openId} onClose={() => setOpenId(null)} onChanged={reload} />
      )}
      {dialog === 'add' && (
        <AddLeadModal
          onClose={() => setDialog(null)}
          onCreated={() => { setDialog(null); reload() }}
          onOpenExisting={(id) => { setDialog(null); setOpenId(id) }}
        />
      )}
      {dialog === 'import' && <ImportModal onClose={() => setDialog(null)} onImported={reload} />}
    </>
  )
}
