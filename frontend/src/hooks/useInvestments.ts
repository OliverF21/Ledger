import { useState, useEffect, useCallback, useRef } from 'react'
import { apiFetch } from '../api/client'

// Shared read helper for every GET hook in this file.
//
// Each of them used to do a bare `apiFetch(...).then(r => r.json())` with no
// `r.ok` check, so a non-2xx response's error body -- FastAPI's
// `{"detail": ...}` -- was handed to setState as though it were valid data.
// The UI then rendered against a shape that doesn't exist, which is a crash
// rather than a degraded view: `optimization.tickers.map(...)` on an object
// with no `tickers` throws, taking down the whole Investments page. A single
// backend 500 was enough to do it.
//
// Throwing on !ok mirrors the convention the write paths in this file
// already use (`if (!res.ok) throw new Error(json.detail || ...)`) and routes
// failures into each hook's existing `.catch(...)`, which resets that hook to
// its empty/null state -- the established read-path convention here.
async function fetchJson<T>(path: string): Promise<T> {
  const res = await apiFetch(path)
  if (!res.ok) {
    const body: { detail?: string } = await res.json().catch(() => ({}))
    throw new Error(body.detail || `Request failed (HTTP ${res.status})`)
  }
  return res.json() as Promise<T>
}

export interface AllocationSlice {
  type: string
  value: number
  pct: number
  color: string
}

export interface InvestmentsSummary {
  total_value: number
  total_cost_basis: number | null
  unrealized_gain: number | null
  allocation: AllocationSlice[]
  account_count: number
  position_count: number
  last_synced_at: string | null
}

export function useInvestmentsSummary() {
  const [data, setData] = useState<InvestmentsSummary | null>(null)
  const [loading, setLoading] = useState(true)

  const refetch = useCallback(async () => {
    setLoading(true)
    try {
      setData(await fetchJson<InvestmentsSummary>('/api/investments/summary'))
    } catch {
      setData(null)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => { refetch() }, [refetch])

  return { data, loading, refetch }
}

export interface Position {
  ticker: string | null
  name: string | null
  type: string | null
  quantity: number
  price: number | null
  value: number
  cost_basis: number | null
  gain: number | null
  gain_pct: number | null
  currency: string | null
}

export interface AccountHoldings {
  id: number
  name: string
  institution_name: string | null
  subtype: string | null
  total_value: number
  positions: Position[]
}

export function useInvestmentsHoldings() {
  const [accounts, setAccounts] = useState<AccountHoldings[]>([])
  const [loading, setLoading] = useState(true)

  const refetch = useCallback(async () => {
    setLoading(true)
    try {
      const data = await fetchJson<{ accounts?: AccountHoldings[] }>('/api/investments/holdings')
      setAccounts(data.accounts ?? [])
    } catch {
      setAccounts([])
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => { refetch() }, [refetch])

  return { accounts, loading, refetch }
}

export interface HistoryPoint {
  date: string
  total: number
}

export interface ComparisonPoint {
  date: string
  portfolio_pct: number
  sp500_pct: number
}

/** Against the S&P 500, over the days Ledger recorded or could rebuild from the transactions. Deposits and withdrawals do not count. */
export interface MarketComparison {
  since: string
  /** Days before it are rebuilt from the transactions. */
  recorded_from: string | null
  change_amount: number
  change_pct: number
  sp500_pct: number
  points: ComparisonPoint[]
}

export interface InvestmentsHistory {
  snapshots: HistoryPoint[]
  change_amount: number
  change_pct: number
  /** "todays_holdings": Ledger has not recorded the whole range and could not rebuild it, so today's holdings are priced back in time. */
  basis: 'recorded' | 'todays_holdings'
  /** Days before it are rebuilt from the transactions. */
  recorded_from: string | null
  comparison: MarketComparison | null
}

export function useInvestmentsHistory(months: number) {
  const [data, setData] = useState<InvestmentsHistory | null>(null)
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    setLoading(true)
    fetchJson<InvestmentsHistory>(`/api/investments/history?months=${months}`)
      .then(setData)
      .catch(() => setData(null))
      .finally(() => setLoading(false))
  }, [months])

  return { data, loading }
}

export interface InvestmentActivityItem {
  id: number
  account_name: string
  ticker: string | null
  name: string
  type: string
  subtype: string | null
  amount: number
  quantity: number | null
  price: number | null
  date: string
}

export function useInvestmentTransactions(months: number) {
  const [transactions, setTransactions] = useState<InvestmentActivityItem[]>([])
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    setLoading(true)
    fetchJson<{ transactions?: InvestmentActivityItem[] }>(`/api/investments/transactions?months=${months}`)
      .then(d => setTransactions(d.transactions ?? []))
      .catch(() => setTransactions([]))
      .finally(() => setLoading(false))
  }, [months])

  return { transactions, loading }
}

