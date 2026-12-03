/** Shared primitives: states, badges, modal, toasts. Kept in one file so the
 *  visual language stays consistent across screens. */

import {
  createContext, useCallback, useContext, useEffect, useMemo, useState,
  type ReactNode,
} from 'react'
import { AlertTriangle, CheckCircle2, Info, Loader2, X, XCircle } from 'lucide-react'
import { PLATFORM_META, STATUS_META, dueLabel, titleCase } from '../lib/format'
import type { LeadStatus } from '../lib/api'

/* --------------------------------------------------------------- badges */
export function PlatformBadge({ platform }: { platform: string }) {
  const meta = PLATFORM_META[platform] ?? { label: titleCase(platform), badge: 'bg-ink-100 text-ink-700 border-hairline', dot: 'bg-ink-400' }
  return (
    <span className={`chip border ${meta.badge}`}>
      <span className={`h-1.5 w-1.5 rounded-full ${meta.dot}`} />
      {meta.label}
    </span>
  )
}

export function StatusChip({ status }: { status: LeadStatus }) {
  const meta = STATUS_META[status]
  return <span className={`chip whitespace-nowrap ${meta?.cls ?? 'bg-ink-100 text-ink-600'}`}>{meta?.label ?? status}</span>
}

export function ScoreBar({ score }: { score: number }) {
  const tone = score >= 70 ? 'bg-emerald-500' : score >= 40 ? 'bg-amber-500' : 'bg-ink-300'
  return (
    <div className="flex items-center gap-2" title={`Intent score ${Math.round(score)} of 100`}>
      <div className="h-1.5 w-16 overflow-hidden rounded-full bg-ink-100">
        <div className={`h-full rounded-full ${tone}`} style={{ width: `${Math.max(2, Math.min(100, score))}%` }} />
      </div>
      <span className="nums text-xs text-ink-600">{Math.round(score)}</span>
    </div>
  )
}

export function DueChip({ date }: { date: string | null }) {
  const due = dueLabel(date)
  if (!due) return null
  const cls = due.tone === 'late' ? 'bg-red-100 text-red-800' : due.tone === 'today' ? 'bg-amber-100 text-amber-800' : 'bg-ink-100 text-ink-600'
  return <span className={`chip whitespace-nowrap ${cls}`}>{due.text}</span>
}

/* ---------------------------------------------------------------- states */
export function Spinner({ className = 'h-4 w-4' }: { className?: string }) {
  return <Loader2 className={`${className} animate-spin`} />
}

export function LoadingBlock({ label = 'Loading…', rows = 3 }: { label?: string; rows?: number }) {
  return (
    <div className="space-y-3 p-6" role="status" aria-live="polite">
      <div className="flex items-center gap-2 text-sm text-ink-500">
        <Spinner /> {label}
      </div>
      {Array.from({ length: rows }).map((_, i) => (
        <div key={i} className="skeleton h-12 w-full" />
      ))}
    </div>
  )
}

export function EmptyState({
  icon: Icon, title, body, action,
}: { icon?: any; title: string; body?: string; action?: ReactNode }) {
  return (
    <div className="flex flex-col items-center justify-center gap-3 px-6 py-14 text-center">
      {Icon && (
        <div className="rounded-full bg-ink-100 p-3 text-ink-400">
          <Icon className="h-6 w-6" />
        </div>
      )}
      <div>
        <p className="font-semibold text-ink-800">{title}</p>
        {body && <p className="mx-auto mt-1 max-w-md text-sm text-ink-500">{body}</p>}
      </div>
      {action}
    </div>
  )
}

export function ErrorState({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  return (
    <div className="rounded-lg border border-red-200 bg-red-50 p-4" role="alert">
      <div className="flex gap-3">
        <XCircle className="mt-0.5 h-5 w-5 shrink-0 text-red-600" />
        <div className="min-w-0 flex-1">
          <p className="font-semibold text-red-900">Something went wrong</p>
          <p className="mt-1 break-words text-sm text-red-800">{(error as Error)?.message ?? String(error)}</p>
          {onRetry && (
            <button onClick={onRetry} className="btn-ghost btn-sm mt-3 border-red-300 text-red-800">
              Try again
            </button>
          )}
        </div>
      </div>
    </div>
  )
}

export function InlineNotice({
  tone = 'info', children,
}: { tone?: 'info' | 'warn' | 'error' | 'success'; children: ReactNode }) {
  const map = {
    info: { cls: 'border-brand-200 bg-brand-50 text-brand-900', Icon: Info },
    warn: { cls: 'border-amber-200 bg-amber-50 text-amber-900', Icon: AlertTriangle },
    error: { cls: 'border-red-200 bg-red-50 text-red-900', Icon: XCircle },
    success: { cls: 'border-emerald-200 bg-emerald-50 text-emerald-900', Icon: CheckCircle2 },
  }[tone]
  return (
    <div className={`flex gap-2.5 rounded-lg border p-3 text-sm ${map.cls}`}>
      <map.Icon className="mt-0.5 h-4 w-4 shrink-0" />
      <div className="min-w-0 flex-1">{children}</div>
    </div>
  )
}

/* ----------------------------------------------------------------- modal */
export function Modal({
  open, onClose, title, subtitle, children, footer, wide,
}: {
  open: boolean; onClose: () => void; title: string; subtitle?: ReactNode
  children: ReactNode; footer?: ReactNode; wide?: boolean
}) {
  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    document.addEventListener('keydown', onKey)
    document.body.style.overflow = 'hidden'
    return () => {
      document.removeEventListener('keydown', onKey)
      document.body.style.overflow = ''
    }
  }, [open, onClose])

  if (!open) return null
  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-black/50 p-4 backdrop-blur-md sm:p-8"
      onMouseDown={(e) => e.target === e.currentTarget && onClose()}
    >
      <div
        className={`animate-fade-up card my-auto w-full bg-surface ${wide ? 'max-w-4xl' : 'max-w-xl'} shadow-pop`}
        role="dialog"
        aria-modal="true"
        aria-label={title}
      >
        <header className="flex items-start justify-between gap-4 border-b border-hairline px-5 py-4">
          <div className="min-w-0">
            <h2 className="t-title truncate">{title}</h2>
            {subtitle && <div className="t-muted mt-1">{subtitle}</div>}
          </div>
          <button onClick={onClose} className="rounded-lg p-1.5 text-ink-400 transition-colors hover:bg-ink-100 hover:text-ink-700" aria-label="Close">
            <X className="h-4 w-4" />
          </button>
        </header>
        <div className="max-h-[calc(100vh-14rem)] overflow-y-auto px-5 py-4">{children}</div>
        {footer && <footer className="flex flex-wrap justify-end gap-2 border-t border-hairline px-5 py-3">{footer}</footer>}
      </div>
    </div>
  )
}

