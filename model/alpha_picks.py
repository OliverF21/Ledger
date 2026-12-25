"""Side project: ranks Russell 3000 stocks by the return regression.py's first model expects beyond what beta explains.

    .venv/bin/python alpha_picks.py                       the 25 highest, companies above $1 billion
    .venv/bin/python alpha_picks.py --top 50 --min-cap 10 the 50 highest, companies above $10 billion

    fair return = cash + beta x academic market premium
    alpha       = E_r - fair return, minus the same number for VOO, so VOO is exactly 0

It also replays the ranking over the past, using only what was known at each date, and prints whether it worked. The rule,
set before the first run: PASS = the picks, held a year, beat beta x VOO after costs with t >= 2.
A research list, not advice: nothing else in the project reads it.

Output: results/alpha_picks.csv (every ranked stock) and results/alpha_picks.png.
"""
import argparse
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

import academic
import market
import regression as R
from market import table

OUT = "results"
HOLD = 12        # months a pick is held in the replay
COST = 0.002     # of the amount bought or sold, as in voo_test.py
MIN_MONTHS = 24  # fewer returns than this and beta is only assumed to be 1: not ranked
PARTS = {"quality_z": "quality", "risk_z": "risk", "size_z": "size", "value_z": "value", "momentum_z": "momentum"}


def alpha_table(T):
    """month x cik: expected monthly return beyond cash + beta x market premium, VOO = 0."""
    history = academic.load()
    E_r = table(R.er, "E_r", like=T["ret"])
    cash = history["rf"].reindex(E_r.index, method="ffill")
    premium = history["mkt"].expanding(120).mean().reindex(E_r.index, method="ffill")
    fair = T["beta"].mul(premium, axis=0).add(cash, axis=0)
    enough = T["ret"].notna().cumsum().shift(1) >= MIN_MONTHS
    alpha = (E_r - fair).where(enough)
    voo = market.weighted(alpha, market.voo_weights(T["cap"]))
    return alpha.sub(voo, axis=0), E_r, fair


def picks_now(alpha, E_r, fair, T, min_cap):
    """The newest month, best first, with the factor contributions behind each E_r (% a year)."""
    now = E_r.dropna(how="all").index.max()
    names = R.df[R.df.date == now].set_index("cik")[["ticker", "sector", "market_cap"]]
    t = names.assign(beta=T["beta"].loc[now], expected=1200 * E_r.loc[now], fair=1200 * fair.loc[now], alpha=1200 * alpha.loc[now])
    z = R.factors[R.factors.date == now].set_index("cik")[R.fcols]
    t = t.join((1200 * z.mul(R.hist_shrinkage.loc[now, R.fcols], axis=1)).rename(columns=PARTS))
    t = t[(t.market_cap >= min_cap * 1e9)].dropna(subset=["alpha"]).sort_values("alpha", ascending=False)
    t["market_cap"] /= 1e9
    t.insert(0, "rank", range(1, len(t) + 1))
    return now, t.rename(columns={"market_cap": "cap $B"})


def replay(score, T, eligible, top):
    """Monthly rank IC and fifths on return above beta x VOO, and the top picks held for a year.
    A new list is bought every month with 1/12 of the money, so the result does not hang on one lucky starting month."""
    s = score.where(eligible)
    s = s[s.notna().sum(axis=1) >= 200]
    above = T["above"].reindex(s.index)
    ic = s.where(above.notna()).rank(axis=1).corrwith(above.where(s.notna()).rank(axis=1), axis=1).dropna()
    fifth = np.ceil(5 * s.rank(axis=1, pct=True))
    fifths = pd.DataFrame({q: above.where(fifth == q).mean(axis=1) for q in range(1, 6)}).dropna()

    held = (s.rank(axis=1, ascending=False) <= top).astype(float)
    held = held.div(held.sum(axis=1), axis=0).rolling(HOLD).mean().dropna(how="all")
    ret, beta = T["raw"].reindex(held.index), T["beta"].reindex(held.index)
    known = held.where(ret.notna(), 0)
    known = known.div(known.sum(axis=1), axis=0)
    month = (known * ret.fillna(0)).sum(axis=1) - COST * 2 / HOLD  # each pick is bought once and sold once a year
    b = (known * beta).sum(axis=1)
    done = T["voo"].reindex(held.index).notna() & ret.notna().any(axis=1)
    return ic, fifths, month[done], b[done]


