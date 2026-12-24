"""One module per factor (CLAUDE.md): quality, value, size, momentum, risk. Each declares its metrics; the shared
engines evaluate them: metrics.py (one date, the reference), history.py (fast monthly fundamentals), panel_history.py
(joins prices and calls add_price_factors). Adding a fundamental ratio is a dict entry in its factor's module.
"""
import pandas as pd

from factors import grid, momentum, quality, risk, size, value

RATIOS = {**quality.RATIOS, **value.RATIOS}
STABILITY = dict(quality.STABILITY)
AVERAGES = dict(quality.AVERAGES)
PRICE_COLUMNS = ["size", "mom_12_1", "beta"]  # vol_12m and ivol_12m arrive with the prices (prices.py)


def add_price_factors(df, pm):
    """Add size, mom_12_1 and beta to the history panel df (cik, date, market_cap). pm = prices_monthly (all months,
    including the ones before df starts, which momentum and beta need)."""
    dates = pd.date_range(pm.date.min(), pm.date.max(), freq="ME")
    r = grid.monthly_returns(pm, dates)
    m = risk.market_return(r, grid.wide(df, "market_cap", dates))
    long = lambda w, name: w.stack().rename(name).reset_index()
    out = long(momentum.momentum(pm, dates), "mom_12_1").merge(long(risk.beta(r, m), "beta"), on=["date", "cik"],
                                                               how="outer")
    df = df.drop(columns=PRICE_COLUMNS, errors="ignore").merge(out, on=["date", "cik"], how="left")
    df["size"] = size.size(df.market_cap)
    return df
