import panel_history



df = panel_history.load()


## Calculate z scores for each variable
def z_score(var):
    lo, hi = var.quantile(0.01), var.quantile(0.99)
    var = var.clip(lo, hi)
    return (var - var.mean())/var.std()

cols = ["roa", "cfa", "debt_to_assets", "book_to_price", "earnings_to_price", "ocf_to_price", "size", "mom_12_1", "beta", "vol_12m", "roa_stability"]
for col in cols: 
    df[col+ "_z"] = df.groupby("date")[col].transform(z_score)

## adjustments
df["debt_to_assets_z"] = df["debt_to_assets_z"] * -1
df["roa_stability_z"] = df["roa_stability_z"] * -1