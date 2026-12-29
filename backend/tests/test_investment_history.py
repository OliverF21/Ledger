from __future__ import annotations

import os
from datetime import date, timedelta
from decimal import Decimal

from cryptography.fernet import Fernet

os.environ.setdefault("ENCRYPTION_KEY", Fernet.generate_key().decode())

import pytest  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app.models import (  # noqa: E402
    Account,
    BalanceSnapshot,
    Base,
    Holding,
    InvestmentTransaction,
    Item,
    MarketPrice,
    Security,
    User,
)
from app.services.investment_service import (  # noqa: E402
    build_investment_history,
    investment_net_equity_total,
)


@pytest.fixture
def db_session(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'history.db'}")
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    session = SessionLocal()
    session.add(User(id=1, username="default_user"))
    session.commit()
    try:
        yield session
    finally:
        session.close()


def _brokerage(db, *, balance: str = "2000"):
    item = Item(user_id=1, item_id="item-1", access_token_encrypted="x")
    db.add(item)
    db.flush()
    account = Account(
        item_id=item.id,
        plaid_account_id="acc-1",
        name="Brokerage",
        type="investment",
        current_balance=Decimal(balance),
    )
    db.add(account)
    db.flush()
    return account


def test_short_snapshots_period_change_differs_for_6m_vs_1y(db_session):
    """Plaid has no historical balances — snapshots only exist since first sync.
    Period change for 6M vs 1Y must still differ by marking current holdings
    to market over the selected window."""
    account = _brokerage(db_session, balance="2000")
    sec = Security(plaid_security_id="sec-A", ticker_symbol="TICKA", type="equity")
    db_session.add(sec)
    db_session.flush()
    db_session.add(
        Holding(
            account_id=account.id,
            security_id=sec.id,
            quantity=Decimal("10"),
            institution_price=Decimal("200"),
            institution_value=Decimal("2000"),
        )
    )

    today = date.today()
    for days_ago in range(400, -1, -1):
        day = today - timedelta(days=days_ago)
        db_session.add(
            MarketPrice(
                ticker="TICKA",
                price_date=day,
                close_price=Decimal(str(100 + (400 - days_ago) * 0.25)),
            )
        )

    # Only a few weeks of actual account snapshots, same span for any months=.
    for days_ago in range(20, -1, -1):
        db_session.add(
            BalanceSnapshot(
                account_id=account.id,
                balance=Decimal("2000"),
                snapshot_date=today - timedelta(days=days_ago),
            )
        )
    db_session.commit()

    live = investment_net_equity_total([account])
    six = build_investment_history(db_session, account_ids=[account.id], months=6, live_total=live)
    twelve = build_investment_history(db_session, account_ids=[account.id], months=12, live_total=live)

    six_change, twelve_change = six.change_amount, twelve.change_amount
    assert six.basis == twelve.basis == "todays_holdings"

    assert twelve_change != six_change
    # Longer window of a steadily rising book must show a larger dollar change.
    assert abs(twelve_change) > abs(six_change)


def test_full_snapshot_coverage_keeps_using_balances(db_session):
    """When snapshots already span the window, don't replace them with MTM."""
    account = _brokerage(db_session, balance="120")
    today = date.today()
    for days_ago in range(400, -1, -1):
        db_session.add(
            BalanceSnapshot(
                account_id=account.id,
                balance=Decimal(str(100 + (400 - days_ago))),
                snapshot_date=today - timedelta(days=days_ago),
            )
        )
    db_session.commit()

    account.current_balance = 500
    history = build_investment_history(db_session, account_ids=[account.id], months=6, live_total=500.0)
    cutoff = today - timedelta(days=182)
    assert history.basis == "recorded"
    assert history.points[0].date == str(cutoff)
    assert history.points[0].total == pytest.approx(100 + 400 - 182)
    assert history.change_amount == pytest.approx(182)
    assert history.change_pct == pytest.approx(182 / 318 * 100, abs=0.01)


def _record(db, account, balances: dict[int, float]):
    """{days ago: balance}. The last one is also today's live balance."""
    for days_ago, balance in balances.items():
        db.add(BalanceSnapshot(account_id=account.id, balance=balance, snapshot_date=date.today() - timedelta(days=days_ago)))
    account.current_balance = balances[min(balances)]


