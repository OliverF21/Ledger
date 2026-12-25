from factor_z import factors
import pandas as pd
from z_score import df, z_score
import numpy as np
import academic

## merge with return data
factors = factors.merge(df[["date","cik","ret_fwd"]], on=["date","cik"], how="left")

## winsorize return
lo = 0.01
hi = 0.99

def clip(x):
    return x.clip(lower=x.quantile(lo), upper=x.quantile(hi))

factors["winsor_ret_fwd"] = factors.groupby("date")["ret_fwd"].transform(clip)
factors = factors.drop(["ret_fwd"], axis=1)

# define factors separate from return
fcols = ["quality_z","risk_z","size_z","value_z","momentum_z"]

## define function to run OLS for each month
def month_ols(g):
    g = g.dropna(subset = fcols + ["winsor_ret_fwd"])## drop na in factors and return
    if len(g) < 100:
        return pd.Series(np.nan, index=["constant"] + fcols)
    X = np.column_stack([np.ones(len(g)),g[fcols].to_numpy()])## stack ones and factors into one matrix, side by side
    y = g["winsor_ret_fwd"].to_numpy()## return as the dependent variable, winsorized
    b, *_ = np.linalg.lstsq(X, y, rcond=None)
    return pd.Series(b, index=["constant"] + fcols)## return the coefficients as a series

coefficients = factors.groupby("date").apply(month_ols)

premium = coefficients.rolling(60,min_periods=36).mean()

print(premium)

# Newey West adjustment
last = coefficients.dropna().tail(60)
current_premium = last.mean()

def nw_se(series, L=4):
    x = series.to_numpy()
    dev = x - x.mean()
    T = len(dev)
    var = (dev @ dev)/T
    for lag in range(1, (L+1)):
        w = 1 - lag / (L+1)
        var += 2 * w * (dev[lag:] @ dev[:-lag]) / T
    return np.sqrt(var/T)   ## return the standard error

se = last.apply(nw_se)
tstat = current_premium / se
print(tstat)

##shrinkage 
long_run = coefficients.mean()
lam = np.minimum(1,np.log1p(tstat.abs())/np.log(3)) 
shrinkage = lam * current_premium + (1-lam) * long_run  ## only the constant keeps this formula

## factors: shrink toward the long-run academic premium, weighted by certainty
## weight on our own premium = academic se^2 / (academic se^2 + our se^2): the noisier ours is, the less it counts
base, base_se = academic.base(coefficients, fcols)
now = coefficients.index.max()
weight = base_se.loc[now]**2 / (base_se.loc[now]**2 + se[fcols]**2)
shrinkage[fcols] = weight * current_premium[fcols] + (1-weight) * base.loc[now]
print(weight)
print(shrinkage)

#calculate expected returns 
latest = factors.loc[factors.date == factors.date.max(), ["date", "cik", "ticker"] + fcols].copy()
latest["expected_return"] = (
    shrinkage["constant"]
    + latest[fcols].mul(shrinkage[fcols], axis=1).sum(axis=1, min_count=len(fcols))
)

## expected-return history for the out-of-sample test (validation.py step 7)
## ex ante: the premium used at date t only uses coefficients dated t-1 or earlier
## (the coefficient dated t needs ret_fwd from t to t+1, not known at t)
valid = coefficients.dropna()
def known_at(stat):
    return stat.reindex(coefficients.index).ffill().shift(1)

hist_premium = known_at(valid.rolling(60, min_periods=36).mean())
hist_t = known_at(valid.rolling(60, min_periods=36).apply(lambda s: s.mean() / nw_se(s), raw=False))
hist_long_run = known_at(valid.expanding(36).mean())
hist_lam = np.minimum(1, np.log1p(hist_t.abs()) / np.log(3))
hist_shrinkage = hist_lam * hist_premium + (1 - hist_lam) * hist_long_run  # only the constant keeps this formula
hist_se = (hist_premium / hist_t).abs()[fcols]
hist_weight = base_se**2 / (base_se**2 + hist_se**2)
hist_shrinkage[fcols] = hist_weight * hist_premium[fcols] + (1 - hist_weight) * base

p = hist_shrinkage.loc[factors.date, ["constant"] + fcols].to_numpy()
er = factors[["date", "cik", "ticker"]].copy()
er["E_r"] = p[:, 0] + (factors[fcols].to_numpy() * p[:, 1:]).sum(axis=1)  # NaN if any factor or premium is missing
er = er.dropna(subset=["E_r"])
er.to_parquet("expected_returns.parquet", index=False)
coefficients.to_parquet("coefficients.parquet")


##########################################################################################################################
## Second model, run next to the first: return ABOVE VOO instead of plain return. E_r above is not changed by any of this.
##   target    return minus beta x VOO, so the premiums no longer mix "good company" with "moves more than the market"
##   weights   sqrt(market cap) per stock, so thousands of tiny stocks do not decide the premiums
##   value     earnings and cash flow only (value2_z)
## The rest is the same: monthly OLS, 60 months, Newey-West, shrinkage toward the academic premiums (also net of the market).

import market

fcols2 = ["quality_z","risk_z","size_z","value2_z","momentum_z"]
MAX_IC = 0.04           # no monthly stock model is trusted beyond this
N_LARGE = 1000          # the IC is measured on stocks people hold

def fit_months(frame, cols, target, weight):
    """month_ols with a weight per stock: rows are multiplied by sqrt(weight), the standard way to weight least squares."""
    def one(g):
        if len(g) < 100:
            return pd.Series(np.nan, index=["constant"] + cols)
        w = np.sqrt(g[weight].to_numpy())
        X = np.column_stack([np.ones(len(g)), g[cols].to_numpy()])
        b, *_ = np.linalg.lstsq(X * w[:, None], g[target].to_numpy() * w, rcond=None)
        return pd.Series(b, index=["constant"] + cols)
    months = pd.Index(sorted(frame["date"].unique()), name="date")
    return frame.dropna(subset=cols + [target, weight]).groupby("date").apply(one).reindex(months)

