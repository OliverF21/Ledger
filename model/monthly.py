"""Monthly rebuild of panel_history.parquet (ROADMAP Phase 5, step 8). Run by .github/workflows/monthly-data.yml.

Stages, each run as `python monthly.py <stage>`; with no stage, all of them run in turn on one machine:
  universe     new IWV snapshot -> data/universe/<date>.csv
  facts        EDGAR facts -> edgar_cache.db
  history I N  fundamentals history for shard I of N -> work/history-I.parquet
  prices       Yahoo prices and splits -> work/prices.parquet, work/splits.parquet
  merge        join the two, keep companies that left the index, check against the installed panel, install
  model        refresh the academic premiums, then toy_check.py, regression.py (expected_returns.parquet),
               etf_scores.py (etf_scores.parquet), industries.py, model_file.py (data/ledger_model.json), live_record.py (scores/YYYY-MM.parquet), validation.py

edgar_cache.db may start empty (a GitHub runner): facts and prices are all downloaded again. The one thing that cannot be
re-downloaded is the past: old universe snapshots (each one is also written to data/universe/) and prices of delisted
companies (their rows are carried over from the installed panel).
Exits non-zero at the first failed gate, leaving panel_history.parquet as it was. The rejected build stays in
panel_history_candidate.parquet for inspection.
"""
import os
import subprocess
import sys
from pathlib import Path

import pandas as pd
from sqlalchemy import text

import academic
import cache
import history
import panel_history
import prices
import share_classes
import sharecheck
import universe

CANDIDATE = "panel_history_candidate.parquet"
UNIVERSE_DIR = Path("data/universe")
WORK = Path("work")           # what one stage hands to the next
MAX_AGE_DAYS = 20             # under a month, so a machine that keeps its db still refetches every run
MIN_FETCH_OK = 0.98      # companies whose EDGAR fetch did not raise
MIN_WITH_FACTS = 0.95    # companies with at least one fact
MIN_PRICED = 0.95        # universe companies with Yahoo prices (an empty db has no stored table to compare against)
MAX_CHANGED = 0.005      # share of rows shared with the installed panel that may change


def gate(ok, message):
    print(f"{'ok  ' if ok else 'FAIL'}  {message}", flush=True)
    if not ok:
        sys.exit(1)


def compare_panels(old, new, covers):
    """Share of the rows in both panels that changed, per check. A market cap that appears because a cover page now gives
    the share count (share_classes.py) is an improvement, not a warning sign."""
    m = old.merge(new, on=["cik", "date"], suffixes=("_old", "_new"))
    ratio = m.market_cap_new / m.market_cap_old
    changed = {"market_cap moved > 2x": (ratio > 2) | (ratio < 0.5)}
    for col in ["market_cap", "roa", "ret_fwd"]:
        diff = m[f"{col}_old"].isna() != m[f"{col}_new"].isna()
        if col == "market_cap":
            diff &= ~(m.market_cap_old.isna() & m.cik.isin(covers.cik))
        if col == "ret_fwd":
            diff &= m.date < old.date.max()  # the old newest month gains its forward return: expected
        changed[f"{col} newly blank or present"] = diff
    for name, rows in changed.items():
        if rows.any():
            print(f"\n{name}: {int(rows.sum())} rows, for example")
            # no prices or market caps: these logs will be public. new / old is enough to see what happened, NaN = one is blank
            print(m.loc[rows, ["date", "ticker_new"]].assign(cap_new_over_old=ratio[rows].round(2)).head(20).to_string(index=False))
    return {name: rows.mean() for name, rows in changed.items()}


def load_universe():
    """Companies to download: the newest snapshot in data/universe/ plus those that left recently, whose last month
    still needs a return (universe.to_refresh). `current` tells them apart."""
    snaps = pd.concat([pd.read_csv(p, parse_dates=["snapshot_date"], keep_default_na=False, na_values=[""])  # "NA" is a ticker
                       for p in sorted(UNIVERSE_DIR.glob("*.csv"))], ignore_index=True)
    # companies known only from the installed panel: they left before the first stored snapshot
    old = panel_history.load()
    old = old[~old.cik.isin(snaps.cik)].sort_values("date").drop_duplicates("cik", keep="last")
    old = old[["cik", "ticker", "sector", "date"]].rename(columns={"date": "snapshot_date"})
    members = universe.members_of(pd.concat([snaps, old], ignore_index=True))
    info = universe.to_refresh(members)
    print(f"  universe: {info.current.sum()} current companies, {(~info.current).sum()} that left recently")
    return info


def universe_stage():
    snap = universe.refresh_universe(cache.get_engine())
    UNIVERSE_DIR.mkdir(parents=True, exist_ok=True)
    snap.to_csv(UNIVERSE_DIR / f"{snap.snapshot_date.iloc[0].date()}.csv", index=False)


