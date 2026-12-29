"""Hand-checked example for the Phase 4/5 code: 5 stocks x 3 months, compared with numbers worked out on paper, then
sanity checks on the real panel. Exits non-zero if anything is off.

Usage: .venv/bin/python toy_check.py

month_ols, rank_corr and oos_slope skip months with too few stocks (100, 30, 100). To test them unchanged, each toy
stock is repeated 20 times: copying every row equally changes neither an OLS slope nor a rank correlation.
"""
import sys
import tempfile

import numpy as np
import pandas as pd

import etf_scores
import live_record
import market
import model_file
import optimizer
import portfolio
import regression as R
import share_classes
import validation as v
from regression import coefficients, factors, fcols, month_ols, nw_se

failed = []


def check(name, got, want, tol=1e-9):
    ok = np.allclose(np.asarray(got, dtype=float), np.asarray(want, dtype=float), atol=tol, rtol=0)
    print(f"{'ok  ' if ok else 'FAIL'} {name}: got {np.round(np.asarray(got, dtype=float), 4)}, by hand {np.round(want, 4)}")
    if not ok:
        failed.append(name)


def check_true(name, ok, detail):
    print(f"{'ok  ' if ok else 'FAIL'} {name}: {detail}")
    if not ok:
        failed.append(name)


## ---------- the toy panel ----------
# Quality and size are at right angles (sum of q*s = 0) and both have mean 0, so each OLS slope is just
# sum(x * r) / sum(x^2), with sum(q^2) = 10 and sum(s^2) = 14. The other three factors are 0.
q = [-2, -1, 0, 1, 2]
s = [2, -1, -2, -1, 2]
dates = pd.to_datetime(["2020-01-31", "2020-02-29", "2020-03-31"])
returns = [[1, 2, 3, 4, 5],   # rises with quality
           [5, 4, 3, 2, 1],   # falls with quality
           [2, 1, 4, 3, 5]]   # mostly rises
x = [q, q, [2, -1, 0, 1, -2]]  # month 3: stocks 1 and 5 swap places
caps = [1, 1, 1, 1, 3]

toy = pd.concat([pd.DataFrame({"date": d, "cik": [1, 2, 3, 4, 5], "x": x[i], "quality_z": q, "size_z": s, "risk_z": 0,
                               "value_z": 0, "momentum_z": 0, v.RET: returns[i], "market_cap": caps})
                 for i, d in enumerate(dates)], ignore_index=True)
big = pd.concat([toy.assign(cik=toy.cik + 10 * k) for k in range(20)], ignore_index=True)

print("--- toy: 5 stocks x 3 months ---")

# OLS. Month 1: q*r = -2-2+0+4+10 = 10 -> 10/10 = 1;  s*r = 2-2-6-4+10 = 0 -> 0;  constant = mean = 3
#      Month 2: q*r = -10-4+0+2+2 = -10 -> -1;         s*r = 10-4-6-2+2 = 0 -> 0;  constant 3
#      Month 3: q*r = -4-1+0+3+10 = 8 -> 0.8;          s*r = 4-1-8-3+10 = 2 -> 2/14;  constant 3
b = big.groupby("date").apply(month_ols)
check("OLS constant", b["constant"], [3, 3, 3])
check("OLS quality", b["quality_z"], [1, -1, 0.8])
check("OLS size", b["size_z"], [0, 0, 2 / 14])

# Newey-West, 1 lag, on [1, 2, 6]: mean 3, deviations -2, -1, 3. Variance = 14/3, lag-1 = (2 - 3)/3 = -1/3 with
# weight 1/2 counted twice -> 14/3 - 1/3 = 13/3. Standard error = sqrt(13/3 / 3) = sqrt(13)/3
check("Newey-West se", nw_se(pd.Series([1.0, 2.0, 6.0]), L=1), np.sqrt(13) / 3)

# IC = 1 - 6 * sum(d^2) / (5 * 24). Month 3: x ranks 5,2,3,4,1 vs return ranks 2,1,4,3,5 ->
# d = 3,1,-1,1,-4 -> sum d^2 = 28 -> 1 - 168/120 = -0.4
check("IC per month", v.ic_series(big, "x"), [1, -1, -0.4])
check("ic_table mean IR", v.ic_table(big, ["x"]).loc["x", "ic_ir"], (-0.4 / 3) / np.std([1, -1, -0.4], ddof=1))

