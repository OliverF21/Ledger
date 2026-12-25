import { useRef, useState } from 'react'
import {
  useSectorConstraints, useTickerConstraints,
  type OptimizationSettings, type SectorConstraint,
} from '../hooks/useInvestments'

function Toggle({ enabled, onToggle }: { enabled: boolean; onToggle: () => void }) {
  return (
    <button
      onClick={onToggle}
      className={`w-[40px] h-[23px] rounded-full relative cursor-pointer transition-colors ${enabled ? 'bg-white' : 'bg-[#23262f]'}`}
    >
      <div className={`w-[17px] h-[17px] rounded-full absolute top-[3px] transition-all ${enabled ? 'bg-ledger-accent-on right-[3px]' : 'bg-ledger-text-faint left-[3px]'}`} />
    </button>
  )
}

// `referenceValue` renders a small static tick on the track (e.g. an S&P 500
// sector weight) purely as a visual anchor -- it never affects `value` and
// nothing is persisted from it. Dragging still only writes `value`.
function RangeSlider({ label, value, min, max, step, onChange, referenceValue, referenceLabel, size = 'md' }: {
  label: string; value: number; min: number; max: number; step: number; onChange: (v: number) => void
  referenceValue?: number; referenceLabel?: string
  size?: 'sm' | 'md'
}) {
  const pct = Math.max(0, Math.min(100, ((value - min) / (max - min)) * 100))
  const refPct = referenceValue !== undefined ? ((referenceValue - min) / (max - min)) * 100 : null
  return (
    <div>
      <div className={`flex justify-between items-baseline gap-2 ${size === 'sm' ? 'text-[10.5px] mb-[5px]' : 'text-[12px] mb-2'}`}>
        <span className={size === 'sm' ? 'text-white/50' : 'font-semibold'}>{label}</span>
        <span className="text-white/50 tabular-nums">{value}%</span>
      </div>
      <div className="relative">
        <input
          type="range" min={min} max={max} step={step} value={value} aria-label={label}
          onChange={e => onChange(Number(e.target.value))}
          className="ledger-range"
          style={{
            background:
              `linear-gradient(to right, #ffffff 0%, #ffffff ${pct}%, ` +
              `rgba(255,255,255,0.1) ${pct}%, rgba(255,255,255,0.1) 100%)`,
          }}
        />
        {refPct !== null && (
          <div
            title={referenceLabel ?? `Reference: ~${referenceValue}%`}
            className="absolute top-1/2 w-[2px] h-[9px] -translate-y-1/2 bg-white/40 rounded-full pointer-events-none"
            style={{ left: `${refPct}%` }}
          />
        )}
      </div>
    </div>
  )
}

// Real Yahoo/Morningstar equity sector taxonomy -- NOT generic GICS textbook
// names. TickerClassification.sector_weights_json keys come straight from
// yfinance's info["sector"] (app/sector_data_provider.py), normalized
// (lowercase, no spaces/underscores/hyphens). A grid using GICS-style labels
// ("Financials", "Consumer Discretionary", "Materials") would silently match
// no held ticker's classification -- the exact bug already fixed elsewhere
// in this codebase for free-typed sector names (see routes/optimization_settings.py's
// server-side sector normalization). `key` here must stay in that exact
// normalized form.
//
// sp500WeightPct values are a static, hand-set approximate snapshot for the
// on-slider reference marker only -- not live data, not persisted, and not
// refreshed automatically. They exist purely to give the user something
// concrete to drag away from, per the product ask.
const SECTORS: { key: string; label: string; sp500WeightPct: number }[] = [
  { key: 'technology', label: 'Technology', sp500WeightPct: 32 },
  { key: 'financialservices', label: 'Financial Services', sp500WeightPct: 14 },
  { key: 'healthcare', label: 'Healthcare', sp500WeightPct: 10 },
  { key: 'consumercyclical', label: 'Consumer Cyclical', sp500WeightPct: 10 },
  { key: 'communicationservices', label: 'Communication Services', sp500WeightPct: 9 },
  { key: 'industrials', label: 'Industrials', sp500WeightPct: 8 },
  { key: 'consumerdefensive', label: 'Consumer Defensive', sp500WeightPct: 6 },
  { key: 'energy', label: 'Energy', sp500WeightPct: 3 },
  { key: 'utilities', label: 'Utilities', sp500WeightPct: 2.5 },
  { key: 'realestate', label: 'Real Estate', sp500WeightPct: 2 },
  { key: 'basicmaterials', label: 'Basic Materials', sp500WeightPct: 2 },
]

