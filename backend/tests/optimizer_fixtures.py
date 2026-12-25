"""Made-up portfolios, prices and a small model file for the optimizer tests. No network."""
from __future__ import annotations

import json
import zlib
from datetime import date, timedelta
from decimal import Decimal

import numpy as np

from app.models import Account, Holding, Item, MarketPrice, Security, TickerClassification, User

DAYS = 300


def stock(beta, tilt, industry):
    return {"beta": beta, "tilt": tilt, "industry": industry}


MODEL = {
    "version": 1, "as_of": date.today().isoformat(), "premium": 0.07, "cash": 0.04,
    "same_company": {"GOOG": "GOOGL"},
    "stocks": {
        "NVDA": stock(1.9, -0.01, "Chips"), "AMD": stock(1.7, 0.01, "Chips"), "AAPL": stock(1.0, 0.007, "Computers"),
        "KO": stock(0.3, 0.01, "Drinks"), "XOM": stock(0.3, 0.02, "Oil"), "JPM": stock(1.0, 0.0, "Banking"),
        "GOOGL": stock(1.2, 0.008, "Software"), "BRK-B": stock(0.6, 0.0, "Insurance"), "COMP": stock(1.5, 0.0, "Software"),
        "NEW": stock(None, None, "Banking"),
    },
    "funds": {
        "VOO": {"beta": 1.0, "tilt": 0.0, "holdings": {"NVDA": 0.08, "AAPL": 0.07, "GOOGL": 0.02, "GOOG": 0.02},
                "industries": {"Chips": 0.15, "Computers": 0.07, "Other": 0.78}},
        "QQQ": {"beta": 1.2, "tilt": 0.0, "holdings": {"NVDA": 0.1}, "industries": {"Chips": 0.3, "Other": 0.7}},
    },
}
SECTOR = {"NVDA": "technology", "AMD": "technology", "AAPL": "technology", "KO": "consumerdefensive", "XOM": "energy",
          "JPM": "financialservices", "GOOG": "communicationservices", "GOOGL": "communicationservices",
          "BRK.B": "financialservices", "COMP": "technology", "NEW": "financialservices"}


def daily_returns(ticker, days=DAYS, seed=0):
    """A market part (shared) and a part of its own, the same every time for the same ticker."""
    market = np.random.default_rng(seed).normal(0.0004, 0.01, days)
    if ticker == "VOO":
        return market
    own = np.random.default_rng([seed, zlib.crc32(ticker.encode())])
    return market * (0.5 + own.random()) + own.normal(0, 0.012, days)


def seed(db, holdings, *, types=None, days=None, shift=0.0, sector_weights=None, **settings):
    """holdings: {ticker: dollars}. days: {ticker: priced days} for short histories. shift: added to every daily return.
    settings: User.optimization_* values."""
    user = db.query(User).filter_by(id=1).one()
    user.optimization_advanced_enabled = True
    for name, value in settings.items():
        setattr(user, f"optimization_{name}", value)
    item = Item(user_id=1, item_id="made-up", access_token_encrypted="x")
    db.add(item)
    db.flush()
    account = Account(item_id=item.id, plaid_account_id="made-up", name="Brokerage", type="investment",
                      current_balance=Decimal(str(sum(holdings.values()))))
    db.add(account)
    db.flush()
    types = types or {}
    for ticker, dollars in holdings.items():
        kind = types.get(ticker, "etf" if ticker in ("VOO", "SPY", "QQQ", "GLD") else "equity")
        security = Security(plaid_security_id=f"id-{ticker}-{kind}", ticker_symbol=ticker, type=kind)
        db.add(security)
        db.flush()
        db.add(Holding(account_id=account.id, security_id=security.id, quantity=Decimal(1),
                       institution_value=Decimal(str(dollars))))
    for ticker in sorted(set(holdings) | {"VOO", "SPY"}):
        series = 100 * np.cumprod(1 + daily_returns(ticker) + shift)
        series = series[-(days or {}).get(ticker, DAYS):]
        for i, price in enumerate(series):
            db.add(MarketPrice(ticker=ticker, price_date=date.today() - timedelta(days=len(series) - i),
                               close_price=Decimal(f"{price:.6f}")))
    for ticker in sorted(set(holdings) | {"VOO"}):
        if types.get(ticker) == "cryptocurrency":
            continue
        fund = ticker in ("VOO", "SPY", "QQQ", "GLD")
        weights = (sector_weights or {}).get(ticker) or ({"technology": 0.3} if ticker in ("VOO", "QQQ") else
                                                         {SECTOR[ticker]: 1.0} if ticker in SECTOR else None)
        db.add(TickerClassification(ticker=ticker, asset_class="etf" if fund else "equity",
                                    sector_weights_json=json.dumps(weights) if weights else None))
    db.commit()
