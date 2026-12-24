"""The record that decides whether the model works: every month's scores, saved before the returns are known.

Usage: .venv/bin/python live_record.py          save this month's scores (monthly.py does it), then grade the past ones

scores/YYYY-MM.parquet has one row per stock and per fund with every version of the model. A file is never overwritten, so
later changes to the model cannot reach it. Backtests are only as honest as the choices behind them; this is not a backtest.
"""
from pathlib import Path

import numpy as np
import pandas as pd

DIR = Path("scores")
VERSIONS = {"plain": "E_r", "above VOO": "score_voo", "equal mix": "score_mix"}


def save(stocks, funds=None, folder=DIR):
    """stocks: rows of the newest month. Returns the path, and whether it was written now."""
    path = Path(folder) / f"{stocks['date'].max():%Y-%m}.parquet"
    if path.exists():
        return path, False
    rows = [stocks.assign(kind="stock")]
    if funds is not None:
        rows.append(funds.reset_index().rename(columns={"fund": "ticker"}).assign(kind="fund"))
    out = pd.concat(rows, ignore_index=True).assign(made_on=pd.Timestamp.now("UTC").date().isoformat())
    path.parent.mkdir(parents=True, exist_ok=True)
    out.to_parquet(path, index=False)
    return path, True


def grade(above, large, folder=DIR):
    """Rank correlation of each saved score with what happened next. above: month x cik return minus beta x VOO, large: the
    1,000 biggest stocks (regression.above_voo). One row per month whose return is known; funds are not graded."""
    rows = {}
    for path in sorted(Path(folder).glob("*.parquet")):
        saved = pd.read_parquet(path)
        saved = saved[saved["kind"] == "stock"].astype({"cik": int}).set_index("cik")
        date = saved["date"].max()
        if date not in above.index or above.loc[date].notna().sum() < 100:
            continue
        y = above.loc[date].where(large.loc[date]).dropna()
        rows[f"{date:%Y-%m}"] = {name: saved[col].reindex(y.index).corr(y, method="spearman")
                                 for name, col in VERSIONS.items()}
    return pd.DataFrame(rows).T


if __name__ == "__main__":
    import regression as R

    now = R.er[R.er["date"] == R.er["date"].max()]
    mix, *_ = R.second_model(R.factors, R.df, anchor="equal mix")
    mix = mix.rename(columns={"score_voo": "score_mix", "alpha": "alpha_mix"})[["date", "cik", "score_mix", "alpha_mix"]]
    zs = R.factors[["date", "cik"] + sorted(set(R.fcols) | set(R.fcols2))]
    stocks = now.merge(mix, on=["date", "cik"], how="left").merge(zs, on=["date", "cik"], how="left")
    funds = pd.read_parquet("etf_scores.parquet") if Path("etf_scores.parquet").exists() else None
    if funds is not None and funds["date"].iloc[0] != now["date"].iloc[0]:
        funds = None  # left over from another month
    path, new = save(stocks, funds)
    print(f"{path}: {'saved' if new else 'already there, left as it is'}")

    T = R.above_voo(R.factors, R.df)
    table = grade(T["above"], T["large"])
    if table.empty:
        print("no saved month has its return yet")
    else:
        print("rank correlation with the return above VOO, 1,000 largest stocks:")
        print(table.round(3).to_string())
        if len(table) >= 12:
            print("t:", {c: round(table[c].mean() / R.nw_se(table[c]), 1) for c in table})
        print(f"mean over {len(table)} months:", table.mean().round(3).to_dict(), "(needs years, not months, to mean much)")
