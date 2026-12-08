import type { LeadStatus } from './api'

export const CURRENCY = import.meta.env.VITE_CURRENCY ?? '₹'

export const PLATFORM_META: Record<string, { label: string; badge: string; dot: string }> = {
  instagram: { label: 'Instagram', badge: 'bg-fuchsia-50 text-fuchsia-700 border-fuchsia-200', dot: 'bg-fuchsia-500' },
  facebook: { label: 'Facebook', badge: 'bg-blue-50 text-blue-700 border-blue-200', dot: 'bg-blue-600' },
  linkedin: { label: 'LinkedIn', badge: 'bg-sky-100 text-sky-800 border-blue-200', dot: 'bg-sky-600' },
  email: { label: 'Email', badge: 'bg-amber-50 text-amber-700 border-amber-200', dot: 'bg-amber-500' },
}

/** Funnel order. Labels are what a person calls the stage, not the stored key. */
export const STATUSES: { key: LeadStatus; label: string; cls: string; bar: string; hint: string }[] = [
  { key: 'new', label: 'To review', cls: 'bg-brand-100 text-brand-800', bar: 'bg-brand-400', hint: 'Scored, waiting for a person to decide' },
  { key: 'qualified', label: 'Qualified', cls: 'bg-emerald-100 text-emerald-800', bar: 'bg-emerald-500', hint: 'A good fit — reach out' },
  { key: 'contacted', label: 'Contacted', cls: 'bg-violet-100 text-violet-800', bar: 'bg-violet-500', hint: 'In conversation' },
  { key: 'converted', label: 'Converted', cls: 'bg-teal-100 text-teal-800', bar: 'bg-teal-500', hint: 'Won' },
  { key: 'disqualified', label: 'Not qualified', cls: 'bg-ink-100 text-ink-600', bar: 'bg-ink-300', hint: 'Not a fit' },
  { key: 'lost', label: 'Lost', cls: 'bg-red-100 text-red-800', bar: 'bg-red-500', hint: 'Qualified, but did not buy' },
]
export const STATUS_META = Object.fromEntries(STATUSES.map((s) => [s.key, s])) as Record<LeadStatus, (typeof STATUSES)[number]>
export const NEEDS_REASON: LeadStatus[] = ['disqualified', 'lost']
export const OPEN: LeadStatus[] = ['new', 'qualified', 'contacted']

export const SOURCE_LABELS: Record<string, string> = {
  comment: 'Comment', message: 'Direct message', email: 'Email', web_form: 'Web form',
  referral: 'Referral', event: 'Event', import: 'Import', manual: 'Added by hand', discovery: 'Lead Finder',
}

export const titleCase = (s: string) => s.replace(/[_-]+/g, ' ').replace(/^\w/, (c) => c.toUpperCase())

export function money(n: number | null | undefined): string {
  if (n == null) return '—'
  return `${CURRENCY}${n.toLocaleString(undefined, { maximumFractionDigits: 0 })}`
}

/** Stored timestamps are naive UTC; tell the parser so. */
const parse = (iso: string) => new Date(iso.endsWith('Z') || iso.includes('+') ? iso : `${iso}Z`)

export function relativeTime(iso: string | null | undefined): string {
  if (!iso) return '—'
  const then = parse(iso).getTime()
  const mins = Math.round((Date.now() - then) / 60000)
  if (mins < 1) return 'just now'
  if (mins < 60) return `${mins}m ago`
  const hrs = Math.round(mins / 60)
  if (hrs < 24) return `${hrs}h ago`
  const days = Math.round(hrs / 24)
  if (days < 30) return `${days}d ago`
  return new Date(then).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' })
}

export function dateTime(iso: string | null | undefined): string {
  if (!iso) return '—'
  return parse(iso).toLocaleString(undefined, { day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' })
}

/** Today in the user's own timezone, as the API's date format. */
export function localToday(): string {
  const d = new Date()
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
}

/** A follow-up date as a person would say it, and whether it is late. */
export function dueLabel(iso: string | null): { text: string; tone: 'late' | 'today' | 'later' } | null {
  if (!iso) return null
  const day = (s: string) => new Date(`${s}T00:00:00`).getTime()
  const diff = Math.round((day(iso) - day(localToday())) / 86_400_000)
  if (diff < 0) return { text: diff === -1 ? 'Due yesterday' : `${-diff} days overdue`, tone: 'late' }
  if (diff === 0) return { text: 'Due today', tone: 'today' }
  if (diff === 1) return { text: 'Due tomorrow', tone: 'later' }
  const date = new Date(`${iso}T00:00:00`).toLocaleDateString(undefined, { day: 'numeric', month: 'short' })
  return { text: `Due ${date}`, tone: 'later' }
}
