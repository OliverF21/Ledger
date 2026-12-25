# %% [markdown]
# # Compare the expected-return models

# %%
"""Builds every expected-return model for a few stocks and charts them against what the stocks really returned.

Run the file, or run it cell by cell in Cursor (the "Run Cell" links) to see the charts inline.

    .venv/bin/python compare_models.py                      the five stocks below
    .venv/bin/python compare_models.py NVDA AMD WMT         your own choice
    .venv/bin/python compare_models.py --random 5 --seed 3  a random draw from the 1,000 largest stocks

Charts are saved in results/models/. The numbers behind them are printed, and stay in `yearly` and `today` to look at.

The models (expected return per month; the premiums and scores come from regression.py):
    raw factors    constant + sum(60-month premium x z-score)
    E_r            the same, with the premiums shrunk toward the academic ones: regression.py's first model
    beta only      cash + beta x academic market premium
    adjusted       beta only + factor tilt (alpha of regression.py's second model)
    past 3 years   the stock's own average return, as if it continued
    Ledger today   delta x covariance x market weights, from 3 years of daily Yahoo prices of exactly these stocks

Every forecast is made at the end of December with what was known then, and compared with the next calendar year.
"""
import os
import sys

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

import academic
import optimizer
import regression as R  # runs both regressions, about 12 seconds
from market import table

TICKERS = ["CMC", "SIG", "PGR", "AIR", "GILD"]  # change these when you run the cells
OUT = "results/models"
FIRST_YEAR = 2014
N_BASKETS = 2000        # random baskets of 5 in the accuracy chart

# One color per model, the same in every chart
COLORS = {"raw factors": "#00b894", "E_r": "#257de0", "beta only": "#f2a600", "adjusted": "#f47230",
          "past 3 years": "#ee7fac", "Ledger today": "#6a4ce2"}
GRAY, INK, SOFT, GRID = "#c2c2c2", "#191919", "#666666", "#e7e7e7"

# %% Build the models: one table each, rows = months, columns = companies (cik)
E_r = table(R.er, "E_r")
beta = table(R.er, "beta", like=E_r)
tilt = table(R.er, "alpha", like=E_r)          # the factor part of the second model, 0 before 2016
ret = table(R.df, "ret_fwd")                   # row t = the return earned in the month AFTER t
cap = table(R.df, "market_cap", like=ret)

# raw factors: this month's scores x the plain 60-month average premiums, known a month earlier
premium = R.hist_premium.loc[R.factors.date, ["constant"] + R.fcols].to_numpy()
scores = R.factors[["date", "cik"]].copy()
scores["raw"] = premium[:, 0] + (R.factors[R.fcols].to_numpy() * premium[:, 1:]).sum(axis=1)
raw = table(scores, "raw", like=E_r)

# beta and adjusted: the market premium is the academic average since 1963, up to each date
history = academic.load()
cash = history["rf"].reindex(E_r.index, method="ffill")
market_premium = history["mkt"].expanding(120).mean().reindex(E_r.index, method="ffill")
beta_only = beta.mul(market_premium, axis=0).add(cash, axis=0)
adjusted = beta_only + tilt

MODELS = {"raw factors": raw, "E_r": E_r, "beta only": beta_only, "adjusted": adjusted}

# %% From months to calendar years, in %
newest = R.df.sort_values("date").drop_duplicates("cik", keep="last")
name_of = newest.set_index("cik")["ticker"]
start = {d.year + 1: d for d in E_r.index if d.month == 12 and d.year + 1 >= FIRST_YEAR}
last_return = ret.dropna(how="all").index.max()
start = {y: d for y, d in start.items() if d + pd.offsets.MonthEnd(11) <= last_return}  # finished years only

def next_year(monthly):
    """A December's monthly forecast, compounded over 12 months."""
    return pd.DataFrame({y: (1 + monthly.loc[d]) ** 12 - 1 for y, d in start.items()}).T * 100

actual = pd.DataFrame({y: (1 + ret.loc[d:].iloc[:12]).prod(min_count=12) - 1 for y, d in start.items()}).T * 100
forecast = {name: next_year(m) for name, m in MODELS.items()}
past = {}
for y, d in start.items():
    i = ret.index.get_loc(d)
    past[y] = (1 + ret.iloc[i - 36:i]).prod(min_count=36) ** (1 / 3) - 1
forecast["past 3 years"] = pd.DataFrame(past).T * 100

