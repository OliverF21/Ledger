"""VOO's stand-in and what each stock owes to it: shared by regression.py, voo_test.py and portfolio.py.

VOO = the panel's 500 largest companies by market cap, cap-weighted (0.995 monthly correlation with the US market).
"""
import numpy as np
import pandas as pd

N_VOO = 500


def table(frame, col, like=None):
    """month x cik table of one column."""
    t = frame.pivot(index="date", columns="cik", values=col)
    return t if like is None else t.reindex(index=like.index, columns=like.columns)


def voo_weights(cap):
    """Market caps of the 500 largest at each date, blank elsewhere (weighted() divides by their sum)."""
    return cap.where(cap.rank(axis=1, ascending=False) <= N_VOO)


def weighted(x, w):
    w = w.where(x.notna())
    return (x * w).sum(axis=1, min_count=1) / w.sum(axis=1)


def betas(ret, voo):
    """Beta to VOO known at each date: the past 60 months (24 at least), pulled toward 1 by its own uncertainty (Vasicek).
    Raw betas overshoot at both ends, which would make high-beta stocks look worse than they are."""
    roll = lambda x: x.rolling(60, min_periods=24).mean()
    m = pd.DataFrame({c: voo for c in ret.columns}).where(ret.notna())
    var_m = roll(m * m) - roll(m) ** 2
    raw = (roll(ret * m) - roll(ret) * roll(m)) / var_m
    noise = (roll(ret * ret) - roll(ret) ** 2 - raw**2 * var_m) / var_m / ret.notna().rolling(60, min_periods=1).sum()
    spread = (raw.var(axis=1) - noise.mean(axis=1)).clip(lower=0.01)  # variance of the true betas
    keep = 1 / (1 + noise.div(spread, axis=0))
    return (keep * raw + (1 - keep)).shift(1).fillna(1.0)  # row t of ret is earned after t
