import { useEffect, useMemo, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { ArrowDown, ArrowUp, CloudDownload, Download, Plus, Search, Sparkles, Upload, Users, X } from 'lucide-react'
import { api, type AIJob, type AskOutput, type LeadPage, type Summary } from '../lib/api'
import { useAuth } from '../lib/auth'
import { usePeople } from '../lib/people'
import { useApi } from '../lib/useApi'
import { jobProblem, useAIStatus, waitForJob } from '../lib/ai'
import { syncNowWithToast, useOnLeadsChanged, type MarketingOsStatus } from '../lib/marketingOs'
import { SOURCE_LABELS, STATUSES, localToday, money, relativeTime, titleCase } from '../lib/format'
import {
  DueChip, EmptyState, ErrorState, InlineNotice, LoadingBlock, PageHeader, PlatformBadge, ScoreBar, StatusChip, Spinner,
  useToast,
} from '../components/ui'
import LeadModal from '../components/LeadModal'
import AddLeadModal from '../components/AddLeadModal'
import ImportModal from '../components/ImportModal'
import BulkBar from '../components/BulkBar'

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

/** Every filter lives in the URL: the dashboard links to them, a filtered list
 *  can be shared, and a plain-English question sets them. */
const FILTER_KEYS = ['status', 'open', 'platform', 'source', 'owner', 'min_score', 'q', 'due', 'sort', 'order']
const SORT_KEYS: SortKey[] = ['score', 'created_at', 'name', 'value_estimate', 'next_action_due']

export default function Leads() {
  const [params, setParams] = useSearchParams()
  const status = params.get('status') ?? ''
  const open = params.get('open') === '1'
  const platform = params.get('platform') ?? ''
  const source = params.get('source') ?? ''
  const owner = params.get('owner') ?? ''
  const minScore = params.get('min_score') ?? ''
  const search = params.get('q') ?? ''
  const due = params.get('due') ?? ''
  const sortKey = (SORT_KEYS as string[]).includes(params.get('sort') ?? '') ? params.get('sort') as SortKey : 'score'
  const sort = { key: sortKey, order: params.get('order') === 'asc' ? 'asc' : 'desc' } as { key: SortKey; order: 'asc' | 'desc' }
  // ...and so is the open lead, which makes a lead something you can link to.
  const openId = Number(params.get('lead')) || null

  const [searchText, setSearchText] = useState(search)
  const [page, setPage] = useState(0)
  const ai = useAIStatus()
  const [asked, setAsked] = useState<{ text: string; tone: 'info' | 'warn' } | null>(null)
  const [dialog, setDialog] = useState<'add' | 'import' | null>(null)
  const [exporting, setExporting] = useState(false)
  const { isAdmin } = useAuth()
  const people = usePeople()
  const toast = useToast()

  // Wait for a pause in typing before querying; follow the URL when something
  // else (a question, "clear filters") changes the search.
  useEffect(() => {
    const t = setTimeout(() => { if (searchText.trim() !== search) setParam('q', searchText.trim()) }, 300)
    return () => clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchText])
  useEffect(() => { if (search !== searchText.trim()) setSearchText(search) }, [search]) // eslint-disable-line react-hooks/exhaustive-deps

  const today = localToday()
  const filterQs = useMemo(() => {
    const qs = new URLSearchParams()
    if (status) qs.set('status', status)
    else if (open) qs.set('open', 'true')
    if (platform) qs.set('platform', platform)
    if (source) qs.set('source', source)
    if (minScore) qs.set('min_score', minScore)
    if (due) { qs.set('due', due); qs.set('today', today) }
    if (search) qs.set('search', search)
    if (owner === '__none__') qs.set('unassigned', 'true')
    else if (owner) qs.set('owner_id', owner)
    qs.set('sort', sort.key)
    qs.set('order', sort.order)
    return qs.toString()
  }, [status, open, platform, source, minScore, due, today, search, owner, sort.key, sort.order])
  useEffect(() => setPage(0), [filterQs])
  // Admin bulk selection: cleared whenever the filters change.
  const [selected, setSelected] = useState<Set<number>>(new Set())
  const [selectingAll, setSelectingAll] = useState(false)
  useEffect(() => setSelected(new Set()), [filterQs])

  const list = useApi<LeadPage>(`/leads?${filterQs}&limit=${PAGE_SIZE}&offset=${page * PAGE_SIZE}`)
  const summary = useApi<Summary>(`/leads/summary?today=${today}`)
  const reload = () => { list.refetch(); summary.refetch() }
  useOnLeadsChanged(reload)

  const setParam = (key: string, value: string) => {
    setParams((prev) => {
      const next = new URLSearchParams(prev)
      if (value) next.set(key, value); else next.delete(key)
      // Picking a stage replaces "open leads"; the two never combine.
      if (key === 'status' && value) next.delete('open')
      return next
    }, { replace: true })
  }
  const clearFilters = () => {
    setParams((prev) => {
      const next = new URLSearchParams(prev)
      FILTER_KEYS.forEach((k) => next.delete(k))
      return next
    }, { replace: true })
    setSearchText('')
    setAsked(null)
  }
  /** A question's answer, as the list's own filters. */
  const applyAsk = (out: AskOutput) => {
    const f = out.filters
    setParams((prev) => {
      const next = new URLSearchParams(prev)
      FILTER_KEYS.forEach((k) => next.delete(k))
      if (f.status) next.set('status', f.status)
      else if (f.open) next.set('open', '1')
      if (f.platform) next.set('platform', f.platform)
      if (f.source) next.set('source', f.source)
      if (f.unassigned) next.set('owner', '__none__')
      else if (f.owner_id) next.set('owner', String(f.owner_id))
      if (f.min_score) next.set('min_score', String(f.min_score))
      if (f.search) next.set('q', f.search)
      if (f.due) next.set('due', f.due)
      if (f.sort && f.sort !== 'score') next.set('sort', f.sort)
      if (f.order === 'asc') next.set('order', 'asc')
      return next
    }, { replace: true })
  }
  const setOpenId = (id: number | null) => {
    const next = new URLSearchParams(params)
    if (id) next.set('lead', String(id)); else next.delete('lead')
    setParams(next)
  }
  const toggleSort = (key: SortKey, first: 'asc' | 'desc') => {
    const order = sort.key === key ? (sort.order === 'asc' ? 'desc' : 'asc') : first
    setParams((prev) => {
      const next = new URLSearchParams(prev)
      if (key === 'score') next.delete('sort'); else next.set('sort', key)
      if (order === 'desc') next.delete('order'); else next.set('order', order)
      return next
    }, { replace: true })
  }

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
  const filtered = !!(status || open || platform || source || minScore || due || search || owner)
  const ownerName = (id: string) => id === '__none__' ? 'Unassigned'
    : people.find((p) => String(p.id) === id)?.full_name || (isAdmin ? `#${id}` : 'Mine')
  /** Filters the toolbar has no control for: shown as chips you can remove. */
  const chips = [
    open && !status && { key: 'open', label: 'Open leads' },
    platform && { key: 'platform', label: `Platform: ${titleCase(platform)}` },
    source && { key: 'source', label: `Source: ${SOURCE_LABELS[source] ?? source}` },
    minScore && { key: 'min_score', label: `Score ${minScore}+` },
    owner && !isAdmin && { key: 'owner', label: `Owner: ${ownerName(owner)}` },
  ].filter(Boolean) as { key: string; label: string }[]
  const data = list.data
  const pageIds = data?.items.map((l) => l.id) ?? []
  const pageSelected = pageIds.length > 0 && pageIds.every((id) => selected.has(id))
  const toggle = (id: number) => setSelected((prev) => {
    const next = new Set(prev)
    if (next.has(id)) next.delete(id); else next.add(id)
    return next
  })
  const togglePage = () => setSelected((prev) => {
    const next = new Set(prev)
    pageIds.forEach((id) => (pageSelected ? next.delete(id) : next.add(id)))
    return next
  })
  async function selectAllMatching() {
    setSelectingAll(true)
    try {
      const res = await api.get<{ ids: number[]; total: number; capped: boolean }>(`/leads/ids?${filterQs}`)
      setSelected(new Set(res.ids))
      if (res.capped) toast.push('info', `Selected the first ${res.ids.length.toLocaleString()} of ${res.total.toLocaleString()}: bulk actions take up to 1,000 at a time.`)
    } catch (e) {
      toast.push('error', (e as Error).message)
    } finally {
      setSelectingAll(false)
    }
  }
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
                <MarketingOsButton />
              </>
            )}
            <button onClick={() => setDialog('add')} className="btn-primary"><Plus className="h-4 w-4" /> Add lead</button>
          </>
        }
      />

      {ai?.enabled && <AskBox onAnswer={(out) => {
        if (out.understood) { applyAsk(out); setAsked({ text: out.explanation || 'Filters applied.', tone: 'info' }) }
        else setAsked({ text: out.explanation || 'That is not something the lead list can show.', tone: 'warn' })
      }} />}
      {asked && (
        <div className="mb-3">
          <InlineNotice tone={asked.tone}>
            <span className="font-semibold">{asked.tone === 'info' ? 'Your question: ' : 'Could not answer: '}</span>{asked.text}
            <button className="ml-2 underline" onClick={() => (asked.tone === 'info' ? clearFilters() : setAsked(null))}>
              {asked.tone === 'info' ? 'Clear' : 'Dismiss'}
            </button>
          </InlineNotice>
        </div>
      )}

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
            <select className="input w-auto" aria-label="Filter by owner" value={owner} onChange={(e) => setParam('owner', e.target.value)}>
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
        {chips.length > 0 && (
          <div className="flex w-full flex-wrap gap-2">
            {chips.map((c) => (
              <span key={c.key} className="chip bg-brand-500/10 text-brand-800 dark:text-brand-200">
                {c.label}
                <button aria-label={`Remove filter ${c.label}`} onClick={() => setParam(c.key, '')}><X className="h-3 w-3" /></button>
              </span>
            ))}
          </div>
        )}
      </div>

      {isAdmin && selected.size > 0 && (
        <BulkBar ids={[...selected]} people={people} onClear={() => setSelected(new Set())}
          onDone={() => { setSelected(new Set()); reload() }} />
      )}
      {isAdmin && pageSelected && data && data.total > selected.size && (
        <p className="mb-3 text-sm text-ink-600">
          {selected.size === pageIds.length ? `All ${pageIds.length} on this page are selected.` : `${selected.size} selected.`}{' '}
          <button className="font-medium text-brand-600 underline" onClick={selectAllMatching} disabled={selectingAll}>
            {selectingAll ? 'Selecting…' : `Select all ${data.total.toLocaleString()} matching leads`}
          </button>
        </p>
      )}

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
              ? <button onClick={clearFilters} className="btn-ghost btn-sm">Clear filters</button>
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
                  {isAdmin && (
                    <th className="w-8 px-3 py-2.5">
                      <input type="checkbox" aria-label="Select every lead on this page" checked={pageSelected} onChange={togglePage} />
                    </th>
                  )}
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
                  <tr key={lead.id} onClick={() => setOpenId(lead.id)}
                    className={`cursor-pointer hover:bg-brand-50/50 ${selected.has(lead.id) ? 'bg-brand-50/60' : ''}`}>
                    {isAdmin && (
                      <td className="w-8 px-3 py-2.5" onClick={(e) => e.stopPropagation()}>
                        <input type="checkbox" aria-label={`Select ${lead.name || 'lead'}`} checked={selected.has(lead.id)}
                          onChange={() => toggle(lead.id)} />
                      </td>
                    )}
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
        <LeadModal key={openId} leadId={openId} onClose={() => setOpenId(null)} onChanged={reload} onOpenLead={setOpenId} />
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

