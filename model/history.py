"""Fast point-in-time history of the fundamental metrics (ROADMAP Phase 2, step 5).

metrics.py answers "what was metric X at date t?" by re-running fq.pit() and the quarterly logic for every (stock, t).
Here each company is processed once per *filing date*: the knowledge set only changes when a filing arrives, so at each
filing date d we record every base metric's value together with the period end it used. Month-ends are then looked up
with searchsorted ("latest filing at or before t"), and the only asof-dependent rule, staleness (period end more than
metrics.MAX_STALE_DAYS before t), is applied at lookup time. Same point-in-time guarantee, no per-month recomputation.

metrics.py stays the reference implementation; history_check.py compares the two.
Market-cap ratios (book/price, ...) need prices and are built later, from the base columns written here
(shares and shares_filed are kept for that).
"""
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd

import cache
import factors
import fq
import metrics

NAT = np.datetime64("NaT")


def _quarters(s):
    """fq._flow_series(s)[0] on plain tuples, about 10x faster. Same rules: per period end the direct ~91-day fact, else
    YTD minus the YTD ending a quarter earlier. history_check.py compares it with the original."""
    s = s[s.days > 0]
    rows = list(zip(s.start, s.end, s.value, s.days))
    ytd = {(start, end): value for start, end, value, _ in rows}
    ends_of, by_end = {}, {}
    for start, end in ytd:
        ends_of.setdefault(start, []).append(end)
    for r in rows:
        by_end.setdefault(r[1], []).append(r)
    out = {}
    for e in sorted(by_end):
        direct = [r for r in by_end[e] if 80 <= r[3] <= 100]
        if direct:
            out[e] = min(direct, key=lambda r: abs(r[3] - 91))[2]
            continue
        for start, end, value, days in by_end[e]:
            if days > 100:
                prev = [p for p in ends_of[start] if 80 <= (end - p).days <= 100]
                if prev:
                    out[e] = value - ytd[start, prev[0]]
                    break
    return pd.Series(out)


def _flow_event(p, metric, memo):
    """One (TTM value, end of newest quarter) per tag in fq.TAGS[metric] order, from the facts p known at a filing date;
    None where the tag is not a current candidate or has no TTM. Mirrors metrics.ttm_flow, which takes the first one
    fresh at asof. memo {tag: (rows used, result)} skips tags that the newest filing did not touch."""
    c = dict(fq._candidates(p, metric))
    out = []
    for t in fq.TAGS[metric]:
        if t not in c:
            out.append(None)
            continue
        rows = tuple(c[t].index)
        if t not in memo or memo[t][0] != rows:
            memo[t] = (rows, fq.ttm(_quarters(c[t])))
        out.append(memo[t][1])
    return out


def _level_event(p, metric):
    """One (latest balance value, its date) per tag in fq.TAGS[metric] order; None where the tag is not a current
    candidate. Mirrors metrics.level_snapshot, which takes the first one fresh at asof."""
    c = {t: fq._balance_series(s) for t, s in fq._candidates(p, metric)}
    return [(float(c[t].iloc[-1]), c[t].index[-1]) if t in c and len(c[t]) else None for t in fq.TAGS[metric]]


def _shares_events(p):
    """One (value, end, filed) candidate per fq.SHARE_TAGS entry, in order; None where the tag has no rows.
    Mirrors metrics.shares_snapshot, which takes the first candidate that is fresh at asof."""
    out = []
    for tag in fq.SHARE_TAGS:
        s = p[(p.tag == tag) & (p.value > 0)]
        if tag == "WeightedAverageNumberOfSharesOutstandingBasic" and s.days.between(80, 100).any():
            s = s[s.days.between(80, 100)]
        if len(s):
            r = s.sort_values(["end", "filed"]).iloc[-1]
            out.append((float(r.value), r.end, r.filed))
        else:
            out.append(None)
    return out


def _events(f):
    """Per-company event table: one entry per filing date, each metric as a (value, end...) tuple or None. fq.pit, the
    slow part, runs once per filing date and every metric reads its result. Debt staleness (debt_snapshot's only
    asof-dependent rule) is applied at lookup."""
    f = f.reset_index(drop=True)  # _flow_event's memo needs unique row labels
    dates = [pd.Timestamp(x) for x in sorted(f[f.form.isin(cache.PIT_FORMS)].filed.dropna().unique())]
    ev = {"dates": pd.DatetimeIndex(dates).values, "flow": {}, "level": {}, "shares": [], "debt": []}
    specs = {name: spec for name, spec in metrics.BASE_METRICS.items() if "fq_metric" in spec}
    for name, spec in specs.items():
        ev["flow" if spec["kind"] == "flow" else "level"][name] = []
    memo = {}
    for d in dates:
        p = fq.pit(f, d)
        for name, spec in specs.items():
            if spec["kind"] == "flow":
                ev["flow"][name].append(_flow_event(p, spec["fq_metric"], memo))
            else:
                ev["level"][name].append(_level_event(p, spec["fq_metric"]))
        ev["shares"].append(_shares_events(p))
        ev["debt"].append(factors.quality.debt_parts_known(p))
    return ev


def _arrays(items, k=0):
    """List of tuple-or-None -> (values float array, ends datetime64 array) using tuple positions (0, 1+k)."""
    val = np.array([np.nan if x is None else x[0] for x in items], dtype=float)
    end = np.array([NAT if x is None or x[1 + k] is None else x[1 + k] for x in items], dtype="datetime64[ns]")
    return val, end


def _lookup(dates, T):
    """Index of the latest filing date <= each T (-1 if none)."""
    return np.searchsorted(dates, T, side="right") - 1


