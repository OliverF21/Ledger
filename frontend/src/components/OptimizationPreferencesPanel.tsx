import { useEffect, useRef, useState } from 'react'
import {
  useSectorConstraints, useTickerConstraints,
  type OptimizationSettings, type OptimizationSuggestion,
} from '../hooks/useInvestments'

const SAVE_AFTER_MS = 250

// Yahoo's sector names as sector_weights_json stores them (lowercase, no spaces). Generic GICS names would match nothing.
// sp500: approximate weight in the S&P 500, set by hand, only shown for reference.
const SECTORS: { key: string; label: string; sp500: number }[] = [
  { key: 'technology', label: 'Technology', sp500: 32 },
  { key: 'financialservices', label: 'Financial Services', sp500: 14 },
  { key: 'healthcare', label: 'Healthcare', sp500: 10 },
  { key: 'consumercyclical', label: 'Consumer Cyclical', sp500: 10 },
  { key: 'communicationservices', label: 'Communication Services', sp500: 9 },
  { key: 'industrials', label: 'Industrials', sp500: 8 },
  { key: 'consumerdefensive', label: 'Consumer Defensive', sp500: 6 },
  { key: 'energy', label: 'Energy', sp500: 3 },
  { key: 'utilities', label: 'Utilities', sp500: 2.5 },
  { key: 'realestate', label: 'Real Estate', sp500: 2 },
  { key: 'basicmaterials', label: 'Basic Materials', sp500: 2 },
]

/** Follows the pointer at once and saves shortly after it stops moving. */
function PercentSlider({ label, value, min = 0, max = 100, step = 1, onSave, small, reference, shown, action }: {
  label: string; value: number; min?: number; max?: number; step?: number
  onSave: (v: number) => Promise<unknown>
  small?: boolean
  reference?: number
  /** Replaces the plain number while the slider is at rest. */
  shown?: React.ReactNode
  action?: React.ReactNode
}) {
  const [draft, setDraft] = useState<number | null>(null)
  const waiting = useRef<{ timer: number; save: () => void } | null>(null)
  const latest = useRef(0)

  // Leaving the page in the moment before saving still saves
  useEffect(() => () => {
    if (waiting.current) {
      window.clearTimeout(waiting.current.timer)
      waiting.current.save()
    }
  }, [])

  const change = (v: number) => {
    setDraft(v)
    if (waiting.current) window.clearTimeout(waiting.current.timer)
    const id = ++latest.current
    const save = () => {
      waiting.current = null
      onSave(v).finally(() => {
        if (id === latest.current) setDraft(null)
      })
    }
    waiting.current = { save, timer: window.setTimeout(save, SAVE_AFTER_MS) }
  }

  const now = draft ?? value
  const pct = max > min ? Math.max(0, Math.min(100, ((now - min) / (max - min)) * 100)) : 100
  return (
    <div>
      <div className={`flex justify-between items-baseline gap-2 ${small ? 'text-[11.5px] mb-[5px]' : 'text-[12.5px] mb-2'}`}>
        <span className={small ? 'text-ledger-text-muted' : 'font-semibold'}>{label}</span>
        <span className="flex items-baseline gap-3">
          {action}
          <span className="text-ledger-text-secondary tabular-nums">{draft === null && shown ? shown : `${now}%`}</span>
        </span>
      </div>
      <div className="relative">
        <input
          type="range" min={min} max={max} step={step} value={now} aria-label={label}
          onChange={e => change(Number(e.target.value))}
          className="ledger-range block"
          style={{
            background: `linear-gradient(to right, #fff 0%, #fff ${pct}%, rgba(255,255,255,0.1) ${pct}%, rgba(255,255,255,0.1) 100%)`,
          }}
        />
        {reference !== undefined && (
          <div
            title={`S&P 500: about ${reference}%`}
            className="absolute top-1/2 w-[2px] h-[9px] -translate-y-1/2 bg-white/40 rounded-full pointer-events-none"
            style={{ left: `${reference}%` }}
          />
        )}
      </div>
    </div>
  )
}

