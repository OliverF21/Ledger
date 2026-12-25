"""Equivalence check: history.company_history (fast) vs metrics.get_base/get_ratio/rolling_stability (reference).

Usage: .venv/bin/python history_check.py [n_companies] [n_dates] [seed]
Every (company, month-end) pair must agree on the value and on missing-ness; non-zero exit if one does not.
"""
import sys
import time

import numpy as np
import pandas as pd

import cache
import history
import metrics

TOL = 1e-9


def reference_row(facts, asof):
    row = {n: metrics.get_base(facts, n, asof) for n in metrics.BASE_METRICS}
    row["shares_filed"] = metrics.shares_snapshot(facts, asof)[1]  # Timestamp or None
    for n, (num, den) in metrics.RATIOS.items():
        if "market_cap" not in (num, den):
            row[n] = metrics.get_ratio(facts, n, asof)
    for col, (n, years) in metrics.STABILITY.items():
        row[col] = metrics.rolling_stability(facts, n, asof, years=years)
    for col, (n, years) in metrics.AVERAGES.items():
        row[col] = metrics.rolling_average(facts, n, asof, years=years)
    return {k: np.nan if v is None else (v.value if isinstance(v, pd.Timestamp) else v) for k, v in row.items()}


def main(n_companies=30, n_dates=12, seed=0):
    eng = cache.get_engine()
    ciks = pd.read_sql("select cik from fetch_log where n_rows > 0", eng).cik.tolist()
    rng = np.random.default_rng(seed)
    ciks = rng.choice(ciks, min(n_companies, len(ciks)), replace=False)
    all_months = pd.date_range("2010-01-31", pd.Timestamp.today().normalize(), freq="ME")
    bad, checked, t_fast, t_ref = [], 0, 0.0, 0.0
    for cik in ciks:
        facts = cache._read_facts(eng, int(cik))
        months = all_months[np.sort(rng.choice(len(all_months), n_dates, replace=False))]
        t0 = time.time(); fast = history.company_history(facts, months); t_fast += time.time() - t0
        for t in months:
            t0 = time.time(); ref = reference_row(facts, t); t_ref += time.time() - t0
            for col, rv in ref.items():
                fv = fast.loc[t, col] if col in fast.columns else np.nan
                fv = np.nan if pd.isna(fv) else (fv.value if isinstance(fv, pd.Timestamp) else fv)
                checked += 1
                if not ((np.isnan(rv) and np.isnan(fv)) or (np.isfinite(rv) and np.isfinite(fv) and abs(rv - fv) <= TOL * max(1.0, abs(rv)))):
                    bad.append((int(cik), t.date(), col, rv, fv))
    print(f"{len(ciks)} companies x {n_dates} dates, {checked} values compared, {len(bad)} mismatches")
    print(f"reference {t_ref:.1f}s for the sampled dates; fast {t_fast:.2f}s for the same dates")
    for b in bad[:15]:
        print("  MISMATCH", b)
    return len(bad)


if __name__ == "__main__":
    a = [int(x) for x in sys.argv[1:]]
    sys.exit(1 if main(*a) else 0)
