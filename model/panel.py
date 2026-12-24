"""Monthly panel: one row per stock for one rebalance date, raw metrics as columns.

The `panel` table in SQLite is a single snapshot: refresh_panel() wipes and rebuilds it each month.
For a backtest, loop build_panel() over past month-ends and keep the results in memory instead.
"""
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd
import yfinance as yf

import cache
import metrics
import universe

# Small fixed list for iterating on metrics.py without hitting EDGAR for ~2600 tickers
SAMPLE_TICKERS = ["AAPL", "MSFT", "NVDA", "GOOGL", "BRK-B", "JPM", "XOM", "JNJ", "PFE", "WMT",
                  "KO", "CAT", "DUK", "AMT", "TSLA"]


def month_end(asof=None):
    """The last calendar month-end on or before asof (default today)."""
    d = pd.Timestamp(asof or pd.Timestamp.today()).normalize()
    return d if d.is_month_end else d - pd.offsets.MonthEnd(1)


def fetch_prices(tickers, asof, chunk=200, rounds=4, pause=10):
    """Chunked yfinance downloads (one 2,500-ticker call gets rate-limited), retrying only tickers that came back
    empty, up to `rounds` passes. Returns (close at asof, split ratios by date).
    yfinance's Close is split-adjusted to today, which market_cap() undoes using the split history."""
    asof = pd.Timestamp(asof)
    start, end = asof - pd.Timedelta(days=550), pd.Timestamp.today() + pd.Timedelta(days=1)
    closes, splits, todo = [], [], list(tickers)
    for r in range(rounds):
        failed = []
        for i in range(0, len(todo), chunk):
            part = todo[i:i + chunk]
            raw = yf.download(part, start=start, end=end, auto_adjust=False, actions=True, progress=False, threads=True)
            ok = raw["Close"].dropna(axis=1, how="all").columns if len(raw) else []
            closes.append(raw["Close"][list(ok)]) if len(ok) else None
            splits.append(raw["Stock Splits"].reindex(columns=list(ok)).fillna(0)) if len(ok) else None
            failed += [t for t in part if t not in set(ok)]
            time.sleep(1)
        print(f"  prices round {r + 1}: {len(todo) - len(failed)}/{len(todo)} ok")
        todo = failed
        if not todo:
            break
        time.sleep(pause)
    if not closes:
        return pd.Series(dtype=float), pd.DataFrame()
    close = pd.concat(closes, axis=1).loc[:asof].tail(10)  # no price within ~2 weeks of asof -> NaN (delisted / halted)
    px = close.ffill().iloc[-1] if len(close) else pd.Series(dtype=float)
    return px, pd.concat(splits, axis=1)


def market_cap(shares, shares_end, px, split_hist):
    """shares (as reported in the filing dated shares_end) x split-adjusted close x every split since that filing
    = shares x price, both on the share basis at the filing. (metrics.shares_snapshot returns the filing date.)"""
    if shares is None or px is None or not np.isfinite(px):
        return None
    factor = 1.0
    if split_hist is not None:
        s = split_hist[(split_hist.index > shares_end) & (split_hist > 0)]
        factor = float(s.prod()) if len(s) else 1.0
    return shares * px * factor


def _safe(fn, *args, **kwargs):
    try:
        v = fn(*args, **kwargs)
        return None if v is None or not np.isfinite(v) else float(v)
    except Exception:
        return None


def build_row(engine, ticker, asof, px=None, split_hist=None):
    """One ticker's raw metrics for one date. Never raises: failures become None / an error string."""
    row = {"date": asof, "ticker": ticker, "error": None}
    try:
        facts = cache.get_facts(engine, ticker)
    except Exception as e:
        row["error"] = f"{type(e).__name__}: {e}"[:300]
        return row

    for name in metrics.BASE_METRICS:
        row[name] = _safe(metrics.get_base, facts, name, asof)
    try:
        shares, shares_end = metrics.shares_snapshot(facts, asof)
    except Exception:
        shares, shares_end = None, None
    row["price"] = px
    row["market_cap"] = _safe(market_cap, shares, shares_end, px, split_hist)
    for name in metrics.RATIOS:
        row[name] = _safe(metrics.get_ratio, facts, name, asof, market_cap=row["market_cap"])
    for col, (name, years) in metrics.STABILITY.items():
        row[col] = _safe(metrics.rolling_stability, facts, name, asof, years=years)
    for col, (name, years) in metrics.AVERAGES.items():
        row[col] = _safe(metrics.rolling_average, facts, name, asof, years=years)
    return row