// Tickers have no existing search/entry convention elsewhere in this app --
// they're only ever displayed (sourced from synced holdings), never manually
// typed. Backend ticker-constraint matching is an exact string match against
// synced ticker symbols (build_ticker_bounds in sector_constraint_service.py),
// which are uppercase (e.g. "VOO", "AAPL"). Uppercase-on-blur keeps
// user-typed input consistent with that without being intrusive while typing.
function normalizeTicker(raw: string): string {
  return raw.trim().toUpperCase()
}

// One existing ticker constraint: name chip + floor/cap slider pair + remove
// button. Sectors no longer use this -- they're a fixed, always-shown grid
// (see SectorConstraintsGrid below) -- but tickers aren't a fixed enumerable
// set the way sectors are, so they keep the add/remove list.
function ConstraintRow({ name, floorPct, capPct, removing, onFloorChange, onCapChange, onRemove }: {
  name: string
  floorPct: number
  capPct: number
  removing: boolean
  onFloorChange: (v: number) => void
  onCapChange: (v: number) => void
  onRemove: () => void
}) {
  return (
    <div className="glass-chip px-3 py-2.5 mb-2.5">
      <div className="flex items-center justify-between mb-3">
        <span className="inline-flex items-center px-3 py-[5px] rounded-[8px] bg-white/[0.09] border border-white/[0.16] text-[12px] font-bold">
          {name}
        </span>
        <button
          type="button"
          title="Remove constraint"
          onClick={onRemove}
          disabled={removing}
          className="text-[11px] font-semibold text-white/60 hover:text-white disabled:opacity-40"
        >
          Remove
        </button>
      </div>
      <div className="mb-2">
        <RangeSlider size="sm" label="Floor" value={floorPct} min={0} max={100} step={1} onChange={onFloorChange} />
      </div>
      <RangeSlider size="sm" label="Cap" value={capPct} min={0} max={100} step={1} onChange={onCapChange} />
    </div>
  )
}

// Small add-row form, collapsed to a "+ Add ... constraint" glass-chip button
// until clicked -- mirrors Settings.tsx's "+ New rule" / rule-form pattern
// exactly (same border/spacing/Save-Cancel button styling). Ticker-only now.
function AddTickerConstraintForm({ onCreate, availableTickers, defaultCapPct }: {
  onCreate: (ticker: string, floorPct: number, capPct: number) => Promise<unknown>
  availableTickers: string[]
  defaultCapPct: number
}) {
  const [open, setOpen] = useState(false)
  const [name, setName] = useState('')
  const [floor, setFloor] = useState(0)
  const [cap, setCap] = useState(defaultCapPct)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const resetForm = () => {
    setName('')
    setFloor(0)
    setCap(defaultCapPct)
    setError(null)
  }

  const handleCancel = () => {
    setOpen(false)
    resetForm()
  }

  const handleCreate = async () => {
    const normalized = normalizeTicker(name)
    if (!normalized) {
      setError('Enter a ticker')
      return
    }
    setSaving(true)
    setError(null)
    try {
      await onCreate(normalized, floor, cap)
      setOpen(false)
      resetForm()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to create constraint')
    } finally {
      setSaving(false)
    }
  }

  if (!open) {
    if (availableTickers.length > 0) {
      return (
        <label className="ghost-add flex items-center justify-center gap-[7px] h-10 text-[12.5px] font-semibold cursor-pointer">
          <span>+ Add ticker constraint</span>
          <select
            value=""
            aria-label="Add ticker constraint"
            onChange={e => {
              if (!e.target.value) return
              setName(e.target.value)
              setFloor(0)
              setCap(defaultCapPct)
              setError(null)
              setOpen(true)
            }}
            className="bg-transparent border-none outline-none text-white/70 cursor-pointer"
          >
            <option value="">Pick…</option>
            {availableTickers.map(ticker => (
              <option key={ticker} value={ticker}>{ticker}</option>
            ))}
          </select>
        </label>
      )
    }
    return (
      <button
        type="button"
        onClick={() => setOpen(true)}
        className="ghost-add w-full h-10 text-[12.5px] font-semibold"
      >
        + Add ticker constraint
      </button>
    )
  }

  return (
    <div className="border border-ledger-border-subtle rounded-[9px] p-[12px] space-y-[10px]">
      <input
        autoFocus
        type="text"
        value={name}
        onChange={e => setName(e.target.value)}
        onBlur={() => setName(prev => normalizeTicker(prev))}
        placeholder="e.g. VOO"
        className="w-full glass-chip px-[10px] py-[6px] text-[12px] text-ledger-text-primary placeholder-ledger-text-faintest focus:outline-none focus:border-white/60"
      />
      <RangeSlider label="Floor" value={floor} min={0} max={100} step={1} onChange={setFloor} />
      <RangeSlider label="Cap" value={cap} min={0} max={100} step={1} onChange={setCap} />
      {error && <p className="text-[11.5px] text-ledger-negative">{error}</p>}
      <div className="flex gap-[8px]">
        <button
          onClick={handleCreate}
          disabled={saving}
          className="flex-1 bg-ledger-accent text-ledger-accent-on rounded-[7px] py-[7px] text-[12.5px] font-semibold hover:opacity-90 transition-opacity disabled:opacity-50"
        >
          {saving ? 'Saving…' : 'Save'}
        </button>
        <button
          onClick={handleCancel}
          className="px-[14px] rounded-[7px] border border-ledger-border-input text-[12.5px] text-ledger-text-secondary hover:bg-ledger-inset transition-colors"
        >
          Cancel
        </button>
      </div>
    </div>
  )
}

