"""Better weights for the stocks you already hold, around a VOO share that you choose.

    .venv/bin/python portfolio.py holdings.csv                  keep today's VOO share
    .venv/bin/python portfolio.py holdings.csv --voo 50         hold 50% in VOO
    .venv/bin/python portfolio.py holdings.csv --max-trade 10   sell at most 10% of the portfolio

holdings.csv has two columns, ticker and weight (any unit: they are scaled to 100%). Files named holdings*.csv are gitignored.
Nothing is written or sent anywhere: only the tickers go to Yahoo for prices.

    expected return = cash + beta x the market's long-run premium + factor tilt. Past returns of your stocks play no part.
    Only single stocks move. VOO gets the share you set, together with other S&P 500 funds (SPY, IVV): they hold the same
    stocks, so they count as one position. Other funds stay as they are. No company goes above 10%, counting
    what is inside the funds (--cap changes that).

The work is done in optimizer.py, the file Ledger will use, with data/ledger_model.json (model_file.py). mix_test.py has the
backtest: read it before trading on this.
"""
import argparse
from datetime import date

import numpy as np
import pandas as pd

import model_file
import optimizer

YEARS = 3               # of daily prices, as Ledger
MIN_DAYS = 120          # below this a holding's risk cannot be measured
MAX_AGE = 75            # days before the model file is called old
INDUSTRY_WARNING = 0.20  # of the money, counting what is inside funds
RISK_WARNING = 1.5      # an industry's share of risk against its share of money


def read_holdings(path):
    h = pd.read_csv(path)
    h.columns = [c.strip().lower() for c in h.columns]
    h["ticker"] = h["ticker"].map(model_file.clean)
    w = h.groupby("ticker")["weight"].sum().astype(float)
    if (w <= 0).any() or w.empty:
        raise SystemExit("weights must be positive")
    return w / w.sum()


def read_prices(tickers, path=None):
    if path:
        return pd.read_csv(path, index_col=0, parse_dates=True).reindex(columns=tickers)
    import yfinance as yf
    return yf.download(tickers, period=f"{YEARS}y", auto_adjust=True, progress=False)["Close"].reindex(columns=tickers)


def risk_share(w, cov):
    """How much of the portfolio's ups and downs comes from each holding. Adds up to 1."""
    return w * (cov @ w) / (w @ cov @ w)


def summary(w, a, model):
    """One line per portfolio. The expected return is split into its three parts."""
    vol = np.sqrt(w @ a["cov"] @ w)
    beta, tilt = w @ a["beta"] * model["premium"], w @ a["tilt"]
    return {"VOO %": 100 * w[a["voo"]], "expected return %": 100 * (model["cash"] + beta + tilt), "= cash": 100 * model["cash"],
            "+ beta": 100 * beta, "+ tilt": 100 * tilt, "swings %": 100 * vol, "Sharpe": (beta + tilt) / vol}


def companies(w, tickers, model):
    """Share of the portfolio in each company, direct and inside funds."""
    out = {}
    for t, x in zip(tickers, w):
        parts = model["funds"][t]["holdings"] if t in model["funds"] else {t: 1.0}
        for name, part in parts.items():
            name = model["same_company"].get(name, name)
            out[name] = out.get(name, 0) + x * part
    return pd.Series(out).sort_values(ascending=False)


def industries(w, tickers, model, cov):
    """Per industry: money in single stocks, money counting funds, and the share of risk that the single stocks cause."""
    risk = risk_share(w, cov)
    rows = {}
    for t, x, r in zip(tickers, w, risk):
        fund = model["funds"].get(t)
        parts = fund["industries"] if fund else {(model["stocks"].get(t) or model["stocks"].get(model["same_company"].get(t), {})).get("industry") or "Unknown": 1.0}
        for name, part in parts.items():
            row = rows.setdefault(name, {"stocks %": 0.0, "with funds %": 0.0, "stocks' risk %": 0.0})
            row["with funds %"] += 100 * x * part
            if not fund:
                row["stocks %"] += 100 * x
                row["stocks' risk %"] += 100 * r
    return pd.DataFrame(rows).T


