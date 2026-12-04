/**
 * The AI assistant from the browser's side.
 *
 * Model work runs as background jobs: a POST answers at once with a queued job,
 * and the page polls it until it is done. A call usually takes a few seconds,
 * longer when the model server has to load the model first.
 */

import { useEffect, useState } from 'react'
import { api, type AIJob, type AIStatus } from './api'

export const isFinished = (job: Pick<AIJob, 'status'>) => ['done', 'failed', 'skipped'].includes(job.status)

const POLL_MS = [800, 1200, 1500, 2000, 3000]

/** Poll a job until it finishes (or the signal aborts). `onUpdate` sees each state. */
export async function waitForJob<O = Record<string, any>>(
  id: number, opts: { signal?: AbortSignal; onUpdate?: (job: AIJob<O>) => void } = {},
): Promise<AIJob<O>> {
  for (let i = 0; ; i++) {
    const job = await api.get<AIJob<O>>(`/ai/jobs/${id}`, opts.signal)
    opts.onUpdate?.(job)
    if (isFinished(job)) return job
    await new Promise((resolve, reject) => {
      const t = setTimeout(resolve, POLL_MS[Math.min(i, POLL_MS.length - 1)])
      opts.signal?.addEventListener('abort', () => { clearTimeout(t); reject(new DOMException('aborted', 'AbortError')) })
    })
  }
}

/** A finished job that did not produce anything, as one sentence. */
export function jobProblem(job: AIJob<any>): string | null {
  if (job.status === 'done') return null
  if (job.status === 'skipped') return job.error || 'Nothing to do.'
  return job.error || 'The AI could not finish this.'
}

let cached: { at: number; promise: Promise<AIStatus> } | null = null

/** What the assistant can do right now (cached for a minute across the app). */
export function useAIStatus(): AIStatus | null {
  const [status, setStatus] = useState<AIStatus | null>(null)
  useEffect(() => {
    if (!cached || Date.now() - cached.at > 60_000) {
      cached = { at: Date.now(), promise: api.get<AIStatus>('/ai/status') }
    }
    let live = true
    cached.promise.then((s) => live && setStatus(s)).catch(() => { cached = null })
    return () => { live = false }
  }, [])
  return status
}

/** After an admin changes the AI settings. */
export const forgetAIStatus = () => { cached = null }

export const JOB_LABELS: Record<string, string> = {
  score: 'Scoring', summary: 'Summarising', draft: 'Writing a draft', ask: 'Reading your question', themes: 'Finding themes',
}

/** "queued" with an error means it is waiting to retry: say so. */
export function waitingText(job: AIJob<any>): string {
  if (job.status === 'running') return `${JOB_LABELS[job.kind] ?? 'Working'}…`
  if (job.error) return 'Waiting for the AI server…'
  return 'Queued…'
}