// Always renders all 11 sectors (SECTORS above), regardless of whether a
// SectorConstraint row exists for them. A sector with no row is fully
// unconstrained (matches sector_constraint_service.py's "absent = 0-100"
// rule exactly -- nothing changes server-side just from being shown here)
// and its sliders rest at 0/100 with only the S&P reference tick for
// context. The FIRST drag on an unconstrained sector creates a real
// constraint; subsequent drags update it. A "Reset" link (shown only once a
// real constraint exists) deletes the row, returning to the unconstrained
// resting state.
function SectorConstraintsGrid({ constraints, resettingId, onFloorChange, onCapChange, onReset }: {
  constraints: SectorConstraint[]
  resettingId: number | null
  onFloorChange: (sectorKey: string, existing: SectorConstraint | undefined, v: number) => void
  onCapChange: (sectorKey: string, existing: SectorConstraint | undefined, v: number) => void
  onReset: (existing: SectorConstraint) => void
}) {
  const bySector = new Map(constraints.map(c => [c.sector, c]))
  return (
    <>
      {SECTORS.map(s => {
        const existing = bySector.get(s.key)
        const floorPct = existing?.floor_pct ?? 0
        const capPct = existing?.cap_pct ?? 100
        const referenceLabel = `S&P 500: ~${s.sp500WeightPct}%`
        return (
          <div key={s.key} className="glass-chip px-3 py-2.5 mb-2.5">
            <div className="flex items-center justify-between mb-2.5">
              <span className="text-[13px] font-bold">{s.label}</span>
              <div className="flex items-center gap-2.5">
                <span className="text-[11px] text-white/40">~{s.sp500WeightPct}%</span>
                {existing && (
                  <button
                    type="button"
                    disabled={resettingId === existing.id}
                    onClick={() => onReset(existing)}
                    className="text-[11px] font-semibold text-white/60 hover:text-white disabled:opacity-40"
                  >
                    Reset
                  </button>
                )}
              </div>
            </div>
            <div className="mb-2">
              <RangeSlider
                size="sm" label="Floor" value={floorPct} min={0} max={100} step={1}
                referenceValue={s.sp500WeightPct} referenceLabel={referenceLabel}
                onChange={v => onFloorChange(s.key, existing, v)}
              />
            </div>
            <RangeSlider
              size="sm" label="Cap" value={capPct} min={0} max={100} step={1}
              referenceValue={s.sp500WeightPct} referenceLabel={referenceLabel}
              onChange={v => onCapChange(s.key, existing, v)}
            />
          </div>
        )
      })}
    </>
  )
}

