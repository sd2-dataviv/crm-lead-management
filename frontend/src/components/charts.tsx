/** Small SVG charts for the Reports page: a multi-series line chart with a
 *  crosshair tooltip, and a single-series bar chart with per-bar tooltips.
 *  Colours come from the `.viz` CSS variables (fixed categorical order,
 *  validated for colour-blind separation in both themes). Every chart has a
 *  table view next to it, so nothing depends on colour or hover alone. */

import { useLayoutEffect, useRef, useState, type ReactNode } from 'react'

function useWidth<T extends HTMLElement>() {
  const ref = useRef<T>(null)
  const [width, setWidth] = useState(0)
  useLayoutEffect(() => {
    const el = ref.current
    if (!el) return
    const measure = () => setWidth(el.clientWidth)
    measure()
    const ro = new ResizeObserver(measure)
    ro.observe(el)
    return () => ro.disconnect()
  }, [])
  return [ref, width] as const
}

/** Which x labels to draw: every `every`-th, plus the last, never two crowded together. */
const showTick = (i: number, n: number, every: number) =>
  i === n - 1 || (i % every === 0 && n - 1 - i >= every)

/** A round axis maximum and its ticks. */
function niceScale(max: number, ticks = 4) {
  if (max <= 0) return { top: ticks, step: 1 }
  const raw = max / ticks
  const mag = 10 ** Math.floor(Math.log10(raw))
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw) ?? 10 * mag
  return { top: step * Math.ceil(max / step), step }
}

export const compact = (n: number) =>
  Math.abs(n) >= 1e7 ? `${+(n / 1e7).toFixed(1)}Cr` : Math.abs(n) >= 1e5 ? `${+(n / 1e5).toFixed(1)}L`
    : Math.abs(n) >= 1e3 ? `${+(n / 1e3).toFixed(1)}k` : `${Math.round(n)}`

export interface Series { key: string; name: string; color: string; values: number[] }

export function Legend({ series }: { series: Pick<Series, 'key' | 'name' | 'color'>[] }) {
  return (
    <ul className="viz flex flex-wrap gap-x-4 gap-y-1 text-caption" style={{ color: 'var(--viz-ink-2)' }}>
      {series.map((s) => (
        <li key={s.key} className="flex items-center gap-1.5">
          <span className="inline-block h-[3px] w-3.5 rounded-full" style={{ background: s.color }} />
          {s.name}
        </li>
      ))}
    </ul>
  )
}

function Tooltip({ x, y, width, children }: { x: number; y: number; width: number; children: ReactNode }) {
  const left = Math.min(Math.max(8, x + 12), Math.max(8, width - 190))
  return (
    <div role="presentation" className="pointer-events-none absolute z-10 w-[180px] rounded-lg border border-hairline bg-surface px-2.5 py-2 text-caption shadow-pop"
      style={{ left, top: Math.max(0, y - 10), color: 'var(--viz-ink)' }}>
      {children}
    </div>
  )
}

const M = { top: 12, right: 96, bottom: 26, left: 40 }

export function LineChart({
  labels, series, height = 220, format = (n: number) => String(n), ariaLabel,
}: { labels: string[]; series: Series[]; height?: number; format?: (n: number) => string; ariaLabel: string }) {
  const [ref, width] = useWidth<HTMLDivElement>()
  const [hover, setHover] = useState<number | null>(null)
  const n = labels.length
  const w = Math.max(0, width - M.left - M.right)
  const h = height - M.top - M.bottom
  const { top, step } = niceScale(Math.max(1, ...series.flatMap((s) => s.values)))
  const x = (i: number) => M.left + (n <= 1 ? w / 2 : (i / (n - 1)) * w)
  const y = (v: number) => M.top + h - (v / top) * h
  const every = Math.max(1, Math.ceil(n / Math.max(1, Math.floor(w / 64))))

  // End labels, nudged apart so they never collide.
  const ends = series.map((s) => ({ s, v: s.values[n - 1] ?? 0, y: y(s.values[n - 1] ?? 0) })).sort((a, b) => a.y - b.y)
  for (let i = 1; i < ends.length; i++) ends[i].y = Math.max(ends[i].y, ends[i - 1].y + 14)
  const overflow = ends.length ? ends[ends.length - 1].y - (M.top + h + 4) : 0
  if (overflow > 0) ends.forEach((e) => (e.y -= overflow))

  const onMove = (e: React.MouseEvent<SVGRectElement>) => {
    const box = (e.currentTarget as SVGRectElement).getBoundingClientRect()
    const px = e.clientX - box.left
    setHover(n <= 1 ? 0 : Math.max(0, Math.min(n - 1, Math.round((px / box.width) * (n - 1)))))
  }

  return (
    <div ref={ref} className="viz relative w-full">
      {width > 0 && (
        <svg width={width} height={height} role="img" aria-label={ariaLabel}>
          {Array.from({ length: Math.round(top / step) + 1 }, (_, i) => i * step).map((t) => (
            <g key={t}>
              <line x1={M.left} x2={M.left + w} y1={y(t)} y2={y(t)} stroke={t === 0 ? 'var(--viz-axis)' : 'var(--viz-grid)'} strokeWidth={1} />
              <text x={M.left - 8} y={y(t)} dy="0.32em" textAnchor="end" fontSize={11} fill="var(--viz-ink-2)" className="nums">{format(t)}</text>
            </g>
          ))}
          {labels.map((l, i) => showTick(i, n, every) && (
            <text key={i} x={x(i)} y={height - 8} textAnchor="middle" fontSize={11} fill="var(--viz-ink-2)">{l}</text>
          ))}
          {series.map((s) => (
            <polyline key={s.key} fill="none" stroke={s.color} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round"
              points={s.values.map((v, i) => `${x(i)},${y(v)}`).join(' ')} />
          ))}
          {ends.map((e) => (
            <text key={e.s.key} x={M.left + w + 8} y={e.y} dy="0.32em" fontSize={11} fill="var(--viz-ink)">
              {e.s.name} <tspan fill="var(--viz-ink-2)" className="nums">{format(e.v)}</tspan>
            </text>
          ))}
          {hover != null && (
            <g>
              <line x1={x(hover)} x2={x(hover)} y1={M.top} y2={M.top + h} stroke="var(--viz-axis)" strokeWidth={1} />
              {series.map((s) => (
                <circle key={s.key} cx={x(hover)} cy={y(s.values[hover] ?? 0)} r={4} fill={s.color} stroke="var(--viz-surface)" strokeWidth={2} />
              ))}
            </g>
          )}
          <rect x={M.left - 6} y={M.top} width={w + 12} height={h} fill="transparent"
            onMouseMove={onMove} onMouseLeave={() => setHover(null)} />
        </svg>
      )}
      {hover != null && (
        <Tooltip x={x(hover)} y={M.top} width={width}>
          <p className="mb-1 font-semibold">{labels[hover]}</p>
          {series.map((s) => (
            <p key={s.key} className="flex items-center gap-1.5">
              <span className="inline-block h-2 w-2 rounded-full" style={{ background: s.color }} />
              <span className="flex-1" style={{ color: 'var(--viz-ink-2)' }}>{s.name}</span>
              <span className="nums font-medium">{format(s.values[hover] ?? 0)}</span>
            </p>
          ))}
        </Tooltip>
      )}
    </div>
  )
}