/* ---------------------------------------------------------------- toasts */
type Toast = { id: number; tone: 'success' | 'error' | 'info'; message: string }
const ToastCtx = createContext<{ push: (tone: Toast['tone'], message: string) => void } | null>(null)

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<Toast[]>([])

  const push = useCallback((tone: Toast['tone'], message: string) => {
    const id = Date.now() + Math.random()
    setToasts((t) => [...t, { id, tone, message }])
    setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), 6000)
  }, [])

  const value = useMemo(() => ({ push }), [push])

  return (
    <ToastCtx.Provider value={value}>
      {children}
      <div className="pointer-events-none fixed bottom-4 right-4 z-[60] flex w-[calc(100%-2rem)] max-w-sm flex-col gap-2" aria-live="polite">
        {toasts.map((t) => {
          const map = {
            success: { cls: 'border-emerald-200 text-emerald-900', Icon: CheckCircle2, ic: 'text-emerald-600' },
            error: { cls: 'border-red-200 text-red-900', Icon: XCircle, ic: 'text-red-600' },
            info: { cls: 'border-hairline text-ink-900', Icon: Info, ic: 'text-brand-500' },
          }[t.tone]
          return (
            <div key={t.id} className={`animate-fade-up pointer-events-auto flex gap-2.5 rounded-xl border bg-surface p-3 text-sm shadow-pop ${map.cls}`}>
              <map.Icon className={`mt-0.5 h-4 w-4 shrink-0 ${map.ic}`} />
              <span className="min-w-0 flex-1 break-words">{t.message}</span>
              <button onClick={() => setToasts((x) => x.filter((y) => y.id !== t.id))} className="text-ink-400 hover:text-ink-700" aria-label="Dismiss">
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
          )
        })}
      </div>
    </ToastCtx.Provider>
  )
}

export function useToast() {
  const ctx = useContext(ToastCtx)
  if (!ctx) throw new Error('useToast must be used inside ToastProvider')
  return ctx
}

/* ------------------------------------------------------------ page shell */
export function PageHeader({
  title, subtitle, actions,
}: { title: string; subtitle?: string; actions?: ReactNode }) {
  return (
    <div className="mb-6 flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
      <div className="min-w-0">
        <h1 className="t-display">{title}</h1>
        {subtitle && <p className="t-muted mt-2 max-w-2xl">{subtitle}</p>}
      </div>
      {actions && <div className="flex shrink-0 flex-wrap gap-2">{actions}</div>}
    </div>
  )
}

export function StatCard({
  label, value, sub, tone = 'default', icon: Icon, onClick,
}: {
  label: string; value: ReactNode; sub?: ReactNode
  tone?: 'default' | 'good' | 'warn'; icon?: any; onClick?: () => void
}) {
  const accent = tone === 'good' ? 'text-emerald-600' : tone === 'warn' ? 'text-amber-600' : 'text-ink-400'
  const Tag = onClick ? 'button' : 'div'
  return (
    <Tag onClick={onClick} className={`metric-card text-left ${onClick ? 'cursor-pointer' : ''}`}>
      <div className="flex items-start justify-between gap-2">
        <p className="t-eyebrow">{label}</p>
        {Icon && (
          <span className="grid h-7 w-7 place-items-center rounded-lg bg-ink-50 ring-1 ring-inset ring-ink-200/50">
            <Icon className={`h-3.5 w-3.5 ${accent}`} />
          </span>
        )}
      </div>
      <p className="t-metric-lg mt-2.5 text-ink-900">{value}</p>
      {sub && <p className="mt-2 text-caption text-ink-500">{sub}</p>}
    </Tag>
  )
}
