import { useState, type ReactNode } from 'react'
import { useSearchParams } from 'react-router-dom'
import { BarChart3, Table2 } from 'lucide-react'
import type { PerformanceRow, Report } from '../lib/api'
import { useApi } from '../lib/useApi'
import { CURRENCY, PLATFORM_META, SOURCE_LABELS, STATUS_META, localToday, money, titleCase } from '../lib/format'
import { EmptyState, ErrorState, InlineNotice, LoadingBlock, PageHeader, StatCard, StatusChip } from '../components/ui'
import { BarChart, InlineBar, Legend, LineChart, compact } from '../components/charts'
import LeadModal from '../components/LeadModal'

const RANGES = [{ days: 30, label: '30 days' }, { days: 90, label: '90 days' }, { days: 180, label: '6 months' }, { days: 365, label: '12 months' }]
const pct = (n: number | null | undefined) => (n == null ? '—' : `${n}%`)
const days = (n: number | null | undefined) => (n == null ? '—' : `${n} d`)
const hours = (n: number | null | undefined) => (n == null ? '—' : n < 48 ? `${n} h` : `${+(n / 24).toFixed(1)} d`)
const short = (n: number) => `${CURRENCY}${compact(n)}`

export default function Reports() {
  const [params, setParams] = useSearchParams()
  const range = Number(params.get('days')) || 90
  const period = params.get('period') === 'month' ? 'month' : range >= 180 && !params.get('period') ? 'month' : 'week'
  const openId = Number(params.get('lead')) || null
  const { data, loading, error, refetch } = useApi<Report>(`/reports?days=${range}&period=${period}&today=${localToday()}`)
  const set = (key: string, value: string) => setParams((prev) => {
    const next = new URLSearchParams(prev)
    if (value) next.set(key, value); else next.delete(key)
    return next
  }, { replace: true })

  const totals = data && data.trends.reduce((t, r) => ({
    created: t.created + r.created, converted: t.converted + r.converted, lost: t.lost + r.lost, won: t.won + r.won_value,
  }), { created: 0, converted: 0, lost: 0, won: 0 })

  return (
    <>
      <PageHeader
        title="Reports"
        subtitle={data?.scope === 'yours'
          ? 'How your leads are moving. Win chances and "usual" times use the whole team\'s history.'
          : 'How the funnel moves, which sources pay off, where leads stall, and what the pipeline is likely worth.'}
        actions={
          <div className="flex flex-wrap gap-2">
            <div className="flex gap-1 card-inset p-1" role="group" aria-label="Date range">
              {RANGES.map((r) => (
                <button key={r.days} onClick={() => set('days', r.days === 90 ? '' : String(r.days))} aria-pressed={range === r.days}
                  className={`rounded-lg px-3 py-1.5 text-sm ${range === r.days ? 'bg-brand-500 text-white' : 'text-ink-600 hover:bg-ink-100'}`}>
                  {r.label}
                </button>
              ))}
            </div>
            <select className="input w-auto" aria-label="Group by" value={period} onChange={(e) => set('period', e.target.value)}>
              <option value="week">By week</option>
              <option value="month">By month</option>
            </select>
          </div>
        }
      />

      {loading && !data && <LoadingBlock label="Working out the numbers…" rows={5} />}
      {error ? <ErrorState error={error} onRetry={refetch} /> : null}

      {data && totals && data.leads_in_scope === 0 && (
        <div className="card"><EmptyState icon={BarChart3} title="Nothing to report yet" body="Reports fill in as leads come in and move through the funnel." /></div>
      )}

      {data && totals && data.leads_in_scope > 0 && (
        <div className={`space-y-6 transition-opacity ${loading ? 'opacity-60' : ''}`}>
          <div className="grid grid-cols-2 gap-4 lg:grid-cols-5">
            <StatCard label="New leads" value={totals.created.toLocaleString()} sub={`last ${RANGES.find((r) => r.days === range)?.label ?? `${range} days`}`} />
            <StatCard label="Converted" value={totals.converted.toLocaleString()} sub={`${totals.lost} lost`} tone="good" />
            <StatCard label="Win rate" value={pct(totals.converted + totals.lost ? Math.round((totals.converted / (totals.converted + totals.lost)) * 1000) / 10 : null)}
              sub="converted ÷ (converted + lost)" />
            <StatCard label="Won value" value={money(totals.won)} sub="from deals converted in the range" />
            <StatCard label="Likely pipeline" value={money(data.forecast.weighted_value)}
              sub={`of ${money(data.forecast.open_value)} open, weighted by win chance`} />
          </div>

          <Trends report={data} />
          <div className="grid gap-6 2xl:grid-cols-2">
            <Performance title="Sources" rows={data.by_source} label={(k) => SOURCE_LABELS[k] ?? (k ? titleCase(k) : 'Unknown')} />
            <Performance title="Platforms" rows={data.by_platform} label={(k) => PLATFORM_META[k]?.label ?? (k ? titleCase(k) : 'None')} />
          </div>
          <TimeInStage report={data} onOpen={(id) => set('lead', String(id))} />
          <Forecast report={data} />
          <People report={data} />
        </div>
      )}

      {openId != null && (
        <LeadModal key={openId} leadId={openId} onClose={() => set('lead', '')} onChanged={refetch}
          onOpenLead={(id) => set('lead', String(id))} />
      )}
    </>
  )
}

