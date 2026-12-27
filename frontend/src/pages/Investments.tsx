import { useState, useMemo, useEffect, type ReactNode } from 'react'
import { RefreshCw } from 'lucide-react'
import { apiFetch } from '../api/client'
import {
  useInvestmentsSummary,
  useInvestmentsHoldings,
  useInvestmentsHistory,
  useInvestmentTransactions,
  useInvestmentsRisk,
  type AllocationSlice,
  type ComparisonPoint,
} from '../hooks/useInvestments'
import {
  Eyebrow, GlassCard, Chip, StatTile, ChangeBadge, Tag, SegmentedToggle, UnitToggle,
  EmptyState, LoadingRow,
} from '../components/ui/primitives'
import { AreaLineChart, Donut, DonutLegend, type AreaLineHover, type DonutSlice } from '../components/ui/charts'
import { visibleAllocationSlices } from '../components/allocationSlices'
import MarketComparisonChart from '../components/MarketComparisonChart'
import { signedPct } from '../utils/signed'
import OptimizerSection from '../components/OptimizerSection'

function fmt(n: number) {
  return n.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

function fmtWhole(n: number) {
  return `$${Math.round(n).toLocaleString('en-US')}`
}

/** Splits a dollar amount so the cents can be set smaller and dimmer than the
 *  dollars, matching Overview's hero figure. */
function splitAmount(value: number): { dollars: string; cents: string } {
  const abs = Math.abs(value)
  const dollars = Math.floor(abs).toLocaleString('en-US')
  const cents = (abs % 1).toFixed(2).slice(1)
  return { dollars: `${value < 0 ? '−' : ''}$${dollars}`, cents }
}

/** In-flow size is always the live value so scrubbing can't resize this box
 *  and fight the 6M/1Y hit target. */
function HeroFigure({ live, display, loading }: { live: number; display: number; loading?: boolean }) {
  const locked = splitAmount(live)
  const shown = splitAmount(display)
  return (
    <div className="relative mt-2 w-max">
      <div
        className="invisible text-[68px] leading-[0.92] font-bold tracking-[-0.05em] whitespace-nowrap"
        aria-hidden="true"
      >
        {loading ? '—' : locked.dollars}
        {!loading && <span className="text-[34px] font-semibold tracking-[-0.025em]">{locked.cents}</span>}
      </div>
      <div
        className="absolute left-0 top-0 text-[68px] leading-[0.92] font-bold tracking-[-0.05em] whitespace-nowrap"
        style={{ textShadow: '0 0 28px rgba(200,220,255,0.14)' }}
      >
        {loading ? '—' : shown.dollars}
        {!loading && (
          <span className="text-[34px] font-semibold tracking-[-0.025em] text-white/[0.46]">{shown.cents}</span>
        )}
      </div>
    </div>
  )
}

/** Typographic minus (U+2212), matching every other signed figure in the UI —
 *  a hyphen sits too high and too short next to tabular digits. */
function fmtPct(n: number | null, digits = 2): string {
  if (n === null) return '—'
  return `${n < 0 ? '−' : ''}${Math.abs(n).toFixed(digits)}%`
}

const HORIZON_NAMES: Record<number, string> = { 1: '1 day', 5: '1 week', 21: '1 month' }

function formatSecurityType(t: string | null): string {
  if (!t || t.toLowerCase() === 'other') return 'Miscellaneous'
  if (t.toLowerCase() === 'etf') return 'ETF'
  return t.charAt(0).toUpperCase() + t.slice(1).replace(/_/g, ' ')
}

function formatActivityDate(iso: string): string {
  return new Date(iso + 'T00:00:00').toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' })
}

/** One column of the row beneath the portfolio figure. `hint` shows on hover.
 *  Same recipe as Overview's Assets / Liabilities columns. */
function BreakdownColumn({
  label,
  hint,
  total,
  rows,
  labelWidth = 118,
}: {
  label: string
  hint?: string
  total: ReactNode
  rows: { key: string | number; name: string; value: string }[]
  labelWidth?: number
}) {
  return (
    <div
      className={`relative min-w-0 ${hint ? 'group pointer-events-auto cursor-help' : ''}`}
      tabIndex={hint ? 0 : undefined}
    >
      <Eyebrow size="sm">{label}</Eyebrow>
      {hint && (
        <span
          role="tooltip"
          className="hidden group-hover:block group-focus:block absolute left-0 bottom-full mb-2 z-30 w-[232px] px-3 py-2.5 rounded-[12px] border border-white/[0.14] text-left text-[11.5px] leading-snug"
          style={{ background: 'rgb(12,16,22)', boxShadow: '0 18px 40px -24px rgba(0,0,0,0.9)' }}
        >
          {hint}
        </span>
      )}
      <div className="mt-1.5 text-[15px] font-bold tracking-[-0.025em]">{total}</div>
      {rows.length > 0 && (
        <div className="mt-2 flex flex-col gap-[3px]">
          {rows.map(row => (
            <div key={row.key} className="flex gap-2.5 text-[11px]">
              <span className="text-ledger-text-faint truncate" style={{ width: labelWidth }}>{row.name}</span>
              <span className="text-white/80 font-medium whitespace-nowrap">{row.value}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

function Divider() {
  return (
    <div
      className="w-px self-stretch shrink-0"
      style={{ background: 'linear-gradient(180deg, transparent, rgba(255,255,255,0.14), transparent)' }}
    />
  )
}

/** Donut / legend cycling order from the V2 design tokens. */
const ALLOCATION_PALETTE = [
  '#82a9f2', '#63cfcc', '#e6bd79', '#f4907f',
  '#a196fa', '#adb8cb', '#74d8a8', '#95c8ff',
]

type AllocationView = 'type' | 'security'

function buildSecurityAllocation(
  accounts: { positions: { ticker: string | null; name: string | null; value: number }[] }[],
  totalValue: number,
): AllocationSlice[] {
  const bySecurity = new Map<string, number>()

  for (const account of accounts) {
    for (const position of account.positions) {
      const key = position.ticker?.trim() || position.name?.trim() || 'Miscellaneous'
      bySecurity.set(key, (bySecurity.get(key) ?? 0) + position.value)
    }
  }

  return [...bySecurity.entries()]
    .sort((a, b) => b[1] - a[1])
    .map(([label, value], i) => ({
      type: label,
      value: Math.round(value * 100) / 100,
      pct: totalValue ? Math.round((value / totalValue) * 1000) / 10 : 0,
      color: ALLOCATION_PALETTE[i % ALLOCATION_PALETTE.length],
    }))
}

/* ── Screen ─────────────────────────────────────────────────────────────── */

export default function Investments() {
  const { data: summary, loading: summaryLoading, refetch: refetchSummary } = useInvestmentsSummary()
  const { accounts, loading: holdingsLoading, refetch: refetchHoldings } = useInvestmentsHoldings()
  const [historyRange, setHistoryRange] = useState<'6M' | '1Y'>('6M')
  const historyMonths = historyRange === '6M' ? 6 : 12
  const lookbackDays = historyRange === '6M' ? 182 : 365
  const { transactions, loading: txnsLoading } = useInvestmentTransactions(historyMonths)
  const { data: history } = useInvestmentsHistory(historyMonths)
  const { data: risk, loading: riskLoading } = useInvestmentsRisk(lookbackDays)
  const [allocationView, setAllocationView] = useState<AllocationView>('security')
  const [activeSlice, setActiveSlice] = useState<number | null>(null)
  const [activityExpanded, setActivityExpanded] = useState(false)
  const [refreshing, setRefreshing] = useState(false)
  const [varUnit, setVarUnit] = useState<'pct' | 'dollar'>('pct')
  const [hoverPoint, setHoverPoint] = useState<AreaLineHover | null>(null)
  const [compare, setCompare] = useState(false)
  const [hoverCompare, setHoverCompare] = useState<ComparisonPoint | null>(null)

  const loading = summaryLoading || holdingsLoading
  const typeAllocationData = summary?.allocation ?? []
  const securityAllocationData = useMemo(
    () => (summary ? buildSecurityAllocation(accounts, summary.total_value) : []),
    [accounts, summary],
  )
  const allocationData = allocationView === 'type' ? typeAllocationData : securityAllocationData

  const allocationSlices: DonutSlice[] = useMemo(
    () => allocationData.map((slice, i) => ({
      key: slice.type,
      label: allocationView === 'type' ? formatSecurityType(slice.type) : slice.type,
      value: slice.value,
      // Type allocation arrives pre-coloured from the API; re-key security
      // slices onto the V2 palette so both views share one colour family.
      color: allocationView === 'type'
        ? ALLOCATION_PALETTE[i % ALLOCATION_PALETTE.length]
        : slice.color,
    })),
    [allocationData, allocationView],
  )
  const visibleAllocation = useMemo(
    () => visibleAllocationSlices(allocationSlices),
    [allocationSlices],
  )

  useEffect(() => {
    setActiveSlice(null)
  }, [allocationView, allocationData.length])

  useEffect(() => {
    setHoverPoint(null)
    setHoverCompare(null)
  }, [historyRange, compare])

  const visibleTransactions = activityExpanded ? transactions : transactions.slice(0, 4)

  const handleRefresh = async () => {
    setRefreshing(true)
    try {
      await apiFetch('/api/investments/refresh', { method: 'POST' })
      await Promise.all([refetchSummary(), refetchHoldings()])
    } catch (error) {
      console.error('Failed to refresh investments:', error)
    } finally {
      setRefreshing(false)
    }
  }

  if (!loading && (!summary || summary.account_count === 0)) {
    return (
      <GlassCard className="h-[420px] flex items-center justify-center">
        <EmptyState
          title="No investment accounts linked"
          body="Connect a brokerage account in Settings to see position-level holdings, risk metrics and allocation here."
        />
      </GlassCard>
    )
  }

  const hasHistory = Boolean(history && history.snapshots.length >= 2)
  const comparison = compare ? history?.comparison ?? null : null
  const rangeName = historyRange === '6M' ? '6 months' : '12 months'
  // Both gains leave out deposits. The comparison covers only days that Ledger recorded or could rebuild, which can be fewer than the range
  const change = comparison ?? history
  const pricedBack = !comparison && history?.basis === 'todays_holdings'
  const recordedFor = comparison ? (Date.now() - Date.parse(comparison.since)) / 86_400_000 : 0
  const since = comparison && recordedFor < lookbackDays - 7 ? `since ${formatActivityDate(comparison.since)}` : null
  const growthUp = (change?.change_amount ?? 0) >= 0
  const chartColor = growthUp ? '#74d8a8' : '#f4907f'
  const changeToneColor = growthUp ? '#b6ebcd' : '#f5b3a4'
  const hoverSnap = hoverPoint && history ? history.snapshots[hoverPoint.index] ?? null : null
  const currentValue = history?.snapshots[history.snapshots.length - 1]?.total ?? summary?.total_value ?? 0
  const displayValue = hoverSnap?.total ?? currentValue
  const monthlyVar = risk?.var_horizons.find(h => h.days === 21)
  const activeAlloc = activeSlice !== null ? visibleAllocation[activeSlice] ?? null : null
  const activeAllocShare = activeAlloc && currentValue > 0
    ? (activeAlloc.value / currentValue) * 100
    : null

  return (
    <div className="flex flex-col gap-4 min-w-0">
      {/* ── Hero: portfolio curve as the section floor, allocation over the fade.
          Same no-card treatment as Overview's net-worth + spending donut. */}
      <section className="relative h-[446px] shrink-0 mt-1.5 overflow-visible pr-14">
        {comparison && (
          <MarketComparisonChart
            data={comparison}
            color={chartColor}
            onHover={setHoverCompare}
            className="absolute left-0 right-[570px] top-[146px] h-[170px] z-[1]"
          />
        )}
        {hasHistory && !comparison && (
          <AreaLineChart
            values={history!.snapshots.map(s => s.total)}
            times={history!.snapshots.map(s => new Date(s.date + 'T00:00:00').getTime())}
            color={chartColor}
            width={1180}
            height={300}
            padding={{ top: 10, bottom: 22 }}
            className="absolute top-[50px] z-[1] h-[260px]"
            style={{ left: -18, right: -18, width: 'calc(100% + 36px)' }}
            maskImage="linear-gradient(90deg, #000 0%, #000 48%, rgba(0,0,0,0.12) 62%, rgba(0,0,0,0.04) 76%, transparent 90%)"
            onHover={setHoverPoint}
          />
        )}

        <div
          className="absolute left-[2px] top-0 z-30 ledger-rise-fast"
          onPointerEnter={() => setHoverPoint(null)}
        >
          <div className="flex items-center gap-3">
            <Eyebrow className="!tracking-[0.2em] !text-white/40">Portfolio value</Eyebrow>
            <SegmentedToggle
              options={[{ value: '6M', label: '6M' }, { value: '1Y', label: '1Y' }] as const}
              value={historyRange}
              onChange={setHistoryRange}
            />
            <button
              type="button"
              aria-pressed={compare}
              disabled={!history?.comparison}
              title={history && !history.comparison ? 'Shows once Ledger has recorded your balance on 5 days' : undefined}
              onClick={() => setCompare(on => !on)}
              className={`text-[11.5px] font-semibold px-[9px] py-[4px] rounded-[7px] border transition-colors whitespace-nowrap disabled:opacity-40 ${
                comparison
                  ? 'bg-white text-ledger-accent-on border-white'
                  : 'bg-white/[0.06] text-white/56 border-white/[0.13] enabled:hover:text-white'
              }`}
            >
              vs S&amp;P 500
            </button>
            <button
              type="button"
              onClick={handleRefresh}
              disabled={refreshing}
              className="flex items-center gap-[5px] text-[11.5px] font-semibold text-white/[0.36] hover:text-white/85 disabled:opacity-60"
            >
              <RefreshCw className={`w-3 h-3 ${refreshing ? 'animate-spin' : ''}`} strokeWidth={2} />
              {refreshing ? 'Refreshing…' : 'Refresh'}
            </button>
          </div>
          <HeroFigure live={currentValue} display={displayValue} loading={summaryLoading} />

          <div className="relative mt-[13px] h-[22px] w-max">
            <div className={`flex items-center gap-2.5 whitespace-nowrap ${hoverSnap || hoverCompare ? 'invisible' : ''}`}>
              {hasHistory && change!.change_amount !== 0 && (
                <>
                  <ChangeBadge positive={growthUp}>
                    {Math.abs(change!.change_pct).toFixed(1)}%
                  </ChangeBadge>
                  <span className="text-[12.5px] font-semibold" style={{ color: chartColor }}>
                    {growthUp ? '+' : '−'}${fmt(Math.abs(change!.change_amount))}
                  </span>
                </>
              )}
              <span className="text-[12.5px] text-white/40">
                {since ?? `past ${rangeName}`}{pricedBack && ', at today’s holdings'}
              </span>
            </div>
            {hoverSnap && (
              <span className="absolute left-0 top-0 h-[22px] flex items-center text-[12.5px] text-white/40">
                {formatActivityDate(hoverSnap.date)}
              </span>
            )}
            {hoverCompare && (
              <span className="absolute left-0 top-0 h-[22px] flex items-center gap-2.5 whitespace-nowrap text-[12.5px] text-white/40">
                {formatActivityDate(hoverCompare.date)}
                <span className="font-semibold" style={{ color: chartColor }}>You {signedPct(hoverCompare.portfolio_pct)}</span>
                <span className="font-semibold text-[#adb8cb]">S&amp;P 500 {signedPct(hoverCompare.sp500_pct)}</span>
              </span>
            )}
          </div>
        </div>

        <div
          className="absolute left-0 bottom-0 w-[600px] h-[200px] z-10 pointer-events-none"
          style={{
            background:
              'radial-gradient(70% 80% at 22% 62%, rgba(10,12,17,0.42) 0%, rgba(10,12,17,0) 72%)',
          }}
        />

        <div className="absolute left-[2px] bottom-1 z-20 flex items-start gap-[34px] pointer-events-none ledger-fade ledger-delay-1">
          <BreakdownColumn
            label="Current"
            total={`$${fmt(currentValue)}`}
            rows={[
              { key: 'accounts', name: 'Accounts', value: String(summary?.account_count ?? 0) },
              { key: 'positions', name: 'Positions', value: String(summary?.position_count ?? 0) },
            ]}
          />
          <Divider />
          <BreakdownColumn
            label="Period change"
            hint={pricedBack
              ? 'What today’s holdings would have gained, because Ledger has no complete record for this long. Earlier trades are not in it.'
              : `Deposits and withdrawals are not counted.${
                change?.recorded_from ? ` Before ${formatActivityDate(change.recorded_from)}, rebuilt from your transactions.` : ''}`}
            total={
              <span style={{ color: changeToneColor }}>
                {change ? `${growthUp ? '+' : '−'}$${fmt(Math.abs(change.change_amount))}` : '—'}
              </span>
            }
            labelWidth={72}
            rows={change ? [
              { key: 'pct', name: 'Return', value: fmtPct(change.change_pct, 1) },
              { key: 'range', name: 'Range', value: since ? `${Math.round(recordedFor)} days` : rangeName },
            ] : []}
          />
          <Divider />
          <BreakdownColumn
            label="Volatility"
            hint="How much today's holdings swing in a year. Sharpe is the return the model expects above cash, per unit of volatility. Beta is the move for each 1% move of the S&P 500."
            total={fmtPct(risk?.volatility_pct ?? null, 1)}
            labelWidth={72}
            rows={[
              { key: 'sharpe', name: 'Sharpe', value: risk?.sharpe_ratio?.toFixed(2) ?? '—' },
              { key: 'beta', name: 'Beta', value: risk?.beta?.toFixed(2) ?? '—' },
            ]}
          />
          <Divider />
          <BreakdownColumn
            label="Value at risk"
            hint={`An estimate from volatility: a loss larger than this in about 1 month out of 20.${
              risk?.left_out.length ? ` ${risk.left_out.length} ${risk.left_out.length === 1 ? 'holding is' : 'holdings are'} not counted.` : ''}`}
            total={monthlyVar ? fmtWhole(monthlyVar.var_95_dollar) : '—'}
            labelWidth={72}
            rows={[
              { key: 'horizon', name: 'Horizon', value: '1 month' },
              { key: 'confidence', name: 'Confidence', value: '95%' },
            ]}
          />
        </div>

        {/* `right-14` matches section `pr-14`. Absolute `right-0` ignores that
            padding and clips the donut halo against the page's overflow-x. */}
        <div className="absolute right-14 top-5 z-20 flex items-center gap-5 ledger-rise">
          <div className="flex flex-col items-end gap-px">
            <div className="flex items-center gap-2.5 mb-1.5">
              <Eyebrow size="sm">Allocation</Eyebrow>
              <div className="flex gap-2.5 text-[11.5px] font-semibold">
                {(['security', 'type'] as const).map(view => (
                  <button
                    key={view}
                    type="button"
                    onClick={() => setAllocationView(view)}
                    className={allocationView === view ? 'text-white' : 'text-white/[0.36] hover:text-white/85'}
                  >
                    {view === 'type' ? 'Type' : 'Security'}
                  </button>
                ))}
              </div>
            </div>
            {loading ? (
              <span className="text-[11.5px] text-ledger-text-faint">Loading…</span>
            ) : visibleAllocation.length === 0 ? (
              <span className="text-[11.5px] text-ledger-text-faint">No positions yet</span>
            ) : (
              <DonutLegend
                slices={visibleAllocation}
                activeIndex={activeSlice}
                onHover={setActiveSlice}
                formatValue={fmtWhole}
                className="max-h-[268px] overflow-y-auto soft-scrollbar pr-1"
              />
            )}
          </div>

          <Donut
            slices={visibleAllocation}
            size={258}
            radius={84}
            strokeWidth={24}
            activeIndex={activeSlice}
            onHover={setActiveSlice}
          >
            {activeAlloc ? (
              <>
                <div className="text-[9px] uppercase tracking-[0.18em] font-semibold text-white/[0.38] max-w-[110px] truncate">
                  {activeAlloc.label}
                </div>
                <div className="mt-1 text-[30px] font-bold tracking-[-0.04em]">
                  {fmtWhole(activeAlloc.value)}
                </div>
                {activeAllocShare !== null && (
                  <div className="mt-[3px] text-[10.5px] font-semibold text-white/50">
                    {activeAllocShare.toFixed(0)}% of portfolio
                  </div>
                )}
              </>
            ) : (
              <>
                <div className="text-[9px] uppercase tracking-[0.18em] font-semibold text-white/[0.38]">Portfolio</div>
                <div className="mt-1 text-[30px] font-bold tracking-[-0.04em]">
                  {fmtWhole(summary?.total_value ?? 0)}
                </div>
                <div className="mt-[3px] text-[10.5px] font-medium text-white/[0.44]">Total value</div>
              </>
            )}
          </Donut>
        </div>
      </section>

      {/* ── Risk & performance ─────────────────────────────────────────── */}
      {!riskLoading && risk && risk.data_points >= 5 && (
        <GlassCard className="px-5 py-[18px]">
          <div className="flex items-start justify-between gap-4 mb-3.5">
            <div>
              <div className="text-[13px] font-bold">Risk &amp; performance</div>
              <div className="text-[11px] text-white/[0.44] mt-[3px]">
                Trailing {risk.lookback_days} days · time-weighted return basis
              </div>
            </div>
          </div>

          <div className="grid grid-cols-2 gap-2.5 mb-3.5">
            <StatTile label="Max drawdown" value={fmtPct(risk.max_drawdown_pct)} tone="negative" />
            <StatTile
              label="CAGR"
              value={fmtPct(risk.cagr_pct)}
              tone={risk.cagr_pct !== null && risk.cagr_pct < 0 ? 'negative' : 'positive'}
            />
          </div>

          {risk.var_horizons.length > 0 && (
            <Chip className="px-3 py-2.5 mb-3.5">
              <div className="flex items-center justify-between mb-2">
                <Eyebrow size="sm" className="!tracking-[0.14em] !text-white/40">Value at risk</Eyebrow>
                <UnitToggle
                  options={[{ value: 'pct', label: '%' }, { value: 'dollar', label: '$' }] as const}
                  value={varUnit}
                  onChange={setVarUnit}
                />
              </div>
              <div className="grid grid-cols-3 text-[12px] text-white/[0.44] pb-1.5">
                <span>Horizon</span>
                <span className="text-right">95%</span>
                <span className="text-right">99%</span>
              </div>
              {risk.var_horizons.map(horizon => (
                <div key={horizon.days} className="grid grid-cols-3 text-[12.5px] py-1 border-t border-white/[0.06]">
                  <span className="text-white/70">{HORIZON_NAMES[horizon.days]}</span>
                  <span className="text-right font-semibold tabular-nums">
                    {varUnit === 'pct'
                      ? fmtPct(horizon.var_95_pct)
                      : `$${fmt(horizon.var_95_dollar)}`}
                  </span>
                  <span className="text-right font-semibold tabular-nums">
                    {varUnit === 'pct'
                      ? fmtPct(horizon.var_99_pct)
                      : `$${fmt(horizon.var_99_dollar)}`}
                  </span>
                </div>
              ))}
              <div className="text-[10px] text-white/40 mt-2">
                Estimated from the volatility of today&rsquo;s holdings
                {risk.left_out.length > 0 && <> · not counted: {risk.left_out.join(', ')}</>}
              </div>
            </Chip>
          )}

          <div className="grid grid-cols-2 gap-2.5">
            <StatTile
              label="Time-weighted return"
              value={<span className="text-[13.5px]">{fmtPct(risk.twr_pct)}</span>}
              hint="Strategy performance, excludes deposit/withdrawal timing"
            />
            <StatTile
              label="Money-weighted return (XIRR)"
              value={<span className="text-[13.5px]">{fmtPct(risk.mwr_pct)}</span>}
              hint="What you actually earned, includes your deposit/withdrawal timing"
            />
          </div>
        </GlassCard>
      )}

      <OptimizerSection />

      {/* ── Per-account holdings ───────────────────────────────────────── */}
      {!holdingsLoading && accounts.map(account => (
        <GlassCard key={account.id} className="flex flex-col">
          <div className="flex items-center justify-between px-5 py-3.5 border-b border-white/10">
            <div className="min-w-0">
              <div className="text-[13px] font-bold truncate">{account.name}</div>
              <div className="text-[11px] text-white/[0.44] mt-0.5 truncate">
                {account.institution_name ?? 'Unknown institution'}{account.subtype ? ` · ${account.subtype}` : ''}
              </div>
            </div>
            <div className="text-[15px] font-bold shrink-0">${fmt(account.total_value)}</div>
          </div>

          {account.positions.length === 0 ? (
            <EmptyState title="No positions in this account" />
          ) : (
            <div className="overflow-x-auto soft-scrollbar">
              <div className="min-w-[860px]">
                <div className="grid grid-cols-[80px_minmax(0,1fr)_90px_110px_120px_190px] text-[10px] uppercase tracking-[0.1em] text-white/[0.36] font-bold px-5 py-2.5 border-b border-white/[0.08]">
                  <span>Ticker</span>
                  <span>Name</span>
                  <span className="text-right">Qty</span>
                  <span className="text-right">Price</span>
                  <span className="text-right">Value</span>
                  <span className="text-right">Gain</span>
                </div>
                {account.positions.map((position, i) => (
                  <div
                    key={`${position.ticker ?? position.name ?? 'row'}-${i}`}
                    className="grid grid-cols-[80px_minmax(0,1fr)_90px_110px_120px_190px] text-[12.5px] px-5 py-[9px] border-b border-white/[0.06] last:border-0 row-hover-soft"
                  >
                    <span className="font-bold">{position.ticker ?? '—'}</span>
                    <span className="text-white/70 truncate pr-3">{position.name ?? '—'}</span>
                    <span className="text-right tabular-nums">
                      {position.quantity.toLocaleString('en-US', { maximumFractionDigits: 4 })}
                    </span>
                    <span className="text-right tabular-nums">
                      {position.price !== null ? `$${fmt(position.price)}` : '—'}
                    </span>
                    <span className="text-right tabular-nums font-medium">${fmt(position.value)}</span>
                    <span
                      className="text-right tabular-nums font-semibold whitespace-nowrap pl-3"
                      style={{
                        color: position.gain === null
                          ? 'rgba(255,255,255,0.46)'
                          : position.gain >= 0 ? '#b6ebcd' : '#f5b3a4',
                      }}
                    >
                      {position.gain === null ? '—' : (
                        <>
                          {position.gain >= 0 ? '+' : '−'}${fmt(Math.abs(position.gain))}
                          {position.gain_pct !== null && (
                            <span className="ml-1.5 font-medium opacity-60">
                              {position.gain_pct >= 0 ? '+' : '−'}{Math.abs(position.gain_pct).toFixed(1)}%
                            </span>
                          )}
                        </>
                      )}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          )}
        </GlassCard>
      ))}

      {/* ── Recent activity ────────────────────────────────────────────── */}
      <GlassCard className="flex flex-col">
        <div className="flex items-center justify-between px-5 py-3 border-b border-white/10">
          <div>
            <div className="text-[13px] font-bold">Recent activity</div>
            <div className="text-[10px] text-white/[0.44] mt-0.5">Last {historyMonths} months</div>
          </div>
          {!txnsLoading && transactions.length > 4 && (
            <button
              type="button"
              onClick={() => setActivityExpanded(expanded => !expanded)}
              className="text-[11px] font-bold text-white/70 hover:text-white"
            >
              {activityExpanded ? 'Collapse' : `Show all (${transactions.length})`}
            </button>
          )}
        </div>

        {txnsLoading ? (
          <LoadingRow />
        ) : transactions.length === 0 ? (
          <EmptyState title={`No investment activity in the last ${historyMonths} months`} />
        ) : (
          visibleTransactions.map(txn => (
            <div
              key={txn.id}
              className="flex items-center gap-3 px-5 py-[9px] border-b border-white/[0.06] last:border-0 row-hover-soft"
            >
              <div className="flex-1 min-w-0">
                <div className="text-[12px] font-semibold truncate">
                  {txn.name}{txn.ticker ? ` · ${txn.ticker}` : ''}
                </div>
                <div className="text-[10px] text-white/[0.44] mt-px truncate">
                  {txn.account_name} · {formatActivityDate(txn.date)}
                </div>
              </div>
              <Tag className="capitalize">{txn.type}</Tag>
              <span
                className="text-[12px] font-bold w-[90px] text-right tabular-nums shrink-0"
                style={txn.amount < 0 ? { color: '#b6ebcd' } : undefined}
              >
                {txn.amount < 0 ? '+' : '−'}${fmt(Math.abs(txn.amount))}
              </span>
            </div>
          ))
        )}
      </GlassCard>
    </div>
  )
}
