import { useEffect, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent } from 'react'
import type { FrontierPoint } from '../hooks/useInvestments'
import { largestHoldings, pickFrontierHover, type FrontierHover, type HoverPoint, type LabelPlace } from './efficientFrontierHover'

export const CURRENT_COLOR = '#adb8cb'
export const OPTIMIZED_COLOR = '#f4907f'
const FRONTIER_COLOR = '#82a9f2'

interface Props {
  frontier: FrontierPoint[]
  /** The lower half of the curve: more risk for less return. */
  lower: FrontierPoint[]
  /** Random mixes of the same stocks, as [volatility, return]. */
  possible: [number, number][]
  current: FrontierPoint | null
  optimized: FrontierPoint | null
  highestSharpe: FrontierPoint | null
  /** The return on cash, where the capital market line starts. */
  cashPct: number
  marketPct: number
  /** What to call a holding, when that is not its ticker. */
  names: Record<string, string>
}

const PLOT = { left: 44, right: 14, top: 26, bottom: 40 }
// At least this many percentage points on each axis, so that a small difference does not look like a large one
const MIN_AXIS_RANGE = 4

function axis(values: number[], padLow: number, padHigh: number) {
  let lo = Math.min(...values)
  let hi = Math.max(...values)
  const spare = Math.max(MIN_AXIS_RANGE - (hi - lo), 0) / 2
  const range = Math.max(hi - lo, MIN_AXIS_RANGE)
  lo = Math.max(lo - spare - range * padLow, Math.min(lo, 0))
  hi += spare + range * padHigh
  const step = [1, 2, 5, 10, 20, 50].find(s => (hi - lo) / s <= 7) ?? 100
  const ticks: number[] = []
  for (let t = Math.ceil(lo / step) * step; t <= hi; t += step) ticks.push(t)
  return { lo, hi, ticks }
}

const pct1 = (n: number) => `${n < 0 ? '−' : ''}${Math.abs(n).toFixed(1)}%`