# %% Which stocks
def choose(args):
    """Company ids for the tickers asked for, or for a random draw. Inside a notebook the TICKERS above are used."""
    complete = actual.notna().all()
    for f in forecast.values():
        complete &= f.reindex(columns=actual.columns).notna().all()
    large = cap.loc[start[min(start)]][complete].nlargest(1000).index  # largest at the first forecast, full history
    if "ipykernel" in sys.modules:
        args = []
    if "--random" in args:
        n = int(args[args.index("--random") + 1])
        seed = int(args[args.index("--seed") + 1]) if "--seed" in args else 0
        return list(np.random.default_rng(seed).choice(large, n, replace=False)), large
    wanted = [a.upper() for a in args] or TICKERS
    ids = {t: c for c, t in name_of.items()}
    for t in wanted:
        if t not in ids or ids[t] not in E_r.columns:
            print(f"  {t} left out: the model has no score for it")
    ids = [ids[t] for t in dict.fromkeys(wanted) if t in ids and ids[t] in E_r.columns]
    if not ids:
        sys.exit("none of these stocks has a score")
    return ids, large

picked, large = choose(sys.argv[1:])
names = [name_of[c] for c in picked]
print("\nstocks:", ", ".join(names))

# %% Ledger today: the only model that needs daily prices, and the only one that depends on what else is held
def ledger_forecast():
    """Ledger's market_implied_prior. A return above cash, in % a year, shown the way Ledger shows it."""
    import yfinance as yf
    first = min(start.values()) - pd.DateOffset(years=3, months=1)
    prices = yf.download(names + ["SPY"], start=first, auto_adjust=True, progress=False)["Close"]
    if prices["SPY"].notna().sum() < 700 or prices[names].isna().all().any():
        raise ValueError("Yahoo did not return prices for every stock")
    rows = {}
    for y, d in start.items():
        window = prices[(prices.index <= d) & (prices.index > d - pd.DateOffset(years=3))]
        window = window.loc[:, window.notna().sum() >= 60]  # not listed long enough: no forecast that year
        held = [t for t in names if t in window.columns]
        size = cap.loc[d, [picked[names.index(t)] for t in held]].fillna(0).to_numpy(dtype=float)
        if not held or size.sum() == 0:
            continue
        spy = window["SPY"].pct_change().dropna()
        delta = (spy.mean() * 252 - 12 * cash[d]) / (spy.var() * 252)
        delta = delta if delta >= 0.1 else 2.5  # Ledger's own fallback after a bad market
        cov = optimizer.ledoit_wolf_shrinkage(window[held].pct_change().iloc[1:].to_numpy())
        rows[y] = pd.Series(100 * delta * cov @ (size / size.sum()), index=[picked[names.index(t)] for t in held])
    return pd.DataFrame(rows).T.reindex(index=list(start), columns=picked)

try:
    forecast["Ledger today"] = ledger_forecast()
except Exception as e:
    print(f"  Ledger today is left out: {e}")

# %% The numbers: every stock, year and model in one table
yearly = pd.DataFrame({name: f.reindex(columns=picked).stack(future_stack=True) for name, f in forecast.items()})
yearly["actual"] = actual[picked].stack(future_stack=True)
yearly = yearly.rename_axis(["year", "cik"]).dropna().reset_index()  # the same stocks and years for every model
yearly.insert(1, "ticker", yearly["cik"].map(name_of))
yearly = yearly.drop(columns="cik")
if yearly.empty:
    sys.exit("these stocks have no year with a forecast from every model")
shown = [m for m in COLORS if m in forecast]
basket = yearly.groupby("year")[shown + ["actual"]].mean()

print("\nAll stocks together, equal weights, % a year")
print(basket.T.assign(average=lambda t: t.mean(axis=1)).round(0).astype(int).to_string())
miss = pd.DataFrame({"the basket": basket[shown].sub(basket["actual"], axis=0).abs().mean(),
                     "each stock": yearly[shown].sub(yearly["actual"], axis=0).abs().mean()})
print("\nAverage miss, in points a year")
print(miss.round(1).to_string())

# %% Helpers for the charts
os.makedirs(OUT, exist_ok=True)
plt.rcParams.update({"font.size": 10, "text.color": INK, "axes.titlesize": 11, "axes.titlelocation": "left"})

def style(ax, percent=True):
    ax.set_axisbelow(True)
    ax.grid(axis="y", color=GRID, lw=0.8)
    ax.tick_params(colors=SOFT, length=0)
    for side in ax.spines.values():
        side.set_visible(False)
    if percent:
        ax.yaxis.set_major_formatter(lambda v, _: f"{v:.0f}%")

