"""Sanity check: ROA from the fq/metrics pipeline (EDGAR facts) vs ROA from yfinance quarterly statements.

Both sides use the same definition as metrics.RATIOS["roa"]: TTM net income (sum of the last 4 quarters)
divided by the latest total assets. Yahoo's own info["returnOnAssets"] is shown too, for reference only.

Usage: .venv/bin/python roa_check.py            # panel.SAMPLE_TICKERS
       .venv/bin/python roa_check.py AAPL KO    # specific tickers
"""
import sys

import pandas as pd
import yfinance as yf

import cache
import fq
import metrics
from panel import SAMPLE_TICKERS

# Relative difference at or below this is reported as a match (same as 2.py).
TOLERANCE = 0.05


def edgar_roa(engine, ticker, asof):
    """TTM net income, latest assets, ROA, and the period ends used, all from the cached EDGAR facts."""
    facts = cache.get_facts(engine, ticker)
    q, meta = fq.quarterly_flow(facts, "net_income", asof)
    assets_series, assets_tag = fq.balance(facts, "assets", asof)
    return {
        "net_income": metrics.ttm_flow(facts, "net_income", asof),
        "assets": metrics.level_snapshot(facts, "assets", asof),
        "roa": metrics.get_ratio(facts, "roa", asof),
        "ni_end": q.sort_index().index[-1] if len(q) else None,
        "assets_end": assets_series.index[-1] if len(assets_series) else None,
        "ni_tag": meta[0] if meta else None,
    }


def yf_roa(ticker):
    """Same definition from yfinance quarterly statements (newest column first)."""
    t = yf.Ticker(ticker)
    income = t.quarterly_income_stmt
    balance = t.quarterly_balance_sheet
    out = {"net_income": None, "assets": None, "roa": None, "ni_end": None, "assets_end": None,
           "yahoo_roa": t.info.get("returnOnAssets")}

    if "Net Income" in income.index:
        ni = income.loc["Net Income"].sort_index(ascending=False).iloc[:4]
        out["ni_end"] = ni.index[0]
        if len(ni) == 4 and ni.notna().all():
            out["net_income"] = float(ni.sum())
    if "Total Assets" in balance.index:
        assets = balance.loc["Total Assets"].dropna().sort_index(ascending=False)
        if len(assets):
            out["assets_end"] = assets.index[0]
            out["assets"] = float(assets.iloc[0])
    if out["net_income"] is not None and out["assets"]:
        out["roa"] = out["net_income"] / out["assets"]
    return out


def rel_diff(a, b):
    if a is None or b is None:
        return None
    return abs(a - b) / max(abs(a), abs(b), 1e-12)


def same_quarter(a, b):
    """yfinance labels periods by nearby calendar month-end (AAPL's 2026-06-27 -> 06-30, KO's 2026-07-03 -> 06-30)."""
    return a is not None and b is not None and abs((pd.Timestamp(a) - pd.Timestamp(b)).days) <= 10


def check(engine, ticker, asof):
    e, y = edgar_roa(engine, ticker, asof), yf_roa(ticker)
    d = rel_diff(e["roa"], y["roa"])
    if e["roa"] is None or y["roa"] is None:
        status = "MISSING " + ("EDGAR" if e["roa"] is None else "yfinance")
    elif not same_quarter(e["ni_end"], y["ni_end"]):
        status = "PERIOD MISMATCH"
    else:
        status = "MATCH" if d <= TOLERANCE else "DIFFERS"
    return {
        "ticker": ticker,
        "edgar_roa": e["roa"], "yf_roa": y["roa"], "rel_diff": d, "status": status,
        "yahoo_roa": y["yahoo_roa"],
        "ni_diff": rel_diff(e["net_income"], y["net_income"]),
        "assets_diff": rel_diff(e["assets"], y["assets"]),
        "edgar_q_end": e["ni_end"], "yf_q_end": y["ni_end"],
        "ni_tag": e["ni_tag"],
    }


def _ttm(df, row):
    """Sum of the 4 newest quarterly columns of a yfinance statement row; None unless 4 values exist."""
    if row not in df.index:
        return None
    s = df.loc[row].dropna().sort_index(ascending=False).iloc[:4]
    return float(s.sum()) if len(s) == 4 else None


def _latest(df, rows):
    """(value, column date) of the newest balance-sheet column where any of `rows` is reported; rows are summed."""
    rows = [r for r in rows if r in df.index]
    if not rows:
        return None, None
    s = df.loc[rows].T.dropna(how="all").sort_index(ascending=False)
    return (float(s.iloc[0].sum()), s.index[0]) if len(s) else (None, None)