export default function EfficientFrontierChart({
  frontier, lower, possible, current, optimized, highestSharpe, cashPct, marketPct, names,
}: Props) {
  const wrapRef = useRef<HTMLDivElement>(null)
  const [{ width, height }, setSize] = useState({ width: 0, height: 0 })
  const [pointer, setPointer] = useState<{ x: number; y: number } | null>(null)

  useEffect(() => {
    const el = wrapRef.current
    if (!el) return
    const apply = () => setSize({ width: Math.round(el.clientWidth), height: Math.round(el.clientHeight) })
    apply()
    const observer = new ResizeObserver(apply)
    observer.observe(el)
    return () => observer.disconnect()
  }, [])

  const drawn = useMemo(() => {
    // The random mixes and the capital market line do not stretch the axes; what falls outside is cut off
    const points = [...frontier, ...lower, ...[current, optimized, highestSharpe].filter((p): p is FrontierPoint => p !== null)]
    if (width <= 0 || height <= 0 || points.length === 0) return null
    const h = axis(points.map(p => p.volatility_pct), 0.14, 0.06)
    const v = axis(points.map(p => p.return_pct), 0.12, 0.12)
    const right = width - PLOT.right
    const bottom = height - PLOT.bottom
    const x = (vol: number) => PLOT.left + ((vol - h.lo) / (h.hi - h.lo)) * (right - PLOT.left)
    const y = (ret: number) => bottom - ((ret - v.lo) / (v.hi - v.lo)) * (bottom - PLOT.top)
    const place = (p: FrontierPoint, label: string, color: string): HoverPoint =>
      ({ ...p, label, color, x: x(p.volatility_pct), y: y(p.return_pct) })
    const line = (ps: FrontierPoint[]) =>
      ps.map((p, i) => `${i === 0 ? 'M' : 'L'}${x(p.volatility_pct).toFixed(1)} ${y(p.return_pct).toFixed(1)}`).join('')

    const labelAt = (m: HoverPoint, dx: number, dy: number): LabelPlace =>
      dx < 0 || m.x > right - 80 ? { x: m.x - 12, y: m.y + dy, anchor: 'end' } : { x: m.x + dx, y: m.y + dy, anchor: 'start' }
    const markers: (HoverPoint & { labelAt: LabelPlace })[] = []
    if (highestSharpe) {
      const m = place(highestSharpe, 'Highest Sharpe', '#ffffff')
      markers.push({
        ...m,
        name: 'highest_sharpe',
        text: `The most expected return for its risk with ${marketPct}% in the S&P 500, ignoring your limits.`,
        labelAt: labelAt(m, -12, -5),
      })
    }
    if (current) {
      const m = place(current, 'Current', CURRENT_COLOR)
      markers.push({ ...m, name: 'current', labelAt: labelAt(m, 12, 13) })
    }
    if (optimized) {
      const m = place(optimized, marketPct === 100 ? 'Optimized: all S&P 500' : 'Optimized', OPTIMIZED_COLOR)
      markers.push({ ...m, name: 'optimized', labelAt: labelAt(m, 3, 24) })
    }
    return {
      plot: { left: PLOT.left, right, top: PLOT.top, bottom },
      xTicks: h.ticks.map(t => ({ t, at: x(t) })),
      yTicks: v.ticks.map(t => ({ t, at: y(t) })),
      upper: line(frontier),
      lower: line(lower),
      cloud: possible.map(([vol, ret]) => `M${x(vol).toFixed(1)} ${y(ret).toFixed(1)}h0`).join(''),
      capitalMarketLine: highestSharpe?.sharpe != null
        ? { x1: x(0), y1: y(cashPct), x2: x(h.hi), y2: y(cashPct + h.hi * ((highestSharpe.return_pct - cashPct) / highestSharpe.volatility_pct)) }
        : null,
      markers,
      curve: frontier.map(p => place(p, 'On the frontier', FRONTIER_COLOR)),
    }
  }, [frontier, lower, possible, current, optimized, highestSharpe, cashPct, marketPct, width, height])

  const hover = drawn && pointer ? pickFrontierHover(pointer, drawn.plot, drawn.markers, drawn.curve) : null

  const handlePointer = (event: ReactPointerEvent<HTMLDivElement>) => {
    const box = event.currentTarget.getBoundingClientRect()
    setPointer({ x: event.clientX - box.left, y: event.clientY - box.top })
  }

  return (
    <div
      ref={wrapRef}
      className="relative h-full w-full min-h-0 cursor-crosshair"
      onPointerMove={handlePointer}
      onPointerDown={handlePointer}
      onPointerLeave={() => setPointer(null)}
    >
      {drawn && (
        <svg
          viewBox={`0 0 ${width} ${height}`}
          className="absolute inset-0 w-full h-full pointer-events-none"
          role="img"
          aria-label={`Efficient frontier with ${marketPct}% in the S&P 500. The numbers for both portfolios are in the Allocation table.`}
        >
          <defs>
            <clipPath id="frontier-plot">
              <rect x={PLOT.left} y={PLOT.top} width={drawn.plot.right - PLOT.left} height={drawn.plot.bottom - PLOT.top} />
            </clipPath>
          </defs>
          {drawn.yTicks.map(({ t, at }) => (
            <g key={t}>
              <line x1={PLOT.left} x2={drawn.plot.right} y1={at} y2={at} stroke="rgba(255,255,255,0.06)" />
              <text x={PLOT.left - 10} y={at + 4} textAnchor="end" fontSize="11" fill="rgba(255,255,255,0.5)">{t}%</text>
            </g>
          ))}
          {drawn.xTicks.map(({ t, at }) => (
            <text key={t} x={at} y={drawn.plot.bottom + 18} textAnchor="middle" fontSize="11" fill="rgba(255,255,255,0.5)">{t}%</text>
          ))}
          <text x={PLOT.left} y={PLOT.top - 12} fontSize="11" fill="rgba(255,255,255,0.5)">Expected return a year</text>
          <text x={(PLOT.left + drawn.plot.right) / 2} y={height - 4} textAnchor="middle" fontSize="11" fill="rgba(255,255,255,0.5)">
            Volatility a year
          </text>

          <g clipPath="url(#frontier-plot)">
            <path d={drawn.cloud} stroke="#fff" strokeOpacity="0.2" strokeWidth="3" strokeLinecap="round" />
            {drawn.capitalMarketLine && (
              <line {...drawn.capitalMarketLine} stroke="#fff" strokeOpacity="0.3" strokeWidth="1.25" strokeDasharray="4 5" />
            )}
            <path d={drawn.lower} fill="none" stroke={FRONTIER_COLOR} strokeOpacity="0.4" strokeWidth="2" />
            <path d={drawn.upper} fill="none" stroke={FRONTIER_COLOR} strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" />
          </g>

          {drawn.markers.map(m => {
            const best = m.name === 'highest_sharpe'
            return (
              <g key={m.name}>
                <circle
                  cx={m.x} cy={m.y} r={best ? 4.5 : 6}
                  fill={best ? '#14171e' : m.color}
                  stroke={best ? '#fff' : 'rgba(255,255,255,0.75)'}
                  strokeWidth={best ? 1.75 : 1.5}
                />
                <text
                  x={m.labelAt.x} y={m.labelAt.y} textAnchor={m.labelAt.anchor}
                  fontSize="11.5" fontWeight="600"
                  fill={best ? 'rgba(255,255,255,0.7)' : m.color}
                  stroke="#10131a" strokeWidth="4" strokeLinejoin="round" paintOrder="stroke"
                >
                  {m.label}
                </text>
              </g>
            )
          })}
        </svg>
      )}
      {drawn && hover && <HoverBox hover={hover} width={width} height={height} plot={drawn.plot} names={names} />}
    </div>
  )
}