def build_panel(engine, tickers, asof, max_workers=8):
    """Raw panel for one date. No EDGAR calls if the facts cache is fresh; one yfinance batch for prices."""
    asof = month_end(asof)
    px, splits = fetch_prices(list(tickers), asof)

    def one(t):
        p = px.get(t)
        return build_row(engine, t, asof, None if p is None or pd.isna(p) else float(p),
                         splits[t] if t in splits.columns else None)

    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        rows = list(ex.map(one, tickers))
    return pd.DataFrame(rows)


def refresh_panel(engine, asof=None, max_workers=8):
    """Monthly entry point: refresh stale facts for the universe, rebuild the panel, replace the `panel` table."""
    asof = month_end(asof)
    # Latest snapshot, not "at/before asof": the newest holdings file is normally dated after the last month-end.
    info = universe.get_universe(engine, with_info=True)
    status = cache.refresh_many(engine, info.ticker.tolist(), max_workers=max_workers)
    print(f"  facts: {status.ok.sum()}/{len(status)} ok")
    panel = build_panel(engine, info.ticker.tolist(), asof, max_workers=max_workers)
    panel = info[["ticker", "cik", "sector"]].merge(panel, on="ticker", how="right")
    panel = mask_financials(panel)
    with cache._write_lock, engine.begin() as conn:
        panel.to_sql("panel", conn, if_exists="replace", index=False)
    return panel


# Not meaningful for banks/insurers (deposits and insurance float are not "debt"; operating cash flow is noisy).
# Other factors (value, size, momentum) keep financials.
FINANCIALS_SECTOR = "Financials"
NA_FOR_FINANCIALS = ["cfa", "cfa_3y", "debt_to_assets"]


def mask_financials(panel):
    """Set the quality columns that don't apply to financials to NaN."""
    panel = panel.copy()
    panel.loc[panel.sector == FINANCIALS_SECTOR, NA_FOR_FINANCIALS] = np.nan
    return panel


def coverage(panel, cols=("roa", "cfa", "assets", "market_cap"), worst=20, target=90.0):
    """Non-null % per metric column overall and by sector, plus the first `worst` tickers missing each of `cols`.
    The target is checked on non-financials for the columns masked by mask_financials."""
    num = panel.select_dtypes("number").drop(columns=["cik"], errors="ignore")
    overall = (num.notna().mean() * 100).round(1).rename("overall")
    by_sector = num.notna().groupby(panel.sector).mean().T.mul(100).round(1)
    print(pd.concat([overall, by_sector], axis=1).to_string())

    nonfin = panel[panel.sector != FINANCIALS_SECTOR]
    for c in cols:
        pct = 100 * (nonfin if c in NA_FOR_FINANCIALS else panel)[c].notna().mean()
        print(f"\n{c}: {pct:.1f}% non-null {'(non-financials) ' if c in NA_FOR_FINANCIALS else ''}-> {'OK' if pct >= target else 'BELOW TARGET'}")
        missing = (nonfin if c in NA_FOR_FINANCIALS else panel)[lambda d: d[c].isna()]
        missing = missing.sort_values("market_cap", ascending=False, na_position="last") if "market_cap" in missing else missing
        print(missing[["ticker", "sector", "error"]].head(worst).to_string(index=False))


def summarize(panel):
    """Validation view for one date: non-null share and ranges per metric column."""
    num = panel.select_dtypes("number").drop(columns=["cik"], errors="ignore")
    out = num.describe(percentiles=[0.01, 0.5, 0.99]).T
    out.insert(0, "non_null_pct", (num.notna().mean() * 100).round(1))
    print(f"date={panel.date.iloc[0].date()}  rows={len(panel)}  errors={panel.error.notna().sum()}")
    return out


if __name__ == "__main__":
    pd.set_option("display.width", 200, "display.max_columns", 30)
    eng = cache.get_engine()
    p = build_panel(eng, SAMPLE_TICKERS, asof=None)
    print(p.drop(columns=["date", "error"]).set_index("ticker").round(4))
    print(summarize(p).round(4))