export interface VarHorizon {
  days: number
  var_95_pct: number
  var_95_dollar: number
  var_99_pct: number
  var_99_dollar: number
}

export interface RiskMetrics {
  lookback_days: number
  as_of: string
  volatility_pct: number | null
  sharpe_ratio: number | null
  max_drawdown_pct: number | null
  drawdown_duration_days: number | null
  beta: number | null
  cagr_pct: number | null
  twr_pct: number | null
  mwr_pct: number | null
  data_points: number
  var_horizons: VarHorizon[]
  left_out: string[]
  portfolio_value_used: number | null
}

export function useInvestmentsRisk(lookbackDays: number = 365) {
  const [data, setData] = useState<RiskMetrics | null>(null)
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    setLoading(true)
    fetchJson<RiskMetrics>(`/api/investments/risk/metrics?lookback_days=${lookbackDays}`)
      .then(setData)
      .catch(() => setData(null))
      .finally(() => setLoading(false))
  }, [lookbackDays])

  return { data, loading }
}

export interface AllocationWeight {
  ticker: string
  current_weight_pct: number
  suggested_weight_pct: number
  current_dollar: number
  suggested_dollar: number
  label?: string | null
  holds?: string[]
  current_risk_share_pct: number
  suggested_risk_share_pct: number
  cash_pct: number
  beta_pct: number
  tilt_pct: number
  no_score: boolean
  beta: number
  volatility_pct: number
}

export interface ObjectiveResponse {
  name: string
  tickers: AllocationWeight[]
  expected_return_pct: number | null
  volatility_pct: number | null
  sharpe: number | null
}

export interface FrontierPoint {
  volatility_pct: number
  return_pct: number
  sharpe: number | null
  weights_pct: Record<string, number>
}

export interface SectorBreakdownRow {
  sector: string
  weight_pct: number
  floor_pct: number
  cap_pct: number
}

/** A note about the suggestion, such as a limit that could not be met. */
export interface ClipLogEntry {
  reason: string
}

export interface OptimizationSuggestion {
  tickers: AllocationWeight[]
  current_expected_return_pct: number | null
  current_volatility_pct: number | null
  current_sharpe: number | null
  suggested_expected_return_pct: number | null
  suggested_volatility_pct: number | null
  suggested_sharpe: number | null
  data_points: number
  insufficient_data: boolean
  position_cap_pct: number
  /** Set when the cap left too little room and a higher one was used. */
  position_cap_used_pct: number | null
  position_cap_note: string | null
  max_market_share_pct: number | null
  model_as_of: string | null
  model_stale: boolean
  industry_warnings: string[]
  suggested_industry_warnings: string[]
  objectives: ObjectiveResponse[]
  frontier_points: FrontierPoint[] | null
  frontier_lower_points: FrontierPoint[] | null
  highest_sharpe: FrontierPoint | null
  /** Random mixes, as [volatility, return]. */
  possible_portfolios: [number, number][] | null
  sector_breakdown: SectorBreakdownRow[] | null
  clip_log: ClipLogEntry[]
}

/** `refetch` keeps the previous result on screen until the new one is there, also when the request fails. */
export function useInvestmentsOptimization(lookbackDays: number = 365) {
  const [data, setData] = useState<OptimizationSuggestion | null>(null)
  const [loading, setLoading] = useState(true)
  const [updating, setUpdating] = useState(false)
  const [failed, setFailed] = useState(false)
  // Only the latest request may write: a slow earlier one must not overwrite newer numbers. `run` is also on the query
  // string so that a webview cache cannot treat two requests as the same one.
  const requestId = useRef(0)

  const refetch = useCallback(async () => {
    const id = ++requestId.current
    setUpdating(true)
    try {
      const next = await fetchJson<OptimizationSuggestion>(
        `/api/investments/risk/optimize?lookback_days=${lookbackDays}&run=${id}`,
      )
      if (id !== requestId.current) return
      setData(next)
      setFailed(false)
    } catch {
      if (id === requestId.current) setFailed(true)
    } finally {
      if (id === requestId.current) {
        setLoading(false)
        setUpdating(false)
      }
    }
  }, [lookbackDays])

  useEffect(() => { refetch() }, [refetch])

  return { data, loading, updating, failed, refetch }
}