def bars_and_lines(ax, data, models, low, high):
    """Gray bars = what happened, lines = forecasts. A bar or point beyond the edge gets its value written there."""
    years = list(data.index)
    ax.bar(years, data["actual"], width=0.62, color=GRAY, label="actual")
    for m in models:
        ax.plot(years, data[m], color=COLORS[m], lw=2, marker="o", ms=4, label=m)
    ax.axhline(0, color=GRAY, lw=1)
    ax.set_ylim(low, high)
    ax.set_xlim(min(start) - 0.7, max(start) + 0.7)  # the same years everywhere, also for a recent listing
    ax.set_xticks(list(start)[::3])
    for y in years:
        top = data.loc[y, ["actual"] + models].max()
        if top > high:
            ax.text(y + 0.45, high, f"{top:.0f}%", va="top", fontsize=9,
                    bbox={"facecolor": "white", "edgecolor": "none", "pad": 1.5})
    style(ax)

def finish(fig, title, note, file, handles=None, columns=4):
    height = fig.get_figheight()  # titles and notes sit a fixed number of inches from the edges
    fig.suptitle(title, x=0.03, y=1 - 0.12 / height, ha="left", va="top", fontsize=14, fontweight="bold")
    if handles:
        fig.legend(*handles, loc="upper left", bbox_to_anchor=(0.02, 1 - 0.45 / height), ncol=columns, frameon=False)
    fig.text(0.03, 0.12 / height, note, color=SOFT, fontsize=9)
    fig.tight_layout(rect=(0, 0.35 / height, 1, 1 - (0.6 if handles else 0.25) / height))
    fig.savefig(f"{OUT}/{file}", dpi=150, facecolor="white")
    print(f"  saved {OUT}/{file}")
    if "ipykernel" in sys.modules:
        plt.show()
    plt.close(fig)

def limits(data, models):
    """One scale for all panels. A single extreme year may run off the top instead of flattening everything else."""
    values = data[["actual"] + models].to_numpy().ravel()
    usual, highest = max(60, 1.5 * np.quantile(values, 0.97)), np.max(values)
    return min(-10, 1.1 * np.min(values)), usual if highest > 1.5 * usual else 1.1 * highest

note = "Calendar-year returns. Each forecast was made at the end of the year before. "
print("\ncharts:")