def t_stat(x):
    return x.mean() / R.nw_se(x)


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--top", type=int, default=25)
    a.add_argument("--min-cap", type=float, default=1.0, help="smallest company, in $ billions")
    a = a.parse_args()

    T = R.above_voo(R.factors, R.df)
    T["raw"] = table(R.df, "ret_fwd", like=T["ret"])
    alpha, E_r, fair = alpha_table(T)

    now, t = picks_now(alpha, E_r, fair, T, a.min_cap)
    os.makedirs(OUT, exist_ok=True)
    t.to_csv(f"{OUT}/alpha_picks.csv", float_format="%.3f")
    print(f"\n=== {len(t)} companies above ${a.min_cap:g} billion, {now:%B %Y}, % a year ===")
    print("alpha = expected - fair, with VOO at 0. The last five columns are what each factor adds to expected.")
    print(t.head(a.top).set_index("ticker").round(1).to_string())
    print("\nsectors in the list:", t.head(a.top).sector.value_counts().to_dict())
    print(f"average beta: the list {t.head(a.top).beta.mean():.2f}, all ranked {t.beta.mean():.2f}")

    # Does it work, and is it more than "buy low beta"? The other rankings get the same test.
    big = T["cap"] >= a.min_cap * 1e9
    rankings = {"alpha": alpha, "E_r alone": E_r, "low beta alone": -T["beta"].where(alpha.notna()),
                "second model": table(R.er, "score_voo", like=E_r)}
    cash = academic.load()["rf"].reindex(alpha.index, method="ffill")
    rows, keep = {}, {}
    first = max(replay(s, T, big, a.top)[2].index.min() for s in rankings.values())  # the same months for all
    for name, s in rankings.items():
        ic, fifths, month, b = replay(s, T, big, a.top)
        ic, fifths, month, b = ic[first:], fifths[first:], month[first:], b[first:]
        voo = T["voo"].reindex(month.index)
        extra = (month - cash[month.index]) - b * (voo - cash[month.index])
        sharpe = lambda x: (x - cash[x.index]).mean() / (x - cash[x.index]).std() * 12**0.5
        rows[name] = {"rank IC": ic.mean(), "t IC": t_stat(ic), "best - worst fifth %/mo": 100 * (fifths[5] - fifths[1]).mean(),
                      "picks %/yr": 1200 * month.mean(), "VOO %/yr": 1200 * voo.mean(), "beta": b.mean(),
                      "beyond beta %/yr": 1200 * extra.mean(), "t beyond": t_stat(extra), "Sharpe": sharpe(month), "Sharpe VOO": sharpe(voo)}
        keep[name] = (fifths, month, voo, extra)
    test = pd.DataFrame(rows).T
    fifths, month, voo, extra = keep["alpha"]
    print(f"\n=== Would it have worked? Top {a.top}, bought monthly, held a year, {month.index.min():%Y-%m} to {month.index.max():%Y-%m} ===")
    print(test.round(3).to_string())
    half = len(extra) // 2
    print(f"alpha, beyond beta, first half {1200 * extra.iloc[:half].mean():.1f}, second half {1200 * extra.iloc[half:].mean():.1f} % a year")
    ok = test.loc["alpha", "t beyond"] >= 2
    print(f"\n{'PASS' if ok else 'FAIL'}: {test.loc['alpha', 'beyond beta %/yr']:.1f}% a year beyond beta, t = {test.loc['alpha', 't beyond']:.1f} (needs 2)")
    print("Failed companies are missing before 2026-10, so past results look better than they were, most of all for small companies.")

    gray, blue, soft = "#c2c2c2", "#257de0", "#666666"
    fig, ax = plt.subplots(1, 3, figsize=(15, max(5, 0.24 * min(a.top, 40) + 1.6)), width_ratios=[1.3, 1, 1.3])
    show = t.head(min(a.top, 40))[::-1]
    ax[0].barh(show.ticker, show.alpha, color=blue, height=0.65)
    ax[0].set_title(f"Expected alpha, % a year, {now:%B %Y}", loc="left")
    ax[1].bar(["lowest", "2", "3", "4", "highest"], 1200 * fifths.mean(), color=[gray] * 4 + [blue], width=0.65)
    ax[1].set_title("What each fifth really returned\nbeyond beta, % a year", loc="left")
    for x, name, color in ((month, f"top {a.top}", blue), (voo, "VOO", "#8a8a8a")):
        g = (1 + x).cumprod()
        ax[2].plot(g.index, g, color=color, lw=2)
        ax[2].annotate(f" {name}: ${g.iloc[-1]:.1f}", (g.index[-1], g.iloc[-1]), va="center")
    ax[2].set_title("Growth of $1, after costs", loc="left")
    ax[2].margins(x=0.22)
    for x in ax:
        x.tick_params(colors=soft, length=0)
        x.axhline(0, color=gray, lw=1) if x is ax[1] else None
        for side in x.spines.values():
            side.set_visible(False)
        x.set_axisbelow(True)
        x.grid(axis="x" if x is ax[0] else "y", color="#e7e7e7", lw=0.8)
    fig.suptitle(f"Alpha picks: {'PASS' if ok else 'FAIL'} on past data (t = {test.loc['alpha', 't beyond']:.1f}, needs 2)", x=0.01, ha="left", fontweight="bold", fontsize=14)
    fig.tight_layout()
    fig.savefig(f"{OUT}/alpha_picks.png", dpi=130, facecolor="white")
    print(f"\nsaved {OUT}/alpha_picks.csv and {OUT}/alpha_picks.png")


if __name__ == "__main__":
    main()