def facts_stage():
    engine = cache.get_engine()
    ciks = load_universe().cik.astype(int).tolist()
    status = cache.refresh_many(engine, ciks, max_age_days=MAX_AGE_DAYS)  # by CIK, so delisted companies work too
    failed = status[~status.ok].ticker.tolist()  # the "ticker" column holds whatever key was passed, here CIKs
    if failed:  # one more pass, for passing SEC or network errors
        again = cache.refresh_many(engine, failed, max_age_days=MAX_AGE_DAYS)
        status = pd.concat([status[status.ok], again])
    print(status[~status.ok].error.str[:80].value_counts().head(10).to_string())
    gate(status.ok.mean() >= MIN_FETCH_OK, f"EDGAR fetch ok for {status.ok.mean():.1%} of companies")
    with_facts = (status.n_rows > 0).mean()
    gate(with_facts >= MIN_WITH_FACTS, f"facts found for {with_facts:.1%} of companies")
    with engine.connect() as conn:  # fold the write-ahead log into the .db file, which is all the next job gets
        conn.execute(text("PRAGMA wal_checkpoint(TRUNCATE)"))


def history_stage(shard, shards):
    ciks = sorted(load_universe().cik.astype(int))[shard::shards]
    f = history.build_history(ciks, panel_history.month_ends(), workers=os.cpu_count())
    WORK.mkdir(exist_ok=True)
    f.to_parquet(WORK / f"history-{shard}.parquet", index=False)


def prices_stage():
    engine = cache.get_engine()
    info = load_universe()
    prices.refresh_prices(engine, info)
    pm, sp = prices.read_prices(engine)
    priced = info.cik[info.current].isin(pm.cik).mean()
    gate(priced >= MIN_PRICED, f"prices for {priced:.1%} of companies")
    WORK.mkdir(exist_ok=True)
    pm.to_parquet(WORK / "prices.parquet", index=False)
    sp.to_parquet(WORK / "splits.parquet", index=False)


def merge_stage():
    info = load_universe()
    pm, sp = pd.read_parquet(WORK / "prices.parquet"), pd.read_parquet(WORK / "splits.parquet")
    f = pd.concat([pd.read_parquet(p) for p in sorted(WORK.glob("history-*.parquet"))], ignore_index=True)
    covered = info.cik[info.current].isin(f.cik).mean()
    gate(covered >= MIN_WITH_FACTS and not f.duplicated(["cik", "date"]).any(),
         f"fundamentals history for {covered:.1%} of companies, one row per month")
    old = panel_history.load()
    ciks = set(info.cik.astype(int)) & set(pm.cik)
    # a company that left: use the download only if it is still the same stock, not a new owner of its ticker
    for c in ciks & set(info.cik[~info.current]) & set(old.cik):
        if not prices.same_company(pm[pm.cik == c], old[old.cik == c]):
            ciks.remove(c)
    covers = share_classes.update(f)
    new = panel_history.merge(f, pm, sp, info, sorted(ciks))
    new, carried = panel_history.carry_over(new, old)
    print(f"  {len(carried)} companies carried over from the installed panel")
    panel_history.save(new, CANDIDATE)

    kept = old[~old.cik.isin(universe.EXCLUDE)][["cik", "date"]].merge(new[["cik", "date"]], how="left", indicator=True)
    lost = (kept._merge == "left_only").mean()
    gate(lost <= MAX_CHANGED, f"rows of the installed panel missing from the new one: {lost:.2%}")
    n_old, n_new = (df[df.date == df.date.max()].cik.nunique() for df in (old, new))
    gate(new.date.max() >= old.date.max(), f"newest month {new.date.max().date()} (installed {old.date.max().date()})")
    gate(n_new >= 0.95 * n_old, f"companies in the newest month: {n_new} (installed {n_old})")
    for name, share in compare_panels(old, new, covers).items():
        gate(share <= MAX_CHANGED, f"{name}: {share:.2%} of shared rows")

    t = sharecheck.check(new, sp)
    checked = t.yf_shares.notna().mean()
    print(t.loc[t.decades.abs() > 0.5, ["cik", "ticker", "decades"]].sort_values("decades").to_string(index=False))
    gate(checked >= sharecheck.MIN_CHECKED, f"share counts checked for {checked:.0%} of companies")
    gate(not t.flag.any(), f"share counts off by more than 10^{sharecheck.FLAG:g}: {int(t.flag.sum())}")

    os.replace(CANDIDATE, panel_history.PATH)
    print(f"installed {panel_history.PATH}: {len(new)} rows")


def model_stage():
    try:
        print(f"  academic premiums to {academic.refresh().index.max().date()}")
    except OSError as e:  # the averages barely move in a month, so an older copy will do
        if not os.path.exists(academic.PATH):
            raise
        print(f"  download failed ({e}): using the stored copy")
    for script in ["toy_check.py", "regression.py", "etf_scores.py", "industries.py", "model_file.py", "live_record.py", "validation.py"]:  # in turn: importing regression writes its outputs
        print(f"\n--- {script}", flush=True)
        gate(subprocess.run([sys.executable, "-u", script]).returncode == 0, script)


STAGES = {"universe": universe_stage, "facts": facts_stage, "history": history_stage, "prices": prices_stage,
          "merge": merge_stage, "model": model_stage}


def main(argv):
    if argv:
        STAGES[argv[0]](*map(int, argv[1:]))
        return
    for old in WORK.glob("history-*.parquet"):  # left over from a run with another shard count
        old.unlink()
    # One process per stage: the fetch's memory has to be freed before the history build forks its workers
    for stage in [["universe"], ["facts"], ["prices"], ["history", "0", "1"], ["merge"], ["model"]]:
        if subprocess.run([sys.executable, "-u", __file__, *stage]).returncode:
            sys.exit(1)


if __name__ == "__main__":
    main(sys.argv[1:])