function LimitRow({ name, floor, cap, reference, onSave, onRemove }: {
  name: string; floor: number; cap: number; reference?: number
  onSave: (floor: number, cap: number) => Promise<unknown>
  onRemove: () => void
}) {
  return (
    <div className="glass-chip px-3 py-2.5 mb-2">
      <div className="flex items-center justify-between gap-2 mb-2.5">
        <span className="text-[12.5px] font-bold">{name}</span>
        <span className="flex items-center gap-2.5 shrink-0">
          {reference !== undefined && <span className="text-[11px] text-ledger-text-muted">S&amp;P 500 about {reference}%</span>}
          <button type="button" onClick={onRemove} aria-label={`Remove the limit on ${name}`} className="text-[11.5px] font-semibold text-white/60 hover:text-white">
            Remove
          </button>
        </span>
      </div>
      {/* The server refuses a lowest above the highest, so moving one past the other takes it along */}
      <div className="mb-2">
        <PercentSlider small label="At least" value={floor} reference={reference} onSave={v => onSave(v, Math.max(v, cap))} />
      </div>
      <PercentSlider small label="At most" value={cap} reference={reference} onSave={v => onSave(Math.min(v, floor), v)} />
    </div>
  )
}

function AddLimit({ label, options, onAdd }: { label: string; options: { value: string; label: string }[]; onAdd: (value: string) => void }) {
  if (options.length === 0) return null
  return (
    <select
      value=""
      aria-label={label}
      onChange={e => e.target.value && onAdd(e.target.value)}
      className="ghost-add w-full h-9 text-[12px] font-semibold text-center cursor-pointer appearance-none"
      style={{ textAlignLast: 'center' }}
    >
      <option value="">+ {label}</option>
      {options.map(o => <option key={o.value} value={o.value}>{o.label}</option>)}
    </select>
  )
}