# One stock per quintile. Month 3: Q5 is stock 1 (return 2), Q1 is stock 5 (return 5) -> -3
ew = v.quintile_returns(toy, "x")
check("quintile returns month 1", ew.iloc[0][[1, 2, 3, 4, 5]], [1, 2, 3, 4, 5])
check("Q5-Q1", ew["Q5-Q1"], [4, -4, -3])
# Value-weighted needs 2 stocks in a quintile: 10 stocks, x = 1..10. Q5 = the last two, returns 9 and 10 with
# caps 1 and 3 -> (9 + 30)/4 = 9.75. Q1 = returns 1 and 2 with caps 1 and 1 -> 1.5
ten = pd.DataFrame({"date": dates[0], "cik": range(10), "x": range(1, 11), v.RET: np.arange(1.0, 11.0),
                    "market_cap": [1] * 9 + [3]})
check("Q5-Q1 value-weighted", v.quintile_returns(ten, "x", weight="market_cap")["Q5-Q1"], [9.75 - 1.5])

# Q1 and Q5 keep their stock into month 2 (0) and swap it in month 3 (1) -> average 0.5
check("turnover Q1, Q5", v.turnover(toy, "x")[["Q1", "Q5"]], [0.5, 0.5])

# E_r = 3 + 2q, so the slope is half the quality slope above
er = big[["date", "cik"]].assign(E_r=3 + 2 * big.quality_z)
slopes, _, _ = v.oos_slope(er, big)
check("out-of-sample slope", slopes, [0.5, -0.5, 0.4])

## ---------- sanity on the real panel ----------
print("\n--- real panel ---")
f = factors.assign(same=factors[v.RET], noise=np.random.default_rng(0).normal(size=len(factors)))
ic_self = v.ic_series(f, "same").dropna()
check_true("IC of the return with itself is 1", np.allclose(ic_self, 1), f"min {ic_self.min():.4f}")
t = v.ic_table(f, ["noise", "size_z"])
check_true("IC of random noise", abs(t.loc["noise", "t"]) < 2, f"t = {t.loc['noise', 't']:.2f}")
_, vif = v.corr_and_vif(f, fcols)
check_true("every VIF >= 1", (vif >= 1).all(), f"min {vif.min():.2f}")
ew = v.quintile_returns(f, "size_z")
by_date = f.dropna(subset=["size_z", v.RET]).groupby("date")[v.RET].mean()
gap = (ew[[1, 2, 3, 4, 5]].mean(axis=1) - by_date).abs().max()
check_true("mean of the 5 quintiles = mean return", gap < 5e-4, f"largest gap {gap:.6f}")

# Reported, not enforced: rank IC and OLS can disagree when a few big winners drive the mean (see ROADMAP Phase 5)
print(f"note size: mean IC {t.loc['size_z', 'mean']:+.4f} (t {t.loc['size_z', 't']:.2f}), "
      f"mean regression premium {coefficients['size_z'].mean():+.4f}")

# etf_scores.py: a fund is the weighted average of the stocks it holds; GOOG takes GOOGL's score, ZZZ has none
toy_er = pd.Series({"GOOGL": 0.010, "BRK-B": 0.020, "AAA": 0.005})
fund = pd.DataFrame({"ticker": ["GOOGL", "GOOG", "BRK.B", "AAA", "ZZZ"], "weight": [30, 20, 20, 20, 10],
                     "name": ["ALPHABET INC CL A", "ALPHABET INC CL C", "BERKSHIRE HATHAWAY INC", "AAA CORP", "ZZZ CORP"]})
got = etf_scores.score_fund(fund, toy_er)
check("ETF score", got["E_r"], (50 * 0.010 + 20 * 0.020 + 20 * 0.005) / 90)
check("ETF coverage", got["coverage"], 0.9)
check_true("ETF below the coverage limit has no score", etf_scores.score_fund(fund, toy_er, whole=120)["E_r"] is None,
           "90 of 120 = 75%")

## ---------- the second model, the optimizer and the portfolio tool ----------
print("\n--- second model ---")
# Weighted least squares: 5 stocks, caps make the weights 1,1,1,1,3 (the "sqrt_cap" column). Two groups: x = 0 for stocks 1-2
# (returns 1, 3 -> mean 2), x = 1 for 3-5 (returns 2, 4, 7 with weights 1, 1, 3 -> 27/5 = 5.4). Constant 2, slope 3.4
wls = pd.concat([pd.DataFrame({"date": dates[0], "x": [0, 0, 1, 1, 1], "y": [1.0, 3, 2, 4, 7], "w": [1, 1, 1, 1, 3]})] * 20)
check("weighted OLS", R.fit_months(wls, ["x"], "y", "w").iloc[0], [2, 3.4])

