import { describe, expect, it } from 'vitest'
import { MARKER_SNAP_PX, largestHoldings, pickFrontierHover } from './efficientFrontierHover'

const PLOT = { left: 56, top: 20, right: 740, bottom: 378 }

const current = {
  name: 'current',
  label: 'Current',
  color: '#adb8cb',
  x: 200,
  y: 220,
  volatility_pct: 17.7,
  return_pct: 27.4,
  sharpe: 1.26,
  weights_pct: {},
}

const maxSharpe = {
  name: 'max_sharpe',
  label: 'Max Sharpe',
  color: '#f4907f',
  x: 400,
  y: 80,
  volatility_pct: 36.0,
  return_pct: 60.9,
  sharpe: 1.55,
  weights_pct: {},
}

const frontier = [
  { x: 199, y: 360, volatility_pct: 17.5, return_pct: 10.0, label: 'On the frontier', color: '#82a9f2', sharpe: 0.5, weights_pct: {} },
  { x: 250, y: 110, volatility_pct: 22.0, return_pct: 40.0, label: 'On the frontier', color: '#82a9f2', sharpe: 0.5, weights_pct: {} },
  { x: 401, y: 81, volatility_pct: 36.1, return_pct: 60.8, label: 'On the frontier', color: '#82a9f2', sharpe: 0.5, weights_pct: {} },
]

describe('pickFrontierHover', () => {
  it('returns null when the pointer is outside the plot', () => {
    expect(pickFrontierHover({ x: 10, y: 200 }, PLOT, [current], frontier)).toBeNull()
    expect(pickFrontierHover({ x: 200, y: 400 }, PLOT, [current], frontier)).toBeNull()
  })

  it('snaps to the nearest marker when the pointer is inside the marker radius', () => {
    const hover = pickFrontierHover(
      { x: current.x + 8, y: current.y - 6 },
      PLOT,
      [current, maxSharpe],
      frontier,
    )
    expect(hover?.kind).toBe('marker')
    expect(hover?.label).toBe('Current')
    expect(hover?.name).toBe('current')
    expect(hover?.sharpe).toBe(1.26)
  })

  it('prefers a marker over a closer-in-x frontier point', () => {
    const hover = pickFrontierHover(
      { x: current.x, y: current.y },
      PLOT,
      [current],
      frontier,
    )
    expect(hover?.kind).toBe('marker')
    expect(hover?.label).toBe('Current')
  })

  it('reads the nearest point of the curve when no marker is nearby', () => {
    // Nearer in x to the x=199 point, but closer on screen to the x=250 point.
    const pointer = { x: 205, y: 120 }
    const distToCurrent = Math.hypot(pointer.x - current.x, pointer.y - current.y)
    expect(distToCurrent).toBeGreaterThan(MARKER_SNAP_PX)

    const hover = pickFrontierHover(pointer, PLOT, [current, maxSharpe], frontier)
    expect(hover?.kind).toBe('frontier')
    expect(hover?.label).toBe('On the frontier')
    expect(hover?.volatility_pct).toBe(22.0)
    expect(hover?.return_pct).toBe(40.0)
  })

  it('returns null in empty space when there is no frontier to read', () => {
    expect(pickFrontierHover({ x: 500, y: 200 }, PLOT, [current], [])).toBeNull()
  })

  it('counts the label of a marker as the marker', () => {
    const labelled = { ...maxSharpe, labelAt: { x: 388, y: 75, anchor: 'end' as const } }
    expect(pickFrontierHover({ x: 330, y: 70 }, PLOT, [current, labelled], frontier)?.name).toBe('max_sharpe')
    expect(pickFrontierHover({ x: 330, y: 70 }, PLOT, [current, maxSharpe], frontier)?.kind).toBe('frontier')
  })

  it('reads a label as its own marker when another dot is closer, but a dot under a label as the dot', () => {
    const optimized = { ...current, name: 'optimized', label: 'Optimized', x: 155, y: 188, labelAt: { x: 158, y: 212, anchor: 'start' as const } }
    const both = [{ ...current, labelAt: { x: 212, y: 233, anchor: 'start' as const } }, optimized]
    expect(pickFrontierHover({ x: 187, y: 208 }, PLOT, both, frontier)?.name).toBe('optimized')
    expect(pickFrontierHover({ x: 250, y: 229 }, PLOT, both, frontier)?.name).toBe('current')
    expect(pickFrontierHover({ x: 199, y: 215 }, PLOT, both, frontier)?.name).toBe('current')
  })
})

describe('largestHoldings', () => {
  it('shows the three largest and adds up the rest', () => {
    const rows = largestHoldings({ KO: 5, VOO: 60, NVDA: 15, XOM: 8, JPM: 12, GONE: 0 })
    expect(rows).toEqual([
      { name: 'VOO', pct: 60 }, { name: 'NVDA', pct: 15 }, { name: 'JPM', pct: 12 }, { name: '2 others', pct: 13 },
    ])
  })

  it('names a fourth holding instead of writing "1 others"', () => {
    expect(largestHoldings({ A: 40, B: 30, C: 20, D: 10 }).map(r => r.name)).toEqual(['A', 'B', 'C', 'D'])
  })
})
