"""Monthly prices and splits from yfinance, stored by CIK (ROADMAP Phase 2, step 4).

Only month-end rows are kept, never daily bars: ~500k rows instead of ~10M. Per (cik, month-end):
  close      last trading day's Close, split-adjusted to today (yfinance auto_adjust=False)
  adj_close  split- AND dividend-adjusted, so adj_close[t+1] / adj_close[t] - 1 is the total return
  volume     average daily share volume in the month
  vol_12m    total volatility of the trailing 252 daily returns, annualized (factors.risk.daily_vols)
  ivol_12m   idiosyncratic volatility: residual std of the daily regression on the IWV ETF, annualized
and a small `splits` table so market cap can undo the split adjustment (panel.market_cap).
Daily bars are downloaded, used for anything that needs daily data (the volatilities), then discarded: no daily row is
ever stored (STORAGE.md). Changing a daily-based definition means re-running refresh_prices.

SURVIVORSHIP BIAS: yfinance serves prices for currently listed tickers only (the universe is today's IWV holdings),
so delisted/bankrupt names are absent and backtest returns are overstated. A month with no row for a stock that
had one before is *not* a delisting return of -100%; it is simply missing. Swap in a vendor with delisted coverage
before trusting backtest levels. Also, a reused ticker returns the *current* holder's prices.
"""
import time

import pandas as pd
import yfinance as yf
from sqlalchemy import text

import cache
from factors import risk

START = "2008-12-01"  # one month before the first backtest month-end
_today = pd.Timestamp.today().normalize()
LAST_COMPLETE = _today if _today.is_month_end else _today - pd.offsets.MonthEnd(1)

MIN_KEEP = 0.95  # refresh_prices refuses to replace the tables if it covers fewer companies than this share of the stored ones


def _monthly(raw, ticker, mkt):
    """One ticker's month-end frame from a yfinance download. mkt = daily returns of risk.MARKET."""
    close = raw["Close"][ticker].dropna()
    if close.empty:
        return None
    vol, ivol = risk.daily_vols(raw["Adj Close"][ticker], mkt)
    df = pd.DataFrame({"close": close, "adj_close": raw["Adj Close"][ticker].reindex(close.index),
                       "volume": raw["Volume"][ticker].reindex(close.index),
                       "vol_12m": vol.reindex(close.index), "ivol_12m": ivol.reindex(close.index)})
    m = df.groupby(df.index.to_period("M")).agg(close=("close", "last"), adj_close=("adj_close", "last"),
                                                volume=("volume", "mean"), vol_12m=("vol_12m", "last"),
                                                ivol_12m=("ivol_12m", "last"))
    m.index = m.index.to_timestamp(how="end").normalize()  # calendar month-end label
    return m[m.index <= LAST_COMPLETE]  # the current month is still trading: its "month-end" row would be a partial month


def fetch_monthly(tickers, start=START, chunk=100, rounds=4, pause=10):
    """-> (prices {ticker: month-end frame}, splits {ticker: Series of split ratios by date}).
    Chunked, retrying only tickers that came back empty (one big call gets rate-limited)."""
    prices, splits, todo = {}, {}, list(tickers)
    end = pd.Timestamp.today() + pd.Timedelta(days=1)
    m = yf.download(risk.MARKET, start=start, end=end, auto_adjust=False, progress=False)["Adj Close"].squeeze().dropna()
    if m.empty:
        raise RuntimeError(f"no {risk.MARKET} prices: ivol_12m needs the market series")
    mkt = risk.daily_returns(m)
    for r in range(rounds):
        failed = []
        for i in range(0, len(todo), chunk):
            part = todo[i:i + chunk]
            raw = yf.download(part, start=start, end=end, auto_adjust=False, actions=True, progress=False, threads=True)
            for t in part:
                try:
                    mo = _monthly(raw, t, mkt) if len(raw) else None
                except KeyError:
                    mo = None
                if mo is None:
                    failed.append(t)
                    continue
                prices[t] = mo
                s = raw["Stock Splits"][t]
                splits[t] = s[s > 0]
            time.sleep(1)
        print(f"  prices round {r + 1}: {len(todo) - len(failed)}/{len(todo)} ok")
        todo = failed
        if not todo:
            break
        time.sleep(pause)
    return prices, splits


