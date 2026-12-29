export const MARKER_SNAP_PX = 28
const DOT_PX = 8 // this close to a dot, the dot counts even when another marker's label covers it

export interface PlotRect {
  left: number
  top: number
  right: number
  bottom: number
}

/** Where an SVG label starts or ends, on its baseline. */
export interface LabelPlace {
  x: number
  y: number
  anchor: 'start' | 'end'
}

/** Something on the chart that can be pointed at: a marker, or a point of the curve. */
export interface HoverPoint {
  name?: string
  label: string
  color: string
  x: number
  y: number
  volatility_pct: number
  return_pct: number
  sharpe: number | null
  weights_pct: Record<string, number>
  /** One sentence on what this is. */
  text?: string
  /** Where its label is drawn. Pointing at the label counts as pointing at the marker. */
  labelAt?: LabelPlace
}

export interface FrontierHover extends HoverPoint {
  kind: 'marker' | 'frontier'
}

function inside(pointer: { x: number; y: number }, box: PlotRect): boolean {
  return pointer.x >= box.left && pointer.x <= box.right && pointer.y >= box.top && pointer.y <= box.bottom
}

/** The space a label takes, estimated from its length (11.5px semibold). */
function labelBox(label: string, { x, y, anchor }: LabelPlace): PlotRect {
  const width = label.length * 6.4
  const left = anchor === 'start' ? x : x - width
  return { left: left - 2, right: left + width + 2, top: y - 13, bottom: y + 5 }
}

function nearest(pointer: { x: number; y: number }, points: HoverPoint[]): { point: HoverPoint; distance: number } | null {
  let best: { point: HoverPoint; distance: number } | null = null
  for (const point of points) {
    const distance = Math.hypot(pointer.x - point.x, pointer.y - point.y)
    if (!best || distance < best.distance) best = { point, distance }
  }
  return best
}

export function pickFrontierHover(
  pointer: { x: number; y: number },
  plot: PlotRect,
  markers: HoverPoint[],
  frontier: HoverPoint[],
): FrontierHover | null {
  if (!inside(pointer, plot)) return null
  const marker = nearest(pointer, markers)
  if (marker && marker.distance <= DOT_PX) return { kind: 'marker', ...marker.point }
  const labelled = nearest(pointer, markers.filter(m => m.labelAt && inside(pointer, labelBox(m.label, m.labelAt))))
  if (labelled) return { kind: 'marker', ...labelled.point }
  if (marker && marker.distance <= MARKER_SNAP_PX) return { kind: 'marker', ...marker.point }
  const point = nearest(pointer, frontier)
  return point && { kind: 'frontier', ...point.point }
}

/** The largest holdings and one line for the rest, so that the box stays small with many stocks. */
export function largestHoldings(weights: Record<string, number>, show = 3): { name: string; pct: number }[] {
  const held = Object.entries(weights)
    .filter(([, pct]) => pct >= 0.05)
    .sort((a, b) => b[1] - a[1])
    .map(([name, pct]) => ({ name, pct }))
  if (held.length <= show + 1) return held
  const rest = held.slice(show)
  return [...held.slice(0, show), { name: `${rest.length} others`, pct: rest.reduce((sum, h) => sum + h.pct, 0) }]
}