# Shrinkage: ours is 1% with se 0.2%, the anchor 0.4% with se 0.1%: weight on ours = 0.01 / (0.01 + 0.04) = 0.2 -> 0.52%
idx = pd.date_range("2000-01-31", periods=60, freq="ME")
known = pd.DataFrame({"a": np.tile([0.0, 2.0], 30)}, index=idx)
s = nw_se(known["a"].iloc[:59])
pr = R.shrunk_premiums(known, ["a"], pd.DataFrame({"a": 0.4}, index=idx), pd.DataFrame({"a": s / 2}, index=idx))
check("shrunk premium", pr["a"].iloc[-1], 0.2 * known["a"].iloc[:59].mean() + 0.8 * 0.4)

# Alpha: IC 0.02, two stocks with caps 3 and 1, scores 1 and -1, monthly volatility 10% and 20%. VOO's score = 0.5.
# Raw: 0.02 x 0.10 x 0.5 = 0.0010 and 0.02 x 0.20 x -1.5 = -0.0060; VOO's average = (0.0030 - 0.0060)/4 = -0.00075
one = lambda a: pd.DataFrame([a], index=dates[:1], columns=[1, 2], dtype=float)
al = R.alphas(one([1, -1]), one([0.10, 0.20]), one([3, 1]), pd.Series([0.02], index=dates[:1]))
check("alpha", al.iloc[0], [0.00175, -0.00525])
check("VOO's own alpha", market.weighted(al, one([3, 1])), [0])

# No look-ahead: change every return from 2024 on, and no score up to then may move
late = factors.assign(**{v.RET: factors[v.RET].where(factors.date < "2024-01-01", -factors[v.RET])})
late_df = R.df.assign(ret_fwd=R.df.ret_fwd.where(R.df.date < "2024-01-01", -R.df.ret_fwd))
moved, *_ = R.second_model(late, late_df)
both = R.er2.merge(moved, on=["date", "cik"])
gap = (both.alpha_x - both.alpha_y).abs()
check_true("future returns do not change past alphas", gap[both.date <= "2024-01-31"].max() < 1e-12 < gap[both.date > "2024-02-01"].max(),
           f"largest change before {gap[both.date <= '2024-01-31'].max():.1e}, after {gap[both.date > '2024-02-01'].max():.1e}")

print("\n--- optimizer ---")
# Two assets, no correlation, volatility 20% and 10%, excess return 8% and 3%: best weights go as mu/variance = 2 : 3
cov2 = np.diag([0.04, 0.01])
w2, _ = optimizer.max_sharpe(np.array([0.08, 0.03]), cov2, upper=1, gamma=0)
check("two assets, closed form", w2, [0.4, 0.6], tol=1e-4)
rng = np.random.default_rng(1)
voo_r = rng.normal(0.0004, 0.01, 750)
R3 = np.column_stack([voo_r * 1.3 + rng.normal(0, 0.015, 750), voo_r * 0.7 + rng.normal(0, 0.01, 750), voo_r])
lw = optimizer.ledoit_wolf_shrinkage(R3)
check("risk matrix keeps every holding's own swings", np.diag(lw), R3.var(axis=0) * 252)
beta3 = np.cov(R3.T)[:, 2] / R3[:, 2].var(ddof=1)
close = [optimizer.pulled_beta(R3[:, i], voo_r) for i in (0, 1)]
check_true("beta from prices, pulled toward 1", beta3[0] > close[0] > 1 > close[1] > beta3[1], f"{beta3[:2].round(3)} -> {np.round(close, 3)}")

# A made-up model: market premium 6%, two scored stocks (AAA has a second share class), a fund and an unscored stock
toy_model = {"premium": 0.06, "cash": 0.04, "same_company": {"AAAB": "AAA"},
             "stocks": {"AAA": {"beta": 1.0, "tilt": 0.0, "industry": "Chips"}, "BBB": {"beta": 1.5, "tilt": -0.01, "industry": "Banks"}, "NEW": {"beta": None, "tilt": None, "industry": "Banks"}, "HALF": {"beta": 0.9, "tilt": None, "industry": "Banks"}},
             "funds": {"VOO": {"beta": 1.0, "tilt": 0.0, "holdings": {"AAA": 0.05, "AAAB": 0.03}, "industries": {"Chips": 0.5, "Other": 0.5}},
                       "FND": {"beta": 1.1, "tilt": 0.0, "holdings": {"AAA": 0.2}, "industries": {"Chips": 1.0}}}}
