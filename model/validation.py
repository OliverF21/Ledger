"""Phase 5 validation (ROADMAP Phase 5, steps 1-7): does the model predict anything?

Usage: .venv/bin/python validation.py

Imports regression (which runs z_score and factor_z), prints tables, writes charts to results/.
Step 7 (out-of-sample) reads expected_returns.parquet, which importing regression has just rewritten.

Read directions, not levels: the universe is today's IWV holdings (survivorship bias), so quality and low-vol come out
understated and size overstated. Returns are winsorized per date at 1/99, the same as in the regression. risk_z is not
sign-flipped, so a negative IC / Q5-Q1 for risk is the expected result.
"""
import os

import numpy as np
import pandas as pd

from regression import factors, coefficients, fcols, nw_se
from z_score import df, z_score

RET = "winsor_ret_fwd"
OUT = "results"
SPLIT = pd.Timestamp("2020-01-01")  # pre/post subperiods (step 4)
ER_PATH = "expected_returns.parquet"


## ---------- helpers ----------

def summarize(series, L=4):
    """Mean, plain t, Newey-West t and months used for one monthly series."""
    s = series.dropna()
    T = len(s)
    if T < 2 * (L + 1):
        return pd.Series({"mean": np.nan, "t": np.nan, "nw_t": np.nan, "months": T})
    t_plain = s.mean() / (s.std() / np.sqrt(T))
    t_nw = s.mean() / nw_se(s, L)
    return pd.Series({"mean": s.mean(), "t": t_plain, "nw_t": t_nw, "months": T})


def rank_corr(g, col):
    """Spearman correlation of one factor with next-month return inside one date: Pearson of the ranks."""
    g = g.dropna(subset=[col, RET])
    if len(g) < 30:
        return np.nan
    a = g[col].rank()
    b = g[RET].rank()
    return np.corrcoef(a, b)[0, 1]


## ---------- step 1: information coefficient ----------

def ic_series(frame, col):
    return frame.groupby("date").apply(lambda g: rank_corr(g, col))


def ic_table(frame, cols):
    rows = {}
    for col in cols:
        ic = ic_series(frame, col)
        s = summarize(ic)
        s["ic_ir"] = ic.mean() / ic.std()           # monthly information ratio
        s["ic_ir_ann"] = s["ic_ir"] * np.sqrt(12)
        s["coverage_%"] = 100 * frame[col].notna().mean()
        rows[col] = s
    return pd.DataFrame(rows).T


def compare_pair(frame, a, b):
    """IC of two metrics on the same rows (both present), and the t-stat of the monthly difference b - a.
    ic_table uses every row each metric has, so there a 3-year average is also scored on fewer, later months."""
    both = frame.dropna(subset=[a, b])
    ic_a, ic_b = ic_series(both, a), ic_series(both, b)
    d = summarize(ic_b - ic_a)
    return pd.Series({"ic_a": ic_a.mean(), "ic_b": ic_b.mean(), "b-a": d["mean"], "nw_t": d["nw_t"], "months": d["months"]})


## ---------- step 2: quintile portfolios ----------

def assign_quintile(frame, col):
    """Quintile 1 (lowest factor) .. 5 (highest) per date; NaN where the factor is missing."""
    def one(x):
        if x.notna().sum() < 5:
            return pd.Series(np.nan, index=x.index)
        return pd.qcut(x.rank(method="first"), 5, labels=False) + 1
    return frame.groupby("date")[col].transform(one)


def quintile_returns(frame, col, weight=None):
    """Monthly return per quintile (columns 1..5) plus the Q5-Q1 spread. weight=None is equal-weighted,
    otherwise the name of a weight column (market cap at t)."""
    g = frame.assign(q=assign_quintile(frame, col)).dropna(subset=["q", RET])
    if weight is None:
        out = g.groupby(["date", "q"])[RET].mean().unstack()
    else:
        g = g.dropna(subset=[weight])
        g = g.assign(wr=g[RET] * g[weight])
        sums = g.groupby(["date", "q"])[["wr", weight]].sum()
        out = (sums["wr"] / sums[weight]).unstack()
    out.columns = [int(c) for c in out.columns]
    out["Q5-Q1"] = out[5] - out[1]
    return out


## ---------- step 3: turnover ----------

