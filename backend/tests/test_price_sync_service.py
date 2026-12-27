from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models import Account, Base, Holding, Item, MarketPrice, Security, User


@pytest.fixture
def db_session(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'price_sync.db'}")
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    session = SessionLocal()
    session.add(User(id=1, username="default_user"))
    session.commit()
    try:
        yield session
    finally:
        session.close()


def _held_security(db, ticker="AAPL"):
    item = Item(user_id=1, item_id=f"item-{ticker}", access_token_encrypted="x")
    db.add(item)
    db.flush()
    account = Account(item_id=item.id, plaid_account_id=f"acc-{ticker}", name="Brokerage", type="investment")
    db.add(account)
    security = Security(plaid_security_id=f"sec-{ticker}", ticker_symbol=ticker, type="equity")
    db.add(security)
    db.flush()
    db.add(Holding(account_id=account.id, security_id=security.id, quantity=Decimal("10")))
    db.commit()


def test_tickers_needing_sync_includes_held_and_benchmarks(db_session):
    from app.services.price_sync_service import BENCHMARK_TICKERS, tickers_needing_sync

    _held_security(db_session, "AAPL")
    tickers = tickers_needing_sync(db_session)

    assert "AAPL" in tickers
    for benchmark in BENCHMARK_TICKERS:
        assert benchmark in tickers


def test_sync_market_prices_upserts_rows_and_skips_duplicates(db_session, monkeypatch):
    from app.services import price_sync_service

    _held_security(db_session, "AAPL")

    fake_rows = {
        "AAPL": [(date(2026, 1, 2), Decimal("192.53")), (date(2026, 1, 3), Decimal("193.10"))],
        "SPY": [(date(2026, 1, 2), Decimal("470.10"))],
        "BTC-USD": [(date(2026, 1, 2), Decimal("42000.00"))],
    }
    monkeypatch.setattr(price_sync_service, "fetch_daily_closes", lambda tickers, start, end: fake_rows)

    stats = price_sync_service.sync_market_prices(db_session)
    assert stats["rows_upserted"] == 4

    # Second call: fetch_daily_closes still returns the same rows (as if
    # yfinance re-served them), but sync_market_prices must not re-insert
    # dates already stored.
    stats2 = price_sync_service.sync_market_prices(db_session)
    assert stats2["rows_upserted"] == 0
    assert db_session.query(MarketPrice).filter(MarketPrice.ticker == "AAPL").count() == 2


def test_a_split_corrects_the_prices_already_stored(db_session, monkeypatch):
    from app.services import price_sync_service

    _held_security(db_session, "KO")
    asked = []

    def serve(rows):
        def fetch(tickers, start, end):
            asked.append(start)
            return {"KO": rows}
        monkeypatch.setattr(price_sync_service, "fetch_daily_closes", fetch)

    serve([(date(2020, 1, 2), Decimal("80")), (date(2026, 1, 2), Decimal("100")), (date(2026, 1, 5), Decimal("102"))])
    price_sync_service.sync_market_prices(db_session)
    # 4-for-1 split: Yahoo now serves a quarter of every earlier price
    serve([(date(2020, 1, 2), Decimal("20")), (date(2026, 1, 2), Decimal("25")), (date(2026, 1, 5), Decimal("25.5")), (date(2026, 1, 6), Decimal("26"))])
    assert price_sync_service.sync_market_prices(db_session)["rows_upserted"] == 4

    prices = [float(r.close_price) for r in db_session.query(MarketPrice).filter_by(ticker="KO").order_by(MarketPrice.price_date)]
    assert prices == [20, 25, 25.5, 26]
    assert asked[1] == date(2020, 1, 2)  # everything stored is asked for again, also from before the usual window


def test_a_failed_download_keeps_the_stored_prices(db_session, monkeypatch):
    from app.services import price_sync_service

    _held_security(db_session, "KO")
    monkeypatch.setattr(price_sync_service, "fetch_daily_closes", lambda tickers, start, end: {"KO": [(date(2026, 1, 2), Decimal("100"))]})
    price_sync_service.sync_market_prices(db_session)
    monkeypatch.setattr(price_sync_service, "fetch_daily_closes", lambda tickers, start, end: {t: [] for t in tickers})
    price_sync_service.sync_market_prices(db_session)
    assert db_session.query(MarketPrice).filter_by(ticker="KO").count() == 1


def test_sold_securities_get_prices_too_but_options_do_not(db_session):
    from app.models import InvestmentTransaction
    from app.services.price_sync_service import tickers_needing_sync

    _held_security(db_session, "AAPL")
    account = db_session.query(Account).one()
    for ticker, kind in [("DIS", "equity"), ("BTC", "cryptocurrency"), ("AAPL270115C00200000", "derivative")]:
        security = Security(plaid_security_id=f"sold-{ticker}", ticker_symbol=ticker, type=kind)
        db_session.add(security)
        db_session.flush()
        db_session.add(InvestmentTransaction(
            account_id=account.id, security_id=security.id, plaid_investment_transaction_id=ticker, name="sell",
            type="sell", amount=Decimal("-10"), quantity=Decimal("-1"), date=date(2026, 1, 2),
        ))
    db_session.commit()
    tickers = tickers_needing_sync(db_session)
    assert "DIS" in tickers and "BTC-USD" in tickers
    assert "BTC" not in tickers and "AAPL270115C00200000" not in tickers


def test_prices_stored_before_the_new_columns_get_filled(db_session, monkeypatch):
    from app.price_provider import DailyPrice
    from app.services import price_sync_service

    _held_security(db_session, "KO")
    db_session.add(MarketPrice(ticker="KO", price_date=date(2026, 1, 2), close_price=Decimal("98")))
    db_session.commit()
    price = DailyPrice(date(2026, 1, 2), Decimal("98"), Decimal("100"), Decimal("1"))
    monkeypatch.setattr(price_sync_service, "fetch_daily_closes", lambda tickers, start, end: {"KO": [price]})
    assert price_sync_service.sync_market_prices(db_session)["rows_upserted"] == 1
    assert db_session.query(MarketPrice).one().actual_close == 100
    assert price_sync_service.sync_market_prices(db_session)["rows_upserted"] == 0
