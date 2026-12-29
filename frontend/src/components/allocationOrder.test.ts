import { describe, expect, it } from 'vitest'
import type { AllocationWeight } from '../hooks/useInvestments'
import { dollarChange, keepOrder, orderByChange } from './allocationOrder'

const row = (ticker: string, current: number, suggested: number, label: string | null = null) =>
  ({ ticker, label, current_dollar: current, suggested_dollar: suggested, current_weight_pct: current / 100 }) as AllocationWeight

const names = (rows: AllocationWeight[]) => rows.map(r => r.ticker)

describe('allocation order', () => {
  const rows = [row('AAA', 500, 520), row('BBB', 900, 100), row('VOO', 5000, 5000, 'S&P 500'), row('CCC', 100, 700)]

  it('puts the S&P 500 first, then the largest change either way', () => {
    expect(names(orderByChange(rows))).toEqual(['VOO', 'BBB', 'CCC', 'AAA'])
  })
  it('rounds to 10 dollars', () => {
    expect(dollarChange(row('X', 100, 1234))).toBe(1130)
    expect(dollarChange(row('X', 100, 96)) === 0).toBe(true)
  })
  it('keeps an earlier order and puts new rows last', () => {
    expect(names(keepOrder(rows, ['CCC', 'VOO', 'AAA']))).toEqual(['CCC', 'VOO', 'AAA', 'BBB'])
  })
})
