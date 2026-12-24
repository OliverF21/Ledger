"""Backtest of portfolio.py's design on made-up portfolios: a fixed VOO share, and the held stocks optimized around it.

Each January since 2014, 100 portfolios of 12 stocks with random weights (bigger companies are held more often) are kept as they
are or optimized with optimizer.suggest, using only what was known then, and followed for a year. The VOO share is the same in
every comparison, so a win cannot come from simply owning more VOO.
Rule, set before the first run: PASS = at 50% VOO the optimized stocks have a higher Sharpe than the held ones in most
portfolios, and lower swings on average. The factor tilt is compared with beta alone, for information.
"""
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd

import academic
import optimizer
from market import table, voo_weights, weighted

SHARES = [0.0, 0.25, 0.50, 0.75]
N_BOOKS, N_STOCKS, WINDOW, COST = 100, 12, 60, 0.002


def solve(job):
    past, start, inside, beta, alpha, premium = job
    n = len(start)
    cov = optimizer.ledoit_wolf_shrinkage(past) / optimizer.TRADING_DAYS_PER_YEAR * 12  # it annualizes daily data; ours is monthly
    look = np.eye(n + 1)
    look[:n, n] = inside  # VOO's own weight in each stock
    movable = np.append(np.ones(n, bool), False)
    out = {}
    for s in SHARES:
        held = np.append((1 - s) * start, s)
        out["as held", s] = held, True
        out["equal weights", s] = np.append(np.full(n, (1 - s) / n), s), True
        for name, mu in {"beta only": beta * premium, "beta + tilt": beta * premium + alpha}.items():
            w, ok, _ = optimizer.suggest(held, np.append(mu, premium), cov, n, movable, look)
            out[name, s] = w, ok
    return out


if __name__ == "__main__":
    import regression as R

    ret = table(R.df, "ret_fwd")
    cap = table(R.df, "market_cap", like=ret)
    vw = voo_weights(cap)
    voo = weighted(ret, vw)
    beta, alpha = table(R.er, "beta", like=ret), 12 * table(R.er, "alpha", like=ret)
    history = academic.load()
    rf = history["rf"].reindex(ret.index, method="ffill")
    premium = 12 * history["mkt"].expanding(120).mean().reindex(ret.index, method="ffill")
    rng = np.random.default_rng(11)
    jobs, meta = [], []
    for d in [d for d in ret.index if d.month == 12 and 2013 <= d.year and d + pd.offsets.MonthEnd(11) <= voo.dropna().index.max()]:
        i = ret.index.get_loc(d)
        past = ret.iloc[i - WINDOW:i] if i >= WINDOW else ret.iloc[:i]
        ok = past.notna().all() & alpha.loc[d].notna() & cap.loc[d].notna()
        size = cap.loc[d][ok].nlargest(1000) ** 0.5
        for book in range(N_BOOKS):
            names = rng.choice(size.index, N_STOCKS, replace=False, p=(size / size.sum()).to_numpy())
            jobs.append((np.column_stack([past[names], voo[past.index]]), rng.dirichlet(np.full(N_STOCKS, 2.0)),
                         (vw.loc[d, names].fillna(0) / vw.loc[d].sum()).to_numpy(), beta.loc[d, names].to_numpy(),
                         alpha.loc[d, names].to_numpy(), premium[d]))
            meta.append((book, i, names))
    with ProcessPoolExecutor(4) as pool:
        solved = list(pool.map(solve, jobs, chunksize=16))

    rows = {}
    for (book, i, names), job, result in zip(meta, jobs, solved):
        growth = np.cumprod(1 + np.column_stack([ret.iloc[i:i + 12][names].fillna(0), voo.iloc[i:i + 12]]), axis=0)
        for (name, s), (w, ok) in result.items():
            value = growth @ w
            r = value / np.append(1, value[:-1]) - 1 - rf.iloc[i:i + 12].to_numpy()
            r[0] -= COST * np.abs(w - result["as held", s][0]).sum()
            rows.setdefault((name, s), {}).setdefault(book, []).append(r)
    failed = sum(not ok for r in solved for _, ok in r.values())
    sharpe, swings = {}, {}
    for key, books in rows.items():
        x = np.array([np.concatenate(books[b]) for b in range(N_BOOKS)])
        sharpe[key], swings[key] = x.mean(1) / x.std(1) * 12**0.5, 100 * x.std(1) * 12**0.5
    v = np.concatenate([(voo - rf).iloc[i:i + 12] for i in sorted({m[1] for m in meta})])
    grid = lambda f: pd.DataFrame({f"{s:.0%} VOO": {n: f(n, s) for n in ("as held", "equal weights", "beta only", "beta + tilt")} for s in SHARES})
    print(f"\n{len(jobs)} portfolios, {ret.index[meta[0][1]]:%Y-%m} on. 100% VOO: Sharpe {v.mean() / v.std() * 12**0.5:.2f}, swings "
          f"{100 * v.std() * 12**0.5:.1f}%. Solves that failed: {failed}")
    print("\nSharpe, average\n" + grid(lambda n, s: sharpe[n, s].mean()).round(3).to_string())
    print("\nYearly swings, %\n" + grid(lambda n, s: swings[n, s].mean()).round(1).to_string())
    print("\nBetter Sharpe than the same stocks as held, % of portfolios\n"
          + grid(lambda n, s: 100 * (sharpe[n, s] > sharpe["as held", s]).mean()).drop("as held").round(0).to_string())
    key, held = ("beta + tilt", 0.50), ("as held", 0.50)
    wins, calmer = (sharpe[key] > sharpe[held]).mean(), swings[key].mean() < swings[held].mean()
    print(f"\n{'PASS' if wins > 0.5 and calmer else 'FAIL'}: at 50% VOO better in {wins:.0%} of portfolios, swings {swings[held].mean():.1f}% -> {swings[key].mean():.1f}%")
    print(f"tilt against beta alone at 50% VOO: Sharpe {sharpe[key].mean() - sharpe['beta only', 0.5].mean():+.3f}")
