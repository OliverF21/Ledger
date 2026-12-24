"""The test that decides what goes into the model: does it help someone who holds VOO plus a few stocks?

Usage: .venv/bin/python voo_test.py          about a minute

VOO is a stand-in (market.py). Three versions of the model are compared:
  plain         E_r, the first model
  above VOO     the second model of regression.py
  equal mix     the second model, but shrunk toward an equal mix of quality, value, momentum and calm instead of the
                academic premiums

Part 1, all large stocks (the 1,000 biggest): much more data than a single portfolio, so this is where a real signal shows.
  ic            rank correlation of the score with next month's return above what the stock's beta to VOO explains
  top - bottom  that same return, best fifth minus worst fifth by score, % per month
Part 2, sample holdings: 60% VOO + 15 large stocks, redrawn every January, 0.2% cost per dollar traded. Portfolios are set
once a year and then left alone, as most people do; sample_books(every=1) resets them monthly.
  better half   the 40% in stocks goes only to the half with the higher score
  optimized     optimizer.py (10% cap on single stocks, none on VOO), expected return = beta x market premium + alpha
  "extra" columns: return left after matching the risk of the holdings as they are, or of VOO

A version passes if (1) its ic beats the ic of the plain model with t >= 2, and (2) its optimized portfolio has a higher
Sharpe ratio than 100% VOO. Returns are clipped at 1/99 per date, as in the regression; failed companies are missing.
"""
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd

import optimizer
from market import betas, table, voo_weights, weighted

FIRST_YEAR = 2014       # the first January in which every version has a score
N_LARGE = 1000
N_STOCKS, N_BOOKS, VOO_WEIGHT = 15, 60, 0.60
CONFIDENCE = 0.2        # for E_r, whose size is an estimate of a return: its out-of-sample slope (validation.py step 7)
COST = 0.002
WINDOW = 36


# The risk estimate this test has used since the rule was set. Frozen here, so that later versions are judged the same way.
MARKET_PREMIUM = 0.05


def covariance(returns, market, periods):
    """Annual covariance: half the sample, half what beta to the market alone implies. market = its column number;
    periods = rows per year. Variances are the sample's, and so is every covariance with the market, hence beta.
    NaN is allowed: every pair uses the dates both have."""
    x = np.ma.masked_invalid(np.asarray(returns, dtype=float))
    sample = np.ma.cov(x, rowvar=False, allow_masked=True).filled(0.0) * periods
    m = sample[market]
    one_factor = np.outer(m, m) / m[market]
    np.fill_diagonal(one_factor, np.diag(sample))
    mixed = 0.5 * sample + 0.5 * one_factor
    values, vectors = np.linalg.eigh(mixed)  # unequal histories can make it slightly impossible: lift negative variances
    return mixed if values[0] > 0 else vectors * values.clip(1e-8) @ vectors.T


def prior(cov, market, premium=MARKET_PREMIUM):
    """Return above cash with no opinion on any stock: beta x premium."""
    return cov[:, market] / cov[market, market] * premium


def held_weights(n):
    return np.append(np.full(n - 1, (1 - VOO_WEIGHT) / (n - 1)), VOO_WEIGHT)


