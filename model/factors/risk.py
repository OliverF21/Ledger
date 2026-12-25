"""Risk: beta, total volatility and idiosyncratic volatility. Expect a negative premium (low-volatility anomaly).

beta       60 monthly returns (min 24) on the cap-weighted universe return, weights at t-1 (monthly, from the panel)
vol_12m    std of the trailing 252 daily returns, annualized
ivol_12m   residual std of the daily regression on the IWV ETF over the same days, annualized

The volatilities need daily prices, which are never stored: prices.fetch_monthly calls daily_vols() on each download
and keeps only the month-end values, so changing the window means re-running prices.refresh_prices.

SURVIVORSHIP BIAS: the monthly market return is today's universe (see prices.py); the daily one is the ETF itself.
"""
import numpy as np
import pandas as pd

BETA_WINDOW = 60  # months
BETA_MIN = 24     # minimum monthly returns in the window
MARKET = "IWV"    # daily market proxy for ivol_12m
VOL_DAYS = 252    # trailing trading days (12 months)
VOL_MIN = 200     # minimum daily returns in the window


def market_return(r, mcap):
    """Cap-weighted universe return over month t, weighted by market cap at t-1 (known when the month starts)."""
    w = mcap.shift(1)
    w = w.where((w > 0) & r.notna())
    return (r * w).sum(axis=1, min_count=1) / w.sum(axis=1, min_count=1)


def beta(r, m, window=BETA_WINDOW, min_obs=BETA_MIN):
    """Rolling OLS slope of each stock's monthly return on the market return over the last `window` months, using only
    the months where both exist; NaN with fewer than min_obs of them."""
    x = pd.DataFrame(np.repeat(m.to_numpy()[:, None], r.shape[1], axis=1), index=r.index, columns=r.columns)
    x, y = x.where(r.notna()), r.where(x.notna())
    roll = lambda f: f.rolling(window, min_periods=min_obs).sum()  # NaN until min_obs valid months
    n = roll(y.notna().astype(float).where(y.notna()))
    sx, sy, sxy, sxx = roll(x), roll(y), roll(x * y), roll(x * x)
    cov = sxy - sx * sy / n
    var = sxx - sx * sx / n
    return (cov / var).where(var > 0)


def daily_returns(adj):
    adj = adj.where(adj > 0)
    return adj / adj.shift(1) - 1  # a missing day makes the next return NaN rather than a 2-day return


def daily_vols(adj, mkt):
    """Trailing VOL_DAYS-day total and idiosyncratic volatility at every trading day, annualized; both use only days on
    which the stock and the market both have a return. NaN with fewer than VOL_MIN such days. mkt = daily_returns of
    MARKET."""
    r = daily_returns(adj)
    m = mkt.reindex(r.index)
    ok = r.notna() & m.notna()
    r, m = r.where(ok), m.where(ok)
    roll = lambda s: s.rolling(VOL_DAYS, min_periods=VOL_MIN)
    var_r, var_m, cov = roll(r).var(), roll(m).var(), roll(r).cov(m)
    resid = (var_r - cov ** 2 / var_m).clip(lower=0)  # residual variance of r = a + b*m + e
    return np.sqrt(var_r * 252), np.sqrt(resid * 252)