export interface OptimizationSettings {
  position_cap_pct: number
  concentration_strength: number
  market_share_pct: number | null
}

export function useOptimizationPreferences() {
  const [data, setData] = useState<OptimizationSettings | null>(null)
  const [loading, setLoading] = useState(true)

  const refetch = useCallback(() => {
    setLoading(true)
    return fetchJson<OptimizationSettings>('/api/investments/optimization-settings')
      .then(setData).catch(() => setData(null)).finally(() => setLoading(false))
  }, [])

  useEffect(() => { refetch() }, [refetch])

  const update = useCallback(async (patch: Partial<OptimizationSettings>) => {
    const response = await apiFetch('/api/investments/optimization-settings', {
      method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(patch),
    })
    const updated = await response.json().catch(() => ({}))
    if (!response.ok) throw new Error(updated.detail || `Update failed (HTTP ${response.status})`)
    setData(updated)
    return updated
  }, [])

  return { data, loading, update, refetch }
}

export interface SectorConstraint {
  id: number
  sector: string
  floor_pct: number
  cap_pct: number
}

export function useSectorConstraints() {
  const [data, setData] = useState<SectorConstraint[]>([])
  const [loading, setLoading] = useState(true)

  const refetch = useCallback(() => {
    setLoading(true)
    return fetchJson<SectorConstraint[]>('/api/investments/sector-constraints')
      .then(setData).catch(() => setData([])).finally(() => setLoading(false))
  }, [])

  useEffect(() => { refetch() }, [refetch])

  const create = useCallback(async (input: Omit<SectorConstraint, 'id'>): Promise<SectorConstraint> => {
    const res = await apiFetch('/api/investments/sector-constraints', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(input),
    })
    const json = await res.json().catch(() => ({}))
    if (!res.ok) throw new Error(json.detail || `Create failed (HTTP ${res.status})`)
    await refetch()
    return json as SectorConstraint
  }, [refetch])

  const update = useCallback(async (id: number, input: Omit<SectorConstraint, 'id'>): Promise<SectorConstraint> => {
    const res = await apiFetch(`/api/investments/sector-constraints/${id}`, {
      method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(input),
    })
    const json = await res.json().catch(() => ({}))
    if (!res.ok) throw new Error(json.detail || `Update failed (HTTP ${res.status})`)
    await refetch()
    return json as SectorConstraint
  }, [refetch])

  const remove = useCallback(async (id: number): Promise<void> => {
    const res = await apiFetch(`/api/investments/sector-constraints/${id}`, { method: 'DELETE' })
    if (!res.ok) {
      const json = await res.json().catch(() => ({}))
      throw new Error(json.detail || `Delete failed (HTTP ${res.status})`)
    }
    await refetch()
  }, [refetch])

  return { data, loading, create, update, remove, refetch }
}

export interface TickerConstraint {
  id: number
  ticker: string
  floor_pct: number
  cap_pct: number
}

export function useTickerConstraints() {
  const [data, setData] = useState<TickerConstraint[]>([])
  const [loading, setLoading] = useState(true)

  const refetch = useCallback(() => {
    setLoading(true)
    return fetchJson<TickerConstraint[]>('/api/investments/ticker-constraints')
      .then(setData).catch(() => setData([])).finally(() => setLoading(false))
  }, [])

  useEffect(() => { refetch() }, [refetch])

  const create = useCallback(async (input: Omit<TickerConstraint, 'id'>): Promise<TickerConstraint> => {
    const res = await apiFetch('/api/investments/ticker-constraints', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(input),
    })
    const json = await res.json().catch(() => ({}))
    if (!res.ok) throw new Error(json.detail || `Create failed (HTTP ${res.status})`)
    await refetch()
    return json as TickerConstraint
  }, [refetch])

  const update = useCallback(async (id: number, input: Omit<TickerConstraint, 'id'>): Promise<TickerConstraint> => {
    const res = await apiFetch(`/api/investments/ticker-constraints/${id}`, {
      method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(input),
    })
    const json = await res.json().catch(() => ({}))
    if (!res.ok) throw new Error(json.detail || `Update failed (HTTP ${res.status})`)
    await refetch()
    return json as TickerConstraint
  }, [refetch])

  const remove = useCallback(async (id: number): Promise<void> => {
    const res = await apiFetch(`/api/investments/ticker-constraints/${id}`, { method: 'DELETE' })
    if (!res.ok) {
      const json = await res.json().catch(() => ({}))
      throw new Error(json.detail || `Delete failed (HTTP ${res.status})`)
    }
    await refetch()
  }, [refetch])

  return { data, loading, create, update, remove, refetch }
}