def turnover(frame, col):
    """Share of the names in Q1 and in Q5 at t that were not in the same quintile at t-1, averaged over months."""
    q = frame.assign(q=assign_quintile(frame, col)).dropna(subset=["q"])
    dates = sorted(q.date.unique())
    rows = []
    for prev, cur in zip(dates[:-1], dates[1:]):
        row = {"date": cur}
        for k in (1, 5):
            before = set(q.loc[(q.date == prev) & (q.q == k), "cik"])
            now = set(q.loc[(q.date == cur) & (q.q == k), "cik"])
            row[f"Q{k}"] = len(now - before) / len(now) if now else np.nan
        rows.append(row)
    return pd.DataFrame(rows).set_index("date").mean()


## ---------- step 4: regimes ----------

def market_return(frame):
    """Cap-weighted universe return t -> t+1 (weights = market cap at t), from the panel's raw ret_fwd."""
    g = frame.dropna(subset=["market_cap", "ret_fwd"])
    g = g.assign(wr=g["ret_fwd"] * g["market_cap"])
    s = g.groupby("date")[["wr", "market_cap"]].sum()
    return s["wr"] / s["market_cap"]


def by_regime(series_frame, regimes):
    """Mean and NW t of every column of a monthly frame, inside each regime. regimes: {name: boolean Series by date}."""
    out = {}
    for name, mask in regimes.items():
        sub = series_frame[mask.reindex(series_frame.index).fillna(False).astype(bool)]
        for col in sub.columns:
            s = summarize(sub[col])
            out[(name, col)] = s[["mean", "nw_t", "months"]]
    return pd.DataFrame(out).T


## ---------- step 5: multicollinearity ----------

def corr_and_vif(frame, cols):
    """Average per-date Spearman matrix, and average per-date VIF of each column on the others."""
    corrs, vifs = [], []
    for date, g in frame.groupby("date"):
        g = g[cols].dropna()
        if len(g) < 100:
            continue
        corrs.append(g.rank().corr().to_numpy())
        v = {}
        for c in cols:
            others = [o for o in cols if o != c]
            X = np.column_stack([np.ones(len(g)), g[others].to_numpy()])
            y = g[c].to_numpy()
            b, *_ = np.linalg.lstsq(X, y, rcond=None)
            resid = y - X @ b
            r2 = 1 - (resid @ resid) / ((y - y.mean()) @ (y - y.mean()))
            v[c] = 1 / (1 - r2)
        vifs.append(v)
    corr = pd.DataFrame(np.mean(corrs, axis=0), index=cols, columns=cols)
    vif = pd.DataFrame(vifs).mean()
    return corr, vif


## ---------- step 7: out-of-sample ----------

def oos_slope(er, frame):
    """Per date, regress winsorized next-month return on ex-ante E_r. Slope near 1 = calibrated levels."""
    m = er.merge(frame[["date", "cik", RET]], on=["date", "cik"], how="inner").dropna(subset=["E_r", RET])
    slopes = {}
    for date, g in m.groupby("date"):
        if len(g) < 100 or g["E_r"].std() == 0:
            continue
        X = np.column_stack([np.ones(len(g)), g["E_r"].to_numpy()])
        b, *_ = np.linalg.lstsq(X, g[RET].to_numpy(), rcond=None)
        slopes[date] = b[1]
    slopes = pd.Series(slopes, dtype=float)
    s = summarize(slopes)
    s["t_vs_1"] = (slopes.mean() - 1) / nw_se(slopes.dropna())
    # pooled calibration: deciles of E_r within each date, then average over all rows
    m = m[m.date.isin(slopes.index)]
    m["decile"] = m.groupby("date")["E_r"].transform(lambda x: pd.qcut(x.rank(method="first"), 10, labels=False) + 1)
    calib = m.groupby("decile")[["E_r", RET]].mean()
    return slopes, s, calib


## ---------- run ----------