def warnings(table):
    out = []
    for name, r in table.drop(index="Unknown", errors="ignore").iterrows():
        if r["with funds %"] > 100 * INDUSTRY_WARNING:
            out.append(f"{name}: {r['with funds %']:.0f}% of the money, counting funds")
        if r["stocks %"] >= 5 and r["stocks' risk %"] > RISK_WARNING * r["stocks %"]:
            out.append(f"{name}: {r['stocks %']:.0f}% of the money in single stocks, but {r["stocks' risk %"]:.0f}% of the risk")
    return out


def main():
    p = argparse.ArgumentParser()
    p.add_argument("holdings")
    p.add_argument("--voo", type=float, help="percent of the portfolio in VOO; today's share if left out")
    p.add_argument("--cap", type=float, default=100 * optimizer.CAP, help="most in one company, percent, counting funds")
    p.add_argument("--max-trade", type=float, help="most to sell, percent of the portfolio")
    p.add_argument("--stocks", default="", help="tickers to treat as single stocks when they are not recognized, with commas between")
    p.add_argument("--prices", help="daily prices from a file (dates first, one column per ticker, VOO included) instead of Yahoo")
    p = p.parse_args()

    model = model_file.read()
    w = read_holdings(p.holdings)
    same = [t for t in w.index if t in optimizer.MARKET]
    if same and same != ["VOO"]:
        print(f"Counted as one market position, shown as VOO: {', '.join(same)}")
    w = pd.Series(optimizer.bundle_market(w))
    r = read_prices(list(w.index), p.prices).pct_change(fill_method=None).iloc[1:]
    short = [t for t in w.index if r[t].notna().sum() < MIN_DAYS]
    if "VOO" in short:
        raise SystemExit("no prices for VOO")
    if short:
        print(f"Left out, under {MIN_DAYS} days of prices: {', '.join(short)} ({w[short].sum():.1%} of the portfolio). "
              "The percentages below are of the rest.")
        w = w.drop(short) / w.drop(short).sum()
    tickers, held = list(w.index), w.to_numpy()
    a = optimizer.assemble(tickers, r[tickers].to_numpy(), model, {model_file.clean(t) for t in p.stocks.split(",") if t})

    try:
        new, solved, notes = optimizer.suggest(held, a["mu"], a["cov"], a["voo"], a["movable"], a["look"],
                                               None if p.voo is None else p.voo / 100, p.cap / 100,
                                               max_trade=None if p.max_trade is None else p.max_trade / 100, company=a["company"])
    except ValueError as e:
        raise SystemExit(str(e))

    print(f"\nModel of {model['as_of']}. Market premium {model['premium']:.1%} a year above cash of {model['cash']:.1%}")
    if (date.today() - date.fromisoformat(model["as_of"])).days > MAX_AGE:
        print("  WARNING these scores are old: run the monthly job and pull its data")
    print()
    everything_voo = np.eye(len(held))[a["voo"]]
    print(pd.DataFrame({"today": summary(held, a, model), "suggested": summary(new, a, model),
                        "100% VOO": summary(everything_voo, a, model)}).T.round(2).to_string())
    print(f"\nTo get there: sell {100 * np.abs(new - held).sum() / 2:.1f}% of the portfolio and buy as much. Taxes are not counted.")
    for note in notes:
        print(f"Note: {note}")

    print("\nThe same stocks, optimized, for other VOO shares")
    steps = optimizer.dial([0, 0.25, 0.5, 0.75, 1], held, a["mu"], a["cov"], a["voo"], a["movable"], a["look"], cap=p.cap / 100, company=a["company"])
    print(pd.DataFrame([summary(x, a, model) for _, x, ok in steps if ok]).round(2).to_string(index=False))

    unknown = [t for t, m, s in zip(tickers, a["movable"], a["source"]) if not m and t != "VOO" and t not in model["funds"]]
    table = pd.DataFrame({"today %": 100 * held, "suggested %": 100 * new, "change": 100 * (new - held),
                          "risk today %": 100 * risk_share(held, a["cov"]), "risk then %": 100 * risk_share(new, a["cov"]),
                          "expected %": 100 * (model["cash"] + a["mu"]), "beta": a["beta"], "tilt %": 100 * a["tilt"],
                          "swings %": 100 * np.sqrt(np.diag(a["cov"])), "moves": ["you set it" if t == "VOO" else "yes" if m else "fixed" for t, m in zip(tickers, a["movable"])],
                          "beta from": a["source"]}, index=tickers)
    print("\nHoldings, largest first")
    print(table.sort_values("today %", ascending=False).round(1).to_string())
    if unknown:
        print(f"Kept as they are, not recognized as a stock or a fund: {', '.join(unknown)}. Name the stocks among them with --stocks")

    before, after = companies(held, tickers, model), companies(new, tickers, model)
    top = after.index[:5].union(before.index[:5], sort=False)
    print("\nLargest companies, counting what is inside the funds, %")
    print(pd.DataFrame({"today": 100 * before, "suggested": 100 * after}).reindex(top).fillna(0).sort_values("today", ascending=False).round(1).to_string())
    blind = [t for t in tickers if t in unknown or (t in model["funds"] and not model["funds"][t]["holdings"])]
    if blind:
        print(f"Not looked inside: {', '.join(blind)}")

    for name, x in (("today", held), ("suggested", new)):
        t = industries(x, tickers, model, a["cov"])
        print(f"\nIndustries, {name}")
        print(t.sort_values("with funds %", ascending=False).head(6).round(1).to_string())
        for line in warnings(t):
            print(f"  WARNING {line}")
    print("\nSwings and risk are measured on the last 3 years, the same years the mix is chosen on, so expect somewhat larger ones.")


if __name__ == "__main__":
    main()