# %% Chart 1: every model for the whole basket, one panel each
fig, axes = plt.subplots((len(shown) + 1) // 2, 2, figsize=(10, 2.9 * ((len(shown) + 1) // 2) + 0.8), squeeze=False)
low, high = limits(basket, shown)
for ax, m in zip(axes.flat, shown):
    bars_and_lines(ax, basket, [m], low, high)
    ax.set_title(f"{m}: misses by {miss.loc[m, 'the basket']:.1f} points a year")
for ax in list(axes.flat)[len(shown):]:
    ax.set_visible(False)
finish(fig, f"Forecast (line) and actual return (bars): {', '.join(names[:6])}{' ...' if len(names) > 6 else ''}",
       note + "All stocks together, equal weights.", "1_basket_by_model.png")

# %% Chart 2: stock by stock, the main models only
main = [m for m in ("E_r", "adjusted", "Ledger today") if m in shown]
tickers = list(dict.fromkeys(yearly["ticker"]))[:10]
rows = (len(tickers) + 1) // 2
fig, axes = plt.subplots(rows, 2, figsize=(10, 2.9 * rows + 1.3), squeeze=False)
low, high = limits(yearly, main)
for ax, t in zip(axes.flat, tickers):
    bars_and_lines(ax, yearly[yearly["ticker"] == t].set_index("year"), main, low, high)
    ax.set_title(t)
for ax in list(axes.flat)[len(tickers):]:
    ax.set_visible(False)
finish(fig, "Forecast and actual return, stock by stock", note, "2_by_stock.png", axes[0, 0].get_legend_handles_labels())

# %% Chart 3: is this basket typical? The same miss for thousands of random baskets
rng = np.random.default_rng(1)
draws = np.array([rng.choice(len(large), 5, replace=False) for _ in range(N_BASKETS)])
truth = actual[large].to_numpy(dtype=float)
accuracy = {}
for m in [m for m in shown if m != "Ledger today"]:  # Ledger would need daily prices for all 1,000 stocks
    f = forecast[m][large].to_numpy(dtype=float)
    accuracy[m] = {
        "miss": np.abs(f[:, draws].mean(axis=2) - truth[:, draws].mean(axis=2)).mean(),
        "ranking": np.mean([pd.Series(f[i]).corr(pd.Series(truth[i]), method="spearman") for i in range(len(f))])}
accuracy = pd.DataFrame(accuracy).T
print(f"\n{N_BASKETS} random baskets of 5 from the 1,000 largest stocks")
print(accuracy.round(2).to_string())

fig, axes = plt.subplots(1, 2, figsize=(10, 3.9))
for ax, column, title, form in ((axes[0], "miss", "Average miss, points a year (lower is better)", "{:.1f}"),
                                (axes[1], "ranking", "Ranks stocks correctly? (0 = chance, 1 = perfect)", "{:+.2f}")):
    values = accuracy[column][::-1]
    ax.barh(values.index, values, height=0.6, color=[COLORS[m] for m in values.index])
    for i, v in enumerate(values):
        ax.annotate(form.format(v), (max(v, 0), i), xytext=(5, 0), textcoords="offset points", va="center")
    ax.axvline(0, color=GRAY, lw=1)
    ax.set_title(title)
    style(ax, percent=False)
    ax.grid(False)
    ax.set_xticks([])
    ax.tick_params(axis="y", colors=INK)
    ax.margins(x=0.18)
if accuracy["ranking"].abs().max() < 0.25:
    axes[1].set_xlim(-0.25, 0.25)
finish(fig, f"The same test on {N_BASKETS:,} random baskets of 5",
       f"{min(start)} to {max(start)}. Companies that failed are missing from the data, so actual returns look better than they were.",
       "3_accuracy.png")

# %% Chart 4: what today's forecast is made of
now = E_r.index.max()
p = R.hist_shrinkage.loc[now]  # the premiums behind the newest E_r
z = R.factors[R.factors.date == now].set_index("cik").reindex(picked)[R.fcols]
label = {"quality_z": "quality", "risk_z": "risk", "size_z": "size", "value_z": "value", "momentum_z": "momentum"}
parts_er = (1200 * z.mul(p[R.fcols], axis=1)).rename(columns=label)
parts_er.insert(0, "average stock", 1200 * p["constant"])
parts_adj = pd.DataFrame({"cash": 1200 * cash[now], "beta x market": 1200 * beta.loc[now, picked] * market_premium[now],
                          "factor tilt": 1200 * tilt.loc[now, picked]})
for t in (parts_er, parts_adj):
    t.index = names
today = pd.concat({"E_r": parts_er.dropna(), "adjusted": parts_adj.dropna()}, axis=1)
print(f"\nWhat the forecasts of {now:%B %Y} are made of, % a year (12 x the monthly number)")
for m in ("E_r", "adjusted"):
    print(today[m].assign(total=today[m].sum(axis=1)).round(1).to_string(), "\n")

part_colors = {"average stock": GRAY, "cash": GRAY, "beta x market": "#f2a600", "factor tilt": "#257de0", "quality": "#257de0",
               "risk": "#f47230", "size": "#00b894", "value": "#f2a600", "momentum": "#ee7fac"}
fig, axes = plt.subplots(1, 2, figsize=(max(10, 1.1 * len(names) + 5), 5), sharey=True)
for ax, m in zip(axes, ("E_r", "adjusted")):
    t = today[m]
    up, down = np.zeros(len(t)), np.zeros(len(t))
    for part in t.columns:  # what adds goes above zero, what subtracts goes below
        v = t[part].to_numpy(dtype=float)
        ax.bar(t.index, v, bottom=np.where(v >= 0, up, down), width=0.6, color=part_colors[part], edgecolor="white", lw=1.2, label=part)
        up, down = up + np.maximum(v, 0), down + np.minimum(v, 0)
    for i, total in enumerate(t.sum(axis=1)):
        ax.annotate(f"{total:.1f}%", (i, up[i]), xytext=(0, 4), textcoords="offset points", ha="center", fontweight="bold")
    ax.axhline(0, color=SOFT, lw=1)
    ax.set_title(f"{m} (total in bold)")
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.08), ncol=3, frameon=False)
    ax.margins(y=0.1)
    style(ax)
    ax.tick_params(axis="x", colors=INK)
finish(fig, f"What each forecast is made of, {now:%B %Y}", "% a year, 12 x the monthly number. Parts below zero lower the total.",
       "4_what_it_is_made_of.png")