def solve(job):
    """job = (past monthly returns with VOO last, {version: (scores of the stocks, alphas per month)}).
    Returns {portfolio: (weights, converged)}, VOO last."""
    past, versions = job
    n = past.shape[1]
    cov = covariance(past, market=n - 1, periods=12)
    base = prior(cov, market=n - 1)
    is_voo = np.arange(n) == n - 1
    out = {"100% VOO": (np.append(np.zeros(n - 1), 1.0), True), "as held": (held_weights(n), True)}
    for name, (score, alpha) in versions.items():
        half = score >= np.sort(score)[(n - 1) // 2]
        out[f"{name}: better half"] = (np.append(half * (1 - VOO_WEIGHT) / half.sum(), VOO_WEIGHT), True)
        out[f"{name}: optimized"] = optimizer.max_sharpe(base + 12 * np.append(alpha, 0), cov,
                                                       np.where(is_voo, 1.0, optimizer.CAP), penalized=~is_voo, start=held_weights(n))
    return out


def tables(factors, df, ret_col):
    """month x cik tables of returns and market caps, and the VOO stand-in's weights."""
    ret = table(factors, ret_col)
    ret = ret[ret.notna().any(axis=1)]
    cap = table(df, "market_cap", like=ret)
    return ret, cap, voo_weights(cap)


def large_stocks(E, ret, cap, voo, nw_se):
    """Part 1. E = {version: month x cik table of its score}, all on the same rows."""
    large = cap.rank(axis=1, ascending=False) <= N_LARGE
    beta = betas(ret, voo)
    above = (ret - beta.mul(voo, axis=0)).where(large)
    for e in E.values():
        above = above.where(e.notna())
    above = above.loc[str(FIRST_YEAR):]
    rows, ics = {}, {}
    for name, e in E.items():
        e = e.reindex(above.index).where(above.notna())
        ics[name] = e.rank(axis=1).corrwith(above.rank(axis=1), axis=1)
        pct = e.rank(axis=1, pct=True)
        spread = above.where(pct > 0.8).mean(axis=1) - above.where(pct <= 0.2).mean(axis=1)
        ic, first = ics[name], next(iter(ics.values()))
        rows[name] = {"ic": ic.mean(), "t": ic.mean() / nw_se(ic), "ic to 2019": ic[:"2019"].mean(),
                      "ic 2020 on": ic["2020":].mean(), "top - bottom": 100 * spread.mean(),
                      "t ": spread.mean() / nw_se(spread),
                      "t vs first": np.nan if ic is first else (ic - first).mean() / nw_se(ic - first)}
    return pd.DataFrame(rows).T


def sample_books(E, A, ret, cap, voo, rf, nw_se, every=12, seed=7):
    """Part 2. E = scores as in large_stocks; A = {version: alpha per month, missing = 0}."""
    rng = np.random.default_rng(seed)
    first = next(iter(E.values()))
    jobs, meta, months = [], [], {}
    for year in range(FIRST_YEAR, ret.index.max().year + 1):
        months[year] = [d for d in ret.index if d.year == year]
        i = ret.index.get_loc(months[year][0])
        ok = (ret.iloc[i - WINDOW:i].notna().sum() >= 30) & first.loc[months[year][0]].notna()
        c = cap.loc[months[year][0]][ok].nlargest(N_LARGE).pow(0.5)  # bigger companies are held more often
        for book in range(N_BOOKS):
            names = rng.choice(c.index, N_STOCKS, replace=False, p=(c / c.sum()).to_numpy())
            for d in months[year][::every]:
                i = ret.index.get_loc(d)
                past = np.column_stack([ret.iloc[i - WINDOW:i][names], voo.iloc[i - WINDOW:i]])
                versions = {k: (e.loc[d, names].fillna(e.loc[d, names].mean()).to_numpy(),
                                A[k].loc[d, names].fillna(0).to_numpy()) for k, e in E.items()}
                jobs.append((past, versions))
                meta.append((year, book, d, names))
    with ProcessPoolExecutor(4) as pool:
        solved = list(pool.map(solve, jobs, chunksize=16))

    rows, held = [], {}
    for (year, book, start, names), s in zip(meta, solved):
        for k, (w, ok) in s.items():
            before = held.get((k, year, book), held_weights(len(w)))  # moving to 100% VOO costs money too
            traded = np.abs(w - before).sum()
            i = months[year].index(start)
            for d in months[year][i:i + every]:
                r = np.append(ret.loc[d, names].fillna(0).to_numpy(), voo[d])
                gross = w @ r
                rows.append((k, book, d, gross - traded * COST, traded / 2, w[-1], ok))
                w, traded = w * (1 + r) / (1 + gross), 0.0
            held[k, year, book] = w
    x = pd.DataFrame(rows, columns=["k", "book", "date", "ret", "traded", "voo", "ok"])
    x["excess"] = x.ret - x.date.map(rf.asof)
    g = x.groupby(["k", "book"], sort=False)
    sharpe = (g.excess.mean() / g.ret.std() * 12**0.5).unstack(0)
    month = x.pivot_table(index="date", columns="k", values="ret")
    k = x.groupby("k", sort=False)
    out = pd.DataFrame({"return %/yr": 1200 * month.mean(), "vol %": 100 * 12**0.5 * g.ret.std().unstack(0).mean(),
                        "Sharpe": sharpe.mean(), "VOO %": 100 * k.voo.mean(), "sold %/yr": 1200 * k.traded.mean(),
                        "failed solves": k.ok.apply(lambda s: (~s).sum())})
    # the same comparison at equal risk: what is left after removing the reference's market moves
    cash = pd.Series({d: rf.asof(d) for d in month.index})
    for name, ref in {"held": "as held", "VOO": "100% VOO"}.items():
        r = month[ref] - cash
        for c in out.index.drop(ref):
            y = month[c] - cash
            extra = y - y.cov(r) / r.var() * r
            out.loc[c, f"extra vs {name} %/yr"], out.loc[c, f"t extra {name}"] = 1200 * extra.mean(), extra.mean() / nw_se(extra)
    return out.loc[list(sharpe.columns)]


def verdict(large, books, reference):
    """The two-part rule from the top of this file, per version."""
    voo = books.loc["100% VOO", "Sharpe"]
    for name in large.index.drop(reference):
        t, s = large.loc[name, "t vs first"], books.loc[f"{name}: optimized", "Sharpe"]
        print(f"{'PASS' if t >= 2 and s > voo else 'FAIL'}  {name}: ic vs {reference} t = {t:.1f} (needs 2); "
              f"Sharpe {s:.3f} vs {voo:.3f} for 100% VOO")


def evaluate(versions, factors, df, ret_col, rf, nw_se):
    """versions = {name: frame with date, cik, score, alpha}; the first one is the reference. Prints both parts."""
    ret, cap, w = tables(factors, df, ret_col)
    voo = weighted(table(df, "ret_fwd", like=ret), w)  # a fund earns the unclipped return
    E = {k: table(e, "score", like=ret) for k, e in versions.items()}
    A = {k: table(e, "alpha", like=ret) for k, e in versions.items()}
    print(f"\n=== 1. The {N_LARGE} largest stocks, return above beta x VOO, {FIRST_YEAR} to {ret.index.max():%Y-%m} ===")
    a = large_stocks(E, ret, cap, voo, nw_se)
    print(a.round(3).to_string())
    print(f"\n=== 2. {VOO_WEIGHT:.0%} VOO + {N_STOCKS} stocks, {N_BOOKS} sample portfolios, set once a year, after costs ===")
    b = sample_books(E, A, ret, cap, voo, rf, nw_se)
    print(b.round(2).to_string())
    print()
    verdict(a, b, next(iter(versions)))
    return a, b


def current_versions(R):
    """The three versions in the form evaluate() takes. R = the regression module."""
    plain = R.er[["date", "cik", "E_r"]].rename(columns={"E_r": "score"})
    E = table(plain, "score")
    own = weighted(E, voo_weights(table(R.df, "market_cap", like=E)))
    plain["alpha"] = CONFIDENCE * (plain["score"] - plain["date"].map(own))
    second = lambda e: e.rename(columns={"score_voo": "score"})[["date", "cik", "score", "alpha"]]
    return {"plain": plain, "above VOO": second(R.er2),
            "equal mix": second(R.second_model(R.factors, R.df, anchor="equal mix")[0])}


if __name__ == "__main__":
    import academic
    import regression as R

    evaluate(current_versions(R), R.factors, R.df, "winsor_ret_fwd", academic.load()["rf"], R.nw_se)