export function BarChart({
  labels, values, color = 'var(--series-1)', height = 200, format = (n: number) => String(n), detail, ariaLabel,
}: {
  labels: string[]; values: number[]; color?: string; height?: number; format?: (n: number) => string
  detail?: (i: number) => ReactNode; ariaLabel: string
}) {
  const [ref, width] = useWidth<HTMLDivElement>()
  const [hover, setHover] = useState<number | null>(null)
  const m = { ...M, right: 12 }
  const n = labels.length
  const w = Math.max(0, width - m.left - m.right)
  const h = height - m.top - m.bottom
  const { top, step } = niceScale(Math.max(1, ...values))
  const band = n ? w / n : 0
  const gap = Math.max(2, band * 0.25)
  const bw = Math.max(1, band - gap)
  const y = (v: number) => m.top + h - (v / top) * h
  const every = Math.max(1, Math.ceil(n / Math.max(1, Math.floor(w / 64))))
  const r = Math.min(4, bw / 2)

  return (
    <div ref={ref} className="viz relative w-full">
      {width > 0 && (
        <svg width={width} height={height} role="img" aria-label={ariaLabel}>
          {Array.from({ length: Math.round(top / step) + 1 }, (_, i) => i * step).map((t) => (
            <g key={t}>
              <line x1={m.left} x2={m.left + w} y1={y(t)} y2={y(t)} stroke={t === 0 ? 'var(--viz-axis)' : 'var(--viz-grid)'} strokeWidth={1} />
              <text x={m.left - 8} y={y(t)} dy="0.32em" textAnchor="end" fontSize={11} fill="var(--viz-ink-2)" className="nums">{format(t)}</text>
            </g>
          ))}
          {values.map((v, i) => {
            const x0 = m.left + i * band + gap / 2
            const y0 = y(v)
            const bh = m.top + h - y0
            const rr = Math.min(r, bh)
            return (
              <g key={i}>
                {v > 0 && (
                  <path fill={color} opacity={hover == null || hover === i ? 1 : 0.55}
                    d={`M${x0},${m.top + h} V${y0 + rr} Q${x0},${y0} ${x0 + rr},${y0} H${x0 + bw - rr} Q${x0 + bw},${y0} ${x0 + bw},${y0 + rr} V${m.top + h} Z`} />
                )}
                {showTick(i, n, every) && (
                  <text x={x0 + bw / 2} y={height - 8} textAnchor="middle" fontSize={11} fill="var(--viz-ink-2)">{labels[i]}</text>
                )}
                <rect x={m.left + i * band} y={m.top} width={band} height={h} fill="transparent"
                  onMouseEnter={() => setHover(i)} onMouseLeave={() => setHover(null)} />
              </g>
            )
          })}
        </svg>
      )}
      {hover != null && (
        <Tooltip x={m.left + hover * band + band / 2} y={y(values[hover])} width={width}>
          <p className="font-semibold">{labels[hover]}</p>
          <p className="nums">{format(values[hover])}</p>
          {detail && <div style={{ color: 'var(--viz-ink-2)' }}>{detail(hover)}</div>}
        </Tooltip>
      )}
    </div>
  )
}

/** A thin magnitude bar for table cells (one hue, value as text beside it). */
export function InlineBar({ value, max, label }: { value: number; max: number; label: string }) {
  return (
    <div className="viz flex items-center gap-2">
      <div className="h-1.5 w-20 overflow-hidden rounded-full" style={{ background: 'var(--viz-grid)' }}>
        <div className="h-full rounded-full" style={{ width: `${max > 0 ? Math.max(2, (value / max) * 100) : 0}%`, background: 'var(--series-1)' }} />
      </div>
      <span className="nums text-xs text-ink-700">{label}</span>
    </div>
  )
}
