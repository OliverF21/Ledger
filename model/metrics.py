"""Point-in-time metrics from cached EDGAR facts: the reference engine for one date.

BASE_METRICS are the raw quantities shared by the factors (net income feeds both ROA and earnings/price). The factor
metrics themselves (RATIOS, STABILITY, AVERAGES) are declared per factor in the factors/ package and collected here;
the generic functions below interpret them. Every function takes `asof` (a rebalance month-end) and only sees facts
filed on or before it (fq.pit).
"""
import numpy as np
import pandas as pd

import factors
import fq
from factors.quality import debt_snapshot

MAX_STALE_DAYS = fq.MAX_STALE_DAYS  # the newest period used must end within this many days of asof, else None
_fresh = fq.fresh


def ttm_flow(facts, metric, asof):
    """Sum of the last 4 single-quarter values (TTM) of the first current tag, in fq.TAGS order, whose 4 quarters are
    consecutive and end within MAX_STALE_DAYS of asof. Parent-only tags come first; a later tag only fills in while
    they are stale."""
    for _, q in fq.flow_candidates(facts, metric, asof):
        x = fq.ttm(q)
        if x and _fresh(x[1], asof):
            return x[0]
    return None


def level_snapshot(facts, metric, asof):
    """Latest balance-sheet value known at asof, from the first current tag (fq.TAGS order) whose latest value is fresh."""
    for _, s in fq.balance_candidates(facts, metric, asof):
        if len(s) and _fresh(s.index[-1], asof):
            return float(s.iloc[-1])
    return None


def shares_snapshot(facts, asof):
    """(shares outstanding, filing date of that count) known at asof. Tries fq.SHARE_TAGS in order; the weighted-average
    fallback mostly covers multi-class companies, whose cover-page counts are reported per class (dimensioned).
    The filing date, not the period end, is the share basis: a filing made after a split already reports post-split
    counts, so only splits dated after the filing must be applied to reach today's basis (panel.market_cap)."""
    d = fq.pit(facts, asof)
    for tag in fq.SHARE_TAGS:
        s = d[(d.tag == tag) & (d.value > 0)]
        if tag == "WeightedAverageNumberOfSharesOutstandingBasic" and s.days.between(80, 100).any():
            s = s[s.days.between(80, 100)]
        if len(s):
            r = s.sort_values(["end", "filed"]).iloc[-1]
            if _fresh(r.end, asof):
                return float(r.value), r.filed
    return None, None


BASE_METRICS = {
    "net_income":   {"kind": "flow",  "fq_metric": "net_income"},
    "cfo":          {"kind": "flow",  "fq_metric": "cfo"},
    "op_income":    {"kind": "flow",  "fq_metric": "op_income"},
    "gross_profit": {"kind": "flow",  "fq_metric": "gross_profit"},
    "assets":       {"kind": "level", "fq_metric": "assets"},
    "equity":       {"kind": "level", "fq_metric": "equity"},
    "debt":         {"kind": "level", "extractor": debt_snapshot},  # factors.quality
    "shares":       {"kind": "level", "extractor": lambda f, asof: shares_snapshot(f, asof)[0]},
}

# Collected from the factors/ package. RATIOS: name -> (numerator, denominator), each side a BASE_METRICS name or
# "market_cap" (passed in by the caller). STABILITY / AVERAGES: column -> (metric name, years).
RATIOS = factors.RATIOS
STABILITY = factors.STABILITY
AVERAGES = factors.AVERAGES


def get_base(facts, name, asof):
    spec = BASE_METRICS[name]
    if "extractor" in spec:
        return spec["extractor"](facts, asof)
    if spec["kind"] == "flow":
        return ttm_flow(facts, spec["fq_metric"], asof)
    return level_snapshot(facts, spec["fq_metric"], asof)


def get_ratio(facts, name, asof, market_cap=None):
    """RATIOS[name] evaluated at asof. None if a side is missing or the denominator isn't positive
    (assets and market cap are always > 0 when valid)."""
    num_name, den_name = RATIOS[name]
    side = lambda n: market_cap if n == "market_cap" else get_base(facts, n, asof)
    num, den = side(num_name), side(den_name)
    if num is None or den is None or not np.isfinite(den) or den <= 0:
        return None
    return num / den


def rolling_stability(facts, metric_name, asof, years=5, min_obs=3, **kwargs):
    """Std (ddof=1) of a ratio or base metric evaluated at asof, asof-1y, ..., asof-(years-1)y, each point-in-time.
    Meant for fundamentals-only metrics: kwargs like market_cap are today's, not the past dates'."""
    fn = get_ratio if metric_name in RATIOS else get_base
    vals = []
    for k in range(years):
        v = fn(facts, metric_name, pd.Timestamp(asof) - pd.DateOffset(years=k), **kwargs)
        if v is not None:
            vals.append(v)
    return float(np.std(vals, ddof=1)) if len(vals) >= min_obs else None


def rolling_average(facts, metric_name, asof, years=3, **kwargs):
    """Mean of a ratio or base metric at asof, asof-1y, ..., asof-(years-1)y, each point-in-time. None unless every
    year has a value (a "3-year average" built from 2 years is a different variant)."""
    fn = get_ratio if metric_name in RATIOS else get_base
    vals = [fn(facts, metric_name, pd.Timestamp(asof) - pd.DateOffset(years=k), **kwargs) for k in range(years)]
    return float(np.mean(vals)) if all(v is not None for v in vals) else None
