import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { AlertTriangle } from 'lucide-react'
import {
  useInvestmentsOptimization, useOptimizationPreferences,
  type AllocationWeight, type FrontierPoint, type OptimizationSuggestion,
} from '../hooks/useInvestments'
import { dollarChange, keepOrder, orderByChange } from './allocationOrder'
import EfficientFrontierChart, { CURRENT_COLOR, OPTIMIZED_COLOR } from './EfficientFrontierChart'
import OptimizationPreferencesPanel from './OptimizationPreferencesPanel'

const LOOKBACK_DAYS = 1095
const SHOWN = 6 // rows before the rest go behind "N others"

// model/mix_test.py: 1,200 portfolios of 12 random large stocks, one year each, after costs
const PAST_TESTS = [
  ['0%', '0.59', '0.62', '57%'],
  ['50%', '0.74', '0.76', '64%'],
  ['75%', '0.80', '0.81', '60%'],
  ['100%', '0.85', '', ''],
]

const whole = (n: number) => `${n.toFixed(0)}%`
const one = (n: number) => `${n < 0 ? '−' : ''}${Math.abs(n).toFixed(1)}%`
const expected = (t: AllocationWeight) => t.cash_pct + t.beta_pct + t.tilt_pct
const rowName = (t: AllocationWeight) => t.label ?? t.ticker

const signedDollars = (n: number) => (n === 0 ? '–' : `${n < 0 ? '−' : '+'}$${Math.abs(n).toLocaleString('en-US')}`)

/** Largest change first. The order waits while the mouse is down, so rows do not jump around during a slider drag. */
function useOrder(rows: AllocationWeight[]): AllocationWeight[] {
  const [order, setOrder] = useState<string[]>(() => orderByChange(rows).map(t => t.ticker))
  const down = useRef(false)
  const latest = useRef(rows)

  useEffect(() => {
    const sort = () => setOrder(orderByChange(latest.current).map(t => t.ticker))
    const press = () => { down.current = true }
    const release = () => { down.current = false; sort() }
    window.addEventListener('pointerdown', press)
    window.addEventListener('pointerup', release)
    window.addEventListener('pointercancel', release)
    return () => {
      window.removeEventListener('pointerdown', press)
      window.removeEventListener('pointerup', release)
      window.removeEventListener('pointercancel', release)
    }
  }, [])
  useEffect(() => {
    latest.current = rows
    if (!down.current) setOrder(orderByChange(rows).map(t => t.ticker))
  }, [rows])

  return keepOrder(rows, order)
}

function Title({ children, className = '' }: { children: ReactNode; className?: string }) {
  return <h2 className={`text-[15px] font-bold tracking-[-0.02em] ${className}`}>{children}</h2>
}

function Th({ children, left }: { children?: ReactNode; left?: boolean }) {
  return <th scope="col" className={`font-medium pb-2 align-bottom ${left ? 'text-left' : 'text-right pl-3'}`}>{children}</th>
}

function Td({ children, className = '' }: { children?: ReactNode; className?: string }) {
  return <td className={`py-[7px] pl-3 text-right tabular-nums whitespace-nowrap ${className}`}>{children}</td>
}

function Dot({ color }: { color: string }) {
  return <span className="inline-block w-[8px] h-[8px] rounded-full mr-[7px]" style={{ background: color }} />
}

const LINE = 'border-t border-ledger-border-subtle'
const NONE = <span className="text-ledger-text-muted">none</span>

