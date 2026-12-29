/**
 * Dev-only fixture backend.
 *
 * Ledger normally needs a FastAPI server, a database and linked Plaid items
 * before any screen has something to draw. That's a lot of setup for someone
 * who just wants to look at the UI, so `VITE_MOCK_API=1 npm run dev` swaps
 * `fetch` for this table of canned responses and the whole app renders from
 * demo data with no backend running.
 *
 * Guarded twice — on `import.meta.env.DEV` and on the flag — so it cannot
 * reach a production bundle. Nothing else imports from this directory.
 */

const TODAY = new Date()

function isoDaysAgo(days: number): string {
  const d = new Date(TODAY)
  d.setDate(d.getDate() - days)
  return d.toISOString().slice(0, 10)
}

function monthValue(offset: number): string {
  const d = new Date(TODAY.getFullYear(), TODAY.getMonth() - offset, 1)
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`
}

/** Deterministic 0..1 noise so every reload draws the same demo curves. */
function noise(seed: number): number {
  const x = Math.sin(seed * 12.9898) * 43758.5453
  return x - Math.floor(x)
}

/** Smooth upward-drifting series — the shape the hero charts are designed for. */
function series(months: number, start: number, end: number): { date: string; total: number }[] {
  const points = months * 4
  return Array.from({ length: points }, (_, i) => {
    const t = i / (points - 1)
    const trend = start + (end - start) * t
    const wobble = (noise(i * 3.7) - 0.5) * (end - start) * 0.12
    const swell = Math.sin(t * Math.PI * 2.2) * (end - start) * 0.05
    return {
      date: isoDaysAgo(Math.round((points - 1 - i) * ((months * 30) / points))),
      total: Math.round((trend + wobble + swell) * 100) / 100,
    }
  })
}

const CATEGORIES = [
  { name: 'RENT_AND_UTILITIES', value: 1850, color: '#82a9f2' },
  { name: 'FOOD_AND_DRINK', value: 742.18, color: '#63cfcc' },
  { name: 'GENERAL_MERCHANDISE', value: 562.4, color: '#e6bd79' },
  { name: 'ENTERTAINMENT', value: 512.6, color: '#f4907f' },
  { name: 'TRANSPORTATION', value: 388.45, color: '#a196fa' },
  { name: 'MEDICAL', value: 299.1, color: '#adb8cb' },
  { name: 'PERSONAL_CARE', value: 268.3, color: '#74d8a8' },
  { name: 'LOAN_PAYMENTS', value: 189.97, color: '#95c8ff' },
]

const TOTAL_SPEND = CATEGORIES.reduce((sum, c) => sum + c.value, 0)

const TRANSACTIONS = [
  { merchant: 'Whole Foods Market', account_name: 'Chase Sapphire', amount: 86.42, category_plaid: 'FOOD_AND_DRINK', category_plaid_detailed: 'FOOD_AND_DRINK_GROCERIES', day: 0 },
  { merchant: 'Spotify', account_name: 'Amex Platinum', amount: 11.99, category_plaid: 'ENTERTAINMENT', category_plaid_detailed: 'ENTERTAINMENT_MUSIC_AND_AUDIO', day: 2 },
  { merchant: 'Uber', account_name: 'Chase Sapphire', amount: 24.8, category_plaid: 'TRANSPORTATION', category_plaid_detailed: 'TRANSPORTATION_TAXIS_AND_RIDE_SHARES', day: 2 },
  { merchant: 'Payroll — Northwind Labs', account_name: 'Schwab Checking', amount: -3620, category_plaid: 'INCOME', category_plaid_detailed: 'INCOME_WAGES', day: 3 },
  { merchant: 'Blue Bottle Coffee', account_name: 'Amex Platinum', amount: 7.25, category_plaid: 'FOOD_AND_DRINK', category_plaid_detailed: 'FOOD_AND_DRINK_COFFEE', day: 3 },
  { merchant: 'Con Edison', account_name: 'Schwab Checking', amount: 142.06, category_plaid: 'RENT_AND_UTILITIES', category_plaid_detailed: 'RENT_AND_UTILITIES_GAS_AND_ELECTRICITY', day: 4 },
  { merchant: 'Apple', account_name: 'Amex Platinum', amount: 249, category_plaid: 'GENERAL_MERCHANDISE', category_plaid_detailed: 'GENERAL_MERCHANDISE_ELECTRONICS', day: 5 },
  { merchant: 'CVS Pharmacy', account_name: 'Chase Sapphire', amount: 38.4, category_plaid: 'MEDICAL', category_plaid_detailed: 'MEDICAL_PHARMACIES_AND_SUPPLEMENTS', day: 6 },
  { merchant: 'Trader Joe’s', account_name: 'Chase Sapphire', amount: 94.12, category_plaid: 'FOOD_AND_DRINK', category_plaid_detailed: 'FOOD_AND_DRINK_GROCERIES', day: 7 },
  { merchant: 'Equinox', account_name: 'Amex Platinum', amount: 215, category_plaid: 'PERSONAL_CARE', category_plaid_detailed: 'PERSONAL_CARE_GYMS_AND_FITNESS_CENTERS', day: 8 },
  { merchant: 'Target', account_name: 'Chase Sapphire', amount: 64.18, category_plaid: 'GENERAL_MERCHANDISE', category_plaid_detailed: 'GENERAL_MERCHANDISE_SUPERSTORES', day: 9 },
  { merchant: 'Uniqlo', account_name: 'Amex Platinum', amount: 58, category_plaid: 'GENERAL_MERCHANDISE', category_plaid_detailed: 'GENERAL_MERCHANDISE_CLOTHING_AND_ACCESSORIES', day: 10 },
  { merchant: 'Delta Air Lines', account_name: 'Chase Sapphire', amount: 412.6, category_plaid: 'TRAVEL', category_plaid_detailed: 'TRAVEL_FLIGHTS', day: 11 },
  { merchant: 'Rent — 214 Bergen', account_name: 'Schwab Checking', amount: 1850, category_plaid: 'RENT_AND_UTILITIES', category_plaid_detailed: 'RENT_AND_UTILITIES_RENT', day: 14 },
].map((t, i) => ({
  id: i + 1,
  ...t,
  date: isoDaysAgo(t.day),
  merchant_logo_url: null,
  category_user: null,
  category_plaid_detailed: t.category_plaid_detailed,
}))

const ACCOUNTS = [
  { id: 1, item_id: 1, institution_name: 'Schwab', name: 'Schwab Brokerage', type: 'investment', subtype: 'brokerage', current_balance: 186402.1 },
  { id: 2, item_id: 2, institution_name: 'Ally', name: 'Ally Savings', type: 'depository', subtype: 'savings', current_balance: 42300 },
  { id: 3, item_id: 1, institution_name: 'Schwab', name: 'Schwab Checking', type: 'depository', subtype: 'checking', current_balance: 12480.22 },
  { id: 4, item_id: 3, institution_name: 'Coinbase', name: 'Coinbase', type: 'investment', subtype: 'crypto', current_balance: 9148.55 },
  { id: 5, item_id: 4, institution_name: 'Chase', name: 'Chase Sapphire', type: 'credit', subtype: 'credit card', current_balance: 1038.45 },
  { id: 6, item_id: 5, institution_name: 'Amex', name: 'Amex Platinum', type: 'credit', subtype: 'credit card', current_balance: 382 },
].map(a => ({ ...a, institution_logo: null, institution_color: null }))

const HOLDINGS = [
  {
    id: 1,
    name: 'Schwab Brokerage',
    institution_name: 'Schwab',
    subtype: 'brokerage',
    total_value: 186402.1,
    positions: [
      { ticker: 'VTI', name: 'Vanguard Total Stock Market ETF', type: 'etf', quantity: 340.2, price: 268.4, value: 91309.68, cost_basis: 78240, gain: 13069.68, gain_pct: 16.7, currency: 'USD' },
      { ticker: 'VOO', name: 'Vanguard S&P 500 ETF', type: 'etf', quantity: 82.5, price: 512.18, value: 42254.85, cost_basis: 38900, gain: 3354.85, gain_pct: 8.6, currency: 'USD' },
      { ticker: 'AAPL', name: 'Apple Inc.', type: 'equity', quantity: 120, price: 232.9, value: 27948, cost_basis: 21600, gain: 6348, gain_pct: 29.4, currency: 'USD' },
      { ticker: 'NVDA', name: 'NVIDIA Corporation', type: 'equity', quantity: 42, price: 128.6, value: 5401.2, cost_basis: 6820, gain: -1418.8, gain_pct: -20.8, currency: 'USD' },
      { ticker: 'BND', name: 'Vanguard Total Bond Market ETF', type: 'etf', quantity: 258, price: 73.6, value: 18988.8, cost_basis: 19740, gain: -751.2, gain_pct: -3.8, currency: 'USD' },
      { ticker: 'SCHD', name: 'Schwab US Dividend Equity ETF', type: 'etf', quantity: 62, price: 8.05, value: 499.57, cost_basis: 470, gain: 29.57, gain_pct: 6.3, currency: 'USD' },
    ],
  },
  {
    id: 4,
    name: 'Coinbase',
    institution_name: 'Coinbase',
    subtype: 'crypto',
    total_value: 9148.55,
    positions: [
      { ticker: 'BTC', name: 'Bitcoin', type: 'cryptocurrency', quantity: 0.082, price: 88420, value: 7250.44, cost_basis: 5100, gain: 2150.44, gain_pct: 42.2, currency: 'USD' },
      { ticker: 'ETH', name: 'Ethereum', type: 'cryptocurrency', quantity: 0.62, price: 3061.47, value: 1898.11, cost_basis: 2240, gain: -341.89, gain_pct: -15.3, currency: 'USD' },
    ],
  },
]

const PORTFOLIO_TOTAL = HOLDINGS.reduce((sum, a) => sum + a.total_value, 0)

const INVESTMENT_ACTIVITY = [
  { name: 'Buy VTI', ticker: 'VTI', type: 'buy', subtype: 'buy', amount: 4200, quantity: 15.8, price: 265.82, day: 6 },
  { name: 'Dividend VOO', ticker: 'VOO', type: 'dividend', subtype: 'dividend', amount: -318.4, quantity: null, price: null, day: 12 },
  { name: 'Sell NVDA', ticker: 'NVDA', type: 'sell', subtype: 'sell', amount: -2810, quantity: 20, price: 140.5, day: 24 },
  { name: 'Buy BND', ticker: 'BND', type: 'buy', subtype: 'buy', amount: 3000, quantity: 40.9, price: 73.34, day: 41 },
  { name: 'Dividend SCHD', ticker: 'SCHD', type: 'dividend', subtype: 'dividend', amount: -62.8, quantity: null, price: null, day: 58 },
  { name: 'Buy AAPL', ticker: 'AAPL', type: 'buy', subtype: 'buy', amount: 5400, quantity: 25, price: 216, day: 74 },
  { name: 'Buy BTC', ticker: 'BTC', type: 'buy', subtype: 'buy', amount: 2500, quantity: 0.031, price: 80645, day: 96 },
].map((t, i) => ({ id: i + 1, account_name: 'Schwab Brokerage', ...t, date: isoDaysAgo(t.day) }))

type MockBudget = {
  id: number
  category: string
  limit: number
  spent: number
  color: string
  virtual?: boolean
  recurring?: boolean
  merchant_key?: string
}

const BUDGETS: MockBudget[] = [
  { id: 1, category: 'FOOD_AND_DRINK', limit: 800, spent: 742.18, color: '#63cfcc' },
  { id: 2, category: 'ENTERTAINMENT', limit: 450, spent: 512.6, color: '#f4907f' },
  { id: 3, category: 'GENERAL_MERCHANDISE', limit: 600, spent: 562.4, color: '#e6bd79' },
  { id: 4, category: 'TRANSPORTATION', limit: 450, spent: 388.45, color: '#a196fa' },
  { id: 5, category: 'RENT_AND_UTILITIES', limit: 2100, spent: 1850, color: '#82a9f2' },
  { id: 6, category: 'PERSONAL_CARE', limit: 300, spent: 268.3, color: '#74d8a8' },
  // iCloud+ isn't inside a category budget, so the API reserves it automatically.
  { id: -1204, category: 'iCloud+', limit: 9.99, spent: 9.99, color: '#a196fa', virtual: true, recurring: true, merchant_key: 'icloud+' },
]

const dismissedRecurring = new Map<string, string>()

function visibleBudgets() {
  return BUDGETS.filter(b => {
    if (!b.recurring) return true
    const key = (b.merchant_key || b.category || '').trim().toLowerCase()
    return !dismissedRecurring.has(key)
  })
}

function removedRecurring() {
  return [...dismissedRecurring.entries()]
    .map(([merchant_key, merchant]) => ({ merchant_key, merchant }))
    .sort((a, b) => a.merchant.localeCompare(b.merchant))
}

const TOTAL_ASSETS = 250330.87
const TOTAL_LIABILITIES = 1420.45
const NET_WORTH = TOTAL_ASSETS - TOTAL_LIABILITIES

const SP500_SECTORS: Record<string, number> = {
  Technology: 32, 'Financial Services': 14, Healthcare: 10, 'Consumer Cyclical': 10,
  'Communication Services': 9, Industrials: 8, 'Consumer Defensive': 6, Energy: 4,
}

/** Made-up optimizer answer: a market position, three stocks and a bond fund. */
const OPTIMIZER_TICKERS = ([
  // ticker, today %, suggested %, share of risk today/suggested, beta part, tilt, no score
  ['VOO', 50, 50, 46, 50, 7.2, 0, false],
  ['AAPL', 22, 14, 27, 17, 7.4, 0.7, false],
  ['NVDA', 12, 9, 24, 18, 13.7, -1.0, false],
  ['KO', 6, 17, 2, 13, 2.2, 1.1, false],
  ['BND', 10, 10, 1, 2, 0.7, 0, true],
] as const).map(([ticker, today, suggested, risk, newRisk, beta, tilt, noScore]) => ({
  ticker,
  current_weight_pct: today,
  suggested_weight_pct: suggested,
  current_dollar: today * 1955,
  suggested_dollar: suggested * 1955,
  label: ticker === 'VOO' ? 'S&P 500' : null,
  holds: ticker === 'VOO' ? ['SPY', 'VOO'] : [],
  current_risk_share_pct: risk,
  suggested_risk_share_pct: newRisk,
  cash_pct: 4.4,
  beta_pct: beta,
  tilt_pct: tilt,
  no_score: noScore,
  beta: Math.round((beta / 7.2) * 100) / 100,
  volatility_pct: { VOO: 15.8, AAPL: 27, NVDA: 52, KO: 17, BND: 6 }[ticker],
}))

/** Points on a made-up curve. */
function demoCurve(upper: boolean) {
  return Array.from({ length: 25 }, (_, i) => {
    const a = i / 24
    const volatility_pct = Math.round((11.5 + 14 * a ** 1.6) * 100) / 100
    const return_pct = Math.round((9.6 + (upper ? 4.6 : -1.2) * a ** 0.8) * 100) / 100
    return {
      volatility_pct, return_pct,
      sharpe: Math.round(((return_pct - 4.4) / volatility_pct) * 100) / 100,
      weights_pct: { VOO: 50, BND: 10, NVDA: Math.round(40 * a), KO: 40 - Math.round(40 * a) },
    }
  })
}

/** Shaped like OptimizationResponse; the real numbers come from backend/app/services/optimization_service.py. */
function optimizerSuggestion() {
  return {
    tickers: OPTIMIZER_TICKERS,
    current_expected_return_pct: 11.7,
    current_volatility_pct: 16.1,
    current_sharpe: 0.45,
    suggested_expected_return_pct: 10.9,
    suggested_volatility_pct: 13.8,
    suggested_sharpe: 0.47,
    data_points: 752,
    insufficient_data: false,
    position_cap_pct: 10,
    position_cap_used_pct: null,
    position_cap_note: null,
    max_market_share_pct: 90,
    model_as_of: isoDaysAgo(20),
    model_stale: false,
    industry_warnings: ['Computers: 26% of the money, counting funds'],
    suggested_industry_warnings: [],
    objectives: [
      { name: 'max_sharpe', tickers: OPTIMIZER_TICKERS, expected_return_pct: 10.9, volatility_pct: 13.8, sharpe: 0.47 },
    ],
    frontier_points: demoCurve(true),
    frontier_lower_points: demoCurve(false).slice(0, 12),
    highest_sharpe: demoCurve(true).reduce((best, p) => (p.sharpe > best.sharpe ? p : best)),
    possible_portfolios: Array.from({ length: 500 }, (_, i) => {
      const a = ((i * 37) % 500) / 500
      return [12 + 13 * a ** 1.6 + ((i * 7) % 10) / 6, 9 + 4 * a - ((i * 13) % 17) / 12]
    }),
    sector_breakdown: [
      { sector: 'technology', weight_pct: 39, floor_pct: 0, cap_pct: 100 },
      { sector: 'consumerdefensive', weight_pct: 20, floor_pct: 0, cap_pct: 100 },
    ],
    clip_log: [],
  }
}

const GOALS = [
  {
    id: 1,
    name: 'Emergency fund',
    kind: 'emergency_fund',
    kind_label: 'Emergency fund',
    target_amount: 18000,
    opening_amount: 8000,
    labeled_in: 2400,
    labeled_out: 0,
    progress: 10400,
    remaining: 7600,
    monthly_contribution: 800,
    annual_return: 0.04,
    target_date: null,
    status: 'active',
    color: '#82a9f2',
    months_remaining: 10,
    months_exact: 9.5,
    projected_end_month: 'Jun 2027',
    percent_funded: 57.8,
  },
  {
    id: 2,
    name: 'Japan trip',
    kind: 'sinking_fund',
    kind_label: 'Sinking fund',
    target_amount: 4500,
    opening_amount: 500,
    labeled_in: 1200,
    labeled_out: 0,
    progress: 1700,
    remaining: 2800,
    monthly_contribution: 350,
    annual_return: 0,
    target_date: '2027-03-01',
    status: 'active',
    color: '#63cfcc',
    months_remaining: 8,
    months_exact: 8,
    projected_end_month: 'Apr 2027',
    percent_funded: 37.8,
  },
]

/** path (without query) → JSON body. Matched longest-prefix-first. */
function routes(url: URL): unknown | undefined {
  const path = url.pathname
  const months = Number(url.searchParams.get('months') ?? 6)

  switch (path) {
    case '/api/auth/me':
      return { username: 'oliver', name: 'Oliver', email: 'demo@ledger.local', local_only: false }

    case '/api/settings/plaid-config':
      return { client_id: 'demo', env: 'sandbox', redirect_uri: null, has_secret: true, configured: true, wizard_done: true }

    case '/api/setup/status':
      return { account_exists: true, local_only: false, plaid_env: 'sandbox', plaid_ok: true, missing_plaid_vars: [], done: true }

    case '/api/plaid/accounts':
      return { accounts: ACCOUNTS }

    case '/api/plaid/sync/status':
      return { syncing: false, last_synced_at: isoDaysAgo(0), item_count: 3 }

    case '/api/plaid/sync':
      return {
        success: true,
        message: 'Synced 3 new transactions',
        transactions_synced: 3,
        enrichment_backfilled: 0,
        failed_count: 0,
        items: [
          { item_id: 1, institution_name: 'Chase', status: 'ok', synced: 2 },
          { item_id: 2, institution_name: 'Fidelity', status: 'ok', synced: 1 },
        ],
      }

    case '/api/analytics/summary':
      return {
        month: url.searchParams.get('month') ?? monthValue(0),
        total_spending: TOTAL_SPEND,
        total_income: 7240,
        savings_rate: Math.round(((7240 - TOTAL_SPEND) / 7240) * 100),
        spending_by_category: CATEGORIES,
        recent_transactions: [],
        prev_month_spending: TOTAL_SPEND * 0.9,
      }

    case '/api/analytics/net-worth':
      return {
        current_net_worth: NET_WORTH,
        total_assets: TOTAL_ASSETS,
        total_liabilities: TOTAL_LIABILITIES,
        accounts: ACCOUNTS.map(a => ({
          id: a.id,
          name: a.name,
          type: a.type,
          subtype: a.subtype,
          balance: a.current_balance,
          is_liability: a.type === 'credit',
        })),
        snapshots: series(months, NET_WORTH * 0.83, NET_WORTH),
        change_amount: NET_WORTH * 0.17,
        change_pct: 17.2,
      }

    case '/api/analytics/cash-flow': {
      const expanded = url.searchParams.get('expanded') === 'true'
      const food = { parent_id: 'FOOD_AND_DRINK', parent_label: 'Food & Drink' }
      const transit = { parent_id: 'TRANSPORTATION', parent_label: 'Transportation' }
      const housing = { parent_id: 'RENT_AND_UTILITIES', parent_label: 'Rent & Utilities' }
      const spending = expanded
        ? [
            { name: 'Rent', value: 1708, color: '#82a9f2', ...housing },
            { name: 'Gas & Electric', value: 142, color: '#95c8ff', ...housing },
            { name: 'Groceries', value: 480, color: '#63cfcc', ...food },
            { name: 'Restaurants', value: 200, color: '#4fc4c4', ...food },
            { name: 'Coffee', value: 62.18, color: '#7fb0ff', ...food },
            { name: 'GENERAL_MERCHANDISE', value: 562.4, color: '#e6bd79' },
            { name: 'ENTERTAINMENT', value: 512.6, color: '#f4907f' },
            { name: 'Gas', value: 250, color: '#a196fa', ...transit },
            { name: 'Rideshare & Taxis', value: 138.45, color: '#8a7df0', ...transit },
            { name: 'MEDICAL', value: 299.1, color: '#adb8cb' },
            { name: 'PERSONAL_CARE', value: 268.3, color: '#74d8a8' },
            { name: 'LOAN_PAYMENTS', value: 189.97, color: '#d9a85b' },
          ]
        : CATEGORIES.map(c => ({ ...c }))
      return {
        month: url.searchParams.get('month') ?? monthValue(0),
        total_income: 7240,
        total_spending: TOTAL_SPEND,
        savings: 7240 - TOTAL_SPEND,
        income_sources: [
          { id: 'payroll', label: 'Payroll', amount: 6480, color: '#74d8a8', top_transactions: [{ merchant: 'Northwind Labs', amount: -3620, date: isoDaysAgo(3) }] },
          { id: 'dividends', label: 'Dividends', amount: 520, color: '#63cfcc', top_transactions: [] },
          { id: 'refunds', label: 'Refunds', amount: 240, color: '#95c8ff', top_transactions: [] },
        ],
        spending_categories: spending.map(c => ({
          id: c.name,
          label: c.name,
          amount: c.value,
          color: c.color,
          parent_id: 'parent_id' in c ? c.parent_id : null,
          parent_label: 'parent_label' in c ? c.parent_label : null,
          top_transactions: TRANSACTIONS.filter(t => t.category_plaid === c.name).slice(0, 3),
        })),
      }
    }

    case '/api/analytics/trends': {
      const range = Number(url.searchParams.get('months') ?? 6)
      const monthRows = Array.from({ length: range }, (_, i) => {
        const offset = range - 1 - i
        const at = new Date(TODAY.getFullYear(), TODAY.getMonth() - offset, 1)
        const spending = Math.round(TOTAL_SPEND * (0.82 + noise(offset * 5) * 0.36) * 100) / 100
        return {
          month_key: monthValue(offset),
          label: at.toLocaleDateString('en-US', { month: 'short' }),
          full_label: at.toLocaleDateString('en-US', { month: 'long', year: 'numeric' }),
          total_spending: spending,
          total_income: 7240,
          net: Math.round((7240 - spending) * 100) / 100,
          is_partial: offset === 0,
        }
      })
      const categories = CATEGORIES.map(c => {
        const monthly = monthRows.map((_, i) => Math.round(c.value * (0.72 + noise(i * 11 + c.value) * 0.56) * 100) / 100)
        const total = monthly.reduce((sum, v) => sum + v, 0)
        const lastFull = monthly[monthly.length - 2] ?? monthly[0]
        const priorAvg = monthly.slice(0, -2).reduce((sum, v) => sum + v, 0) / Math.max(1, monthly.length - 2)
        return {
          name: c.name,
          color: c.color,
          monthly,
          total: Math.round(total * 100) / 100,
          monthly_avg: Math.round((total / monthly.length) * 100) / 100,
          share_pct: Math.round((c.value / TOTAL_SPEND) * 1000) / 10,
          last_full: lastFull,
          prior_avg: Math.round(priorAvg * 100) / 100,
          change_vs_prior_pct: Math.round(((lastFull - priorAvg) / priorAvg) * 1000) / 10,
        }
      })
      const periodSpending = monthRows.reduce((sum, m) => sum + m.total_spending, 0)
      return {
        months: monthRows,
        categories,
        period_spending: Math.round(periodSpending * 100) / 100,
        period_income: 7240 * monthRows.length,
        monthly_avg_spending: Math.round((periodSpending / monthRows.length) * 100) / 100,
        prev_monthly_avg_spending: Math.round((periodSpending / monthRows.length) * 0.94 * 100) / 100,
        spending_change_pct: 6.4,
      }
    }

    case '/api/transactions': {
      const limit = Number(url.searchParams.get('limit') ?? 50)
      return { transactions: TRANSACTIONS.slice(0, limit), total: TRANSACTIONS.length, has_more: false }
    }

    case '/api/budgets': {
      const budgets = visibleBudgets()
      return {
        month: url.searchParams.get('month') ?? monthValue(0),
        budgets,
        total_limit: budgets.reduce((s, b) => s + b.limit, 0),
        total_spent: budgets.reduce((s, b) => s + b.spent, 0),
        removed_recurring: removedRecurring(),
      }
    }

    case '/api/goals':
      return { goals: GOALS }

    case '/api/subscriptions':
      return {
        subscriptions: [
          { merchant: 'Spotify', category: 'ENTERTAINMENT', cadence: 'monthly', average_amount: 11.99, last_date: isoDaysAgo(2), next_expected_date: isoDaysAgo(-28), occurrence_count: 14 },
          { merchant: 'Equinox', category: 'PERSONAL_CARE', cadence: 'monthly', average_amount: 215, last_date: isoDaysAgo(8), next_expected_date: isoDaysAgo(-22), occurrence_count: 9 },
          { merchant: 'iCloud+', category: 'GENERAL_SERVICES', cadence: 'monthly', average_amount: 9.99, last_date: isoDaysAgo(16), next_expected_date: isoDaysAgo(-14), occurrence_count: 22 },
          { merchant: 'The New York Times', category: 'ENTERTAINMENT', cadence: 'monthly', average_amount: 17, last_date: isoDaysAgo(20), next_expected_date: isoDaysAgo(-10), occurrence_count: 11 },
        ],
      }

    case '/api/settings/alerts/active':
      return {
        budget_exceeded: [{ category: 'ENTERTAINMENT', spent: 512.6, limit: 450 }],
        large_transactions: [{ id: 11, merchant: 'Delta Air Lines', amount: 412.6, date: isoDaysAgo(11) }],
      }

    case '/api/proposals':
      return {
        proposals: [
          {
            id: 1, kind: 'budget_limit', status: 'pending', source: 'claude',
            rationale: 'Entertainment has run over its limit three months running; the trailing median is $505.',
            payload: {}, undo: null, superseded_by: null,
            created_at: new Date().toISOString(), applied_at: null,
            summary: 'Raise the Entertainment budget to $520',
            category_name: 'ENTERTAINMENT', basis_limit: 450, proposed_limit: 520, month: monthValue(0),
          },
          {
            id: 2, kind: 'budget_limit', status: 'pending', source: 'claude',
            rationale: 'Transport has come in under budget for five months; $380 still leaves headroom.',
            payload: {}, undo: null, superseded_by: null,
            created_at: new Date().toISOString(), applied_at: null,
            summary: 'Lower the Transport budget to $380',
            category_name: 'TRANSPORTATION', basis_limit: 450, proposed_limit: 380, month: monthValue(0),
          },
        ],
        pending_count: 2,
      }

    case '/api/investments/summary':
      return {
        total_value: PORTFOLIO_TOTAL,
        total_cost_basis: 173110,
        unrealized_gain: PORTFOLIO_TOTAL - 173110,
        allocation: [
          { type: 'etf', value: 153052.9, pct: 78.2, color: '#82a9f2' },
          { type: 'equity', value: 33349.2, pct: 17, color: '#63cfcc' },
          { type: 'cryptocurrency', value: 9148.55, pct: 4.7, color: '#e6bd79' },
        ],
        account_count: HOLDINGS.length,
        position_count: HOLDINGS.reduce((s, a) => s + a.positions.length, 0),
        last_synced_at: new Date().toISOString(),
      }

    case '/api/investments/holdings':
      return { accounts: HOLDINGS }

    case '/api/investments/history':
      return {
        snapshots: series(months, PORTFOLIO_TOTAL * 0.92, PORTFOLIO_TOTAL),
        change_amount: PORTFOLIO_TOTAL * 0.08,
        change_pct: 8.2,
        basis: 'recorded',
        recorded_from: null,
        comparison: (() => {
          const you = series(months, 100, 108.2)
          const market = series(months, 100, 106.9)
          return {
            since: you[0].date, recorded_from: null, change_amount: PORTFOLIO_TOTAL * 0.08, change_pct: 8.2, sp500_pct: 6.9,
            points: you.map((p, i) => ({
              date: p.date,
              portfolio_pct: (p.total / you[0].total - 1) * 100,
              sp500_pct: (market[i].total / market[0].total - 1) * 100,
            })),
          }
        })(),
      }

    case '/api/investments/transactions':
      return { transactions: INVESTMENT_ACTIVITY }

    case '/api/investments/risk/metrics':
      return {
        lookback_days: 365,
        as_of: isoDaysAgo(0),
        volatility_pct: 16.1,
        sharpe_ratio: 0.45,
        beta: 0.98,
        max_drawdown_pct: -9.41,
        drawdown_duration_days: 38,
        cagr_pct: 11.62,
        twr_pct: 15.8,
        mwr_pct: 13.2,
        data_points: 248,
        var_horizons: [1, 5, 21].map(days => {
          const loss = (z: number) => z * 16.1 * Math.sqrt(days / 252)
          return {
            days,
            var_95_pct: loss(1.645), var_95_dollar: (loss(1.645) / 100) * PORTFOLIO_TOTAL,
            var_99_pct: loss(2.326), var_99_dollar: (loss(2.326) / 100) * PORTFOLIO_TOTAL,
          }
        }),
        left_out: [],
        portfolio_value_used: PORTFOLIO_TOTAL,
      }

    case '/api/investments/risk/optimize':
      return optimizerSuggestion()

    case '/api/investments/optimization-settings':
      return { position_cap_pct: 10, concentration_strength: 0.5, market_share_pct: null }

    case '/api/investments/sector-constraints':
      return []

    case '/api/investments/ticker-constraints':
      return []

    case '/api/investments/risk/sector-reference':
      return { weights: SP500_SECTORS }

    case '/api/crypto/wallets':
      return { wallets: [] }

    case '/api/crypto/alchemy-config':
      return { configured: false }

    case '/api/settings/alerts':
      return { budget_threshold_pct: 90, large_transaction_amount: 400, enabled: true }

    case '/api/categorization-rules':
      return { rules: [] }

    case '/api/settings/sync-config':
      return { auto_sync: true, sync_hour: 6 }

    case '/api/settings/advisor-config':
      return {
        configured: true,
        service_key: 'ledger_demo_key_8f3a',
        config_snippet: '{ "mcpServers": { "ledger": { "command": "uv", "args": ["run", "mcp"] } } }',
        enabled: true,
        prompt: '',
        model: 'claude-sonnet-4-5',
      }

    case '/api/settings/weekly-email':
      return { enabled: false, day: 'monday', email: null }

    case '/api/settings/security/email':
      return { email: 'demo@ledger.local', verified: true }

    case '/api/settings/security/recovery-code':
      return { has_code: true, generated_at: isoDaysAgo(120) }

    case '/api/settings/import':
      return { imported: 0 }

    default:
      return undefined
  }
}

export function installMockApi(): void {
  const realFetch = window.fetch.bind(window)

  window.fetch = async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const raw = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url
    if (!raw.includes('/api/')) return realFetch(input as RequestInfo, init)

    const url = new URL(raw, window.location.origin)
    const method = (init?.method ?? 'GET').toUpperCase()

    if ((url.pathname === '/api/auth/login' || url.pathname === '/api/auth/register') && method !== 'GET') {
      let username = 'oliver'
      try {
        const parsed = init?.body ? JSON.parse(String(init.body)) : {}
        if (typeof parsed.username === 'string' && parsed.username.trim()) username = parsed.username.trim()
      } catch {
        /* keep the demo username */
      }
      await new Promise(resolve => setTimeout(resolve, 90))
      return jsonResponse({ token: 'demo-session-token', username }, 200)
    }

    if (url.pathname === '/api/budgets/recurring' && method === 'DELETE') {
      const key = (url.searchParams.get('merchant_key') || '').trim().toLowerCase()
      if (!key) return jsonResponse({ detail: 'merchant_key is required' }, 400)
      const name = (url.searchParams.get('merchant_name') || key).trim()
      dismissedRecurring.set(key, name || key)
      await new Promise(resolve => setTimeout(resolve, 90))
      return jsonResponse({ success: true }, 200)
    }

    if (url.pathname === '/api/budgets/recurring/restore' && method === 'POST') {
      const key = (url.searchParams.get('merchant_key') || '').trim().toLowerCase()
      if (!key) return jsonResponse({ detail: 'merchant_key is required' }, 400)
      dismissedRecurring.delete(key)
      await new Promise(resolve => setTimeout(resolve, 90))
      return jsonResponse({ success: true }, 200)
    }

    const body = routes(url)

    if (body === undefined) {
      // Unmapped write endpoints (POST/PUT/DELETE) resolve as a no-op success
      // so demo clicks don't throw; unmapped reads 404 loudly enough to notice.
      if (method !== 'GET') return jsonResponse({ success: true }, 200)
      console.warn(`[mock-api] no fixture for ${url.pathname}`)
      return jsonResponse({ detail: 'Not mocked' }, 404)
    }

    // A touch of latency so loading states are visible while designing.
    // Sync is slower so the header button and completion toast can be seen.
    const delay = url.pathname === '/api/plaid/sync' && method === 'POST' ? 700 : 90
    await new Promise(resolve => setTimeout(resolve, delay))
    return jsonResponse(body, 200)
  }

  console.info('[mock-api] serving demo fixtures — no backend required')
}

function jsonResponse(body: unknown, status: number): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}
