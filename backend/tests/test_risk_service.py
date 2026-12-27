# backend/tests/test_risk_service.py
from __future__ import annotations

import os
from datetime import date, timedelta

import numpy as np
from cryptography.fernet import Fernet

# risk_service imports get_cached_risk_free_rate -> app_config -> app.security,
# which raises at import time if ENCRYPTION_KEY is unset. Match the same
# workaround used by other tests that transitively touch app.security
# (e.g. tests/test_risk_free_rate.py, tests/test_app_config.py) so this file
# passes when run standalone, not just as part of the full suite.
os.environ.setdefault("ENCRYPTION_KEY", Fernet.generate_key().decode())

import pytest  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app.models import Account, BalanceSnapshot, Base, Holding, Item, MarketPrice, Security, User  # noqa: E402
from app.services.optimization_service import build_optimization_suggestion  # noqa: E402
from app.services.risk_service import build_risk_metrics  # noqa: E402


@pytest.fixture
def db_session(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'risk.db'}")
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    session = SessionLocal()
    session.add(User(id=1, username="default_user"))
    session.commit()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def account(db_session):
    item = Item(user_id=1, item_id="item-1", access_token_encrypted="x")
    db_session.add(item)
    db_session.flush()
    acc = Account(item_id=item.id, plaid_account_id="acc-1", name="Brokerage", type="investment")
    db_session.add(acc)
    db_session.commit()
    return acc


def test_insufficient_history_returns_nones(db_session, account):
    db_session.add(BalanceSnapshot(account_id=account.id, balance=100, snapshot_date=date.today()))
    db_session.commit()

    data = build_risk_metrics(db_session, lookback_days=365)
    assert data.volatility_pct is None
    assert data.sharpe_ratio is None
    assert data.data_points == 1


def test_known_series_max_drawdown(db_session, account):
    d0 = date.today() - timedelta(days=4)
    values = [100, 102, 101, 105, 103]  # no cash flows -> TWR growth_index == value/100
    for i, v in enumerate(values):
        db_session.add(BalanceSnapshot(account_id=account.id, balance=v, snapshot_date=d0 + timedelta(days=i)))
    db_session.commit()

    data = build_risk_metrics(db_session, lookback_days=10)

    assert data.data_points == 5
    # Hand-computed: running max [100,102,102,105,105], drawdown min at day5
    # = (103-105)/105 = -1.904...%
    assert data.max_drawdown_pct == pytest.approx(-1.9, abs=0.05)
    # Trough at index 4 (day5), peak at index 3 (day4) -> 1 calendar day apart,
    # and since these are consecutive daily snapshots with no gaps, the
    # calendar-day duration matches the index difference here.
    assert data.drawdown_duration_days == 1
    # Nothing is held, so there is no risk of today's holdings to show
    assert data.volatility_pct is None
    assert data.sharpe_ratio is None
    assert data.var_horizons == []


# ── Risk of today's holdings: the same math as the efficient frontier ──

@pytest.fixture
def prices(db_session, account):
    """Three years of made-up daily prices for VOO, AAPL and KO. hold(ticker, dollars, type) adds a holding."""
    rng = np.random.default_rng(1)
    market = rng.normal(0.0004, 0.01, 750)
    returns = {"VOO": market, "AAPL": 1.2 * market + rng.normal(0, 0.012, 750), "KO": 0.4 * market + rng.normal(0, 0.008, 750)}
    for ticker, r in returns.items():
        for i, price in enumerate(100 * np.cumprod(1 + r)):
            db_session.add(MarketPrice(ticker=ticker, price_date=date.today() - timedelta(days=750 - i), close_price=round(price, 4)))

    def hold(ticker, dollars, kind="equity"):
        security = Security(plaid_security_id=f"sec-{ticker}", ticker_symbol=ticker, type=kind, is_cash_equivalent=False)
        db_session.add(security)
        db_session.flush()
        db_session.add(Holding(account_id=account.id, security_id=security.id, quantity=1, institution_value=dollars))
        account.current_balance = float(account.current_balance or 0) + dollars
        db_session.commit()

    return hold


def test_risk_equals_the_current_dot_on_the_efficient_frontier(db_session, prices):
    prices("VOO", 5000)
    prices("AAPL", 3000)
    prices("KO", 2000)
    risk, optimizer = build_risk_metrics(db_session), build_optimization_suggestion(db_session)

    assert risk.volatility_pct == optimizer.current_volatility_pct > 0
    assert risk.sharpe_ratio == optimizer.current_sharpe
    assert risk.beta == pytest.approx(sum(t.current_weight_pct / 100 * t.beta for t in optimizer.tickers), abs=0.01)
    assert risk.portfolio_value_used == 10000
    assert risk.left_out == []


def test_value_at_risk_follows_from_volatility(db_session, prices):
    prices("VOO", 5000)
    prices("AAPL", 5000)
    risk = build_risk_metrics(db_session)

    assert [h.days for h in risk.var_horizons] == [1, 5, 21]
    month = risk.var_horizons[-1]
    assert month.var_95_pct == pytest.approx(1.645 * risk.volatility_pct * (21 / 252) ** 0.5, abs=0.02)
    assert month.var_99_pct == pytest.approx(2.326 * risk.volatility_pct * (21 / 252) ** 0.5, abs=0.02)
    assert month.var_95_dollar == pytest.approx(month.var_95_pct / 100 * 10000, abs=1)


def test_only_the_market_held_has_beta_one(db_session, prices):
    prices("SPY", 1000)  # any S&P 500 fund counts as VOO
    risk = build_risk_metrics(db_session)
    assert risk.beta == 1.0
    assert risk.volatility_pct > 0
    assert risk.left_out == []


def test_crypto_and_holdings_without_prices_are_left_out(db_session, prices):
    prices("VOO", 5000)
    prices("AAPL", 5000)
    before = build_risk_metrics(db_session)
    prices("BTC", 4000, "cryptocurrency")
    prices("NOPRICE", 500)
    after = build_risk_metrics(db_session)

    assert after.left_out == ["BTC", "NOPRICE"]
    assert (after.volatility_pct, after.beta, after.portfolio_value_used) == (before.volatility_pct, before.beta, 10000)


def test_no_holdings_or_no_prices_gives_no_risk_numbers(db_session, account):
    data = build_risk_metrics(db_session)
    assert (data.volatility_pct, data.sharpe_ratio, data.beta, data.var_horizons) == (None, None, None, [])