function Allocation({ data }: { data: OptimizationSuggestion }) {
  const [all, setAll] = useState(false)
  const rows = useOrder(data.tickers)
  const solved = data.objectives.length > 0
  const many = rows.length > SHOWN + 1
  const shown = many && !all ? rows.slice(0, SHOWN) : rows
  const rest = rows.slice(SHOWN)
  const sum = (key: 'current_weight_pct' | 'suggested_weight_pct') => whole(rest.reduce((total, t) => total + t[key], 0))
  const { current_volatility_pct: vol, suggested_volatility_pct: newVol, current_expected_return_pct: ret, suggested_expected_return_pct: newRet } = data
  // Left out: the loosened company limit, explained next to its slider, and "no mix fits", said above the table
  const notes = data.clip_log.map(e => e.reason)
    .filter(reason => reason !== data.position_cap_note && !reason.startsWith('no mix fits all the limits'))

  return (
    <section className="glass-card px-[22px] py-[18px]">
      <Title className="mb-2">Allocation</Title>
      {!solved && (
        <p role="status" className="flex items-start gap-[7px] mb-3 text-[12px] text-ledger-text-secondary leading-snug">
          <AlertTriangle className="w-[13px] h-[13px] mt-[2px] shrink-0 text-ledger-warning" strokeWidth={2} />
          No mix fits all your limits.
        </p>
      )}
      {vol !== null && newVol !== null && ret !== null && newRet !== null && (
        <p className="mb-4 text-[12.5px] leading-relaxed text-ledger-text-secondary">
          Volatility goes from {one(vol)} to <b className="text-ledger-text-primary">{one(newVol)}</b>, and the model&rsquo;s
          expected return from {one(ret)} to <b className="text-ledger-text-primary">{one(newRet)}</b>.
        </p>
      )}
      <table className="w-full text-[12.5px]">
        <thead>
          <tr className="text-ledger-text-muted">
            <Th left><span className="sr-only">Holding</span></Th>
            <Th><Dot color={CURRENT_COLOR} />Current</Th>
            <Th><Dot color={OPTIMIZED_COLOR} />Optimized</Th>
            <Th>Change</Th>
          </tr>
        </thead>
        <tbody>
          {shown.map(t => (
            <tr key={t.ticker} className={LINE}>
              <td className="py-[7px] font-medium">{rowName(t)}</td>
              <Td className="text-ledger-text-secondary">{whole(t.current_weight_pct)}</Td>
              <Td className="font-semibold">{solved ? whole(t.suggested_weight_pct) : NONE}</Td>
              <Td>{solved && signedDollars(dollarChange(t))}</Td>
            </tr>
          ))}
          {many && (
            <tr className={LINE}>
              <td className="py-[7px]">
                <button
                  type="button" aria-expanded={all} onClick={() => setAll(open => !open)}
                  className="font-semibold text-white/60 hover:text-white"
                >
                  {all ? 'Show fewer' : `${rest.length} others`} <span aria-hidden="true" className="text-[9px]">{all ? '▲' : '▼'}</span>
                </button>
              </td>
              <Td className="text-ledger-text-secondary">{!all && sum('current_weight_pct')}</Td>
              <Td className="font-semibold">{!all && (solved ? sum('suggested_weight_pct') : NONE)}</Td>
              <Td>{!all && solved && signedDollars(rest.reduce((total, t) => total + dollarChange(t), 0))}</Td>
            </tr>
          )}
        </tbody>
      </table>
      <ul className={`mt-2 pt-2.5 space-y-1 text-[11.5px] text-ledger-text-muted leading-snug ${LINE}`}>
        <li>All accounts are combined. Taxes on sales are not counted.</li>
        {notes.map(note => <li key={note}>{note[0].toUpperCase() + note.slice(1)}{/[.!?]$/.test(note) ? '' : '.'}</li>)}
      </ul>
    </section>
  )
}