def shrunk_premiums(coefs, cols, anchor, anchor_se):
    """Premiums known at each date: our 60-month mean, pulled toward the anchor by certainty (as hist_shrinkage above)."""
    valid = coefs[cols].dropna()
    known = lambda x: x.reindex(coefs.index).ffill().shift(1)
    ours = known(valid.rolling(60, min_periods=36).mean())
    t = known(valid.rolling(60, min_periods=36).apply(lambda s: s.mean() / nw_se(s), raw=False))
    w = anchor_se**2 / (anchor_se**2 + (ours / t)**2)
    return w * ours + (1 - w) * anchor

def equal_mix(anchor):
    """The other anchor: quality, value, momentum and calm (minus risk) count the same, size not at all. Its size is the
    average of the academic premiums, so only the proportions differ."""
    sign = pd.Series({"quality_z": 1, "risk_z": -1, "size_z": 0, "value2_z": 1, "momentum_z": 1})
    level = anchor.drop(columns="size_z").abs().mean(axis=1)
    return pd.DataFrame({k: sign[k] * level for k in anchor.columns})

def scores(frame, premium, cols):
    """Prediction of the return above VOO, as a z-score per date."""
    p = premium.loc[frame["date"], cols].to_numpy()
    raw = pd.Series((frame[cols].to_numpy() * p).sum(axis=1), index=frame.index)
    return raw.groupby(frame["date"]).transform(z_score)

def earned_ic(score, above, large):
    """How well the score has ranked returns so far: mean monthly rank correlation on large stocks, known at each date,
    cut in half because the past always looks better, and kept between 0 and MAX_IC. 0 until there are 36 months of it."""
    x = score.where(large & above.notna())
    ic = x.rank(axis=1).corrwith(above.where(x.notna()).rank(axis=1), axis=1)
    return (ic.expanding(36).mean().shift(1) / 2).clip(0, MAX_IC).fillna(0), ic

def alphas(score, vol, cap, ic):
    """Expected monthly return beyond beta x VOO = IC x the stock's own monthly volatility x (its score - VOO's score).
    The last line makes VOO's own alpha exactly 0, so a fund's alpha is the weighted average of its stocks' alphas."""
    w = market.voo_weights(cap.where(score.notna() & vol.notna()))
    a = (vol * score.sub(market.weighted(score, w), axis=0)).mul(ic, axis=0)
    return a.sub(market.weighted(a, w), axis=0)

def above_voo(frame, panel):
    """Everything the second model needs, as month x cik tables. frame: factors with winsor_ret_fwd; panel: z_score.df."""
    ret = market.table(frame, "winsor_ret_fwd")
    cap = market.table(panel, "market_cap", like=ret)
    voo = market.weighted(market.table(panel, "ret_fwd", like=ret), market.voo_weights(cap))
    beta = market.betas(ret, voo)
    vol = market.table(panel, "ivol_12m", like=ret) / 12**0.5
    vol = vol.clip(vol.quantile(0.01, axis=1), vol.quantile(0.99, axis=1), axis=0)  # one broken price gave a forecast of -8,900% a year
    return {"ret": ret, "cap": cap, "voo": voo, "beta": beta, "above": ret - beta.mul(voo, axis=0),
            "large": cap.rank(axis=1, ascending=False) <= N_LARGE,
            "vol": vol}

def second_model(frame, panel, anchor="academic"):
    """Returns (one row per stock and date with score_voo, alpha, beta, E_r_voo; monthly coefficients; premiums; IC used)."""
    T = above_voo(frame, panel)
    long = lambda t: t.stack().rename_axis(["date","cik"])
    f = frame.merge(long(T["above"]).rename("above").reset_index(), on=["date","cik"], how="left")
    f = f.merge(long(np.sqrt(T["cap"])).rename("sqrt_cap").reset_index(), on=["date","cik"], how="left")
    coefs = fit_months(f, fcols2, "above", "sqrt_cap")
    A = academic.above_market(academic.load())
    A["value2_z"] = A["value_z"]
    b, b_se = academic.base(coefs, fcols2, A)
    premium = shrunk_premiums(coefs, fcols2, b if anchor == "academic" else equal_mix(b), b_se)
    f["score_voo"] = scores(f, premium, fcols2)
    S = market.table(f, "score_voo", like=T["ret"])
    ic, _ = earned_ic(S, T["above"], T["large"])
    out = f[["date","cik","score_voo"]]
    for name, t in {"alpha": alphas(S, T["vol"], T["cap"], ic), "beta": T["beta"]}.items():
        out = out.merge(long(t).rename(name).reset_index(), on=["date","cik"], how="left")
    # expected return = cash + beta x what the US market has earned above cash since 1963, as known at each date + alpha
    cash = academic.load()["rf"].reindex(ic.index, method="ffill")
    premium_mkt = academic.load()["mkt"].expanding(120).mean().reindex(ic.index, method="ffill")
    out["E_r_voo"] = out["date"].map(cash) + out["beta"] * out["date"].map(premium_mkt) + out["alpha"]
    return out, coefs, premium, ic

er2, coefficients2, premium2, ic2 = second_model(factors, df)
print("second model, premiums now (% per month above VOO):")
print((100 * premium2.iloc[-1]).round(3).to_string())
print(f"earned IC now: {ic2.iloc[-1]:.3f}")
er = er.merge(er2, on=["date","cik"], how="left")
er.to_parquet("expected_returns.parquet", index=False)
