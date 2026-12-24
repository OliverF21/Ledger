"""Backtest the model with Markowitz portfolios, using Ledger's optimizer logic.

Usage: .venv/bin/python portfolio_test.py

Each month: rank stocks by E_r, take the top 50, weight them, hold one month. Weights:
  equal       1/50 each
  markowitz   maximum Sharpe ratio, as Ledger's optimization_service.py (copied into optimizer.py): long only, 10% position cap, concentration penalty
  min var     same, but every stock gets the same E_r: shows what the covariance does without the model's opinion
The covariance is Ledger's own ledoit_wolf_shrinkage on the trailing 36 months (Ledger uses 3 years of daily prices; the
panel has monthly ones). Ledger's Black-Litterman step is skipped: E_r goes in as the expected return directly.
Returns are clipped at 1/99 per date, as in the regression. Costs are 0.2% per dollar traded, including rebalancing.
"""
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd
from scipy.optimize import minimize

from optimizer import CAP, TRADING_DAYS_PER_YEAR, ledoit_wolf_shrinkage, max_sharpe

TOP = 50
WINDOW, MIN_MONTHS = 36, 24
COST = 0.002


def min_variance(cov, cap=CAP):
    n = len(cov)
    scale = np.trace(cov) / n
    res = minimize(lambda w: (w @ cov @ w / scale, 2 * cov @ w / scale), np.full(n, 1 / n), jac=True, method="SLSQP",
                   bounds=[(0, cap)] * n, options={"maxiter": 500},
                   constraints=[{"type": "eq", "fun": lambda w: w.sum() - 1, "jac": lambda w: np.ones(n)}])
    return (res.x, True) if res.success else (np.full(n, 1 / n), False)


def one_month(job):
    """job = (E_r of the chosen stocks, their trailing monthly returns, monthly risk-free rate)."""
    mu, past, rf = job
    cov = ledoit_wolf_shrinkage(past) / TRADING_DAYS_PER_YEAR * 12  # the function annualizes daily data; ours is monthly
    out = {"equal": (np.full(len(mu), 1 / len(mu)), True), "markowitz": max_sharpe((mu - rf) * 12, cov, CAP),
           "min var": min_variance(cov)}
    return {k: (w, ok, np.sqrt(w @ cov @ w)) for k, (w, ok) in out.items()}


def run(e, returns, rf, pool):
    """Weights and net returns per weighting. returns = month x cik table of next-month returns."""
    dates, names, jobs = [], [], []
    for date, g in e.groupby("date"):
        i = returns.index.get_loc(date)
        past = returns.iloc[max(0, i - WINDOW):i]  # rows dated before t: earned by t, so known at t
        enough = past.columns[past.notna().sum() >= MIN_MONTHS]
        g = g[g.cik.isin(enough)].nlargest(TOP, "E_r")
        if returns.loc[date].notna().sum() == 0:
            continue  # the newest month has no return yet
        dates.append(date)
        names.append(g.cik.to_numpy())
        jobs.append((g.E_r.to_numpy(), past[g.cik].to_numpy(), rf.asof(date)))
    solved = list(pool.map(one_month, jobs, chunksize=4))

    result = {}
    for k in solved[0]:
        held, rows = pd.Series(dtype=float), []
        for date, cik, s in zip(dates, names, solved):
            w, ok, predicted = s[k]
            new = pd.Series(w, index=cik)
            traded = new.sub(held, fill_value=0).abs().sum()  # buys + sells, after last month's price drift
            r = returns.loc[date, cik].fillna(0)  # no next price: treated as flat, as nothing better is known
            gross = new @ r
            rows.append({"date": date, "ret": gross - traded * COST, "traded": traded / 2, "biggest": w.max(),
                         "names": 1 / (w @ w), "predicted": predicted, "ok": ok})
            held = new * (1 + r) / (1 + gross)
        result[k] = pd.DataFrame(rows).set_index("date")
    return result


def perf(t, rf):
    r = t["ret"]
    wealth = (1 + r).cumprod()
    excess = r - rf.reindex(r.index, method="ffill")
    return {"return %/yr": 100 * (wealth.iloc[-1] ** (12 / len(r)) - 1), "vol %": 100 * r.std() * 12**0.5,
            "Sharpe": excess.mean() / r.std() * 12**0.5,
            "worst drop %": 100 * (wealth / wealth.cummax().clip(lower=1) - 1).min(),
            "turnover %/mo": 100 * t["traded"].iloc[1:].mean(), "effective names": t["names"].mean(),
            "biggest %": 100 * t["biggest"].mean(), "predicted vol %": 100 * t["predicted"].mean(),
            "failed solves": (~t["ok"]).sum()}


if __name__ == "__main__":
    import academic
    import regression as R
    import validation as v

    pd.set_option("display.width", 220)
    pd.set_option("display.max_columns", None)
    returns = R.factors.pivot(index="date", columns="cik", values=v.RET)
    rf = academic.load()["rf"]

    # the previous model, for comparison: t-stat shrinkage toward our own long-run mean
    old = R.hist_lam * R.hist_premium + (1 - R.hist_lam) * R.hist_long_run
    p = old.loc[R.factors.date, ["constant"] + R.fcols].to_numpy()
    er_old = R.factors[["date", "cik"]].assign(E_r=p[:, 0] + (R.factors[R.fcols].to_numpy() * p[:, 1:]).sum(axis=1)).dropna()

    books = {}
    with ProcessPoolExecutor(4) as pool:
        for name, e in {"new": R.er, "old": er_old}.items():
            for k, t in run(e, returns, rf, pool).items():
                books[f"{name}, {k}"] = t
    months = books["new, equal"].index

    cap = R.df.pivot(index="date", columns="cik", values="market_cap").reindex(months)
    ret = returns.loc[months]
    cap = cap.where(ret.notna())
    flat = dict(traded=0.0, biggest=np.nan, names=np.nan, predicted=np.nan, ok=True)
    books["all stocks, cap weight"] = pd.DataFrame({"ret": (cap * ret).sum(axis=1) / cap.sum(axis=1), **flat})
    books["all stocks, equal weight"] = pd.DataFrame({"ret": ret.mean(axis=1), **flat})

    print(f"\n=== Top {TOP} stocks, {months.min():%Y-%m} to {months.max():%Y-%m} ({len(months)} months), after costs ===")
    print(pd.DataFrame({k: perf(t, rf) for k, t in books.items()}).T.astype(float).round(2))
    market = books["all stocks, cap weight"]["ret"]
    print("\n=== Against the cap-weighted market ===")
    rows = {}
    for k, t in books.items():
        d = t["ret"] - market
        beta = t["ret"].cov(market) / market.var()
        a = (t["ret"] - rf.reindex(months, method="ffill")) - beta * (market - rf.reindex(months, method="ffill"))
        if d.abs().sum() > 0:
            rows[k] = {"beta": beta, "alpha %/mo": 100 * a.mean(), "alpha t": a.mean() / R.nw_se(a),
                       "alpha before 2020": 100 * a[:"2019"].mean(), "alpha 2020 on": 100 * a["2020":].mean()}
    print(pd.DataFrame(rows).T.round(2))
    d = books["new, markowitz"]["ret"] - books["new, equal"]["ret"]
    print(f"\nnew model, markowitz minus equal weight: {100 * d.mean():+.2f}% a month (t {d.mean() / R.nw_se(d):.1f})")
