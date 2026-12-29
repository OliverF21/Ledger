"""The one file that portfolio.py and Ledger read -> data/ledger_model.json. Run after regression.py and etf_scores.py.

    premium       what the US market has earned above cash a year since 1963: the same number for every holding
    cash          the Treasury bill rate a year, only used to show an expected return
    stocks        beta, tilt (a year) and industry per ticker. tilt is null without a score, beta too for a company the model lacks
    funds         beta and tilt (the average of the fund's stocks, null if under 80% of it is scored), the share of the fund in
                  each company (from 0.1%), and in each industry
    same_company  second share classes -> the one that counts, so GOOG and GOOGL share one limit

It holds only public companies and model numbers, nothing about anyone's portfolio. An extra month in a new format must raise
"version", so that a reader can refuse what it does not know.
"""
import json
from pathlib import Path

import pandas as pd

import academic

FILE = Path("data/ledger_model.json")
VERSION = 1
SMALLEST = 0.001  # fund positions under 0.1% are left out: they cannot matter for a 10% limit
SAME_COMPANY = {"GOOG": "GOOGL", "BRK-A": "BRK-B", "FOX": "FOXA", "NWS": "NWSA", "LEN-B": "LEN", "HEI-A": "HEI", "BF-A": "BF-B",
                "UA": "UAA", "LBRDA": "LBRDK", "FWONA": "FWONK", "CWEN-A": "CWEN", "MOG-B": "MOG-A", "UHAL": "UHAL-B"}


def same_company(stocks):
    """SAME_COMPANY, turned around where the model has only the other class: the index file keeps the larger one each month."""
    return dict((b, a) if a in stocks and b not in stocks else (a, b) for a, b in SAME_COMPANY.items())


def clean(ticker):
    return str(ticker).strip().upper().replace(".", "-").replace(" ", "-")


def number(x):
    return None if pd.isna(x) else round(float(x), 4)


def build(er, etf, holdings, industries, premium, cash):
    """er: expected_returns.parquet; etf: etf_scores.parquet; holdings: fund, ticker, weight; industries: ticker, industry."""
    date = er["date"].max()
    now = er[er["date"] == date].drop_duplicates("ticker")
    label = {clean(t): i for t, i in zip(industries["ticker"], industries["industry"])}
    stocks = {clean(r.ticker): {"beta": number(r.beta), "tilt": number(12 * r.alpha), "industry": label.get(clean(r.ticker))}
              for r in now.itertuples() if pd.notna(r.beta)}
    for t, i in label.items():  # known companies without a score (foreign, too new): stocks all the same
        stocks.setdefault(t, {"beta": None, "tilt": None, "industry": i})
    same = same_company(stocks)
    funds = {}
    for t, h in holdings.groupby("fund"):
        h = h.assign(ticker=h["ticker"].map(clean)).groupby("ticker")["weight"].sum().sort_values(ascending=False)
        row = etf.loc[t] if t in etf.index else {}
        groups = h.groupby(lambda x: label.get(x) or label.get(same.get(x)) or "Unknown").sum()
        ok = pd.notna(row.get("beta")) and pd.notna(row.get("alpha"))
        funds[t] = {"beta": number(row["beta"]) if ok else None, "tilt": number(12 * row["alpha"]) if ok else None,
                    "holdings": {k: number(v) for k, v in h[h >= SMALLEST].items()},
                    "industries": {k: number(v) for k, v in groups[groups >= SMALLEST].items()}}
    return {"version": VERSION, "as_of": f"{date:%Y-%m-%d}", "premium": number(premium), "cash": number(cash),
            "same_company": same, "stocks": stocks, "funds": funds}


def read(path=FILE):
    model = json.loads(Path(path).read_text())
    if model["version"] != VERSION:
        raise ValueError(f"{path} has format {model['version']}, this code reads {VERSION}")
    return model


if __name__ == "__main__":
    history = academic.load()
    model = build(pd.read_parquet("expected_returns.parquet"), pd.read_parquet("etf_scores.parquet"),
                  pd.read_parquet("fund_holdings.parquet"), pd.read_csv("data/industries.csv"),
                  12 * history["mkt"].mean(), 12 * history["rf"].iloc[-1])
    FILE.write_text(json.dumps(model, separators=(",", ":"), sort_keys=True))
    scored = sum(s["tilt"] is not None for s in model["stocks"].values())
    print(f"{FILE}: {model['as_of']}, {scored} scored stocks of {len(model['stocks'])}, {len(model['funds'])} funds, "
          f"premium {model['premium']:.1%}, cash {model['cash']:.1%}, {FILE.stat().st_size / 1000:.0f} KB")
