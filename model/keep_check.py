"""Checks that companies leaving the index keep their history (made-up companies, no network, temporary database).

Usage: .venv/bin/python keep_check.py     (non-zero exit if anything is off)
"""
import os
import sys
import tempfile

import numpy as np
import pandas as pd

import cache
import panel_history
import prices
import universe

failed = []


def check(name, ok):
    print(f"{'ok  ' if ok else 'FAIL'} {name}")
    if not ok:
        failed.append(name)


def history(seed, end, months=40, scale=1.0):
    d = pd.date_range(end=end, periods=months, freq="ME")
    p = scale * 50 * np.cumprod(1 + np.random.default_rng(seed).normal(0.01, 0.08, months))
    return pd.DataFrame({"close": p, "adj_close": p, "volume": 1.0, "vol_12m": 0.3, "ivol_12m": 0.2}, index=d)


def snapshot(engine, date, rows):
    df = pd.DataFrame(rows, columns=["ticker", "cik"]).assign(name="x", sector="Industrials", industry=None, weight=1.0,
                                                              snapshot_date=pd.Timestamp(date))
    with engine.begin() as conn:
        df.to_sql("universe_membership", conn, if_exists="append", index=False)


def refresh(engine, downloads, splits=None):
    """refresh_prices with Yahoo replaced by a dict {ticker: history}."""
    empty = pd.Series(dtype=float, index=pd.DatetimeIndex([]))
    prices.fetch_monthly = lambda tickers, **kw: ({t: downloads[t] for t in tickers if t in downloads},
                                                  {t: (splits or {}).get(t, empty) for t in tickers if t in downloads})
    prices.refresh_prices(engine, universe.to_refresh(universe.get_members(engine)))
    return prices.read_prices(engine)


with tempfile.TemporaryDirectory() as tmp:
    engine = cache.get_engine(os.path.join(tmp, "t.db"))
    # month 1: 40 filler companies and four that will leave. Every one of them downloads
    filler = [(f"F{i}", 100 + i) for i in range(40)]
    leavers = [("DEAD", 1), ("REUSE", 2), ("SMALL", 3), ("TAKEN", 4)]
    snapshot(engine, "2026-01-05", filler + leavers)
    seeds = {t: c for t, c in filler + leavers}
    split = pd.Series([2.0], index=pd.to_datetime(["2025-06-10"]))
    first, sp = refresh(engine, {t: history(s, "2026-01-31") for t, s in seeds.items()}, {**{"DEAD": split}, "F0": split})

    # month 2: all four left. DEAD has no Yahoo data; REUSE now returns another company's prices; SMALL still trades and
    # was re-adjusted for a split; TAKEN's ticker belongs to a new member. F1 fails to download
    snapshot(engine, "2026-02-05", filler + [("TAKEN", 5)])
    down = {t: history(s, "2026-02-28", 41) for t, s in seeds.items() if t not in ("DEAD", "F1", "TAKEN")}
    down["REUSE"] = history(999, "2026-02-28", 41)
    small = history(3, "2026-01-31")
    small.loc[pd.Timestamp("2026-02-28")] = small.iloc[-1] * 0.7
    down["SMALL"] = small.assign(close=small.close / 2, adj_close=small.adj_close / 2)
    down["TAKEN"] = history(555, "2026-02-28", 41)
    members = universe.get_members(engine)
    second, sp2 = refresh(engine, down, {"F0": split})

    old, new = dict(list(first.groupby("cik"))), dict(list(second.groupby("cik")))
    same = lambda c: np.allclose(old[c].adj_close, new[c].adj_close) if len(old[c]) == len(new[c]) else False
    check("5 leavers and joiners are all members, 4 not current", (~members.current).sum() == 4 and 5 in set(members.cik))
    check("no Yahoo data: stored prices kept", same(1))
    check("  and its splits", (sp2.cik == 1).sum() == 1)
    check("ticker reused by another company: stored prices kept", same(2))
    check("left but still trading: updated, one more month", len(new[3]) == len(old[3]) + 1)
    check("ticker now a member's: old company keeps its own prices", same(4))
    check("  and the new member gets the download", np.allclose(new[5].adj_close, down["TAKEN"].adj_close))
    check("current member that failed to download keeps its rows", same(101))
    check("no duplicate company-months", not second.duplicated(["cik", "date"]).any())

    try:
        refresh(engine, {t: d for t, d in list(down.items())[:20]}, {"F0": split})
        check("half-empty download refused", False)
    except RuntimeError:
        check("half-empty download refused", len(prices.read_prices(engine)[0]) == len(second))

    # a year later the leavers are no longer looked up, and are still stored
    snapshot(engine, "2027-02-05", filler)
    todo = universe.to_refresh(universe.get_members(engine))
    check("old leavers are not looked up again", not set(todo.cik) & {1, 2, 3, 4, 5})
    third, _ = refresh(engine, {t: history(s, "2027-01-31", 52) for t, s in filler}, {"F0": split})
    check("  and keep their history", {1, 2, 3, 4, 5} <= set(third.cik))

    # the whole panel build, with no fundamentals: rows stop at the month-end after the last snapshot, with a return
    panel_history.history.build_history = lambda ciks, dates, workers=8: pd.DataFrame(
        [{"cik": c, "date": d, **{k: np.nan for k in ("net_income", "cfo", "op_income", "gross_profit", "assets", "equity",
                                                      "shares", "debt", "roa", "cfa", "debt_to_assets", "op_roa",
                                                      "gross_prof", "roa_stability", "roa_3y", "cfa_3y")},
          "shares_filed": pd.NaT} for c in ciks for d in dates])
    panel = panel_history.build(engine, first="2024-01-31")
    s, d, f = (panel[panel.cik == c].set_index("date") for c in (3, 1, 100))
    check("SMALL's last row is January 2026", s.index.max() == pd.Timestamp("2026-01-31"))
    check("  with its return into February", np.isclose(s.ret_fwd.iloc[-1], -0.3))
    check("DEAD is in the panel up to January 2026", d.index.max() == pd.Timestamp("2026-01-31") and len(d) > 20)
    check("a current member keeps its newest rows", f.index.max() == pd.Timestamp("2027-01-31"))
    engine.dispose()

print(f"\n{len(failed)} failed")
sys.exit(1 if failed else 0)