if __name__ == "__main__":
    os.makedirs(OUT, exist_ok=True)
    pd.set_option("display.width", 250)
    pd.set_option("display.max_columns", None)  # the regime tables are 12 columns wide
    pd.set_option("display.float_format", lambda x: f"{x:.4f}")

    frame = factors.merge(df[["date", "cik", "market_cap", "ret_fwd"]], on=["date", "cik"], how="left")

    print("\n=== Step 1: information coefficient (Spearman with winsorized next-month return) ===")
    print(ic_table(frame, fcols))

    print("\n=== Step 2: quintile portfolios, monthly return ===")
    spreads_ew, spreads_vw = {}, {}
    for col in fcols:
        ew = quintile_returns(frame, col)
        vw = quintile_returns(frame, col, weight="market_cap")
        spreads_ew[col] = ew["Q5-Q1"]
        spreads_vw[col] = vw["Q5-Q1"]
        print(f"\n{col}  (EW mean per quintile; Q5-Q1 EW and VW summary)")
        print(ew.mean().to_frame("EW").T)
        print(pd.DataFrame({"EW": summarize(ew["Q5-Q1"]), "VW": summarize(vw["Q5-Q1"])}).T)
    spreads_ew = pd.DataFrame(spreads_ew)
    spreads_vw = pd.DataFrame(spreads_vw)

    print("\n=== Step 3: turnover (share of quintile replaced per month) ===")
    print(pd.DataFrame({col: turnover(frame, col) for col in fcols}).T)

    print("\n=== Step 4: regime stability ===")
    mkt = market_return(frame)
    regimes = {
        "pre-2020": pd.Series(mkt.index < SPLIT, index=mkt.index),
        "2020-on": pd.Series(mkt.index >= SPLIT, index=mkt.index),
        "up market": mkt > 0,
        "down market": mkt <= 0,
    }
    print("Monthly regression coefficients:")
    print(by_regime(coefficients, regimes).unstack(0))
    print("EW Q5-Q1 spreads:")
    print(by_regime(spreads_ew, regimes).unstack(0))

    print("\n=== Step 5: multicollinearity (composites) ===")
    corr, vif = corr_and_vif(frame, fcols)
    print("Average per-date Spearman correlation:")
    print(corr)
    print("Average per-date VIF:")
    print(vif)

    print("\n=== Step 6: variant comparison (IC of single metrics, z-scored per date) ===")
    variants = ["roa", "op_roa", "roa_3y", "gross_prof", "cfa", "cfa_3y", "vol_12m", "ivol_12m"]
    vz = df[["date", "cik"]].copy()
    for v in variants:
        vz[v + "_z"] = df.groupby("date")[v].transform(z_score)
    vframe = vz.merge(frame[["date", "cik", RET]], on=["date", "cik"], how="inner")
    print(ic_table(vframe, [v + "_z" for v in variants]))
    print("Same rows for both metrics (b - a, so a positive nw_t favours b):")
    pairs = [("roa", "op_roa"), ("roa", "roa_3y"), ("roa", "gross_prof"), ("cfa", "cfa_3y"), ("vol_12m", "ivol_12m")]
    print(pd.DataFrame({f"{a} vs {b}": compare_pair(vframe, a + "_z", b + "_z") for a, b in pairs}).T)

    print("\n=== Step 7: out-of-sample test (realized return on ex-ante E[r]) ===")
    if os.path.exists(ER_PATH):
        er = pd.read_parquet(ER_PATH)
        slopes, s, calib = oos_slope(er, frame)
        print(s.to_frame("slope").T)
        print("Calibration by E[r] decile (pooled):")
        print(calib)
    else:
        slopes = None
        print(f"skipped: {ER_PATH} not found (Phase 4 step 7 writes it)")

    ## charts
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        ax = (1 + spreads_ew.fillna(0)).cumprod().plot(figsize=(10, 5), title="Cumulative EW Q5-Q1 (winsorized returns)")
        ax.axhline(1, color="grey", lw=0.5)
        plt.savefig(f"{OUT}/quintile_spread_ew.png", dpi=120, bbox_inches="tight"); plt.close()

        ax = (1 + spreads_vw.fillna(0)).cumprod().plot(figsize=(10, 5), title="Cumulative VW Q5-Q1 (winsorized returns)")
        ax.axhline(1, color="grey", lw=0.5)
        plt.savefig(f"{OUT}/quintile_spread_vw.png", dpi=120, bbox_inches="tight"); plt.close()

        ax = coefficients[fcols].rolling(60, min_periods=36).mean().plot(figsize=(10, 5),
                                                                          title="Rolling 60-month premium")
        ax.axhline(0, color="grey", lw=0.5)
        plt.savefig(f"{OUT}/rolling_premium.png", dpi=120, bbox_inches="tight"); plt.close()

        if slopes is not None and len(slopes):
            ax = slopes.rolling(12).mean().plot(figsize=(10, 4), title="OOS slope, 12-month mean (goal: 1)")
            ax.axhline(1, color="grey", lw=0.5)
            plt.savefig(f"{OUT}/oos_slope.png", dpi=120, bbox_inches="tight"); plt.close()
        print(f"\ncharts written to {OUT}/")
    except ImportError:
        print("\nmatplotlib not installed: no charts")
