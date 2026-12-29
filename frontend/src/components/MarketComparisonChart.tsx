import { useEffect, useMemo, useRef, useState, type PointerEvent } from 'react'
import type { ComparisonPoint, MarketComparison } from '../hooks/useInvestments'
import { signedPct } from '../utils/signed'

const MARKET_COLOR = '#adb8cb'
const LABELS = 104 // room right of the lines for their names
const LABEL_GAP = 17

/** Percent growth of the portfolio and the S&P 500 from the same day. Deposits are in neither line. */
export default function MarketComparisonChart({ data, color, className, onHover }: {
  data: MarketComparison
  color: string
  className?: string
  onHover: (point: ComparisonPoint | null) => void
}) {
  const ref = useRef<HTMLDivElement>(null)
  const [{ width, height }, setSize] = useState({ width: 0, height: 0 })
  const [hover, setHover] = useState<number | null>(null)

  useEffect(() => {
    const el = ref.current
    if (!el) return
    const apply = () => setSize({ width: el.clientWidth, height: el.clientHeight })
    apply()
    const observer = new ResizeObserver(apply)
    observer.observe(el)
    return () => observer.disconnect()
  }, [])

  const drawn = useMemo(() => {
    const { points } = data
    if (width <= LABELS || height <= 0) return null
    const values = points.flatMap(p => [p.portfolio_pct, p.sp500_pct])
    const lo = Math.min(...values)
    const hi = Math.max(...values)
    const times = points.map(p => Date.parse(p.date))
    const right = width - LABELS
    const x = times.map(t => 3 + ((t - times[0]) / (times[times.length - 1] - times[0])) * (right - 6))
    const y = (v: number) => height - 5 - ((v - lo) / (hi - lo || 1)) * (height - 10)
    const line = (key: 'portfolio_pct' | 'sp500_pct') =>
      points.map((p, i) => `${i ? 'L' : 'M'}${x[i].toFixed(1)} ${y(p[key]).toFixed(1)}`).join('')
    // The two names move apart when the lines end close together
    const last = points[points.length - 1]
    let you = y(last.portfolio_pct)
    let market = y(last.sp500_pct)
    if (Math.abs(you - market) < LABEL_GAP) {
      const middle = Math.min(Math.max((you + market) / 2, LABEL_GAP / 2), height - LABEL_GAP / 2)
      const side = you <= market ? -1 : 1
      you = middle + (side * LABEL_GAP) / 2
      market = middle - (side * LABEL_GAP) / 2
    }
    return { x, y, right, you: line('portfolio_pct'), market: line('sp500_pct'), labels: { you, market } }
  }, [data, width, height])

  const move = (index: number | null) => {
    if (index === hover) return
    setHover(index)
    onHover(index === null ? null : data.points[index])
  }
  const handleMove = (event: PointerEvent<HTMLDivElement>) => {
    if (!drawn) return
    const at = event.clientX - event.currentTarget.getBoundingClientRect().left
    let best = 0
    drawn.x.forEach((x, i) => { if (Math.abs(x - at) < Math.abs(drawn.x[best] - at)) best = i })
    move(best)
  }

  const dot = hover ?? data.points.length - 1
  return (
    <div ref={ref} className={className} onPointerMove={handleMove} onPointerLeave={() => move(null)}>
      {drawn && (
        <svg
          width={width} height={height} className="block overflow-visible" role="img"
          aria-label={`You ${signedPct(data.change_pct)}, S&P 500 ${signedPct(data.sp500_pct)}`}
        >
          <line x1={3} x2={drawn.right - 3} y1={drawn.y(0)} y2={drawn.y(0)} stroke="rgba(255,255,255,0.12)" />
          <path d={drawn.market} fill="none" stroke={MARKET_COLOR} strokeWidth="1.6" strokeDasharray="5 4" />
          <path d={drawn.you} fill="none" stroke={color} strokeWidth="2" strokeLinejoin="round" />
          {hover !== null && <line x1={drawn.x[hover]} x2={drawn.x[hover]} y1={0} y2={height} stroke="rgba(255,255,255,0.3)" />}
          <circle cx={drawn.x[dot]} cy={drawn.y(data.points[dot].sp500_pct)} r="3" fill={MARKET_COLOR} />
          <circle cx={drawn.x[dot]} cy={drawn.y(data.points[dot].portfolio_pct)} r="3.5" fill={color} />
          <g fontSize="11.5" fontWeight="600">
            <text x={drawn.right + 6} y={drawn.labels.you + 4} fill={color}>You {signedPct(data.change_pct)}</text>
            <text x={drawn.right + 6} y={drawn.labels.market + 4} fill={MARKET_COLOR}>S&amp;P 500 {signedPct(data.sp500_pct)}</text>
          </g>
        </svg>
      )}
    </div>
  )
}