// The toggle and its settings (sliders, sector grid, ticker constraints) are
// owned here; the LIVE toggle value and its mutator come from the parent
// (Investments.tsx also needs `prefs.advanced_enabled` to decide whether to
// show the results section, so it owns the single useOptimizationPreferences
// instance rather than each side keeping its own copy that could drift).
//
// Settings/constraint edits persist immediately (PUT/POST/DELETE per drag or
// click) but do NOT trigger a re-optimization by themselves anymore -- only
// clicking "Run optimization" (onRun) does. Dragging a slider used to fire a
// full backend re-solve (two SLSQP objectives + a 20-point frontier sweep)
// on every tick of a native <input type="range">, which is many times per
// second while dragging; this also fixes that.
//
// Run waits for those writes to finish. The button sits directly under the
// sliders, so a click in the same moment as the last drag used to start the
// solve before the PUT committed and the new weights came back identical.
export default function OptimizationPreferencesPanel({ prefs, updatePrefs, onRun, running, heldTickers = [], market = null, className = '' }: {
  prefs: OptimizationSettings | null
  updatePrefs: (patch: Partial<OptimizationSettings>) => Promise<OptimizationSettings>
  onRun: () => void | Promise<void>
  running: boolean
  heldTickers?: string[]
  /** Today's share in the market and the most it can be: what the other funds leave over. */
  market?: { today: number; max: number } | null
  className?: string
}) {
  const { data: sectorConstraints, create: createSector, update: updateSector, remove: removeSector } = useSectorConstraints()
  const { data: tickerConstraints, create: createTicker, update: updateTicker, remove: removeTicker } = useTickerConstraints()
  const [resettingSectorId, setResettingSectorId] = useState<number | null>(null)
  const [removingTickerId, setRemovingTickerId] = useState<number | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [starting, setStarting] = useState(false)
  const inflight = useRef(new Set<Promise<unknown>>())

  const track = <T,>(mutation: Promise<T>): Promise<T> => {
    inflight.current.add(mutation)
    const clear = () => inflight.current.delete(mutation)
    mutation.then(clear, clear)
    return mutation
  }

  // Every mutation in this panel routes through here so failures are always
  // visible (previously: console.error only, so e.g. dragging an existing
  // constraint's floor above its own cap -- which the backend correctly
  // rejects with 422 -- silently did nothing from the user's perspective).
  const runMutation = async <T,>(mutation: Promise<T>, fallbackMessage: string): Promise<T | undefined> => {
    track(mutation)
    try {
      const result = await mutation
      setError(null)
      return result
    } catch (err) {
      setError(err instanceof Error ? err.message : fallbackMessage)
      return undefined
    }
  }

  const handleRunClick = async () => {
    if (running || starting) return
    setStarting(true)
    try {
      while (inflight.current.size > 0) {
        await Promise.allSettled([...inflight.current])
      }
      await onRun()
    } finally {
      setStarting(false)
    }
  }

  if (!prefs) return null

  const availableTickers = heldTickers.filter(t => !tickerConstraints.some(c => c.ticker === t))

  const handleSectorFloorChange = (sectorKey: string, existing: SectorConstraint | undefined, v: number) =>
    runMutation(
      existing
        ? updateSector(existing.id, { sector: sectorKey, floor_pct: v, cap_pct: existing.cap_pct })
        : createSector({ sector: sectorKey, floor_pct: v, cap_pct: 100 }),
      'Failed to update sector constraint',
    )

  const handleSectorCapChange = (sectorKey: string, existing: SectorConstraint | undefined, v: number) =>
    runMutation(
      existing
        ? updateSector(existing.id, { sector: sectorKey, floor_pct: existing.floor_pct, cap_pct: v })
        : createSector({ sector: sectorKey, floor_pct: 0, cap_pct: v }),
      'Failed to update sector constraint',
    )

  const handleResetSector = async (existing: SectorConstraint) => {
    setResettingSectorId(existing.id)
    await runMutation(removeSector(existing.id), 'Failed to reset sector constraint')
    setResettingSectorId(null)
  }

  const handleRemoveTicker = async (id: number) => {
    setRemovingTickerId(id)
    await runMutation(removeTicker(id), 'Failed to remove ticker constraint')
    setRemovingTickerId(null)
  }

  return (
    <div className={`glass-card flex flex-col px-[22px] pt-5 pb-[18px] min-h-0 ${className}`}>
      <div className="flex items-center justify-between shrink-0">
        <div className="text-[15px] font-bold tracking-[-0.02em]">Advanced optimization</div>
        <Toggle enabled={prefs.advanced_enabled} onToggle={() => runMutation(
          updatePrefs({ advanced_enabled: !prefs.advanced_enabled }),
          'Failed to update optimization preferences',
        )} />
      </div>
      {prefs.advanced_enabled && (
        <>
          <div className="flex-1 min-h-0 overflow-y-auto soft-scrollbar mt-4 pr-1">
            {error && (
              <div className="text-[11.5px] text-ledger-negative mb-3">
                {error}
              </div>
            )}

            {market && (
              <div className="mb-[18px]">
                <RangeSlider
                  label="Share in the market (S&P 500)"
                  value={Math.min(Math.round(prefs.market_share_pct ?? market.today), Math.floor(market.max))}
                  min={0} max={Math.floor(market.max)} step={1}
                  onChange={v => runMutation(
                    updatePrefs({ market_share_pct: v }), 'Failed to update optimization preferences',
                  )}
                />
                <div className="flex justify-between items-baseline gap-3 mt-1.5 text-[11px] text-white/40">
                  <span>You choose this. Only your single stocks are optimized around it.</span>
                  {prefs.market_share_pct === null ? (
                    <span className="shrink-0">Keeping today&apos;s share</span>
                  ) : (
                    <button
                      type="button"
                      className="shrink-0 font-semibold text-white/60 hover:text-white"
                      onClick={() => runMutation(
                        updatePrefs({ market_share_pct: null }), 'Failed to update optimization preferences',
                      )}
                    >
                      Keep today&apos;s share
                    </button>
                  )}
                </div>
              </div>
            )}

            <div className="grid grid-cols-2 gap-5 mb-[18px]">
              <RangeSlider label="Position cap" value={prefs.position_cap_pct} min={2} max={50} step={1}
                onChange={v => runMutation(
                  updatePrefs({ position_cap_pct: v }), 'Failed to update optimization preferences',
                )} />
              <RangeSlider label="Diversification" value={prefs.concentration_strength * 100} min={0} max={100} step={5}
                onChange={v => runMutation(
                  updatePrefs({ concentration_strength: v / 100 }), 'Failed to update optimization preferences',
                )} />
            </div>

            <div className="text-[12px] font-bold mb-2.5">
              Sector constraints{' '}
              <span className="text-white/40 font-medium">— S&amp;P 500 weight marked for reference</span>
            </div>
            <SectorConstraintsGrid
              constraints={sectorConstraints}
              resettingId={resettingSectorId}
              onFloorChange={handleSectorFloorChange}
              onCapChange={handleSectorCapChange}
              onReset={handleResetSector}
            />

            <div className="text-[12px] font-bold mt-3.5 mb-2.5">
              Ticker constraints{' '}
              <span className="text-white/40 font-medium">— overrides the position cap for that ticker</span>
            </div>
            {tickerConstraints.map(c => (
              <ConstraintRow
                key={c.id}
                name={c.ticker}
                floorPct={c.floor_pct}
                capPct={c.cap_pct}
                removing={removingTickerId === c.id}
                onFloorChange={v => runMutation(
                  updateTicker(c.id, { ticker: c.ticker, floor_pct: v, cap_pct: c.cap_pct }),
                  'Failed to update ticker constraint',
                )}
                onCapChange={v => runMutation(
                  updateTicker(c.id, { ticker: c.ticker, floor_pct: c.floor_pct, cap_pct: v }),
                  'Failed to update ticker constraint',
                )}
                onRemove={() => handleRemoveTicker(c.id)}
              />
            ))}
            <AddTickerConstraintForm
              availableTickers={availableTickers}
              defaultCapPct={prefs.position_cap_pct}
              onCreate={async (ticker, floor_pct, cap_pct) => {
                const created = await runMutation(
                  createTicker({ ticker, floor_pct, cap_pct }),
                  'Failed to create ticker constraint',
                )
                if (!created) throw new Error('Failed to create ticker constraint')
              }}
            />
          </div>

          <button
            type="button"
            onClick={handleRunClick}
            disabled={running || starting}
            className="solid-cta rounded-[13px] flex items-center justify-center gap-2 h-11 mt-3.5 text-[13.5px] font-bold shrink-0"
          >
            {running || starting ? 'Optimizing…' : 'Run optimization'}
          </button>
        </>
      )}
    </div>
  )
}