def same_company(new, old, min_months=6, tol=0.02):
    """Do two month-end histories (columns date, adj_close) describe the same stock? Compares monthly returns on the
    months both have, which split and dividend re-adjustments leave (almost) unchanged. A ticker taken over by another
    company fails, and so does a download that lost most of the old months."""
    m = old[["date", "adj_close"]].merge(new[["date", "adj_close"]], on="date", suffixes=("_old", "_new")).sort_values("date")
    if len(m) < min(min_months, len(old)) or len(m) < 0.9 * len(old):
        return False
    gap = (m.adj_close_old.pct_change() - m.adj_close_new.pct_change()).abs().dropna()
    return gap.empty or gap.median() < tol


def keep_stored(pm, sp, old_pm, old_sp, current):
    """Merge a fresh download with the stored tables so no company loses its history. A company keeps its stored rows
    and splits, untouched, when it was not downloaded, or when it has left the index and the download does not look like
    the same stock. Never mixes the two within one company: each set is adjusted to its own date.
    Returns (prices, splits, CIKs kept from the stored tables)."""
    fresh = set(pm.cik)
    stored = {c: g for c, g in old_pm.groupby("cik")}
    kept = {c for c in stored if c not in fresh}
    for c, g in pm[~pm.cik.isin(current)].groupby("cik"):
        if c in stored and not same_company(g, stored[c]):
            kept.add(c)
    pm = pd.concat([pm[~pm.cik.isin(kept)], old_pm[old_pm.cik.isin(kept)]], ignore_index=True)
    sp = pd.concat([sp[~sp.cik.isin(kept)], old_sp[old_sp.cik.isin(kept)]], ignore_index=True)
    return pm, sp, kept


def refresh_prices(engine, info, **kw):
    """Refresh the prices_monthly and splits tables. `info` = universe frame with ticker and cik columns, and `current`
    if it also holds companies that left the index (universe.to_refresh). Companies already stored but not downloaded
    keep their stored rows."""
    prices, splits = fetch_monthly(info.ticker.tolist(), **kw)
    cik = dict(zip(info.ticker, info.cik.astype(int)))
    pm = pd.concat([m.assign(cik=cik[t]) for t, m in prices.items()]).rename_axis("date").reset_index()
    pm["date"] = pm["date"].dt.strftime("%Y-%m-%d")  # short text dates keep the table small
    sp = pd.concat([s.rename("ratio").to_frame().assign(cik=cik[t]) for t, s in splits.items() if len(s)]
                   ).rename_axis("date").reset_index()
    sp["date"] = pd.to_datetime(sp["date"]).dt.tz_localize(None).dt.strftime("%Y-%m-%d")

    current = set(info.cik[info.current] if "current" in info else info.cik)
    with engine.connect() as conn:
        has_tables = engine.dialect.has_table(conn, "prices_monthly") and engine.dialect.has_table(conn, "splits")
    if has_tables:
        old_pm, old_sp = pd.read_sql("select * from prices_monthly", engine), pd.read_sql("select * from splits", engine)
        # a half-empty Yahoo run must not replace last month's good tables (STORAGE.md). Only current members count:
        # companies that left are not expected to download
        expected = current & set(old_pm.cik)
        got = expected & set(pm.cik)
        if len(got) < MIN_KEEP * len(expected):
            raise RuntimeError(f"prices for {len(got)} of {len(expected)} stored members: not replacing the tables")
        pm, sp, kept = keep_stored(pm, sp, old_pm, old_sp, current)
        print(f"  prices: {len(kept)} companies kept from the stored tables ({len(kept & current)} are current members)")
    with cache._write_lock, engine.begin() as conn:
        pm.to_sql("prices_monthly", conn, if_exists="replace", index=False)
        sp.to_sql("splits", conn, if_exists="replace", index=False)
        conn.execute(text("create index ix_prices_monthly_cik on prices_monthly(cik, date)"))
    print(f"  prices: {len(pm)} month-end rows for {pm.cik.nunique()} companies, {len(sp)} splits; "
          f"{len(current - set(pm.cik))} current members have no price history")
    return pm, sp


def read_prices(engine):
    pm = pd.read_sql("select * from prices_monthly", engine, parse_dates=["date"])
    sp = pd.read_sql("select * from splits", engine, parse_dates=["date"])
    return pm, sp