one = optimizer.bundle_market({"SPY": 0.3, "AAA": 0.4, "VOO": 0.1, "FXAIX": 0.2})
check("S&P 500 funds are one position", [one["VOO"], one["AAA"], len(one)], [0.6, 0.4, 2])
check("no market fund held: VOO is there with 0", optimizer.bundle_market({"AAA": 1.0})["VOO"], 0)
names = ["AAA", "BBB", "NEW", "FND", "GOLD", "VOO"]
R6 = np.column_stack([voo_r * b + rng.normal(0, 0.01, 750) for b in (1, 1.5, 1.2, 1.1, 0.1)] + [voo_r])
a6 = optimizer.assemble(names, R6, toy_model)
check("expected return = beta x premium + tilt", a6["mu"][[0, 1, 3, 5]], [0.06, 0.08, 0.066, 0.06])
check("past gains do not change it", optimizer.assemble(names, R6 + 0.01, toy_model)["mu"], a6["mu"])
check("no score: tilt 0", a6["tilt"][[2, 4]], [0, 0])
half = optimizer.assemble(["HALF", "VOO"], R6[:, [2, 5]], toy_model)
check("a beta without a score is still used", [half["beta"][0], half["tilt"][0]], [0.9, 0])
check_true("only known single stocks move", list(a6["movable"]) == [True, True, True, False, False, False], "funds and gold are fixed")
check("two share classes inside VOO count together", a6["look"][0, 5], 0.08)
held6 = np.array([0.20, 0.10, 0.10, 0.10, 0.05, 0.45])
part = [a6["voo"], a6["movable"], a6["look"]]
w6, ok6, _ = optimizer.suggest(held6, a6["mu"], a6["cov"], *part, voo_share=0.60, cap=0.15)
check("VOO gets the share asked for, funds and gold stay", [w6[5], w6[3], w6[4], w6.sum()], [0.60, 0.10, 0.05, 1])
check_true("limit counts what funds hold", ok6 and w6[0] + 0.60 * 0.08 + 0.10 * 0.2 < 0.15 + 1e-6, f"{w6[0]:.3f} direct + 0.068 in funds")
_, _, note = optimizer.suggest(held6, a6["mu"], a6["cov"], *part, cap=0.05)
check_true("an impossible limit is raised, and said", len(note) == 1 and "was used" in note[0], note[0])
w7, ok7, _ = optimizer.suggest(held6, a6["mu"], a6["cov"], *part, cap=0.5, max_trade=0.03)
check("trading limit is respected", [np.abs(w7 - held6).sum() / 2, w7.sum(), w7[5]], [0.03, 1, 0.45], tol=1e-5)
real_solver = optimizer.max_sharpe
optimizer.max_sharpe = lambda *x, **k: (x[0] * 0, False)
w8, ok8, _ = optimizer.suggest(held6, a6["mu"], a6["cov"], *part)
optimizer.max_sharpe = real_solver
check("no solution: today's weights, not equal ones", w8 if not ok8 else w8 * 0, held6)
two = optimizer.assemble(["AAA", "AAAB", "BBB", "NEW", "VOO"], R6[:, [0, 1, 2, 3, 5]], toy_model)
check_true("a second share class is a stock too", bool(two["movable"][1]) and two["source"][1] == "model", "AAAB uses AAA's numbers")
w9, _, _ = optimizer.suggest(np.full(5, 0.2), two["mu"], two["cov"], two["voo"], two["movable"], two["look"], cap=0.30, company=two["company"])
check_true("share classes held directly share one limit", w9[0] + w9[1] + 0.2 * 0.08 < 0.30 + 1e-6, f"{w9[0] + w9[1]:.3f} direct + 0.016 in VOO")
own5 = np.array([0.05, np.nan, np.nan, np.nan, np.nan])  # your own limit on one class: the other gets what is left of the 30%
w9b, ok9b, note9b = optimizer.suggest(np.full(5, 0.2), two["mu"], two["cov"], two["voo"], two["movable"], two["look"], cap=0.30, company=two["company"], ceiling=own5)
check_true("also when one class has its own limit", ok9b and not note9b and w9b[0] < 0.05 + 1e-6 and w9b[0] + w9b[1] + 0.2 * 0.08 < 0.30 + 1e-6, f"{w9b[0]:.3f} + {w9b[1]:.3f} direct + 0.016 in VOO")
turned = model_file.same_company({"UA": {}, "GOOGL": {}})
check_true("share classes point at the one in the model", turned["UAA"] == "UA" and "UA" not in turned and turned["GOOG"] == "GOOGL", "UAA -> UA, GOOG -> GOOGL")
nothing = np.full(6, np.nan)
least, most = nothing.copy(), nothing.copy()
least[1], most[0] = 0.12, 0.05
w10, ok10, _ = optimizer.suggest(held6, a6["mu"], a6["cov"], *part, cap=0.30, floor=least, ceiling=most)
check_true("limits set per ticker", ok10 and w10[1] > 0.12 - 1e-6 and w10[0] < 0.05 + 1e-6, f"AAA {w10[0]:.3f} (most 0.05), BBB {w10[1]:.3f} (least 0.12)")
chips = [("Chips", np.array([1, 0, 0, 1, 0, 0.5]), 0.0, 0.38)]  # 0.10 fund + 0.225 in VOO are fixed, so 0.055 is left for AAA
w11, ok11, _ = optimizer.suggest(held6, a6["mu"], a6["cov"], *part, cap=0.30, groups=chips)
check_true("sector limit counts funds", ok11 and w11[0] < 0.055 + 1e-6, f"AAA {w11[0]:.3f}, room 0.055")
_, ok12, _ = optimizer.suggest(held6, a6["mu"], a6["cov"], *part, cap=0.30, groups=[("Chips", chips[0][1], 0.0, 0.2)])
check_true("limits that cannot be met: no suggestion", not ok12, "a 20% sector limit with 32.5% fixed in funds")
check("shares of risk add up", portfolio.risk_share(held6, a6["cov"]).sum(), 1)
check("industries, counting funds", portfolio.industries(held6, names, toy_model, a6["cov"]).loc["Chips", "with funds %"], 100 * (0.2 + 0.1 + 0.45 / 2))