def _fresh(T, end):
    return (T - end) <= np.timedelta64(metrics.MAX_STALE_DAYS, "D")  # NaT end -> False


def _take(idx, arr):
    """arr[idx], with the missing marker (NaT / NaN) where idx is -1."""
    return np.where(idx >= 0, arr[np.clip(idx, 0, None)], NAT if arr.dtype.kind == "M" else np.nan)


def base_at(ev, T):
    """Every base metric as of each date in T (datetime64 array). NaN = None in metrics.py."""
    idx = _lookup(ev["dates"], T)
    out = {}
    # flows and balances: first tag (fq.TAGS order) whose value is fresh at T
    for kind in ("flow", "level"):
        for name, events in ev[kind].items():
            res = np.full(len(T), np.nan)
            for j in reversed(range(len(events[0]) if events else 0)):  # reversed so the earliest tag's overwrite wins
                val, end = _arrays([e[j] for e in events])
                v, e = _take(idx, val), _take(idx, end)
                res = np.where(_fresh(T, e), v, res)
            out[name] = res

    # shares: first candidate (in SHARE_TAGS order) that is fresh; also report its filing date for the split adjustment
    cols = [[s[j] if s else None for s in ev["shares"]] for j in range(len(fq.SHARE_TAGS))]
    sh = np.full(len(T), np.nan)
    sh_filed = np.full(len(T), NAT, dtype="datetime64[ns]")
    for items in reversed(cols):  # reversed so the earliest tag's overwrite wins
        (val, end), (_, filed) = _arrays(items, 0), _arrays(items, 1)
        v, e, fl = _take(idx, val), _take(idx, end), _take(idx, filed)
        ok = _fresh(T, e)
        sh, sh_filed = np.where(ok, v, sh), np.where(ok, fl, sh_filed)
    out["shares"], out["shares_filed"] = sh, sh_filed

    # debt: Assets or the newest debt fact stale, or no debt fact -> NaN (factors.quality.debt_snapshot)
    dv, ae = _arrays(ev["debt"], 0)  # tuple is (value, assets_end, debt_end)
    _, de = _arrays(ev["debt"], 1)
    v, a_end, d_end = _take(idx, dv), _take(idx, ae), _take(idx, de)
    out["debt"] = np.where(_fresh(T, a_end) & _fresh(T, d_end), v, np.nan)
    return out


def ratio_of(base, name):
    """metrics.RATIOS[name] without market cap. NaN if a side is missing or the denominator isn't positive."""
    num, den = metrics.RATIOS[name]
    n, d = base[num], base[den]
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(np.isfinite(n) & np.isfinite(d) & (d > 0), n / d, np.nan)


def stability_at(ev, T, name, years, min_obs=3):
    """Std (ddof=1) of ratio `name` evaluated at T, T-1y, ..., T-(years-1)y, each point-in-time
    (metrics.rolling_stability)."""
    cols = []
    for k in range(years):
        Tk = (pd.DatetimeIndex(T) - pd.DateOffset(years=k)).values
        cols.append(ratio_of(base_at(ev, Tk), name))
    m = np.column_stack(cols)
    ok = np.isfinite(m)
    n = ok.sum(axis=1)
    z = np.where(ok, m, 0.0)
    with np.errstate(invalid="ignore", divide="ignore"):
        mean = z.sum(axis=1) / n
        sd = np.sqrt((np.where(ok, m - mean[:, None], 0.0) ** 2).sum(axis=1) / (n - 1))
    return np.where(n >= min_obs, sd, np.nan)


def average_at(ev, T, name, years):
    """Mean of ratio `name` at T, T-1y, ..., T-(years-1)y, each point-in-time; NaN unless all years have a value
    (metrics.rolling_average)."""
    cols = []
    for k in range(years):
        Tk = (pd.DatetimeIndex(T) - pd.DateOffset(years=k)).values
        cols.append(ratio_of(base_at(ev, Tk), name))
    return np.column_stack(cols).mean(axis=1)  # any NaN year -> NaN


def company_history(f, month_ends):
    """Fundamentals known at each month-end for one company's cached facts. Index = month_ends."""
    T = pd.DatetimeIndex(month_ends).values
    ev = _events(f) if not f.empty else None
    if ev is None or len(ev["dates"]) == 0:
        return pd.DataFrame(index=pd.DatetimeIndex(month_ends))
    base = base_at(ev, T)
    out = pd.DataFrame(base, index=pd.DatetimeIndex(month_ends))
    for name in metrics.RATIOS:
        num, den = metrics.RATIOS[name]
        if "market_cap" not in (num, den):
            out[name] = ratio_of(base, name)
    for col, (name, years) in metrics.STABILITY.items():
        out[col] = stability_at(ev, T, name, years)
    for col, (name, years) in metrics.AVERAGES.items():
        out[col] = average_at(ev, T, name, years)
    return out


_engine = None


def _one(args):
    global _engine
    cik, month_ends = args
    _engine = _engine or cache.get_engine()
    h = company_history(cache._read_facts(_engine, cik), month_ends)
    h.insert(0, "cik", cik)
    h.index.name = "date"
    return h.dropna(how="all", subset=[c for c in h.columns if c != "cik"]).reset_index()


def build_history(ciks, month_ends, workers=8):
    """Fundamentals history for many companies (one process per company at a time). Long format: cik, date, columns."""
    jobs = [(int(c), list(month_ends)) for c in ciks]
    with ProcessPoolExecutor(workers) as ex:
        parts = []
        for i, h in enumerate(ex.map(_one, jobs, chunksize=8), 1):
            parts.append(h)
            if i % 250 == 0:
                print(f"  history: {i}/{len(jobs)}")
    return pd.concat(parts, ignore_index=True)