/** The user's settings. Every change is saved and then `onChanged` asks for new numbers. */
export default function OptimizationPreferencesPanel({ prefs, updatePrefs, onChanged, optimization }: {
  prefs: OptimizationSettings
  updatePrefs: (patch: Partial<OptimizationSettings>) => Promise<OptimizationSettings>
  onChanged: () => Promise<unknown>
  optimization: OptimizationSuggestion
}) {
  const sectors = useSectorConstraints()
  const tickers = useTickerConstraints()
  const [error, setError] = useState<string | null>(null)
  const queue = useRef<Promise<unknown>>(Promise.resolve())
  const waiting = useRef(0)

  // One change at a time and in order, so that an older value never overwrites a newer one. Only the last asks for numbers
  const save = (change: () => Promise<unknown>) => {
    waiting.current += 1
    const done = queue.current.then(async () => {
      try {
        await change()
        setError(null)
      } catch (err) {
        setError(err instanceof Error ? err.message : 'Could not save this setting')
      } finally {
        waiting.current -= 1
      }
      if (waiting.current === 0) await onChanged()
    })
    queue.current = done
    return done
  }

  const row = optimization.tickers.find(t => t.label)
  const most = Math.floor(optimization.max_market_share_pct ?? 100)
  const today = Math.min(Math.round(row?.current_weight_pct ?? 0), most)
  const share = Math.min(Math.round(prefs.market_share_pct ?? today), most)
  const limits = sectors.data.length + tickers.data.length
  const used = optimization.position_cap_used_pct

  return (
    <section className="glass-card px-[22px] pt-5 pb-[18px]">
      <h2 className="text-[15px] font-bold tracking-[-0.02em]">Optimization</h2>
      {error && <p role="alert" className="mt-3 text-[11.5px] text-ledger-negative">{error}</p>}
      <div className="mt-5 space-y-7">
        {row && (
          <PercentSlider
            label="S&P 500 share" value={share} max={most}
            onSave={v => save(() => updatePrefs({ market_share_pct: v }))}
            action={share !== today && (
              <button
                type="button"
                onClick={() => save(() => updatePrefs({ market_share_pct: null }))}
                className="text-[11.5px] font-semibold text-white/60 hover:text-white"
              >
                Reset to {today}%
              </button>
            )}
          />
        )}
        <PercentSlider
          label="Most in one company" value={prefs.position_cap_pct} min={2} max={50}
          onSave={v => save(() => updatePrefs({ position_cap_pct: v }))}
          shown={used !== null && optimization.position_cap_note && (
            <span
              tabIndex={0}
              aria-describedby="cap-note"
              className="group relative inline-block cursor-help underline decoration-dotted decoration-white/40 underline-offset-4"
            >
              {used.toFixed(1)}%
              <span
                id="cap-note" role="tooltip"
                className="hidden group-hover:block group-focus:block absolute right-0 top-full mt-2 z-30 w-[232px] px-3 py-2.5 rounded-[12px] border border-white/[0.14] text-left text-[11.5px] leading-snug"
                style={{ background: 'rgb(12,16,22)', fontVariantNumeric: 'normal', fontFeatureSettings: 'normal', boxShadow: '0 18px 40px -24px rgba(0,0,0,0.9)' }}
              >
                {optimization.position_cap_note[0].toUpperCase() + optimization.position_cap_note.slice(1)}.
              </span>
            </span>
          )}
        />
      </div>

      <details className="mt-5">
        <summary className="w-fit text-[12.5px] font-semibold text-white/60 hover:text-white cursor-pointer select-none">
          More settings{limits > 0 && ` (${limits} ${limits === 1 ? 'limit' : 'limits'})`}
        </summary>
        <div className="mt-4 mb-7">
          <PercentSlider
            label="Diversification" value={Math.round(prefs.concentration_strength * 100)} step={5}
            onSave={v => save(() => updatePrefs({ concentration_strength: v / 100 }))}
          />
        </div>

        <h3 className="text-[12.5px] font-semibold mb-2">Sector limits</h3>
        {sectors.data.map(c => {
          const sector = SECTORS.find(s => s.key === c.sector)
          return (
            <LimitRow
              key={c.id} name={sector?.label ?? c.sector} floor={c.floor_pct} cap={c.cap_pct} reference={sector?.sp500}
              onSave={(floor_pct, cap_pct) => save(() => sectors.update(c.id, { sector: c.sector, floor_pct, cap_pct }))}
              onRemove={() => save(() => sectors.remove(c.id))}
            />
          )
        })}
        <AddLimit
          label="Add sector limit"
          options={SECTORS.filter(s => !sectors.data.some(c => c.sector === s.key)).map(s => ({ value: s.key, label: s.label }))}
          onAdd={sector => save(() => sectors.create({
            sector, floor_pct: 0, cap_pct: Math.max(5, Math.ceil(1.25 * (SECTORS.find(s => s.key === sector)?.sp500 ?? 20))),
          }))}
        />

        <h3 className="text-[12.5px] font-semibold mt-4 mb-2">Ticker limits</h3>
        {tickers.data.map(c => (
          <LimitRow
            key={c.id} name={c.ticker} floor={c.floor_pct} cap={c.cap_pct}
            onSave={(floor_pct, cap_pct) => save(() => tickers.update(c.id, { ticker: c.ticker, floor_pct, cap_pct }))}
            onRemove={() => save(() => tickers.remove(c.id))}
          />
        ))}
        <AddLimit
          label="Add ticker limit"
          options={optimization.tickers
            .filter(t => !t.label && !tickers.data.some(c => c.ticker === t.ticker))
            .map(t => ({ value: t.ticker, label: t.ticker }))}
          onAdd={ticker => save(() => tickers.create({ ticker, floor_pct: 0, cap_pct: prefs.position_cap_pct }))}
        />
      </details>
    </section>
  )
}