function HoverBox({ hover, width, height, plot, names }: {
  names: Record<string, string>; hover: FrontierHover; width: number; height: number; plot: { top: number; bottom: number }
}) {
  return (
    <div className="pointer-events-none">
      <div
        className="absolute w-px opacity-55"
        style={{ left: hover.x, top: plot.top, height: plot.bottom - plot.top, background: hover.color }}
      />
      <div
        className="absolute h-[9px] w-[9px] rounded-full -translate-x-1/2 -translate-y-1/2"
        style={{
          left: hover.x, top: hover.y, background: hover.color,
          boxShadow: `0 0 0 2px rgba(8,11,15,0.92), 0 0 0 3.5px ${hover.color}`,
        }}
      />
      <div
        role="status"
        className="absolute z-10 w-[184px] px-3 py-2.5 rounded-[12px] border border-white/[0.14]"
        style={{
          left: hover.x > width * 0.6 ? hover.x - 200 : hover.x + 16,
          top: Math.max(4, Math.min(hover.y - 60, height - (hover.text ? 290 : 222))),
          background: 'rgb(12,16,22)',
          boxShadow: 'inset 0 1px 0 rgba(255,255,255,0.10), 0 18px 40px -24px rgba(0,0,0,0.9)',
        }}
      >
        <div className="flex items-center gap-[7px] mb-1.5">
          <span className="w-[8px] h-[8px] rounded-full shrink-0" style={{ background: hover.color }} />
          <span className="text-[11.5px] font-semibold text-white/80">{hover.label}</span>
        </div>
        {hover.text && <p className="text-[11.5px] text-ledger-text-secondary leading-snug mb-2">{hover.text}</p>}
        <HoverRow label="Expected return" value={pct1(hover.return_pct)} />
        <HoverRow label="Volatility" value={pct1(hover.volatility_pct)} />
        {hover.sharpe != null && <HoverRow label="Sharpe" value={hover.sharpe.toFixed(2)} />}
        <div className="my-1.5 border-t border-ledger-border-subtle" />
        {largestHoldings(hover.weights_pct).map(h => <HoverRow key={h.name} label={names[h.name] ?? h.name} value={pct1(h.pct)} />)}
      </div>
    </div>
  )
}

function HoverRow({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex items-baseline justify-between gap-3 py-[1.5px]">
      <span className="text-[11px] text-ledger-text-muted truncate">{label}</span>
      <span className="text-[12px] font-semibold tabular-nums">{value}</span>
    </div>
  )
}