def yf_values(ticker):
    """yfinance counterparts of the metrics.BASE_METRICS inputs. Debt = current + long-term debt WITHOUT leases,
    matching the lease decision in ROADMAP.md (yfinance's 'Total Debt' includes leases, so it is not used)."""
    t = yf.Ticker(ticker)
    bs = t.quarterly_balance_sheet
    assets, assets_end = _latest(bs, ["Total Assets"])
    equity, _ = _latest(bs, ["Stockholders Equity"])
    debt, _ = _latest(bs, ["Current Debt", "Long Term Debt"])
    return {"cfo": _ttm(t.quarterly_cashflow, "Operating Cash Flow"), "assets": assets, "equity": equity,
            "debt": debt if debt is not None else (0.0 if assets else None), "assets_end": assets_end}


# check name -> (numerator, denominator) on the BASE_METRICS names used by both sides
MULTI_CHECKS = {"cfa": ("cfo", "assets"), "debt_to_assets": ("debt", "assets"), "equity_to_assets": ("equity", "assets")}


def check_multi(engine, ticker, asof, sector=None):
    """cfa, debt_to_assets and equity (book_to_price's numerator, shown as equity/assets so market cap drops out).
    One output row per metric: EDGAR vs yfinance ratio, relative difference and status."""
    facts = cache.get_facts(engine, ticker)
    e = {n: metrics.get_base(facts, n, asof) for n in ("cfo", "assets", "equity", "debt")}
    y = yf_values(ticker)
    assets_series, _ = fq.balance(facts, "assets", asof)
    e_end = assets_series.index[-1] if len(assets_series) else None
    rows = []
    for name, (num, den) in MULTI_CHECKS.items():
        ratio = lambda v: v[num] / v[den] if v[num] is not None and v[den] else None
        er, yr = ratio(e), ratio(y)
        d = rel_diff(er, yr)
        if sector == "Financials" and name in ("cfa", "debt_to_assets"):
            status = "N/A (financials)"
        elif er is None or yr is None:
            status = "MISSING " + ("EDGAR" if er is None else "yfinance")
        elif not same_quarter(e_end, y["assets_end"]):
            status = "PERIOD MISMATCH"
        else:
            # near-zero ratios (tiny debt) differ hugely in relative terms; compare in absolute points as well
            status = "MATCH" if d <= TOLERANCE or abs(er - yr) < 0.005 else "DIFFERS"
        rows.append({"ticker": ticker, "sector": sector, "metric": name, "edgar": er, "yf": yr, "rel_diff": d, "status": status})
    return rows


def run_random(n, seed):
    import universe
    engine = cache.get_engine()
    info = universe.get_universe(engine, with_info=True)
    sample = info.sample(n, random_state=seed)
    asof = pd.Timestamp.today().normalize()
    rows = []
    for t, sec in zip(sample.ticker, sample.sector):
        try:
            rows += check_multi(engine, t, asof, sec)
        except Exception as ex:
            rows.append({"ticker": t, "sector": sec, "metric": "ALL", "status": f"ERROR {type(ex).__name__}: {ex}"[:80]})
    df = pd.DataFrame(rows)
    pd.set_option("display.width", 200, "display.max_rows", 500)
    pct = lambda v: "" if pd.isna(v) else f"{v:.2%}"
    print(df.to_string(index=False, formatters={"edgar": pct, "yf": pct, "rel_diff": pct}))
    print("\n" + df.groupby("metric").status.value_counts().unstack(fill_value=0).to_string())


if __name__ == "__main__":
    if sys.argv[1:2] == ["--random"]:  # .venv/bin/python roa_check.py --random 20 [seed]
        run_random(int(sys.argv[2]), int(sys.argv[3]) if len(sys.argv) > 3 else 0)
        sys.exit()
    tickers = sys.argv[1:] or SAMPLE_TICKERS
    asof = pd.Timestamp.today().normalize()  # latest data on both sides
    engine = cache.get_engine()

    rows = []
    for t in tickers:
        try:
            rows.append(check(engine, t, asof))
        except Exception as ex:
            rows.append({"ticker": t, "status": f"ERROR {type(ex).__name__}: {ex}"[:80]})
    df = pd.DataFrame(rows).set_index("ticker")

    pd.set_option("display.width", 200, "display.max_columns", 20)
    pct = lambda v: "" if pd.isna(v) else f"{v:.2%}"
    day = lambda v: "" if pd.isna(v) else pd.Timestamp(v).strftime("%Y-%m-%d")
    print(df.to_string(formatters={
        "edgar_roa": pct, "yf_roa": pct, "rel_diff": pct, "yahoo_roa": pct, "ni_diff": pct, "assets_diff": pct,
        "edgar_q_end": day, "yf_q_end": day}))
    print(f"\n{(df.status == 'MATCH').sum()}/{len(df)} match within {TOLERANCE:.0%}")
    print(
        "\nNotes:"
        "\n- ni_diff / assets_diff show which side of the ratio causes a DIFFERS."
        "\n- PERIOD MISMATCH: one source has a newer quarter than the other (e.g. a 10-Q the facts feed hasn't caught up on)."
        "\n- yfinance 'Net Income' excludes minority interest; ni_tag=ProfitLoss on the EDGAR side includes it."
        "\n- yahoo_roa is Yahoo's own figure with an undisclosed definition; expect it to differ."
    )
