"""Latest share count per company vs yfinance sharesOutstanding (ROADMAP Phase 5 operations).

EDGAR share counts can be tagged with the wrong scale for years (RPAY: 88.6B instead of 88.6M from 2023 on), and
nothing inside the filings settles it when the error persists. yfinance's count is an outside source independent of
XBRL tagging. Run after every panel_history rebuild; it exits non-zero when a company is off by ~10^3 or more.

Usage: .venv/bin/python sharecheck.py [panel_history.parquet]   (exit 0 ok, 1 flagged, 2 too few checked)

Gaps of 2-10x are expected and not flagged: multi-class companies (yfinance counts one class: UA, CENT), mutual holding
companies (CLBK), and tickers now used by another company (the panel's latest row is years old).
"""
import sys
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from multiprocessing import get_context

import numpy as np
import pandas as pd
import yfinance as yf
from yfinance.exceptions import YFRateLimitError

import cache
import panel_history
import prices

FLAG = 2.0      # decades: a 10^3 scale error lands ~3 away; real share-count differences stay within ~1
MIN_CHECKED = 0.95  # below this share of companies checked, the run proves nothing and exits 2
WORKERS = 2     # Yahoo rate-limits ~2,500 info calls on 8 threads within minutes


def _yf_shares(ticker, tries=5):
    """sharesOutstanding, waiting out rate limits (30 s, 60 s, ...); None if Yahoo has no count for the ticker."""
    for i in range(tries):
        try:
            return yf.Ticker(ticker).info.get("sharesOutstanding")
        except YFRateLimitError:
            time.sleep(30 * (i + 1))
        except Exception:
            return None
    return None


def check(df, sp, workers=WORKERS):
    """One row per company: its latest panel share count on today's split basis vs yfinance. Returns the table with
    `decades` = log10(panel / yfinance) and `flag` where |decades| > FLAG."""
    df = df[df.groupby("cik").date.transform("max") == df.date.max()]  # companies that left: their ticker may be reused
    last = df.dropna(subset=["shares"]).sort_values("date").groupby("cik").tail(1).copy()
    last["shares_today"] = last.shares * panel_history.split_factor(last.shares_filed, last.cik.to_numpy(), sp)
    with ThreadPoolExecutor(workers) as ex:
        last["yf_shares"] = pd.Series(list(ex.map(_yf_shares, last.ticker)), index=last.index, dtype=float)
    missing = last.index[last.yf_shares.isna()]
    if len(missing):  # Yahoo sometimes drops our session halfway ("Invalid Crumb"). A new process starts a new session
        with ProcessPoolExecutor(workers, mp_context=get_context("spawn")) as ex:
            last.loc[missing, "yf_shares"] = np.array(list(ex.map(_yf_shares, last.ticker[missing])), dtype=float)
        print(f"  asked Yahoo again for {len(missing)} companies, {last.yf_shares[missing].notna().sum()} answered")
    last["decades"] = np.log10(last.shares_today / last.yf_shares.astype(float))
    last["flag"] = last.decades.abs() > FLAG
    return last[["cik", "ticker", "date", "shares_today", "yf_shares", "decades", "flag"]].reset_index(drop=True)


if __name__ == "__main__":
    df = panel_history.load(sys.argv[1] if len(sys.argv) > 1 else panel_history.PATH)
    _, sp = prices.read_prices(cache.get_engine())
    t = check(df, sp)
    pd.set_option("display.width", 200)
    checked = t.yf_shares.notna().mean()
    print(f"compared {t.yf_shares.notna().sum()} of {len(t)} companies; flagged (> 10^{FLAG:g} apart): {int(t.flag.sum())}")
    print(t[t.decades.abs() > 0.5].sort_values("decades").to_string(index=False))
    if checked < MIN_CHECKED:
        print(f"only {checked:.0%} checked (Yahoo rate limits?): no verdict")
        sys.exit(2)
    sys.exit(1 if t.flag.any() else 0)