def _deposit(db, account, days_ago: int, amount: float):
    db.add(InvestmentTransaction(
        account_id=account.id, plaid_investment_transaction_id=f"t{days_ago}-{amount}", name="deposit", type="cash",
        subtype="deposit" if amount > 0 else "withdrawal", amount=-amount, date=date.today() - timedelta(days=days_ago),
    ))


@pytest.mark.parametrize("deposit_day, missing", [
    (100, []),  # on a day Ledger recorded
    (100, [100, 99, 98]),  # while Ledger was closed
    (102, []),  # the transaction is dated before the balance shows it
    (97, []),  # and after
])
def test_a_deposit_is_not_a_gain(db_session, deposit_day, missing):
    account = _brokerage(db_session)
    _record(db_session, account, {d: 1500 if d <= 100 else 1000 for d in range(200, -1, -1) if d not in missing})
    _deposit(db_session, account, deposit_day, 500)
    db_session.commit()
    history = build_investment_history(db_session, account_ids=[account.id], months=6, live_total=1500)
    assert (history.change_amount, history.change_pct) == (0, 0)
    assert history.points[0].total == 1000 and history.points[-1].total == 1500  # the value itself does include it


def test_a_withdrawal_is_not_a_loss(db_session):
    account = _brokerage(db_session)
    _record(db_session, account, {d: 400 if d <= 100 else 1000 for d in range(200, -1, -1)})
    _deposit(db_session, account, 100, -600)
    db_session.commit()
    history = build_investment_history(db_session, account_ids=[account.id], months=6, live_total=400)
    assert (history.change_amount, history.change_pct) == (0, 0)


def test_an_account_linked_later_is_not_a_gain_but_its_growth_counts(db_session):
    first = _brokerage(db_session)
    second = Account(item_id=first.item_id, plaid_account_id="second", name="Roth", type="investment")
    db_session.add(second)
    db_session.flush()
    _record(db_session, first, {d: 1000 for d in range(200, -1, -1)})
    _record(db_session, second, {d: 1000 if d else 1100 for d in range(50, -1, -1) if d != 20})  # and one day missing
    db_session.commit()
    history = build_investment_history(db_session, account_ids=[first.id, second.id], months=6, live_total=2100)
    assert history.change_amount == 100
    assert history.change_pct == pytest.approx(5)  # 100 on 2,000


def test_a_gain_on_a_large_deposit_is_measured_on_the_whole_amount(db_session):
    account = _brokerage(db_session)
    _record(db_session, account, {d: 10_201 if d <= 100 else 100 for d in range(200, -1, -1)})
    _deposit(db_session, account, 100, 10_000)
    db_session.commit()
    history = build_investment_history(db_session, account_ids=[account.id], months=6, live_total=10_201)
    assert history.change_amount == 101
    assert history.change_pct == pytest.approx(1)  # not 101%


def test_comparison_with_the_market_starts_when_ledger_started_recording(db_session):
    account = _brokerage(db_session)
    _record(db_session, account, {d: (1000 if d > 5 else 1600) * (1.1 if d <= 2 else 1) for d in range(10, -1, -1)})
    _deposit(db_session, account, 5, 600)
    assert build_investment_history(db_session, account_ids=[account.id], months=6, live_total=1760).comparison is None  # no prices
    for d in range(40, 0, -1):
        if d not in (10, 9):  # like a weekend
            db_session.add(MarketPrice(ticker="VOO", price_date=date.today() - timedelta(days=d), close_price=500 if d > 3 else 525))
    db_session.commit()
    c = build_investment_history(db_session, account_ids=[account.id], months=6, live_total=1760).comparison
    assert c.since == str(date.today() - timedelta(days=10)) and len(c.points) == 11
    assert (c.points[0].portfolio_pct, c.points[0].sp500_pct) == (0, 0)
    assert c.change_pct == pytest.approx(10) and c.change_amount == pytest.approx(160)
    assert c.sp500_pct == pytest.approx(5)