function Details({ data }: { data: OptimizationSuggestion }) {
  const solved = data.objectives.length > 0
  const market = data.tickers.find(t => t.label) // its beta is 1, so its beta part is the whole premium
  const industries = [
    ...data.industry_warnings.map(text => ({ who: 'Current', text })),
    ...data.suggested_industry_warnings.map(text => ({ who: 'Optimized', text })),
  ]
  return (
    <details className="px-1">
      <summary className="w-fit text-[12.5px] font-semibold text-white/60 hover:text-white cursor-pointer select-none">Details</summary>
      <div className="flex gap-4 items-start mt-3">
        <section className="glass-card flex-1 min-w-0 px-5 py-[18px]">
          <Title className="mb-3">Holdings</Title>
          <table className="w-full text-[12.5px]">
            <thead>
              <tr className="text-ledger-text-muted">
                <Th left>Holding</Th>
                <Th>Share of risk,<br />current</Th>
                <Th>Share of risk,<br />optimized</Th>
                <Th>Expected<br />return</Th>
                <Th>Beta</Th>
                <Th>Volatility</Th>
              </tr>
            </thead>
            <tbody>
              {orderByChange(data.tickers).map(t => (
                <tr key={t.ticker} className={LINE}>
                  <td className="py-[7px] font-medium">
                    {rowName(t)}
                    {t.holds && t.holds.length > 0 && (
                      <span className="ml-2 font-normal text-[11.5px] text-ledger-text-muted">{t.holds.join(', ')}</span>
                    )}
                  </td>
                  <Td>{whole(t.current_risk_share_pct)}</Td>
                  <Td>{solved ? whole(t.suggested_risk_share_pct) : NONE}</Td>
                  <Td>{one(expected(t))}</Td>
                  <Td>{t.beta.toFixed(2)}</Td>
                  <Td>{one(t.volatility_pct)}</Td>
                </tr>
              ))}
            </tbody>
          </table>
          {industries.length > 0 && (
            <div className={`mt-3 pt-3 text-[12px] leading-relaxed text-ledger-text-secondary ${LINE}`}>
              <h3 className="font-semibold text-ledger-text-primary mb-0.5">Industry concentration</h3>
              {industries.map(({ who, text }) => (
                <div key={who + text}><span className="text-ledger-text-muted">{who}:</span> {text}</div>
              ))}
            </div>
          )}
        </section>
        <section className="glass-card w-[360px] shrink-0 px-5 py-[18px]">
          <Title className="mb-3">Past tests, 2014 to 2025</Title>
          <table className="w-full text-[12.5px]">
            <thead>
              <tr className="text-ledger-text-muted">
                <Th left>S&amp;P 500 share</Th>
                <Th>Sharpe,<br />as held</Th>
                <Th>Sharpe,<br />optimized</Th>
                <Th>Optimized<br />was higher</Th>
              </tr>
            </thead>
            <tbody>
              {PAST_TESTS.map(([share, held, optimized, higher]) => (
                <tr key={share} className={LINE}>
                  <td className="py-[7px] font-medium">{share}</td>
                  <Td>{held}</Td><Td>{optimized}</Td><Td className="text-ledger-text-secondary">{higher}</Td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      </div>
      <p className="mt-4 text-[11.5px] text-ledger-text-muted leading-relaxed max-w-[860px]">
        Expected return: cash{market && ` (${one(market.cash_pct)})`} + beta × the market&rsquo;s long-run premium
        {market && ` (${one(market.beta_pct)})`} + factor score. Volatility is measured on about three years
        of daily prices. Past tests use 1,200 random 12-stock portfolios, held one year each, after costs. Failed companies are
        missing, so their levels are too high.
      </p>
    </details>
  )
}

function Legend() {
  return (
    <div className="flex items-center gap-4 flex-wrap justify-end text-[11.5px] font-semibold text-white/60">
      <span className="flex items-center gap-[7px]">
        <svg width="16" height="10" viewBox="0 0 16 10" aria-hidden="true"><path d="M1 8 Q5 2 15 2" stroke="#82a9f2" strokeWidth="2" fill="none" strokeLinecap="round" /></svg>
        Frontier
      </span>
      <span className="flex items-center gap-[7px]">
        <svg width="16" height="10" viewBox="0 0 16 10" aria-hidden="true"><path d="M1 9 L15 1" stroke="rgba(255,255,255,.55)" strokeWidth="1.25" strokeDasharray="3 3" /></svg>
        Capital market line
      </span>
      <span className="flex items-center gap-[7px]">
        <svg width="14" height="10" viewBox="0 0 14 10" fill="#fff" opacity=".5" aria-hidden="true"><circle cx="2" cy="7" r="1.5" /><circle cx="7" cy="3" r="1.5" /><circle cx="12" cy="6" r="1.5" /></svg>
        Possible portfolios
      </span>
    </div>
  )
}

const longDate = (iso: string) =>
  new Date(`${iso}T12:00:00`).toLocaleDateString('en-US', { month: 'long', day: 'numeric', year: 'numeric' })

export default function OptimizerSection() {
  const { data, loading, updating, failed, refetch } = useInvestmentsOptimization(LOOKBACK_DAYS)
  const { data: prefs, update } = useOptimizationPreferences()

  const points = useMemo(() => {
    const point = (key: 'current' | 'suggested'): FrontierPoint | null => {
      const vol = data?.[`${key}_volatility_pct`]
      const ret = data?.[`${key}_expected_return_pct`]
      if (!data || vol == null || ret == null) return null
      return {
        volatility_pct: vol, return_pct: ret, sharpe: data[`${key}_sharpe`],
        weights_pct: Object.fromEntries(data.tickers.map(t => [t.ticker, t[`${key}_weight_pct`]])),
      }
    }
    return { current: point('current'), optimized: point('suggested') }
  }, [data])

  if (loading || !prefs) return null
  if (!data) {
    return (
      <section className="glass-card px-[22px] py-[18px]">
        <Title>Optimization</Title>
        <p className="mt-2 text-[12.5px] text-ledger-text-secondary">
          This could not be loaded.{' '}
          <button type="button" onClick={refetch} className="font-semibold text-white underline underline-offset-2">Try again</button>
        </p>
      </section>
    )
  }
  if (data.insufficient_data) {
    return (
      <section className="glass-card px-[22px] py-[18px]">
        <Title>Optimization</Title>
        <p className="mt-2 text-[12.5px] text-ledger-text-secondary leading-relaxed">{data.clip_log.map(e => e.reason).join(' ')}</p>
      </section>
    )
  }

  const market = data.tickers.find(t => t.label)
  const marketPct = Math.round(Math.min(prefs.market_share_pct ?? market?.current_weight_pct ?? 0, data.max_market_share_pct ?? 100))
  return (
    <div className="flex flex-col gap-4">
      <div className="flex gap-4 items-start">
        <div className="w-[360px] xl:w-[392px] shrink-0 flex flex-col gap-4">
          <OptimizationPreferencesPanel prefs={prefs} updatePrefs={update} onChanged={refetch} optimization={data} />
          <Allocation data={data} />
        </div>
        <section className="glass-card flex-1 min-w-0 h-[680px] flex flex-col px-5 py-[18px]" aria-busy={updating}>
          <div className="shrink-0 flex items-start justify-between gap-3">
            <Title>Efficient frontier</Title>
            <Legend />
          </div>
          {failed && (
            <p role="alert" className="mt-2 text-[11.5px] text-ledger-negative">
              Could not update, so this is the previous result.{' '}
              <button type="button" onClick={refetch} className="font-semibold underline underline-offset-2">Try again</button>
            </p>
          )}
          <div className="flex-1 min-h-0 mt-2">
            <EfficientFrontierChart
              frontier={data.frontier_points ?? []}
              lower={data.frontier_lower_points ?? []}
              possible={data.possible_portfolios ?? []}
              highestSharpe={data.highest_sharpe}
              current={points.current}
              optimized={points.optimized}
              cashPct={data.tickers[0]?.cash_pct ?? 0}
              marketPct={marketPct}
              names={market?.label ? { [market.ticker]: market.label } : {}}
            />
          </div>
        </section>
      </div>
      <Details data={data} />
      <p className={`px-1 text-[11.5px] leading-relaxed ${data.model_stale ? 'text-ledger-warning' : 'text-ledger-text-muted'}`}>
        Expected return is a model assumption. Not financial advice.
        {data.model_as_of && ` Model data is from ${longDate(data.model_as_of)}${data.model_stale ? ', more than 75 days old' : ''}.`}
      </p>
    </div>
  )
}
