/** The Lead Finder: saved searches for companies (admins run them) and the
 *  prospects they find, waiting for a person to accept or dismiss them. */

import { useEffect, useMemo, useState } from 'react'
import { Check, ExternalLink, Globe, Mail, MapPin, Pencil, Phone, Play, Plus, Telescope, Trash2, Undo2, X } from 'lucide-react'
import {
  api, type AcceptResult, type FinderOptions, type Prospect, type ProspectPage, type ProspectSearch, type ProspectStatus,
} from '../lib/api'
import { useAuth } from '../lib/auth'
import { useApi } from '../lib/useApi'
import { relativeTime } from '../lib/format'
import { EmptyState, ErrorState, InlineNotice, LoadingBlock, Modal, PageHeader, Spinner, useToast } from '../components/ui'
import LeadModal from '../components/LeadModal'

const PAGE_SIZE = 50
const TABS: { key: ProspectStatus; label: string }[] = [
  { key: 'new', label: 'Waiting' },
  { key: 'accepted', label: 'Accepted' },
  { key: 'dismissed', label: 'Dismissed' },
  { key: 'in_crm', label: 'Already in the CRM' },
  { key: 'blocked', label: 'Blocked' },
]
const SITE_NOTE: Record<string, string> = {
  none: 'No website listed',
  robots: 'Its robots.txt asks not to be read',
  unreachable: 'Website did not answer',
  refused: 'Website address is not on the public internet',
}

function FitBar({ score }: { score: number | null }) {
  if (score == null) return <span className="text-caption text-ink-400">rating…</span>
  const tone = score >= 70 ? 'bg-emerald-500' : score >= 40 ? 'bg-amber-500' : 'bg-ink-300'
  return (
    <div className="flex items-center gap-2" title={`Fit ${Math.round(score)} of 100`}>
      <div className="h-1.5 w-14 overflow-hidden rounded-full bg-ink-100">
        <div className={`h-full rounded-full ${tone}`} style={{ width: `${Math.max(2, Math.min(100, score))}%` }} />
      </div>
      <span className="nums w-6 text-xs font-medium text-ink-700">{Math.round(score)}</span>
    </div>
  )
}

const host = (url: string) => { try { return new URL(url).hostname.replace(/^www\./, '') } catch { return url } }

