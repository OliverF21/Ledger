from z_score import df, z_score

## Quality
quality = df[["date","cik","ticker","roa_z","cfa_z", "debt_to_assets_z","roa_stability_z"]]
## one measure of ROA/E, other metric of accruals (change in working capital), 
quality["mean_safety"]= quality[["roa_stability_z","debt_to_assets_z"]].mean(axis=1)
quality["quality_raw"]= quality[["roa_z","cfa_z","mean_safety"]].mean(axis=1)
quality["quality_z"] = quality.groupby("date")["quality_raw"].transform(z_score)

quality = quality.drop(["roa_stability_z","debt_to_assets_z","mean_safety"], axis=1)

## Risk
risk = df[["date","cik","ticker","beta_z","vol_12m_z"]]
# another one is skewness of returns (more returns on the left side of the distribution, but bad shocks)
risk["risk_raw"]= risk[["beta_z","vol_12m_z"]].mean(axis=1)
risk["risk_z"] = risk.groupby("date")["risk_raw"].transform(z_score)

## Size
size = df[["date","cik","ticker","size_z"]]


##Value
value = df[["date","cik","ticker","book_to_price_z","earnings_to_price_z","ocf_to_price_z"]]
value["value_raw"]= value[["book_to_price_z","earnings_to_price_z","ocf_to_price_z"]].mean(axis=1)
value["value_z"] = value.groupby("date")["value_raw"].transform(z_score)
## value without book/price, for the second model (regression.py): book/price predicted nothing here
value["value2_raw"]= value[["earnings_to_price_z","ocf_to_price_z"]].mean(axis=1)
value["value2_z"] = value.groupby("date")["value2_raw"].transform(z_score)
value = value.drop(["value2_raw","book_to_price_z","earnings_to_price_z","ocf_to_price_z"], axis=1)

## Momentum
momentum = df[["date","cik","ticker","mom_12_1_z"]]
momentum["momentum_z"] = momentum["mom_12_1_z"]
momentum = momentum.drop(["mom_12_1_z"], axis=1)

## Combine all factors
from functools import reduce
factors = reduce(lambda a, b: a.merge(b.drop(columns="ticker"), on=["date","cik"]), [quality, risk, size, value, momentum])
factors = factors.drop(["quality_raw","risk_raw","value_raw","roa_z","vol_12m_z","beta_z","cfa_z"], axis=1)
