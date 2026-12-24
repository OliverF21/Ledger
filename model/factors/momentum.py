"""Momentum: return from t-12 to t-1, skipping the latest month (the standard short-term-reversal adjustment)."""
from factors import grid


def momentum(pm, dates, lookback=12, skip=1):
    p = grid.prices(pm, dates)
    return p.shift(skip) / p.shift(lookback) - 1