print("\n--- share classes and live record ---")
page = """<table><tr><th>Cover</th><th>x</th></tr><tr><td>Common Class A [Member]</td><td> </td></tr><tr><td>Entity Listings
[Line Items]</td><td> </td></tr><tr><td>Entity Common Stock, Shares Outstanding</td><td>1,000</td></tr><tr><td>Common Class B [Member]</td><td></td></tr>
<tr><td>Entity Common Stock, Shares Outstanding</td><td>500</td></tr></table>"""
check("classes, one row each", share_classes.cover_shares(page)[0], 1500)
check("Berkshire's A shares count 1,500 times", share_classes.cover_shares(page, 1067983)[0], 1_500_500)
page = """<table><tr><th>Cover</th><th>Dec. 31, 2014</th><th>Feb. 1, 2015 Class A [Member]</th><th>Feb. 1, 2015 Class B [Member]</th></tr>
<tr><td>Entity Common Stock, Shares Outstanding</td><td> </td><td>70</td><td>30</td></tr></table>"""
check("classes, one column each", share_classes.cover_shares(page), [100, 2])
frame = pd.DataFrame({"cik": 7, "date": pd.to_datetime(["2020-01-31", "2020-02-29", "2020-03-31", "2021-06-30"]),
                      "shares": [np.nan, np.nan, 9.0, np.nan], "shares_filed": pd.to_datetime([None, None, "2020-03-01", None])})
covers = pd.DataFrame({"cik": 7, "filed": pd.to_datetime(["2020-02-10"]), "shares": [5.0]})
got, _ = share_classes.fill(frame, covers)  # not before the filing, not over the feed's own count, not after a year
check("cover count used only when public", got.shares.fillna(-1), [-1, 5, 9, -1])
with tempfile.TemporaryDirectory() as d:
    month = pd.DataFrame({"date": dates[0], "cik": range(200), "ticker": "T", "E_r": np.arange(200.0),
                          "score_voo": np.arange(200.0), "score_mix": -np.arange(200.0)})
    live_record.save(month, folder=d)
    _, again = live_record.save(month.assign(E_r=0.0), folder=d)
    real = pd.DataFrame([np.arange(200.0)], index=dates[:1])
    check_true("a saved month is never overwritten", not again, "second save refused")
    check("live record graded", live_record.grade(real, real >= 0, folder=d).iloc[0], [1, 1, -1])

print(f"\n{len(failed)} failed" + (f": {failed}" if failed else ""))
sys.exit(1 if failed else 0)
