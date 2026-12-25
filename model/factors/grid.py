"""Calendar month-end x CIK frames shared by the price factors. Shifting by k rows is exactly k calendar months, and a
missing month gives NaN instead of silently spanning a longer period."""
import pandas as pd


def wide(df, col, dates):
    """dates x cik frame of one column, reindexed to the full month-end grid."""
    return df.pivot_table(index="date", columns="cik", values=col, aggfunc="last").reindex(dates).rename_axis("date")


def prices(pm, dates):
    """Month-end adj_close (split- and dividend-adjusted); not positive -> NaN (yfinance adjustment failures)."""
    p = wide(pm, "adj_close", dates)
    return p.where(p > 0)


def monthly_returns(pm, dates):
    """Total return over month t (t-1 -> t). NaN if either month is missing (as panel_history.add_fwd_return)."""
    p = prices(pm, dates)
    return p / p.shift(1) - 1
