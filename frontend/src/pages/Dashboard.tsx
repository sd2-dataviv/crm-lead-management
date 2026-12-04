import { useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { AlarmClock, BadgeCheck, CircleDollarSign, Flame, Target, Users } from 'lucide-react'
import type { Lead, LeadPage, Summary } from '../lib/api'
import { useApi } from '../lib/useApi'
import { useOnLeadsChanged } from '../lib/marketingOs'
import { SOURCE_LABELS, STATUSES, localToday, money, titleCase } from '../lib/format'
import {
  DueChip, EmptyState, ErrorState, InlineNotice, LoadingBlock, PageHeader, ScoreBar, StatCard,
} from '../components/ui'
import LeadModal from '../components/LeadModal'

export default function Dashboard() {
  const today = localToday()
  const navigate = useNavigate()
  const summary = useApi<Summary>(`/leads/summary?today=${today}`)
  const due = useApi<LeadPage>(`/leads?due=week&today=${today}&sort=next_action_due&order=asc&limit=8`)
  const hot = useApi<LeadPage>('/leads?status=new&sort=score&order=desc&limit=6')
  const [openId, setOpenId] = useState<number | null>(null)

  const reload = () => { summary.refetch(); due.refetch(); hot.refetch() }
  useOnLeadsChanged(reload)
  const s = summary.data

  return (
    <>
      <PageHeader title="Dashboard" subtitle="Where the funnel stands, and what needs you today." />

      {summary.loading && !s && <div className="card"><LoadingBlock rows={3} /></div>}
      {summary.error ? <ErrorState error={summary.error} onRetry={summary.refetch} /> : null}

      {s && s.total === 0 && (
        <div className="card">
          <EmptyState
            icon={Users} title="No leads yet"
            body="Add one by hand, import a CSV, or let another system push leads to the intake endpoint."
            action={<Link to="/leads" className="btn-primary btn-sm">Go to Leads</Link>}
          />
        </div>
      )}

      {s && s.total > 0 && (
        <div className="space-y-5">
          {s.followups_overdue > 0 && (
            <InlineNotice tone="warn">
              <span className="font-semibold">
                {s.followups_overdue} follow-up{s.followups_overdue === 1 ? ' is' : 's are'} overdue.
              </span>{' '}
              <Link to="/leads?due=overdue" className="underline">See them</Link>
            </InlineNotice>
          )}

          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <StatCard
              label="To review" value={s.new.toLocaleString()} icon={Users}
              tone={s.new ? 'warn' : 'default'} sub={`of ${s.total.toLocaleString()} leads in total`}
              onClick={() => navigate('/leads?status=new')}
            />
            <StatCard
              label="Qualification rate" icon={BadgeCheck}
              value={s.qualification_rate == null ? '—' : `${s.qualification_rate}%`}
              sub={s.qualification_rate == null ? 'Nothing reviewed yet' : 'of reviewed leads were a fit'}
            />
            <StatCard
              label="Converted" value={s.converted.toLocaleString()} icon={Target}
              tone={s.converted ? 'good' : 'default'}
              sub={s.conversion_rate == null ? 'No qualified leads yet' : `${s.conversion_rate}% of qualified leads · ${money(s.won_value)} won`}
            />
            <StatCard
              label="Open pipeline" value={money(s.open_pipeline_value)} icon={CircleDollarSign}
              sub={`${s.new + s.qualified + s.contacted} open · ${s.unassigned_open} without an owner`}
              onClick={() => navigate('/pipeline')}
            />
          </div>

          <div className="grid gap-5 lg:grid-cols-2">
            <section className="card p-5">
              <h2>Funnel</h2>
              <div className="mt-4 space-y-2.5">
                {STATUSES.map((st) => (
                  <Bar
                    key={st.key} label={st.label} count={s.by_status[st.key] ?? 0}
                    max={Math.max(...Object.values(s.by_status))} bar={st.bar} to={`/leads?status=${st.key}`}
                  />
                ))}
              </div>
            </section>

            <section className="card p-5">
              <h2>Where leads come from</h2>
              <div className="mt-4 space-y-2.5">
                {Object.entries(s.by_source).sort((a, b) => b[1] - a[1]).map(([source, count]) => (
                  <Bar
                    key={source} label={SOURCE_LABELS[source] ?? titleCase(source)} count={count}
                    max={Math.max(...Object.values(s.by_source))} bar="bg-brand-400"
                  />
                ))}
              </div>
            </section>

            <LeadList
              title="Follow-ups this week" icon={AlarmClock} page={due.data} loading={due.loading} onOpen={setOpenId}
              empty="Nothing due in the next seven days. Set a next action and due date on a lead to see it here."
              line={(l) => l.next_action || 'Follow up'} right={(l) => <DueChip date={l.next_action_due} />}
              more="/leads?due=week"
            />
            <LeadList
              title="Hottest leads to review" icon={Flame} page={hot.data} loading={hot.loading} onOpen={setOpenId}
              empty="Everything has been reviewed."
              line={(l) => l.interest || l.message || '—'} right={(l) => <ScoreBar score={l.score} />}
              more="/leads?status=new"
            />
          </div>
        </div>
      )}

      {openId != null && (
        <LeadModal key={openId} leadId={openId} onClose={() => setOpenId(null)} onChanged={reload} onOpenLead={setOpenId} />
      )}
    </>
  )
}

function Bar({ label, count, max, bar, to }: { label: string; count: number; max: number; bar: string; to?: string }) {
  const row = (
    <div className="flex items-center gap-3 text-sm">
      <span className="w-28 shrink-0 truncate text-ink-600">{label}</span>
      <div className="h-2.5 flex-1 overflow-hidden rounded-full bg-ink-100">
        <div className={`h-full origin-left animate-bar-grow rounded-full ${bar}`} style={{ width: `${max ? (count / max) * 100 : 0}%` }} />
      </div>
      <span className="nums w-10 shrink-0 text-right font-semibold text-ink-900">{count}</span>
    </div>
  )
  return to ? <Link to={to} className="block rounded-lg px-1 py-0.5 hover:bg-ink-50">{row}</Link> : <div className="px-1 py-0.5">{row}</div>
}

function LeadList({
  title, icon: Icon, page, loading, empty, line, right, more, onOpen,
}: {
  title: string; icon: any; page: LeadPage | null; loading: boolean; empty: string; more: string
  line: (l: Lead) => string; right: (l: Lead) => React.ReactNode; onOpen: (id: number) => void
}) {
  return (
    <section className="card p-5">
      <div className="flex items-center justify-between gap-2">
        <h2 className="flex items-center gap-2"><Icon className="h-4 w-4 text-brand-500" /> {title}</h2>
        {page && page.total > page.items.length && (
          <Link to={more} className="text-caption font-semibold text-brand-600 hover:underline">All {page.total}</Link>
        )}
      </div>
      {loading && !page && <LoadingBlock rows={2} />}
      {page && page.items.length === 0 && <p className="mt-4 text-sm text-ink-500">{empty}</p>}
      {page && page.items.length > 0 && (
        <ul className="mt-3 divide-y divide-hairline">
          {page.items.map((l) => (
            <li key={l.id}>
              <button onClick={() => onOpen(l.id)} className="flex w-full items-center gap-3 rounded-lg px-1 py-2.5 text-left hover:bg-ink-50">
                <div className="min-w-0 flex-1">
                  <p className="truncate text-sm font-medium text-ink-900">{l.name}</p>
                  <p className="truncate text-caption text-ink-500">{line(l)}</p>
                </div>
                <div className="shrink-0">{right(l)}</div>
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
