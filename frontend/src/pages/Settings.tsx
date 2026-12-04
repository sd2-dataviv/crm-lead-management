import { useEffect, useState } from 'react'
import { Check, CloudDownload, Copy, KeyRound, Plus, RefreshCw, Shuffle, ShieldOff, ShieldCheck, Trash2 } from 'lucide-react'
import { api, type Assignment, type BulkResult, type IntakeKey, type IntakeKeyCreated, type Settings as SettingsData } from '../lib/api'
import { useApi } from '../lib/useApi'
import { dateTime, relativeTime } from '../lib/format'
import { describeSync, syncNowWithToast, type MarketingOsStatus } from '../lib/marketingOs'
import { ErrorState, InlineNotice, LoadingBlock, Modal, PageHeader, Spinner, useToast } from '../components/ui'

const STATE_CLS: Record<IntakeKey['state'], string> = {
  active: 'bg-emerald-500/15 text-emerald-700 dark:text-emerald-300',
  expiring: 'bg-amber-500/15 text-amber-700 dark:text-amber-300',
  expired: 'bg-ink-100 text-ink-500',
  revoked: 'bg-ink-100 text-ink-500',
}

export default function Settings() {
  const { data, loading, error, refetch, setData } = useApi<SettingsData>('/settings')
  return (
    <div className="space-y-6">
      <PageHeader title="Settings" subtitle="How leads come in and who can do what. Every change is recorded in the audit log." />
      {loading && !data && <LoadingBlock rows={4} />}
      {error ? <ErrorState error={error} onRetry={refetch} /> : null}
      {data && (
        <>
          <General settings={data} onSaved={setData} />
          <AssignmentSettings />
          <MarketingOsSettings />
          <IntakeKeys legacy={data.legacy_intake_token_set} perMinute={data.intake_rate_per_minute} />
          <BlockList count={data.blocked_identifiers} onChanged={refetch} />
          <section className="card p-5">
            <h2 className="t-title mb-1">Admins</h2>
            <p className="t-muted mb-3 text-sm">
              Set by whoever deploys the app, in <code>CRM_ADMIN_EMAILS</code>. Everyone else who signs in is a user.
            </p>
            {data.admin_emails.length ? (
              <ul className="flex flex-wrap gap-2">
                {data.admin_emails.map((e) => (
                  <li key={e} className="chip bg-brand-500/15 text-brand-700 dark:text-brand-300"><ShieldCheck className="h-3 w-3" /> {e}</li>
                ))}
              </ul>
            ) : <InlineNotice tone="warn">No admin emails are configured.</InlineNotice>}
            <p className="mt-4 text-caption text-ink-400">
              Version {data.version} · sign-in: {data.auth_mode === 'platform' ? 'WorkflowHub' : 'development mode (none)'} ·
              audit log kept {data.audit_retention_days} days
            </p>
          </section>
        </>
      )}
    </div>
  )
}

