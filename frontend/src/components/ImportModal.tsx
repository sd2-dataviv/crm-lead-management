import { useState } from 'react'
import { Upload } from 'lucide-react'
import { api, type ImportResult } from '../lib/api'
import { InlineNotice, Modal, Spinner, useToast } from './ui'

export default function ImportModal({ onClose, onImported }: { onClose: () => void; onImported: () => void }) {
  const toast = useToast()
  const [file, setFile] = useState<File | null>(null)
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState<ImportResult | null>(null)

  async function run() {
    if (!file) return
    setBusy(true)
    setResult(null)
    try {
      const r = await api.upload<ImportResult>('/leads/import', file)
      setResult(r)
      if (r.created) onImported()
    } catch (e) {
      toast.push('error', (e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <Modal
      open onClose={onClose} title="Import leads from CSV"
      subtitle="Imported leads arrive as “To review” — a person still decides who qualifies."
      footer={
        <>
          <button onClick={onClose} className="btn-ghost">{result ? 'Done' : 'Cancel'}</button>
          <button onClick={run} disabled={busy || !file} className="btn-primary">
            {busy ? <Spinner /> : <Upload className="h-4 w-4" />} Import
          </button>
        </>
      }
    >
      <div className="space-y-4">
        <div>
          <label className="label" htmlFor="i_file">CSV file (up to 2 MB, 5,000 rows)</label>
          <input
            id="i_file" type="file" accept=".csv,text/csv" className="input"
            onChange={(e) => { setFile(e.target.files?.[0] ?? null); setResult(null) }}
          />
        </div>
        <p className="text-sm text-ink-500">
          The first row must be headers. Recognised columns: <code>name</code>, <code>email</code>, <code>phone</code>,{' '}
          <code>company</code>, <code>handle</code>, <code>platform</code>, <code>location</code>, <code>interest</code>,{' '}
          <code>message</code>, <code>owner</code> (a person's email or name), <code>score</code>, <code>value_estimate</code>, <code>next_action</code>,{' '}
          <code>next_action_due</code>, <code>notes</code>. Common variants like “Full Name” or “Mobile” work too.
          Rows matching an existing lead's email, or handle on the same platform, are skipped.
        </p>

        {result && (
          <div className="space-y-2">
            <InlineNotice tone={result.created ? 'success' : 'info'}>
              <span className="font-semibold">{result.created} lead{result.created === 1 ? '' : 's'} imported.</span>
              {result.skipped_duplicates > 0 && ` ${result.skipped_duplicates} skipped as duplicates.`}
              {result.ignored_columns.length > 0 && ` Columns ignored: ${result.ignored_columns.join(', ')}.`}
            </InlineNotice>
            {result.unknown_owners?.length > 0 && (
              <InlineNotice tone="warn">
                No CRM user matches {result.unknown_owners.length === 1 ? 'this owner' : 'these owners'}, so those
                leads were left unassigned: {result.unknown_owners.join(', ')}. People appear here once they have
                signed in to the CRM.
              </InlineNotice>
            )}
            {result.error_count > 0 && (
              <InlineNotice tone="warn">
                <p className="font-semibold">{result.error_count} row{result.error_count === 1 ? '' : 's'} could not be imported:</p>
                <ul className="mt-1 list-inside list-disc">
                  {result.errors.map((e) => <li key={e.row}>Row {e.row} — {e.error}</li>)}
                </ul>
                {result.error_count > result.errors.length && <p className="mt-1">…and {result.error_count - result.errors.length} more.</p>}
              </InlineNotice>
            )}
          </div>
        )}
      </div>
    </Modal>
  )
}
