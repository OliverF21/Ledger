"""Runs the app's optimizer on four made-up portfolios and saves what it suggests, so that two versions can be compared.

    cd backend && python ../scripts/measure_optimizer.py prices.csv result.json

The prices are downloaded once into prices.csv and reused, so both versions see the same days. Nothing real is read: the
portfolios are invented and go into a temporary database.
"""
import json
import os
import sys
import tempfile
from datetime import date
from decimal import Decimal
from pathlib import Path

from cryptography.fernet import Fernet

sys.path.insert(0, os.getcwd())
os.environ.setdefault("ENCRYPTION_KEY", Fernet.generate_key().decode())
os.environ["LEDGER_APPDATA"] = tempfile.mkdtemp()  # never touch the real app's files

import pandas as pd  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app.models import Account, Base, Holding, Item, MarketPrice, Security, TickerClassification, User  # noqa: E402
from app.services.optimization_service import build_optimization_suggestion  # noqa: E402

PORTFOLIOS = {  # ticker: dollars
    "mostly VOO": {"VOO": 8000, "AAPL": 800, "KO": 600, "JPM": 600},
    "VOO plus chips": {"VOO": 5000, "NVDA": 2000, "AMD": 1500, "AVGO": 1500},
    "stocks only": {"AAPL": 2000, "XOM": 1700, "KO": 1600, "JPM": 1600, "UNH": 1600, "PG": 1500},
    "funds only": {"VOO": 4000, "QQQ": 3000, "SCHD": 2000, "GLD": 1000},
}
SECTORS = {"AAPL": "technology", "NVDA": "technology", "AMD": "technology", "AVGO": "technology", "KO": "consumerdefensive",
           "PG": "consumerdefensive", "JPM": "financialservices", "XOM": "energy", "UNH": "healthcare"}
FUNDS = ["VOO", "QQQ", "SCHD", "GLD"]


def prices(path):
    if not Path(path).exists():
        import yfinance as yf
        tickers = sorted(set(SECTORS) | set(FUNDS) | {"SPY"})
        yf.download(tickers, period="3y", auto_adjust=True, progress=False)["Close"].dropna(how="all").to_csv(path)
    return pd.read_csv(path, index_col=0, parse_dates=True)


def run(holdings, closes):
    engine = create_engine(f"sqlite:///{tempfile.mkdtemp()}/made_up.db")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.add(User(id=1, username="default_user", optimization_advanced_enabled=True))
    db.add(Item(id=1, user_id=1, item_id="made-up", access_token_encrypted="x"))
    db.add(Account(id=1, item_id=1, plaid_account_id="made-up", name="Made up", type="investment",
                   current_balance=Decimal(sum(holdings.values()))))
    for i, (ticker, dollars) in enumerate(holdings.items(), 1):
        db.add(Security(id=i, plaid_security_id=ticker, ticker_symbol=ticker, type="equity" if ticker in SECTORS else "etf"))
        db.add(Holding(account_id=1, security_id=i, quantity=Decimal(1), institution_value=Decimal(dollars)))
    for ticker in closes.columns:
        for day, price in closes[ticker].dropna().items():
            db.add(MarketPrice(ticker=ticker, price_date=day.date(), close_price=Decimal(str(round(price, 4)))))
        if ticker in SECTORS or ticker in FUNDS:
            weights = {SECTORS[ticker]: 1.0} if ticker in SECTORS else {}
            db.add(TickerClassification(ticker=ticker, asset_class="equity" if ticker in SECTORS else "etf",
                                        sector_weights_json=json.dumps(weights) if weights else None))
    db.commit()
    data = build_optimization_suggestion(db)
    return {
        "today": {"expected %": data.current_expected_return_pct, "swings %": data.current_volatility_pct},
        "suggestions": {o.name: {"expected %": o.expected_return_pct, "swings %": o.volatility_pct,
                                 "weights %": {w.ticker: w.suggested_weight_pct for w in o.tickers}} for o in data.objectives},
        "notes": [n.get("reason") or n for n in data.clip_log],
    }


if __name__ == "__main__":
    closes = prices(sys.argv[1])
    out = {name: run(holdings, closes) for name, holdings in PORTFOLIOS.items()}
    Path(sys.argv[2]).write_text(json.dumps({"run": str(date.today()), "portfolios": out}, indent=1, default=str))
    for name, result in out.items():
        print(f"\n{name}\n  today: {result['today']}")
        for objective, s in result["suggestions"].items():
            print(f"  {objective}: expected {s['expected %']}, swings {s['swings %']}, {s['weights %']}")
        for note in result["notes"]:
            print(f"  note: {note}")