export default function Finder() {
  const { isAdmin } = useAuth()
  const toast = useToast()
  const options = useApi<FinderOptions>('/finder/options')
  const searches = useApi<ProspectSearch[]>('/finder/searches')

  const [status, setStatus] = useState<ProspectStatus>('new')
  const [searchId, setSearchId] = useState('')
  const [q, setQ] = useState('')
  const [query, setQuery] = useState('')
  const [minFit, setMinFit] = useState('')
  const [contact, setContact] = useState(false)
  const [sort, setSort] = useState<'fit' | 'name' | 'found'>('fit')
  const [page, setPage] = useState(0)
  useEffect(() => { const t = setTimeout(() => setQuery(q.trim()), 300); return () => clearTimeout(t) }, [q])

  const qs = useMemo(() => {
    const p = new URLSearchParams({ status, sort, limit: String(PAGE_SIZE), offset: String(page * PAGE_SIZE) })
    if (searchId) p.set('search_id', searchId)
    if (query) p.set('q', query)
    if (minFit) p.set('min_fit', minFit)
    if (contact) p.set('contact', 'true')
    return p.toString()
  }, [status, searchId, query, minFit, contact, sort, page])
  useEffect(() => setPage(0), [status, searchId, query, minFit, contact, sort])
  const list = useApi<ProspectPage>(`/finder/prospects?${qs}`)

  const [selected, setSelected] = useState<Set<number>>(new Set())
  useEffect(() => setSelected(new Set()), [qs])
  const [editing, setEditing] = useState<ProspectSearch | 'new' | null>(null)
  const [openLead, setOpenLead] = useState<number | null>(null)
  const [busy, setBusy] = useState<string | null>(null)

  // While a search runs or ratings are coming in, keep the page current.
  const running = searches.data?.some((s) => s.run_status === 'running') ?? false
  const rating = (list.data?.rating_pending ?? 0) > 0
  useEffect(() => {
    if (!running && !rating) return
    const t = setInterval(() => { searches.refetch(); list.refetch() }, 3000)
    return () => clearInterval(t)
  }, [running, rating, searches.refetch, list.refetch])

  const reload = () => { searches.refetch(); list.refetch() }

  async function act(key: string, fn: () => Promise<void>) {
    setBusy(key)
    try { await fn() } catch (e) { toast.push('error', (e as Error).message) } finally { setBusy(null) }
  }
  const accept = (ids: number[]) => act(`accept-${ids.join()}`, async () => {
    const r = await api.post<AcceptResult>('/finder/prospects/accept', { ids })
    const extra = [r.already_in_crm && `${r.already_in_crm} already in the CRM`, r.blocked && `${r.blocked} on the block list`]
      .filter(Boolean).join(', ')
    toast.push(r.accepted ? 'success' : 'info',
      `${r.accepted} added to Leads${r.auto_assigned ? ` (${r.auto_assigned} assigned automatically)` : ''}${extra ? `; ${extra}` : ''}.`)
    setSelected(new Set())
    reload()
  })
  const dismiss = (ids: number[]) => act(`dismiss-${ids.join()}`, async () => {
    const r = await api.post<{ dismissed: number }>('/finder/prospects/dismiss', { ids })
    toast.push('success', `${r.dismissed} dismissed. They won't be shown again unless you restore them.`)
    setSelected(new Set())
    reload()
  })
  const restore = (ids: number[]) => act(`restore-${ids.join()}`, async () => {
    await api.post('/finder/prospects/restore', { ids })
    reload()
  })
  const run = (s: ProspectSearch) => act(`run-${s.id}`, async () => {
    await api.post(`/finder/searches/${s.id}/run`)
    toast.push('info', `Searching ${s.area}… this takes a minute or two.`)
    searches.refetch()
  })
  const remove = (s: ProspectSearch) => act(`del-${s.id}`, async () => {
    if (!window.confirm(`Remove "${s.name}"? Its ${s.waiting} waiting prospect(s) go with it; accepted and dismissed ones stay.`)) return
    await api.del(`/finder/searches/${s.id}`)
    if (searchId === String(s.id)) setSearchId('')
    reload()
  })

  const data = list.data
  const items = data?.items ?? []
  const allSelected = items.length > 0 && items.every((p) => selected.has(p.id))
  const toggle = (id: number) => setSelected((s) => { const n = new Set(s); n.has(id) ? n.delete(id) : n.add(id); return n })

  return (
    <>
      <PageHeader
        title="Lead Finder"
        subtitle="Companies that could buy from you, found on OpenStreetMap and read from their own websites. The AI rates the fit; nothing becomes a lead until someone accepts it."
        actions={isAdmin && (
          <button className="btn-primary" onClick={() => setEditing('new')} disabled={options.data?.enabled === false}>
            <Plus className="h-4 w-4" /> New search
          </button>
        )}
      />
      {options.data && !options.data.enabled && (
        <div className="mb-4"><InlineNotice tone="warn">The Lead Finder is switched off on this server (DISCOVERY_ENABLED=false).</InlineNotice></div>
      )}

      {/* ------------------------------------------------ searches */}
      <section aria-labelledby="searches-heading" className="mb-6">
        <h2 id="searches-heading" className="t-title mb-3">Searches</h2>
        {searches.error ? <ErrorState error={searches.error} onRetry={searches.refetch} /> : null}
        {!searches.data && !searches.error && <LoadingBlock rows={2} />}
        {searches.data?.length === 0 && (
          <div className="card">
            <EmptyState icon={Telescope} title="No searches yet"
              body={isAdmin ? 'Describe a kind of business, a place and who is a good customer, then run it.' : 'An admin sets up searches. Prospects they find will appear here.'}
              action={isAdmin && <button className="btn-primary" onClick={() => setEditing('new')}><Plus className="h-4 w-4" /> New search</button>} />
          </div>
        )}
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
          {searches.data?.map((s) => <SearchCard key={s.id} s={s} isAdmin={isAdmin} busy={busy}
            active={searchId === String(s.id)} onShow={() => { setSearchId(searchId === String(s.id) ? '' : String(s.id)); setStatus('new') }}
            onRun={() => run(s)} onEdit={() => setEditing(s)} onDelete={() => remove(s)} />)}
        </div>
      </section>

      {/* ------------------------------------------------ prospects */}
      <section aria-labelledby="prospects-heading">
        <div className="mb-3 flex flex-wrap items-center gap-2">
          <h2 id="prospects-heading" className="t-title mr-2">Prospects</h2>
          <div className="flex flex-wrap gap-1 card-inset p-1" role="group" aria-label="Filter by decision">
            {TABS.map((t) => (
              <button key={t.key} onClick={() => setStatus(t.key)} aria-pressed={status === t.key}
                className={`rounded-lg px-3 py-1.5 text-sm transition-colors ${status === t.key ? 'bg-brand-500 text-white' : 'text-ink-600 hover:bg-ink-100'}`}>
                {t.label}
                {data?.counts[t.key] ? <span className="nums ml-1.5 text-xs opacity-70">{data.counts[t.key]}</span> : null}
              </button>
            ))}
          </div>
        </div>
        <div className="mb-3 flex flex-wrap items-center gap-2">
          <input className="input w-56" placeholder="Search name, city, kind…" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search prospects" />
          <select className="input w-auto" value={searchId} onChange={(e) => setSearchId(e.target.value)} aria-label="Filter by search">
            <option value="">All searches</option>
            {searches.data?.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
          </select>
          <select className="input w-auto" value={minFit} onChange={(e) => setMinFit(e.target.value)} aria-label="Minimum fit">
            <option value="">Any fit</option><option value="40">Fit 40+</option><option value="60">Fit 60+</option><option value="80">Fit 80+</option>
          </select>
          <label className="flex items-center gap-1.5 text-sm text-ink-700">
            <input type="checkbox" checked={contact} onChange={(e) => setContact(e.target.checked)} /> Has email or phone
          </label>
          <select className="input ml-auto w-auto" value={sort} onChange={(e) => setSort(e.target.value as typeof sort)} aria-label="Sort">
            <option value="fit">Best fit first</option><option value="name">Name</option><option value="found">Newest found</option>
          </select>
        </div>
        {rating && status === 'new' && (
          <p className="mb-2 flex items-center gap-2 text-caption text-ink-500"><Spinner className="h-3 w-3" /> The AI is rating {data?.rating_pending} prospect(s)…</p>
        )}
        {status === 'new' && selected.size > 0 && (
          <div className="mb-3 flex flex-wrap items-center gap-2 rounded-xl border border-brand-500/30 bg-brand-500/10 px-4 py-2 text-sm" role="region" aria-label="Selected prospects">
            <span className="font-medium text-ink-800">{selected.size} selected</span>
            <button className="btn-primary btn-sm" disabled={busy !== null} onClick={() => accept([...selected])}><Check className="h-3.5 w-3.5" /> Accept as leads</button>
            <button className="btn-ghost btn-sm" disabled={busy !== null} onClick={() => dismiss([...selected])}><X className="h-3.5 w-3.5" /> Dismiss</button>
            <button className="ml-auto text-caption underline" onClick={() => setSelected(new Set())}>Clear</button>
          </div>
        )}

        {list.error ? <ErrorState error={list.error} onRetry={list.refetch} /> : null}
        <div className="card overflow-hidden">
          {!data && !list.error ? <LoadingBlock rows={4} /> : items.length === 0 ? (
            <EmptyState icon={Telescope} title={status === 'new' ? 'Nothing waiting' : 'Nothing here'}
              body={status === 'new' ? 'Run a search to find companies, or loosen the filters.' : undefined} />
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full min-w-[900px] text-sm">
                <thead className="border-b border-hairline bg-ink-50 text-left">
                  <tr className="t-eyebrow">
                    {status === 'new' && (
                      <th className="w-8 px-3 py-2.5">
                        <input type="checkbox" aria-label="Select all on this page" checked={allSelected}
                          onChange={() => setSelected(allSelected ? new Set() : new Set(items.map((p) => p.id)))} />
                      </th>
                    )}
                    <th className="px-3 py-2.5">Company</th>
                    <th className="px-3 py-2.5">Fit and why</th>
                    <th className="px-3 py-2.5">Contact</th>
                    <th className="px-3 py-2.5 text-right"><span className="sr-only">Actions</span></th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-hairline">
                  {items.map((p) => <ProspectRow key={p.id} p={p} status={status} busy={busy}
                    checked={selected.has(p.id)} onCheck={() => toggle(p.id)}
                    onAccept={() => accept([p.id])} onDismiss={() => dismiss([p.id])} onRestore={() => restore([p.id])}
                    onOpenLead={setOpenLead} />)}
                </tbody>
              </table>
            </div>
          )}
        </div>
        {data && data.total > PAGE_SIZE && (
          <div className="mt-3 flex items-center justify-between text-sm text-ink-600">
            <span className="nums">{page * PAGE_SIZE + 1}–{Math.min(data.total, (page + 1) * PAGE_SIZE)} of {data.total}</span>
            <div className="flex gap-2">
              <button className="btn-ghost btn-sm" disabled={page === 0} onClick={() => setPage(page - 1)}>Previous</button>
              <button className="btn-ghost btn-sm" disabled={(page + 1) * PAGE_SIZE >= data.total} onClick={() => setPage(page + 1)}>Next</button>
            </div>
          </div>
        )}
        <p className="mt-4 text-caption text-ink-400">
          {options.data?.attribution ?? 'Business data © OpenStreetMap contributors (ODbL)'}. Websites are read only where their
          robots.txt allows. Only business contacts are kept (info@, sales@ and the like), never addresses that look like a person's.
        </p>
      </section>

      {editing && options.data && (
        <SearchModal search={editing === 'new' ? null : editing} options={options.data}
          onClose={() => setEditing(null)} onSaved={() => { setEditing(null); searches.refetch() }} />
      )}
      {openLead != null && <LeadModal leadId={openLead} onClose={() => setOpenLead(null)} onChanged={() => {}} />}
    </>
  )
}

function SearchCard({ s, isAdmin, busy, active, onShow, onRun, onEdit, onDelete }: {
  s: ProspectSearch; isAdmin: boolean; busy: string | null; active: boolean
  onShow: () => void; onRun: () => void; onEdit: () => void; onDelete: () => void
}) {
  const c = s.run_counts
  return (
    <div className={`card flex flex-col gap-2 p-4 ${active ? 'ring-2 ring-brand-500' : ''}`} data-testid="finder-search">
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <h3 className="truncate font-semibold text-ink-900">{s.name}</h3>
          <p className="truncate text-caption text-ink-500" title={`${s.category_label} · ${s.area}${s.keywords ? ` · “${s.keywords}”` : ''}`}>
            {s.category_label} · <MapPin className="inline h-3 w-3" /> {s.area}{s.keywords ? ` · “${s.keywords}”` : ''}
          </p>
        </div>
        {isAdmin && (
          <div className="flex shrink-0 gap-1">
            <button className="btn-ghost btn-sm" onClick={onEdit} aria-label={`Edit ${s.name}`} disabled={s.run_status === 'running'}><Pencil className="h-3.5 w-3.5" /></button>
            <button className="btn-ghost btn-sm" onClick={onDelete} aria-label={`Remove ${s.name}`} disabled={s.run_status === 'running' || busy !== null}><Trash2 className="h-3.5 w-3.5" /></button>
          </div>
        )}
      </div>
      <div className="text-caption text-ink-600" aria-live="polite">
        {s.run_status === 'running' ? (
          <span className="flex items-center gap-1.5"><Spinner className="h-3 w-3" />
            {c.found == null ? `Searching ${s.area}…` : c.websites_total
              ? `Found ${c.found}; reading websites ${c.websites_done ?? 0} of ${c.websites_total}…`
              : c.lookups_total
                ? `Found ${c.found}; looking up websites ${c.lookups_done ?? 0} of ${c.lookups_total}…` : `Found ${c.found}…`}
          </span>
        ) : s.run_status === 'failed' ? (
          <span className="text-red-700 dark:text-red-300">Last run failed: {s.run_error}</span>
        ) : s.run_status === 'done' ? (
          <span>Ran {relativeTime(s.run_finished_at ?? s.run_started_at ?? s.created_at)}: {c.found ?? 0} found, {c.new ?? 0} new
            {c.in_crm ? `, ${c.in_crm} already in the CRM` : ''}{c.known ? `, ${c.known} seen before` : ''}.
            {c.lookups_total ? ` Web search found ${c.websites_found ?? 0} website${c.websites_found === 1 ? '' : 's'} for ${c.lookups_done ?? 0} looked up.` : ''}
            {c.web_search_error && <span className="block text-amber-700 dark:text-amber-300">Web search stopped: {c.web_search_error}</span>}</span>
        ) : <span className="text-ink-400">Not run yet.</span>}
      </div>
      <div className="mt-auto flex items-center gap-2 pt-1">
        <button className={`btn-sm ${active ? 'btn-primary' : 'btn-ghost'}`} onClick={onShow} aria-pressed={active}>
          {s.waiting} waiting
        </button>
        {isAdmin && (
          <button className="btn-ghost btn-sm ml-auto" onClick={onRun} disabled={s.run_status === 'running' || busy !== null}>
            {busy === `run-${s.id}` ? <Spinner className="h-3 w-3" /> : <Play className="h-3.5 w-3.5" />} {s.run_status === 'idle' ? 'Run' : 'Run again'}
          </button>
        )}
      </div>
    </div>
  )
}

function ProspectRow({ p, status, busy, checked, onCheck, onAccept, onDismiss, onRestore, onOpenLead }: {
  p: Prospect; status: ProspectStatus; busy: string | null; checked: boolean; onCheck: () => void
  onAccept: () => void; onDismiss: () => void; onRestore: () => void; onOpenLead: (id: number) => void
}) {
  return (
    <tr className="align-top hover:bg-ink-50/60">
      {status === 'new' && (
        <td className="w-8 px-3 py-3"><input type="checkbox" aria-label={`Select ${p.name}`} checked={checked} onChange={onCheck} /></td>
      )}
      <td className="max-w-[280px] px-3 py-3">
        <p className="font-medium text-ink-900">{p.name}</p>
        <p className="text-caption text-ink-500">{[p.industry || p.category, p.city].filter(Boolean).join(' · ')}</p>
        {p.address && p.address !== p.city && <p className="truncate text-caption text-ink-400" title={p.address}>{p.address}</p>}
        <p className="mt-1 flex flex-wrap gap-x-3 text-caption">
          {p.website && (
            <a href={p.website} target="_blank" rel="noopener noreferrer nofollow" className="inline-flex items-center gap-1 text-brand-700 hover:underline dark:text-brand-300">
              <Globe className="h-3 w-3" /> {host(p.website)}
            </a>
          )}
          {p.website_source === 'web search' && (
            <span className="text-ink-400" title="OpenStreetMap lists no website; this one came from a web search for the name. Check it is theirs.">
              found by web search
            </span>
          )}
          <a href={p.source_url} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 text-ink-500 hover:underline">
            <ExternalLink className="h-3 w-3" /> OpenStreetMap
          </a>
        </p>
        {SITE_NOTE[p.website_status] && (
          <p className="text-caption text-ink-400">
            {p.website_status === 'none' && p.web_searched ? 'No website listed, and web search found none' : SITE_NOTE[p.website_status]}
          </p>
        )}
      </td>
      <td className="max-w-[380px] px-3 py-3">
        <FitBar score={p.fit_score} />
        {p.fit_reason && <p className="mt-1 text-caption text-ink-600">{p.fit_reason}</p>}
        {status === 'dismissed' && (
          <p className="mt-1 text-caption text-ink-400">Dismissed by {p.decided_by_label}{p.dismiss_reason ? `: ${p.dismiss_reason}` : ''}</p>
        )}
      </td>
      <td className="max-w-[220px] px-3 py-3 text-caption">
        {p.email && <p className="flex items-center gap-1 truncate text-ink-700"><Mail className="h-3 w-3 shrink-0" /> {p.email}</p>}
        {p.phone && <p className="flex items-center gap-1 text-ink-700"><Phone className="h-3 w-3 shrink-0" /> <span className="nums">{p.phone}</span></p>}
        {!p.email && !p.phone && <span className="text-ink-400">{status === 'blocked' ? 'Removed (block list)' : 'None found'}</span>}
      </td>
      <td className="whitespace-nowrap px-3 py-3 text-right">
        {status === 'new' && (
          <div className="flex justify-end gap-1.5">
            <button className="btn-primary btn-sm" onClick={onAccept} disabled={busy !== null}><Check className="h-3.5 w-3.5" /> Accept</button>
            <button className="btn-ghost btn-sm" onClick={onDismiss} disabled={busy !== null} aria-label={`Dismiss ${p.name}`}><X className="h-3.5 w-3.5" /></button>
          </div>
        )}
        {(status === 'accepted' || status === 'in_crm') && p.lead_id && (
          <button className="btn-ghost btn-sm" onClick={() => onOpenLead(p.lead_id!)}>Open lead</button>
        )}
        {status === 'dismissed' && (
          <button className="btn-ghost btn-sm" onClick={onRestore} disabled={busy !== null}><Undo2 className="h-3.5 w-3.5" /> Restore</button>
        )}
      </td>
    </tr>
  )
}

function SearchModal({ search, options, onClose, onSaved }: {
  search: ProspectSearch | null; options: FinderOptions; onClose: () => void; onSaved: () => void
}) {
  const toast = useToast()
  const [form, setForm] = useState({
    name: search?.name ?? '',
    category: search?.category ?? options.categories[0]?.key ?? '',
    tags: (search?.tags ?? []).join(', '),
    area: search?.area ?? '',
    keywords: search?.keywords ?? '',
    fit_profile: search?.fit_profile ?? '',
    max_results: search?.max_results ?? 100,
  })
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)
  const set = (k: keyof typeof form, v: string | number) => setForm((f) => ({ ...f, [k]: v }))

  async function save() {
    setSaving(true)
    setError('')
    const body = { ...form, tags: form.category === 'custom' ? form.tags.split(',').map((t) => t.trim()).filter(Boolean) : [] }
    try {
      if (search) await api.patch(`/finder/searches/${search.id}`, body)
      else await api.post('/finder/searches', body)
      toast.push('success', search ? 'Search saved.' : 'Search added. Run it to find companies.')
      onSaved()
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setSaving(false)
    }
  }

  return (
    <Modal open onClose={onClose} title={search ? 'Edit search' : 'New search'} wide
      subtitle="One kind of business in one place. Smaller areas give better results."
      footer={<>
        <button className="btn-ghost" onClick={onClose}>Cancel</button>
        <button className="btn-primary" onClick={save} disabled={saving || !form.name.trim() || form.area.trim().length < 2}>
          {saving && <Spinner />} {search ? 'Save' : 'Add search'}
        </button>
      </>}>
      <div className="grid gap-4 sm:grid-cols-2">
        <label className="sm:col-span-2"><span className="label">Name</span>
          <input className="input" value={form.name} onChange={(e) => set('name', e.target.value)} placeholder="Coaching centres in Hyderabad" maxLength={200} /></label>
        <label><span className="label">Kind of business</span>
          <select className="input" value={form.category} onChange={(e) => set('category', e.target.value)}>
            {options.categories.map((c) => <option key={c.key} value={c.key}>{c.label}</option>)}
          </select></label>
        <label><span className="label">Where</span>
          <input className="input" value={form.area} onChange={(e) => set('area', e.target.value)} placeholder="Kukatpally, Hyderabad" maxLength={200} /></label>
        {form.category === 'custom' && (
          <label className="sm:col-span-2"><span className="label">OpenStreetMap tags (comma-separated)</span>
            <input className="input" value={form.tags} onChange={(e) => set('tags', e.target.value)} placeholder="office=it, craft=*" />
            <span className="text-caption text-ink-500">key=value, or key=* for any value. See wiki.openstreetmap.org/wiki/Map_features.</span></label>
        )}
        <label><span className="label">Name contains (optional)</span>
          <input className="input" value={form.keywords} onChange={(e) => set('keywords', e.target.value)} placeholder="academy institute" maxLength={300} />
          <span className="text-caption text-ink-500">Any of these words.</span></label>
        <label><span className="label">At most</span>
          <input className="input" type="number" min={1} max={options.max_results} value={form.max_results}
            onChange={(e) => set('max_results', Math.max(1, Math.min(options.max_results, Number(e.target.value) || 1)))} />
          <span className="text-caption text-ink-500">businesses per run (server limit {options.max_results}).</span></label>
        <label className="sm:col-span-2"><span className="label">Who is a good customer?</span>
          <textarea className="input min-h-[96px]" value={form.fit_profile} onChange={(e) => set('fit_profile', e.target.value)} maxLength={2000}
            placeholder="What you sell, and what a business that needs it looks like. E.g. “We sell an online test-series platform. Good fits are coaching centres for JEE/NEET with 100+ students; not home tutors.”" />
          <span className="text-caption text-ink-500">The AI rates each company against this. You can change it later and re-rate.</span></label>
      </div>
      {!options.fetch_websites ? (
        <div className="mt-3"><InlineNotice tone="info">Reading websites is switched off on this server, so only OpenStreetMap's details are used.</InlineNotice></div>
      ) : options.web_search && (
        <p className="mt-3 text-caption text-ink-500">Companies OpenStreetMap lists without a website get a web search for their own site
          (at most a few dozen per run, a couple of seconds each).</p>
      )}
      {error && <div className="mt-3"><InlineNotice tone="error">{error}</InlineNotice></div>}
    </Modal>
  )
}
