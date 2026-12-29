import type { AllocationWeight } from '../hooks/useInvestments'

/** Dollars to the nearest 10: the suggestion is not more exact than that. */
export const dollarChange = (t: AllocationWeight) => Math.round((t.suggested_dollar - t.current_dollar) / 10) * 10

/** The S&P 500 first, then the largest change. */
export function orderByChange(rows: AllocationWeight[]): AllocationWeight[] {
  return [...rows].sort((a, b) =>
    Number(Boolean(b.label)) - Number(Boolean(a.label))
    || Math.abs(dollarChange(b)) - Math.abs(dollarChange(a))
    || b.current_weight_pct - a.current_weight_pct)
}

/** Rows in an order decided earlier, so they stay put while a slider moves. New ones go last. */
export function keepOrder(rows: AllocationWeight[], order: string[]): AllocationWeight[] {
  const place = (t: AllocationWeight) => (order.includes(t.ticker) ? order.indexOf(t.ticker) : order.length)
  return [...rows].sort((a, b) => place(a) - place(b))
}