function Card({ title, sub, actions, children }: { title: string; sub?: ReactNode; actions?: ReactNode; children: ReactNode }) {
  return (
    <section className="card p-5">
      <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="t-title">{title}</h2>
          {sub && <p className="t-muted mt-1 text-sm">{sub}</p>}
        </div>
        {actions}
      </div>
      {children}
    </section>
  )
}

function TableToggle({ table, onChange }: { table: boolean; onChange: (v: boolean) => void }) {
  return (
    <button className="btn-ghost btn-sm" onClick={() => onChange(!table)} aria-pressed={table}>
      {table ? <BarChart3 className="h-3.5 w-3.5" /> : <Table2 className="h-3.5 w-3.5" />} {table ? 'Chart' : 'Table'}
    </button>
  )
}

const TH = 'whitespace-nowrap px-3 py-2 text-left font-medium'
const TD = 'whitespace-nowrap px-3 py-2'

function Trends({ report }: { report: Report }) {
  const [table, setTable] = useState(false)
  const rows = report.trends
  const labels = rows.map((r) => r.label)
  const series = [
    { key: 'created', name: 'New', color: 'var(--series-1)', values: rows.map((r) => r.created) },
    { key: 'qualified', name: 'Passed review', color: 'var(--series-2)', values: rows.map((r) => r.qualified) },
    { key: 'converted', name: 'Converted', color: 'var(--series-3)', values: rows.map((r) => r.converted) },
    { key: 'lost', name: 'Lost', color: 'var(--series-4)', values: rows.map((r) => r.lost) },
  ]
  const per = report.range.period
  return (
    <div className="grid gap-6 xl:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
      <Card title={`Leads per ${per}`} sub="New leads, and the decisions people made, by when they happened."
        actions={<TableToggle table={table} onChange={setTable} />}>
        {table ? (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="t-eyebrow border-b border-hairline">
                <tr><th className={TH}>{per === 'week' ? 'Week of' : 'Month'}</th><th className={TH}>New</th><th className={TH}>Passed review</th>
                  <th className={TH}>Converted</th><th className={TH}>Lost</th><th className={TH}>Not qualified</th><th className={TH}>Win rate</th><th className={TH}>Won value</th></tr>
              </thead>
              <tbody className="nums divide-y divide-hairline">
                {rows.map((r) => (
                  <tr key={r.start}><td className={TD}>{r.label}</td><td className={TD}>{r.created}</td><td className={TD}>{r.qualified}</td>
                    <td className={TD}>{r.converted}</td><td className={TD}>{r.lost}</td><td className={TD}>{r.disqualified}</td>
                    <td className={TD}>{pct(r.win_rate)}</td><td className={TD}>{money(r.won_value)}</td></tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="space-y-2">
            <Legend series={series} />
            <LineChart labels={labels} series={series} ariaLabel={`Leads per ${per}: new, passed review, converted and lost`} />
          </div>
        )}
      </Card>
      <Card title={`Won value per ${per}`} sub="The value of leads converted in each period. Hover for the win rate.">
        <BarChart labels={labels} values={rows.map((r) => r.won_value)} format={short} ariaLabel={`Won value per ${per}`}
          detail={(i) => <>{rows[i].converted} converted, {rows[i].lost} lost · win rate {pct(rows[i].win_rate)}</>} />
      </Card>
    </div>
  )
}

function Performance({ title, rows, label }: { title: string; rows: PerformanceRow[]; label: (k: string) => string }) {
  const best = Math.max(0, ...rows.map((r) => r.conversion_rate ?? 0))
  return (
    <Card title={title} sub="Leads that arrived in the range, and how they have done so far. No spend is recorded, so this is return, not ROI.">
      {rows.length === 0 ? <p className="text-sm text-ink-500">No leads in this range.</p> : (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="t-eyebrow border-b border-hairline">
              <tr><th className={TH}>{title.slice(0, -1)}</th><th className={TH}>Leads</th><th className={TH}>Converted</th>
                <th className={TH}>Won value</th><th className={TH}>Avg deal</th><th className={TH}>Days to convert</th><th className={TH}>Still open</th></tr>
            </thead>
            <tbody className="divide-y divide-hairline">
              {rows.map((r) => (
                <tr key={r.key}>
                  <td className={`${TD} font-medium text-ink-800`}>{label(r.key)}</td>
                  <td className={`${TD} nums`}>{r.leads}</td>
                  <td className={TD}><InlineBar value={r.conversion_rate ?? 0} max={best} label={`${r.converted} · ${pct(r.conversion_rate)}`} /></td>
                  <td className={`${TD} nums`}>{money(r.won_value)}</td>
                  <td className={`${TD} nums`}>{money(r.average_deal)}</td>
                  <td className={`${TD} nums`} title="Median, from added to converted">{days(r.median_days_to_convert)}</td>
                  <td className={`${TD} nums text-ink-600`}>{r.open} · {money(r.open_value)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  )
}

function TimeInStage({ report, onOpen }: { report: Report; onOpen: (id: number) => void }) {
  const t = report.time_in_stage
  return (
    <Card title="Time in stage"
      sub={'How long leads stay in each open stage before moving on, and who has been sitting longer than usual ("usual" is three in four past leads).'}>
      <div className="grid gap-6 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="t-eyebrow border-b border-hairline">
              <tr><th className={TH}>Stage</th><th className={TH}>Typical stay</th><th className={TH}>Usual at most</th>
                <th className={TH}>In it now</th><th className={TH}>Longer than usual</th></tr>
            </thead>
            <tbody className="divide-y divide-hairline">
              {t.stages.map((s) => (
                <tr key={s.stage}>
                  <td className={TD}><StatusChip status={s.stage} /></td>
                  <td className={`${TD} nums`} title={`Median of ${s.moved_on} that moved on in the range`}>
                    {days(s.median_days)} <span className="text-caption text-ink-400">({s.moved_on})</span>
                  </td>
                  <td className={`${TD} nums`}>
                    {days(s.stuck_after_days)}
                    {s.stuck_basis === 'default' && <span className="ml-1 text-caption text-ink-400" title="Too little history: a default of 14 days">(default)</span>}
                  </td>
                  <td className={`${TD} nums`}>{s.now_in_stage}{s.now_median_days != null && <span className="text-caption text-ink-400"> · {days(s.now_median_days)} typical</span>}</td>
                  <td className={`${TD} nums ${s.stuck ? 'font-semibold text-amber-700 dark:text-amber-300' : ''}`}>{s.stuck}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div>
          <p className="label">Waiting longest{t.stuck_total > t.stuck_leads.length ? ` (top ${t.stuck_leads.length} of ${t.stuck_total})` : ''}</p>
          {t.stuck_leads.length === 0 ? <p className="text-sm text-ink-500">Nobody is waiting longer than usual.</p> : (
            <ul className="divide-y divide-hairline rounded-lg border border-hairline" data-testid="stuck-leads">
              {t.stuck_leads.map((s) => (
                <li key={s.id} className="flex items-center gap-2 px-3 py-2 text-sm">
                  <button className="min-w-0 flex-1 truncate text-left font-medium text-ink-800 hover:underline" onClick={() => onOpen(s.id)}>{s.name || `Lead #${s.id}`}</button>
                  <span className="shrink-0 text-caption text-ink-500">{STATUS_META[s.stage]?.label} · {s.owner_name || 'unassigned'}</span>
                  <span className="nums shrink-0 text-caption font-medium text-amber-700 dark:text-amber-300">{s.days} d</span>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </Card>
  )
}

function Forecast({ report }: { report: Report }) {
  const f = report.forecast
  const basis = (b: string, n: number) => b === 'stage' ? `from ${n} closed leads that reached this stage`
    : b === 'overall' ? `too few closed from this stage (${n}); using the overall win rate` : 'not enough closed leads yet'
  return (
    <Card title="Forecast"
      sub={`Open value × the chance that leads at that stage went on to convert, from ${f.closed_history} closed lead${f.closed_history === 1 ? '' : 's'}. A guide, not a promise.`}>
      {f.closed_history < 5 && (
        <div className="mb-3"><InlineNotice tone="info">Win chances appear once at least 5 leads have been closed (converted, lost or not qualified).</InlineNotice></div>
      )}
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="t-eyebrow border-b border-hairline">
            <tr><th className={TH}>Stage</th><th className={TH}>Open leads</th><th className={TH}>Open value</th>
              <th className={TH}>Win chance</th><th className={TH}>Likely value</th></tr>
          </thead>
          <tbody className="divide-y divide-hairline">
            {f.stages.map((s) => (
              <tr key={s.stage}>
                <td className={TD}><StatusChip status={s.stage} /></td>
                <td className={`${TD} nums`}>{s.leads}{s.without_value > 0 && <span className="text-caption text-ink-400"> · {s.without_value} without a value</span>}</td>
                <td className={`${TD} nums`}>{money(s.value)}</td>
                <td className={`${TD} nums`} title={basis(s.probability_basis, s.closed_examples)}>
                  {pct(s.probability)} {s.probability_basis === 'overall' && <span className="text-caption text-ink-400">(overall)</span>}
                </td>
                <td className={`${TD} nums font-medium`}>{s.weighted_value == null ? '—' : money(s.weighted_value)}</td>
              </tr>
            ))}
            <tr className="font-semibold">
              <td className={TD}>Total</td><td className={TD} /><td className={`${TD} nums`}>{money(f.open_value)}</td>
              <td className={`${TD} nums`}>{f.overall_win_rate != null && <span className="font-normal text-ink-500">{pct(f.overall_win_rate)} overall</span>}</td>
              <td className={`${TD} nums`}>{money(f.weighted_value)}</td>
            </tr>
          </tbody>
        </table>
      </div>
      {f.leads_without_value > 0 && (
        <p className="mt-2 text-caption text-ink-500">{f.leads_without_value} open lead{f.leads_without_value === 1 ? ' has' : 's have'} no estimated value and add nothing here.</p>
      )}
    </Card>
  )
}

function People({ report }: { report: Report }) {
  const rows = report.people
  return (
    <Card title={report.scope === 'yours' ? 'You' : 'People'}
      sub="Open work now; new leads, conversions and speed to first contact in the range. Overdue counts open tasks on open leads.">
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="t-eyebrow border-b border-hairline">
            <tr><th className={TH}>Owner</th><th className={TH}>Open leads</th><th className={TH}>New</th><th className={TH}>Converted</th>
              <th className={TH}>Lost</th><th className={TH}>Win rate</th><th className={TH}>Won value</th><th className={TH}>First contact</th>
              <th className={TH}>Not contacted</th><th className={TH}>Overdue tasks</th></tr>
          </thead>
          <tbody className="nums divide-y divide-hairline">
            {rows.map((r) => (
              <tr key={r.owner_id ?? 'none'}>
                <td className={`${TD} font-medium ${r.owner_id ? 'text-ink-800' : 'text-ink-500'}`} style={{ fontVariantNumeric: 'normal' }}>{r.name}</td>
                <td className={TD}>{r.open}</td><td className={TD}>{r.new}</td><td className={TD}>{r.converted}</td><td className={TD}>{r.lost}</td>
                <td className={TD}>{pct(r.win_rate)}</td><td className={TD}>{money(r.won_value)}</td>
                <td className={TD} title="Median time from added to the first call, email, message, meeting or 'contacted'">{hours(r.median_hours_to_first_contact)}</td>
                <td className={TD}>{r.not_contacted}</td>
                <td className={`${TD} ${r.overdue_tasks ? 'font-semibold text-red-700 dark:text-red-300' : ''}`}>{r.overdue_tasks}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  )
}
