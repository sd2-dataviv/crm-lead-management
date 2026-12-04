import { useState } from 'react'
import { Link } from 'react-router-dom'
import { api, type Board, type Lead, type LeadStatus } from '../lib/api'
import { useApi } from '../lib/useApi'
import { useOnLeadsChanged } from '../lib/marketingOs'
import { NEEDS_REASON, OPEN, STATUSES, STATUS_META, money } from '../lib/format'
import { DueChip, ErrorState, LoadingBlock, Modal, PageHeader, ScoreBar, Spinner, useToast } from '../components/ui'
import LeadModal from '../components/LeadModal'

const PER_COLUMN = 50

export default function Pipeline() {
  const board = useApi<Board>(`/leads/board?per_column=${PER_COLUMN}`)
  useOnLeadsChanged(board.refetch)
  const toast = useToast()
  const [openId, setOpenId] = useState<number | null>(null)
  const [dragging, setDragging] = useState<Lead | null>(null)
  const [over, setOver] = useState<LeadStatus | null>(null)
  const [pending, setPending] = useState<{ lead: Lead; to: LeadStatus } | null>(null)
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(false)

  async function move(lead: Lead, to: LeadStatus, why = '') {
    setBusy(true)
    try {
      await api.post(`/leads/${lead.id}/status`, { status: to, reason: why })
      toast.push('success', `${lead.name} moved to ${STATUS_META[to].label}.`)
      setPending(null)
      setReason('')
      board.refetch()
    } catch (e) {
      toast.push('error', (e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  function drop(to: LeadStatus) {
    const lead = dragging
    setDragging(null)
    setOver(null)
    if (!lead || lead.status === to) return
    // Closing a lead needs a reason, so ask before moving rather than fail after.
    if (NEEDS_REASON.includes(to)) setPending({ lead, to })
    else move(lead, to)
  }

  return (
    <>
      <PageHeader
        title="Pipeline"
        subtitle="Drag a lead to another stage, or open it to move it from there. Each column shows its best-scoring leads first."
      />

      {board.loading && !board.data && <div className="card"><LoadingBlock label="Loading pipeline…" rows={3} /></div>}
      {board.error ? <ErrorState error={board.error} onRetry={board.refetch} /> : null}

      {board.data && (
        <div className="flex gap-3 overflow-x-auto pb-4">
          {STATUSES.map((stage) => {
            const column = board.data![stage.key]
            const isTarget = over === stage.key && dragging?.status !== stage.key
            return (
              <section
                key={stage.key} aria-label={stage.label}
                onDragOver={(e) => { if (dragging) { e.preventDefault(); setOver(stage.key) } }}
                onDragLeave={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node)) setOver(null) }}
                onDrop={(e) => { e.preventDefault(); drop(stage.key) }}
                className={`card-inset flex w-64 shrink-0 flex-col p-2 transition-shadow ${isTarget ? 'ring-2 ring-brand-400' : ''}`}
              >
                <header className="px-2 pb-2 pt-1">
                  <div className="flex items-center justify-between gap-2">
                    <h2 className="flex items-center gap-2 text-heading">
                      <span className={`h-2 w-2 rounded-full ${stage.bar}`} /> {stage.label}
                    </h2>
                    <span className="nums text-sm font-semibold text-ink-500">{column.total}</span>
                  </div>
                  <p className="mt-0.5 text-caption text-ink-500">
                    {column.value > 0 && OPEN.concat('converted').includes(stage.key) ? money(column.value) : stage.hint}
                  </p>
                </header>

                <div className="flex min-h-24 flex-1 flex-col gap-2">
                  {column.items.map((lead) => (
                    <button
                      key={lead.id} draggable
                      onDragStart={(e) => { e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/plain', String(lead.id)); setDragging(lead) }}
                      onDragEnd={() => { setDragging(null); setOver(null) }}
                      onClick={() => setOpenId(lead.id)}
                      className={`card cursor-grab bg-surface p-3 text-left transition-all hover:shadow-lift active:cursor-grabbing ${
                        dragging?.id === lead.id ? 'opacity-40' : ''
                      }`}
                    >
                      <p className="truncate text-sm font-semibold text-ink-900">{lead.name}</p>
                      <p className="truncate text-caption text-ink-500">{lead.company || lead.interest || lead.message || '—'}</p>
                      <div className="mt-2 flex items-center justify-between gap-2">
                        <ScoreBar score={lead.score} />
                        {lead.value_estimate != null && <span className="nums text-caption font-semibold text-ink-700">{money(lead.value_estimate)}</span>}
                      </div>
                      {(lead.owner_name || (lead.next_action_due && OPEN.includes(lead.status))) && (
                        <div className="mt-2 flex items-center justify-between gap-2">
                          <span className="truncate text-caption text-ink-500">{lead.owner_name}</span>
                          {OPEN.includes(lead.status) && <DueChip date={lead.next_action_due} />}
                        </div>
                      )}
                    </button>
                  ))}
                  {column.items.length === 0 && (
                    <p className="grid flex-1 place-items-center rounded-xl border border-dashed border-hairline p-4 text-center text-caption text-ink-400">
                      {dragging ? 'Drop here' : 'Nothing here'}
                    </p>
                  )}
                  {column.total > column.items.length && (
                    <Link to={`/leads?status=${stage.key}`} className="px-2 py-1 text-caption font-semibold text-brand-600 hover:underline">
                      + {column.total - column.items.length} more in Leads
                    </Link>
                  )}
                </div>
              </section>
            )
          })}
        </div>
      )}

      {pending && (
        <Modal
          open onClose={() => { setPending(null); setReason('') }}
          title={`Mark ${pending.lead.name} as ${STATUS_META[pending.to].label.toLowerCase()}?`}
          subtitle="The reason is what makes the funnel reviewable later."
          footer={
            <>
              <button onClick={() => { setPending(null); setReason('') }} className="btn-ghost">Cancel</button>
              <button onClick={() => move(pending.lead, pending.to, reason)} disabled={busy || !reason.trim()} className="btn-primary">
                {busy ? <Spinner /> : null} Confirm
              </button>
            </>
          }
        >
          <label className="label" htmlFor="p_reason">Reason</label>
          <input
            id="p_reason" autoFocus className="input" value={reason} onChange={(e) => setReason(e.target.value)}
            placeholder={pending.to === 'lost' ? 'Chose a competitor / budget / went quiet' : 'Out of budget / not our audience / spam'}
            onKeyDown={(e) => e.key === 'Enter' && reason.trim() && !busy && move(pending.lead, pending.to, reason)}
          />
        </Modal>
      )}

      {openId != null && (
        <LeadModal key={openId} leadId={openId} onClose={() => setOpenId(null)} onChanged={board.refetch} onOpenLead={setOpenId} />
      )}
    </>
  )
}
