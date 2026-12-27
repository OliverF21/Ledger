"""
Backfills/updates app.models.MarketPrice for every ticker we need daily price
history for: every security held or traded (sold ones are needed to rebuild what
the portfolio was worth back then) plus the fixed benchmark tickers (SPY, BTC-USD) used by
risk_service.py for beta. Called nightly by the scheduler (app/scheduler.py)
and safe to call more often.

The whole history is downloaded every time, not just the new days: Yahoo
restates all earlier prices after a split or a dividend, and old prices next to
new ones would show a 4-for-1 split as a 75% crash.
"""
from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy.orm import Session

from app.models import Holding, InvestmentTransaction, MarketPrice, Security
from app.price_provider import DailyPrice, fetch_daily_closes

BENCHMARK_TICKERS = ["SPY", "VOO", "BTC-USD"]  # VOO: the optimizer's market
BACKFILL_DAYS = 1100  # ~3yr so fresh installs / new tickers have room past a 1yr lookback (optimizer, beta)


def price_ticker(security: Security) -> str | None:
    """The name Yahoo knows it by. Its BTC is a fund; the coin is BTC-USD."""
    ticker = security.ticker_symbol
    if ticker and security.type == "cryptocurrency" and not ticker.upper().endswith("-USD"):
        return f"{ticker}-USD"
    return ticker


def tickers_needing_sync(db: Session) -> list[str]:
    used = db.query(Security).filter(
        Security.ticker_symbol.isnot(None),
        Security.is_cash_equivalent.is_(False),
        Security.type.is_distinct_from("derivative"),  # Yahoo keeps no prices of expired options
    )
    held = used.filter(Security.holdings.any()).all()
    traded = used.filter(Security.investment_transactions.any()).all()
    tickers = {s.ticker_symbol for s in held} | {price_ticker(s) for s in (*held, *traded)}
    tickers.discard("")
    tickers.update(BENCHMARK_TICKERS)
    return sorted(tickers)


def _first_price_date(db: Session, ticker: str) -> date | None:
    row = (
        db.query(MarketPrice.price_date)
        .filter(MarketPrice.ticker == ticker)
        .order_by(MarketPrice.price_date.asc())
        .first()
    )
    return row[0] if row else None


def sync_market_prices(db: Session) -> dict:
    """Fetch daily closes for every held + benchmark ticker; add missing days and correct restated ones.
    Returns {"tickers_synced": int, "tickers_priced": int, "rows_upserted": int}; none priced means the download failed."""
    tickers = tickers_needing_sync(db)
    if not tickers:
        return {"tickers_synced": 0, "tickers_priced": 0, "rows_upserted": 0}

    today = date.today()
    # Also what was stored before the backfill window, so that no old day keeps a price from before a split
    stored_since = [d for t in tickers if (d := _first_price_date(db, t))]
    start = min([today - timedelta(days=BACKFILL_DAYS), *stored_since])
    by_ticker = fetch_daily_closes(tickers, start=start, end=today + timedelta(days=1))

    rows_upserted = 0
    for ticker in tickers:
        stored = {row.price_date: row for row in db.query(MarketPrice).filter(MarketPrice.ticker == ticker)}
        for price in by_ticker.get(ticker, []):
            new = DailyPrice(*price)
            row = stored.get(new.day)
            if row is None:
                db.add(MarketPrice(ticker=ticker, price_date=new.day, close_price=new.close,
                                   actual_close=new.actual_close, split_factor=new.split_factor))
            elif (row.close_price, row.actual_close, row.split_factor) != new[1:]:
                row.close_price, row.actual_close, row.split_factor = new[1:]
            else:
                continue
            rows_upserted += 1
    db.commit()
    return {"tickers_synced": len(tickers), "tickers_priced": sum(bool(by_ticker.get(t)) for t in tickers), "rows_upserted": rows_upserted}