/* ------------------------------------------------------------------ general */
function General({ settings, onSaved }: { settings: SettingsData; onSaved: (s: SettingsData) => void }) {
  const toast = useToast()
  const [name, setName] = useState(settings.organization_name)
  const [threshold, setThreshold] = useState(String(settings.promote_threshold))
  const [busy, setBusy] = useState(false)
  useEffect(() => { setName(settings.organization_name); setThreshold(String(settings.promote_threshold)) }, [settings])

  const t = Number(threshold)
  const valid = name.trim() !== '' && threshold !== '' && Number.isFinite(t) && t >= 0 && t <= 100
  const dirty = name.trim() !== settings.organization_name || t !== settings.promote_threshold

  async function save(body: Record<string, unknown>, done: string) {
    setBusy(true)
    try {
      onSaved(await api.patch<SettingsData>('/settings', body))
      toast.push('success', done)
    } catch (e) {
      toast.push('error', (e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="card p-5">
      <h2 className="t-title mb-4">General</h2>
      <div className="grid gap-4 sm:grid-cols-2">
        <div>
          <label className="label" htmlFor="s_org">Organisation name</label>
          <input id="s_org" className="input" value={name} onChange={(e) => setName(e.target.value)} />
        </div>
        <div>
          <label className="label" htmlFor="s_threshold">Promotion threshold (0–100)</label>
          <input id="s_threshold" type="number" min={0} max={100} className="input" value={threshold}
            onChange={(e) => setThreshold(e.target.value)} />
          <p className="mt-1.5 text-caption text-ink-500">
            Intake items scoring below this are ignored unless the sender labelled them a lead.
            {settings.promote_threshold_overridden
              ? <> The deployment default is {settings.promote_threshold_default}.{' '}
                  <button className="underline" disabled={busy}
                    onClick={() => save({ reset_promote_threshold: true }, 'Threshold back to the default.')}>Use the default</button></>
              : ' This is the deployment default.'}
          </p>
        </div>
      </div>
      <div className="mt-4 flex justify-end">
        <button className="btn-primary" disabled={busy || !dirty || !valid}
          onClick={() => save({ organization_name: name.trim(), promote_threshold: t }, 'Settings saved.')}>
          {busy ? <Spinner /> : null} Save
        </button>
      </div>
    </section>
  )
}

/* -------------------------------------------------------------- intake keys */
function IntakeKeys({ legacy, perMinute }: { legacy: boolean; perMinute: number }) {
  const { data: keys, loading, error, refetch } = useApi<IntakeKey[]>('/intake-keys')
  const toast = useToast()
  const [name, setName] = useState('')
  const [busy, setBusy] = useState<string | null>(null)
  const [shown, setShown] = useState<IntakeKeyCreated | null>(null)
  const [rotating, setRotating] = useState<IntakeKey | null>(null)
  const [grace, setGrace] = useState('24')

  async function act(key: string, fn: () => Promise<unknown>, done?: string) {
    setBusy(key)
    try {
      const out = await fn()
      if (done) toast.push('success', done)
      refetch()
      return out
    } catch (e) {
      toast.push('error', (e as Error).message)
    } finally {
      setBusy(null)
    }
  }

  const create = async () => {
    const out = await act('create', () => api.post<IntakeKeyCreated>('/intake-keys', { name: name.trim() }))
    if (out) { setShown(out as IntakeKeyCreated); setName('') }
  }
  const rotate = async () => {
    if (!rotating) return
    const out = await act(`rotate-${rotating.id}`, () =>
      api.post<IntakeKeyCreated>(`/intake-keys/${rotating.id}/rotate`, { grace_hours: Number(grace) }))
    if (out) { setShown(out as IntakeKeyCreated); setRotating(null) }
  }
  const revoke = (k: IntakeKey) => {
    if (!window.confirm(`Revoke "${k.name}" (${k.prefix}…)? Anything still using it will be refused straight away.`)) return
    act(`revoke-${k.id}`, () => api.post(`/intake-keys/${k.id}/revoke`), 'Key revoked.')
  }

  return (
    <section className="card p-5">
      <div className="mb-1 flex items-center gap-2"><KeyRound className="h-4 w-4 text-ink-400" /><h2 className="t-title">Intake keys</h2></div>
      <p className="t-muted mb-4 text-sm">
        One key per system that pushes leads (ai-marketing-os, a web form…). It is sent as the{' '}
        <code>X-Intake-Token</code> header to <code>/api/v1/intake/leads</code>. Each key may make {perMinute} calls a minute.
      </p>
      {legacy && (
        <div className="mb-4">
          <InlineNotice tone="info">
            The older single <code>INTAKE_TOKEN</code> setting is also still accepted. Once every sender uses its own key,
            remove that setting to switch it off.
          </InlineNotice>
        </div>
      )}

      <div className="mb-4 flex gap-2">
        <input className="input" placeholder="What is this key for? e.g. ai-marketing-os" aria-label="New key name"
          value={name} maxLength={100} onChange={(e) => setName(e.target.value)}
          onKeyDown={(e) => e.key === 'Enter' && name.trim() && create()} />
        <button className="btn-primary shrink-0" disabled={!!busy || !name.trim()} onClick={create}>
          {busy === 'create' ? <Spinner /> : <Plus className="h-4 w-4" />} New key
        </button>
      </div>

      {loading && !keys && <LoadingBlock rows={2} />}
      {error ? <ErrorState error={error} onRetry={refetch} /> : null}
      {keys && keys.length === 0 && <p className="text-sm text-ink-500">No keys yet.</p>}
      {keys && keys.length > 0 && (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left text-caption text-ink-500">
                <th className="py-2 pr-3 font-medium">Name</th><th className="py-2 pr-3 font-medium">Key</th>
                <th className="py-2 pr-3 font-medium">State</th><th className="py-2 pr-3 font-medium">Last used</th>
                <th className="py-2 pr-3 font-medium">Calls</th><th className="py-2" />
              </tr>
            </thead>
            <tbody className="divide-y divide-hairline">
              {keys.map((k) => {
                const usable = k.state === 'active' || k.state === 'expiring'
                return (
                  <tr key={k.id} className={usable ? '' : 'text-ink-400'}>
                    <td className="py-2 pr-3 font-medium text-ink-900">{k.name}</td>
                    <td className="py-2 pr-3 font-mono text-xs">{k.prefix}…</td>
                    <td className="py-2 pr-3">
                      <span className={`chip ${STATE_CLS[k.state]}`}
                        title={k.expires_at ? `Stops working ${dateTime(k.expires_at)}` : undefined}>
                        {k.state}{k.state === 'expiring' && k.expires_at ? ` · ${dateTime(k.expires_at)}` : ''}
                      </span>
                    </td>
                    <td className="py-2 pr-3" title={k.last_used_at ? dateTime(k.last_used_at) : undefined}>
                      {k.last_used_at ? relativeTime(k.last_used_at) : 'never'}
                    </td>
                    <td className="py-2 pr-3 tabular-nums">{k.use_count}</td>
                    <td className="py-2 text-right">
                      {usable && (
                        <div className="flex justify-end gap-1.5">
                          {k.state === 'active' && (
                            <button className="btn-ghost btn-sm" disabled={!!busy} onClick={() => setRotating(k)}>
                              <RefreshCw className="h-3.5 w-3.5" /> Rotate
                            </button>
                          )}
                          <button className="btn-ghost btn-sm" disabled={!!busy} onClick={() => revoke(k)}>
                            {busy === `revoke-${k.id}` ? <Spinner className="h-3 w-3" /> : <Trash2 className="h-3.5 w-3.5" />} Revoke
                          </button>
                        </div>
                      )}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}

      {shown && <ShowKeyOnce created={shown} onClose={() => setShown(null)} />}
      {rotating && (
        <Modal open title={`Rotate "${rotating.name}"`} onClose={() => setRotating(null)}
          footer={<>
            <button className="btn-ghost" onClick={() => setRotating(null)}>Cancel</button>
            <button className="btn-primary" disabled={!!busy} onClick={rotate}>
              {busy ? <Spinner /> : <RefreshCw className="h-4 w-4" />} Rotate
            </button>
          </>}>
          <p className="mb-3 text-sm text-ink-700">
            A new key is issued now. Keep the old one working long enough to update the sending system.
          </p>
          <label className="label" htmlFor="k_grace">Old key keeps working for</label>
          <select id="k_grace" className="input" value={grace} onChange={(e) => setGrace(e.target.value)}>
            <option value="0">No time: stop it now</option>
            <option value="1">1 hour</option>
            <option value="24">24 hours</option>
            <option value="72">3 days</option>
            <option value="168">7 days</option>
          </select>
        </Modal>
      )}
    </section>
  )
}

function ShowKeyOnce({ created, onClose }: { created: IntakeKeyCreated; onClose: () => void }) {
  const [copied, setCopied] = useState(false)
  const copy = async () => {
    try { await navigator.clipboard.writeText(created.key); setCopied(true) } catch { /* select it by hand */ }
  }
  return (
    <Modal open title={`Key for "${created.name}"`} onClose={onClose}
      footer={<button className="btn-primary" onClick={onClose}>I have saved it</button>}>
      <InlineNotice tone="warn">This is the only time the key is shown. Only a fingerprint of it is stored.</InlineNotice>
      <div className="mt-3 flex gap-2">
        <input readOnly className="input font-mono text-xs" value={created.key} aria-label="New intake key"
          onFocus={(e) => e.currentTarget.select()} data-testid="new-intake-key" />
        <button className="btn-ghost shrink-0" onClick={copy}>
          {copied ? <Check className="h-4 w-4" /> : <Copy className="h-4 w-4" />} {copied ? 'Copied' : 'Copy'}
        </button>
      </div>
      <p className="mt-3 text-caption text-ink-500">
        Send it as <code>X-Intake-Token: {created.prefix}…</code> on <code>POST /api/v1/intake/leads</code>.
      </p>
    </Modal>
  )
}

/* ------------------------------------------------------- erasure block list */
function BlockList({ count, onChanged }: { count: number; onChanged: () => void }) {
  const toast = useToast()
  const [form, setForm] = useState({ email: '', phone: '', handle: '', platform: '' })
  const [busy, setBusy] = useState<string | null>(null)
  const [result, setResult] = useState<string | null>(null)
  const filled = form.email.trim() || form.phone.trim() || (form.handle.trim() && form.platform.trim())

  async function go(kind: 'check' | 'lift') {
    if (kind === 'lift' && !window.confirm('Allow this person to be added to the CRM again?')) return
    setBusy(kind)
    try {
      if (kind === 'check') {
        const r = await api.post<{ blocked: boolean }>('/privacy/blocklist/check', form)
        setResult(r.blocked ? 'Blocked: this person asked to be erased.' : 'Not blocked.')
      } else {
        const r = await api.post<{ removed: number }>('/privacy/blocklist/lift', form)
        setResult(r.removed ? 'Block lifted. They can be added again.' : 'Nothing to lift: they were not blocked.')
        onChanged()
      }
    } catch (e) {
      toast.push('error', (e as Error).message)
    } finally {
      setBusy(null)
    }
  }
  const set = (k: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement>) => {
    setResult(null); setForm((f) => ({ ...f, [k]: e.target.value }))
  }

  return (
    <section className="card p-5">
      <div className="mb-1 flex items-center gap-2"><ShieldOff className="h-4 w-4 text-ink-400" /><h2 className="t-title">Erasure block list</h2></div>
      <p className="t-muted mb-4 text-sm">
        When a lead is erased at the person's request, their email, phone and handle are kept here as fingerprints
        (not readable) so intake, imports or a colleague don't add them back. {count} identifier{count === 1 ? '' : 's'} blocked.
        If someone comes back and consents, lift their block.
      </p>
      <div className="grid gap-3 sm:grid-cols-4">
        <input className="input" placeholder="Email" aria-label="Email" value={form.email} onChange={set('email')} />
        <input className="input" placeholder="Phone" aria-label="Phone" value={form.phone} onChange={set('phone')} />
        <input className="input" placeholder="Handle" aria-label="Handle" value={form.handle} onChange={set('handle')} />
        <input className="input" placeholder="Platform (with handle)" aria-label="Platform" value={form.platform} onChange={set('platform')} />
      </div>
      <div className="mt-3 flex items-center gap-2">
        <button className="btn-ghost btn-sm" disabled={!filled || !!busy} onClick={() => go('check')}>
          {busy === 'check' ? <Spinner className="h-3 w-3" /> : null} Check
        </button>
        <button className="btn-ghost btn-sm" disabled={!filled || !!busy} onClick={() => go('lift')}>
          {busy === 'lift' ? <Spinner className="h-3 w-3" /> : null} Lift block
        </button>
        {result && <span className="text-sm text-ink-700" role="status">{result}</span>}
      </div>
    </section>
  )
}

/* ------------------------------------------------------------ assignment */
function AssignmentSettings() {
  const { data, error, refetch, setData } = useApi<Assignment>('/assignment')
  const toast = useToast()
  const [busy, setBusy] = useState<string | null>(null)

  async function save(body: Record<string, unknown>, done: string) {
    setBusy(Object.keys(body)[0])
    try {
      setData(await api.patch<Assignment>('/assignment', body))
      toast.push('success', done)
    } catch (e) {
      toast.push('error', (e as Error).message)
    } finally {
      setBusy(null)
    }
  }
  async function distribute() {
    setBusy('distribute')
    try {
      const r = await api.post<BulkResult & { assigned: number }>('/assignment/distribute')
      toast.push('success', `Assigned ${r.assigned} lead${r.assigned === 1 ? '' : 's'}: `
        + (Object.entries(r.by_person ?? {}).map(([p, n]) => `${p} ${n}`).join(', ') || 'none'))
      refetch()
    } catch (e) {
      toast.push('error', (e as Error).message)
    } finally {
      setBusy(null)
    }
  }

  if (error) return <ErrorState error={error} onRetry={refetch} />
  if (!data) return <LoadingBlock rows={2} />
  const pool = data.people.filter((p) => p.in_pool).map((p) => p.id)
  const togglePerson = (id: number) =>
    save({ pool: pool.includes(id) ? pool.filter((x) => x !== id) : [...pool, id] }, 'Pool updated.')
  const active = data.people.filter((p) => p.is_active)

  return (
    <section className="card p-5" aria-labelledby="assign-heading" data-testid="assignment-settings">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 id="assign-heading" className="t-title mb-1">Automatic assignment</h2>
          <p className="t-muted max-w-2xl text-sm">
            New leads that arrive without an owner (intake, or CSV rows with no owner) go to whoever below has the
            fewest open leads. Ties go to whoever has waited longest for one.
          </p>
        </div>
        <label className="flex items-center gap-2 text-sm font-medium text-ink-800">
          <input type="checkbox" checked={data.auto_assign} disabled={busy !== null}
            onChange={(e) => save({ auto_assign: e.target.checked }, e.target.checked ? 'Automatic assignment is on.' : 'Automatic assignment is off.')} />
          {data.auto_assign ? 'On' : 'Off'}
        </label>
      </div>

      <p className="label mt-4">Who takes new leads</p>
      {active.length === 0 ? (
        <p className="text-sm text-ink-500">Nobody has signed in yet. People appear here after their first sign-in.</p>
      ) : (
        <ul className="divide-y divide-hairline rounded-lg border border-hairline">
          {active.map((p) => (
            <li key={p.id} className="flex items-center gap-3 px-3 py-2 text-sm">
              <input type="checkbox" id={`pool-${p.id}`} checked={p.in_pool} disabled={busy !== null}
                onChange={() => togglePerson(p.id)} />
              <label htmlFor={`pool-${p.id}`} className="min-w-0 flex-1 truncate text-ink-800">
                {p.name}{p.email && p.email !== p.name ? <span className="ml-1.5 text-ink-400">{p.email}</span> : null}
              </label>
              <span className="nums shrink-0 text-caption text-ink-500">{p.open_leads} open</span>
              <span className="hidden w-36 shrink-0 text-right text-caption text-ink-400 sm:block">
                {p.last_assigned_at ? `last given one ${relativeTime(p.last_assigned_at)}` : ''}
              </span>
            </li>
          ))}
        </ul>
      )}
      {data.auto_assign && pool.length === 0 && (
        <div className="mt-3"><InlineNotice tone="warn">Nobody is in the pool, so new leads stay unassigned.</InlineNotice></div>
      )}

      <div className="mt-4 flex flex-wrap items-center gap-3">
        <button className="btn-ghost btn-sm" onClick={distribute} disabled={busy !== null || pool.length === 0 || data.unassigned_open === 0}>
          {busy === 'distribute' ? <Spinner className="h-3 w-3" /> : <Shuffle className="h-3.5 w-3.5" />}
          Distribute {data.unassigned_open} unassigned open lead{data.unassigned_open === 1 ? '' : 's'} now
        </button>
        <span className="text-caption text-ink-500">Closed leads are left alone. You can also assign a selection from the Leads page.</span>
      </div>
    </section>
  )
}


function MarketingOsSettings() {
  const { data, error, refetch } = useApi<MarketingOsStatus>('/marketing-os')
  const toast = useToast()
  const [busy, setBusy] = useState(false)

  async function syncNow() {
    setBusy(true)
    await syncNowWithToast(toast.push)
    setBusy(false)
    refetch()
  }

  if (error) return <ErrorState error={error} onRetry={refetch} />
  if (!data) return <LoadingBlock rows={2} />
  const last = data.last
  const failed = !!last?.detail?.error

  return (
    <section className="card p-5" aria-labelledby="mos-heading" data-testid="marketing-os-settings">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 id="mos-heading" className="t-title mb-1">Leads from ai-marketing-os</h2>
          <p className="t-muted max-w-2xl text-sm">
            New leads found by ai-marketing-os are copied here, as you, with their stage and score. People already in
            the CRM are linked rather than added twice, and anyone on the block list is skipped.
            {data.connected && (data.auto_sync_minutes > 0
              ? ` It also syncs when an admin opens the app, at most every ${data.auto_sync_minutes} minutes.`
              : ' It syncs only when you ask.')}
          </p>
        </div>
        {data.connected && (
          <button className="btn-ghost btn-sm" onClick={syncNow} disabled={busy}>
            {busy ? <Spinner className="h-3 w-3" /> : <CloudDownload className="h-3.5 w-3.5" />} Sync now
          </button>
        )}
      </div>

      {!data.connected ? (
        <div className="mt-3">
          <InlineNotice tone="warn">
            Not connected. On WorkflowHub this switches on once this app's <code>node.yaml</code> lists
            {' '}<code>marketing-os</code> under <code>uses:</code> and the app is uploaded again.
          </InlineNotice>
        </div>
      ) : last ? (
        <div className="mt-3">
          <InlineNotice tone={failed ? 'error' : 'info'}>
            <span className="font-semibold">Last sync {relativeTime(last.at)}</span>
            <span className="text-ink-500"> ({dateTime(last.at)}, {last.detail?.auto ? 'automatic, opened by ' : 'by '}{last.by})</span>
            {': '}
            {failed ? last.detail?.error : last.detail ? describeSync(last.detail) : last.summary}
          </InlineNotice>
        </div>
      ) : (
        <p className="mt-3 text-sm text-ink-500">No sync yet.</p>
      )}
    </section>
  )
}
