import { useEffect, useRef, useState } from 'react'
import { Activity, AlertTriangle, CheckCircle2, DatabaseBackup, Download, HardDriveUpload, History, XCircle } from 'lucide-react'
import { api, type BackupFile, type BackupStatus, type SystemInfo } from '../lib/api'
import { useApi } from '../lib/useApi'
import { dateTime, relativeTime } from '../lib/format'
import { ErrorState, InlineNotice, LoadingBlock, Modal, PageHeader, Spinner, useToast } from '../components/ui'

const CHECK_LABELS: Record<string, string> = {
  database: 'Database', schema: 'Database schema', auth_service: 'WorkflowHub sign-in service', backups: 'Backups',
  ai: 'AI model server', web_search: 'Web search (SearXNG)',
}

const size = (n: number) => (n > 1e6 ? `${(n / 1e6).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1e3))} kB`)

export default function System() {
  const sys = useApi<SystemInfo>('/system')
  const backups = useApi<BackupStatus>('/backups')
  const pending = backups.data?.available && (backups.data.pending.backup || backups.data.pending.restore)

  // While the backup service has work queued, check again every few seconds.
  useEffect(() => {
    if (!pending) return
    const t = setInterval(() => { backups.refetch(); sys.refetch() }, 5000)
    return () => clearInterval(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pending])

  return (
    <div className="space-y-6">
      <PageHeader title="System" subtitle="Is everything working, what went wrong recently, and backups." />
      {sys.loading && !sys.data && <LoadingBlock rows={3} />}
      {sys.error ? <ErrorState error={sys.error} onRetry={sys.refetch} /> : null}
      {sys.data && <Health info={sys.data} onRefresh={sys.refetch} />}
      {sys.data && <Errors info={sys.data} />}
      {backups.error ? <ErrorState error={backups.error} onRetry={backups.refetch} /> : null}
      {backups.data && <Backups state={backups.data} onChanged={() => { backups.refetch(); sys.refetch() }} />}
    </div>
  )
}

function Health({ info, onRefresh }: { info: SystemInfo; onRefresh: () => void }) {
  const tone = info.status === 'ok' ? 'text-emerald-600' : info.status === 'degraded' ? 'text-amber-600' : 'text-red-600'
  return (
    <section className="card p-5">
      <div className="mb-4 flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Activity className={`h-4 w-4 ${tone}`} />
          <h2 className="t-title">Health: <span className={tone}>{info.status}</span></h2>
        </div>
        <button className="btn-ghost btn-sm" onClick={onRefresh}>Check again</button>
      </div>
      <ul className="grid gap-3 sm:grid-cols-2">
        {Object.entries(info.checks).map(([key, c]) => (
          <li key={key} className="card-inset flex items-start gap-2.5 p-3">
            {c.ok ? <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600" />
              : <XCircle className="mt-0.5 h-4 w-4 shrink-0 text-red-600" />}
            <div className="min-w-0 text-sm">
              <p className="font-medium text-ink-900">{CHECK_LABELS[key] ?? key}</p>
              <p className="text-caption text-ink-500">
                {c.skipped ? `Not checked: ${c.skipped}`
                  : c.error ? `Problem: ${c.error}`
                  : key === 'schema' ? `At ${c.current}${c.ok ? '' : `, expected ${c.expected}`}`
                  : key === 'backups' ? (c.overdue ? 'The last backup is overdue or failed.'
                    : !c.service_alive ? 'The backup service is not running.'
                    : c.last_backup_at ? `Last backup ${relativeTime(c.last_backup_at)}` : 'No backup yet.')
                  : key === 'ai' ? `${c.model}${c.loaded ? ', loaded' : ', not loaded yet (the first request will be slower)'}`
                  : c.ms !== undefined ? `Answered in ${c.ms} ms` : 'OK'}
              </p>
            </div>
          </li>
        ))}
      </ul>
      <p className="mt-3 text-caption text-ink-400">Version {info.version}</p>
    </section>
  )
}

function Errors({ info }: { info: SystemInfo }) {
  return (
    <section className="card p-5">
      <div className="mb-1 flex items-center gap-2"><AlertTriangle className="h-4 w-4 text-ink-400" /><h2 className="t-title">Recent errors</h2></div>
      <p className="t-muted mb-3 text-sm">
        Unexpected failures since the app last started. Someone who saw an error can quote its reference, which
        matches a line in the app's logs.
      </p>
      {info.recent_errors.length === 0 ? <p className="text-sm text-ink-500">None.</p> : (
        <ul className="divide-y divide-hairline text-sm">
          {info.recent_errors.slice(0, 20).map((e, i) => (
            <li key={i} className="py-2">
              <p className="text-ink-900">{e.error ?? e.message}</p>
              <p className="text-caption text-ink-500">
                {relativeTime(e.at)} · {e.logger}{e.request_id && <> · reference <code>{e.request_id}</code></>}
              </p>
              {e.where && <p className="mt-0.5 truncate font-mono text-caption text-ink-400" title={e.where}>{e.where}</p>}
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

/* ----------------------------------------------------------------- backups */
function Backups({ state, onChanged }: { state: BackupStatus; onChanged: () => void }) {
  const toast = useToast()
  const [busy, setBusy] = useState<string | null>(null)
  const [restoring, setRestoring] = useState<BackupFile | null>(null)
  const file = useRef<HTMLInputElement>(null)

  if (!state.available) {
    return (
      <section className="card p-5">
        <div className="mb-1 flex items-center gap-2"><DatabaseBackup className="h-4 w-4 text-ink-400" /><h2 className="t-title">Backups</h2></div>
        <InlineNotice tone="info">{state.reason}</InlineNotice>
      </section>
    )
  }

  async function act(key: string, fn: () => Promise<unknown>, done: string) {
    setBusy(key)
    try {
      await fn()
      toast.push('success', done)
      onChanged()
    } catch (e) {
      toast.push('error', (e as Error).message)
    } finally {
      setBusy(null)
    }
  }

  const upload = (f: File) => act('upload', () => api.upload('/backups/upload', f), 'Backup uploaded. You can restore it from the list.')

  return (
    <section className="card p-5">
      <div className="mb-1 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2"><DatabaseBackup className="h-4 w-4 text-ink-400" /><h2 className="t-title">Backups</h2></div>
        <div className="flex gap-2">
          <input ref={file} type="file" accept=".dump" className="hidden" aria-label="Backup file to upload"
            onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ''; if (f) upload(f) }} />
          <button className="btn-ghost btn-sm" disabled={!!busy} onClick={() => file.current?.click()}>
            {busy === 'upload' ? <Spinner className="h-3 w-3" /> : <HardDriveUpload className="h-3.5 w-3.5" />} Upload a backup
          </button>
          <button className="btn-primary btn-sm" disabled={!!busy || state.pending.backup}
            onClick={() => act('run', () => api.post('/backups/run'), 'Backup started. It appears below within a minute.')}>
            {busy === 'run' || state.pending.backup ? <Spinner className="h-3 w-3" /> : <DatabaseBackup className="h-3.5 w-3.5" />} Back up now
          </button>
        </div>
      </div>
      <p className="t-muted mb-4 text-sm">
        A full copy of the database every {state.interval_hours} h; the newest {state.keep} are kept. Download one now
        and then to keep a copy off this server.
      </p>

      {!state.service_alive && (
        <div className="mb-3"><InlineNotice tone="error">The backup service is not running, so no backups are being made.</InlineNotice></div>
      )}
      {state.last_backup && !state.last_backup.ok && (
        <div className="mb-3"><InlineNotice tone="error">Last backup failed: {state.last_backup.message}</InlineNotice></div>
      )}
      {state.pending.restore && (
        <div className="mb-3"><InlineNotice tone="warn">Restoring {state.pending.restore.file}… the app may be briefly unavailable.</InlineNotice></div>
      )}
      {state.last_restore && (
        <div className="mb-3">
          <InlineNotice tone={state.last_restore.ok ? 'success' : 'error'}>
            <span className="font-semibold">Last restore ({relativeTime(state.last_restore.finished_at)}):</span> {state.last_restore.message}
          </InlineNotice>
        </div>
      )}

      {state.files.length === 0 ? <p className="text-sm text-ink-500">No backups yet.</p> : (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left text-caption text-ink-500">
                <th className="py-2 pr-3 font-medium">Backup</th><th className="py-2 pr-3 font-medium">Made</th>
                <th className="py-2 pr-3 font-medium">Size</th><th className="py-2" />
              </tr>
            </thead>
            <tbody className="divide-y divide-hairline">
              {state.files.map((f) => (
                <tr key={f.name}>
                  <td className="py-2 pr-3">
                    <span className="font-mono text-xs text-ink-900">{f.name}</span>
                    {f.kind !== 'scheduled' && (
                      <span className="chip ml-2 bg-ink-100 text-ink-600">{f.kind === 'pre-restore' ? 'before a restore' : 'uploaded'}</span>
                    )}
                  </td>
                  <td className="py-2 pr-3 text-ink-600" title={dateTime(f.created_at)}>{relativeTime(f.created_at)}</td>
                  <td className="py-2 pr-3 tabular-nums text-ink-600">{size(f.size)}</td>
                  <td className="py-2 text-right">
                    <div className="flex justify-end gap-1.5">
                      <button className="btn-ghost btn-sm" disabled={!!busy}
                        onClick={() => act(`dl-${f.name}`, () => api.download(`/backups/download?name=${encodeURIComponent(f.name)}`,
                          f.name.split('/').pop()!), 'Download started.')}>
                        {busy === `dl-${f.name}` ? <Spinner className="h-3 w-3" /> : <Download className="h-3.5 w-3.5" />} Download
                      </button>
                      <button className="btn-ghost btn-sm" disabled={!!busy || !!state.pending.restore} onClick={() => setRestoring(f)}>
                        <History className="h-3.5 w-3.5" /> Restore
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {restoring && <RestoreDialog file={restoring} onClose={() => setRestoring(null)} onDone={onChanged} />}
    </section>
  )
}

function RestoreDialog({ file, onClose, onDone }: { file: BackupFile; onClose: () => void; onDone: () => void }) {
  const toast = useToast()
  const [typed, setTyped] = useState('')
  const [busy, setBusy] = useState(false)
  const go = async () => {
    setBusy(true)
    try {
      await api.post('/backups/restore', { name: file.name, confirm: typed })
      toast.push('success', 'Restore started. A copy of the current data is saved first.')
      onDone()
      onClose()
    } catch (e) {
      toast.push('error', (e as Error).message)
      setBusy(false)
    }
  }
  return (
    <Modal open title="Restore this backup?" onClose={onClose}
      footer={<>
        <button className="btn-ghost" onClick={onClose}>Cancel</button>
        <button className="btn-danger" disabled={typed !== 'RESTORE' || busy} onClick={go}>
          {busy ? <Spinner /> : <History className="h-4 w-4" />} Restore
        </button>
      </>}>
      <InlineNotice tone="warn">
        Every lead, timeline and setting is replaced with the contents of <code>{file.name}</code>
        {' '}(made {dateTime(file.created_at)}). Anything added since then is lost, except in the safety copy
        taken just before the restore.
      </InlineNotice>
      <label className="label mt-4" htmlFor="r_confirm">Type RESTORE to confirm</label>
      <input id="r_confirm" className="input" autoComplete="off" value={typed} onChange={(e) => setTyped(e.target.value)} />
    </Modal>
  )
}