/** A question in plain English, answered as the list's own filters (AI-6). */
function AskBox({ onAnswer }: { onAnswer: (out: AskOutput) => void }) {
  const [question, setQuestion] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const ask = async () => {
    if (question.trim().length < 3 || busy) return
    setBusy(true)
    setError(null)
    try {
      const job = await api.post<AIJob<AskOutput>>('/ai/ask', { question: question.trim() })
      const done = await waitForJob<AskOutput>(job.id)
      const problem = jobProblem(done)
      if (problem) setError(problem)
      else onAnswer(done.output)
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="mb-3">
      <form className="relative" onSubmit={(e) => { e.preventDefault(); ask() }}>
        <Sparkles className="pointer-events-none absolute left-3 top-1/2 z-10 h-4 w-4 -translate-y-1/2 text-brand-500" />
        <input
          className="input pl-9 pr-24" maxLength={300} aria-label="Ask about your leads"
          placeholder="Ask in plain English, e.g. hot leads from Instagram that nobody owns"
          value={question} onChange={(e) => setQuestion(e.target.value)}
        />
        <button type="submit" className="btn-primary btn-sm absolute right-1.5 top-1/2 -translate-y-1/2" disabled={busy || question.trim().length < 3}>
          {busy ? <Spinner className="h-3 w-3" /> : null} {busy ? 'Thinking' : 'Ask'}
        </button>
      </form>
      {error && <p className="mt-1.5 text-sm text-red-700" role="alert">{error}</p>}
    </div>
  )
}


/** Admins: pull new leads from ai-marketing-os now. Hidden until it is connected. */
function MarketingOsButton() {
  const status = useApi<MarketingOsStatus>('/marketing-os')
  const toast = useToast()
  const [busy, setBusy] = useState(false)
  if (!status.data?.connected) return null
  async function run() {
    setBusy(true)
    await syncNowWithToast(toast.push)
    setBusy(false)
    status.refetch()
  }
  return (
    <button onClick={run} className="btn-ghost" disabled={busy} title="Bring new leads across from ai-marketing-os">
      {busy ? <Spinner /> : <CloudDownload className="h-4 w-4" />} Sync ai-marketing-os
    </button>
  )
}
