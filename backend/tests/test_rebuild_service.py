"""A made-up account is simulated forward day by day. Ledger then sees only today's holdings and the transactions, and has to
find the values of the simulation again."""
from __future__ import annotations

import os
import random
from collections import defaultdict
from datetime import date, timedelta

from cryptography.fernet import Fernet

os.environ.setdefault("ENCRYPTION_KEY", Fernet.generate_key().decode())

import pytest  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app.models import (  # noqa: E402
    Account, BalanceSnapshot, Base, Holding, InvestmentTransaction, Item, MarketPrice, Security, User,
)
from app.services.investment_service import build_investment_history  # noqa: E402
from app.services.returns_service import build_performance  # noqa: E402

TODAY = date.today()
DAYS = 500
SPLIT_DAY = 200  # days ago, 4-for-1 in BBB


def ago(n: int) -> date:
    return TODAY - timedelta(days=n)


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, autoflush=False)()
    session.add_all([User(id=1, username="default_user"), Item(id=1, user_id=1, item_id="item", access_token_encrypted="x")])
    session.commit()
    yield session
    session.close()
    engine.dispose()


class World:
    """One account, its trades in the shares and prices of their day, and its true value each day."""

    def __init__(self, db, seed=0):
        self.db, self.rng = db, random.Random(seed)
        self.price: dict[str, dict[int, float]] = {}
        self.securities = {}
        for ticker in ("VOO", "AAA", "BBB", "CCC"):
            p, series = 100.0, {}
            for n in range(DAYS, -1, -1):
                p *= 1 + self.rng.gauss(0.0004, 0.015)
                series[n] = p
            self.price[ticker] = series
            for n, p in series.items():  # Yahoo: dividends taken out of close_price, splits out of both
                factor = 4 if ticker == "BBB" and n > SPLIT_DAY else 1
                db.add(MarketPrice(ticker=ticker, price_date=ago(n), close_price=p * (0.95 if n > 100 else 1), actual_close=p, split_factor=factor))
            self.securities[ticker] = Security(plaid_security_id=ticker, ticker_symbol=ticker, type="equity")
            db.add(self.securities[ticker])
        self.accounts = 0
        db.flush()

    def traded_at(self, ticker, n):
        """The price people paid that day, before any later split."""
        return self.price[ticker][n] * (4 if ticker == "BBB" and n > SPLIT_DAY else 1)

    def account(self, events: dict[int, list[tuple]], linked: int = 0, cash: float = 0.0, held=None):
        """events: {days ago: [("deposit", dollars) | ("buy" or "sell", ticker, dollars) | ("dividend", ticker, dollars)]}"""
        self.accounts += 1
        account = Account(item_id=1, plaid_account_id=f"a{self.accounts}", name="x", type="investment")
        self.db.add(account)
        self.db.flush()
        shares = defaultdict(float, held or {})
        true, growth, before = {}, {}, None
        index = 1.0
        for n in range(max(events), -1, -1):
            if n == SPLIT_DAY:
                shares["BBB"] *= 4
            start_value = cash + sum(k * self.traded_at(t, n) for t, k in shares.items())
            flow = 0.0
            for i, (kind, *what) in enumerate(events.get(n, [])):
                ticker, dollars = what if len(what) == 2 else (None, what[0])
                quantity = dollars / self.traded_at(ticker, n) if kind in ("buy", "sell") else 0
                if kind == "deposit":
                    cash, flow = cash + dollars, flow + dollars
                elif kind == "dividend":
                    cash += dollars
                else:
                    sign = 1 if kind == "buy" else -1
                    shares[ticker] += sign * quantity
                    cash -= sign * dollars
                amount = dollars if kind == "buy" else -dollars
                self.db.add(InvestmentTransaction(
                    account_id=account.id, plaid_investment_transaction_id=f"{account.id}-{n}-{i}", name=kind,
                    security_id=self.securities[ticker].id if ticker else None,
                    type=kind if quantity else "cash", subtype=("withdrawal" if dollars < 0 else "deposit") if kind == "deposit" else kind,
                    amount=amount, quantity=quantity * (-1 if kind == "sell" else 1),
                    price=self.traded_at(ticker, n) if quantity else None, date=ago(n),
                ))
            true[n] = cash + sum(k * self.traded_at(t, n) for t, k in shares.items())
            if before:
                index *= (true[n] - flow) / before if flow <= 0 else true[n] / (before + flow) if before + flow else 1
            growth[n], before = index, true[n]
            assert start_value is not None
        for ticker, k in shares.items():
            if k > 1e-9:
                self.db.add(Holding(account_id=account.id, security_id=self.securities[ticker].id, quantity=k,
                                    institution_price=self.price[ticker][0], institution_value=k * self.price[ticker][0]))
        account.current_balance = true[0]
        for n in range(linked, -1, -1):
            self.db.add(BalanceSnapshot(account_id=account.id, balance=true[n], snapshot_date=ago(n)))
        self.db.commit()
        return account, true, growth


EVENTS = {
    450: [("deposit", 10_000)], 449: [("buy", "AAA", 6_000), ("buy", "BBB", 3_000)],
    300: [("deposit", 4_000), ("buy", "CCC", 4_500)], 250: [("dividend", "AAA", 80)],
    220: [("sell", "BBB", 1_000)], 150: [("sell", "CCC", 2_000), ("buy", "BBB", 2_500)],
    90: [("deposit", -900)], 40: [("sell", "AAA", 1_200)],
}


def performance(db, *accounts):
    return build_performance(db, [a.id for a in accounts], ago(365), TODAY, live=True)


@pytest.mark.parametrize("linked", [0, 60])
def test_values_and_growth_come_back_through_sales_splits_dividends_and_deposits(db, linked):
    account, true, growth = World(db).account(EVENTS, linked=linked)
    p = performance(db, account)
    assert p.points[0].date == ago(365) and p.recorded_from == ago(linked)
    for point, total in zip(p.points, p.totals):
        assert total == pytest.approx(true[(TODAY - point.date).days], rel=1e-4)
    assert p.points[-1].growth_index == pytest.approx(growth[0] / growth[365], rel=2e-3)
    assert p.gain == pytest.approx(true[0] - true[365] - (4_000 - 900), abs=1)


def test_random_accounts_come_back(db):
    world = World(db, seed=1)
    rng = random.Random(7)
    for _ in range(12):
        events, held, cash = {480: [("deposit", 20_000)]}, defaultdict(float), 20_000.0
        for n in sorted(rng.sample(range(1, 480), 40), reverse=True):
            ticker = rng.choice(["AAA", "BBB", "CCC"])
            worth = held[ticker] * world.price[ticker][n]
            if worth > 500 and rng.random() < 0.45:
                dollars = worth * rng.choice([1.0, 0.5])
                events[n] = [("sell", ticker, dollars)]
                held[ticker] -= dollars / world.price[ticker][n]
                cash += dollars
            elif cash > 100:
                dollars = cash * rng.uniform(0.2, 0.9)
                events[n] = [("buy", ticker, dollars)]
                held[ticker] += dollars / world.price[ticker][n]
                cash -= dollars
        account, true, growth = world.account(events)
        p = performance(db, account)
        assert p.points[0].date == ago(365)
        assert p.totals[0] == pytest.approx(true[365], rel=1e-3)
        assert p.points[-1].growth_index == pytest.approx(growth[0] / growth[365], rel=2e-3)


def test_the_page_uses_it_instead_of_todays_holdings(db):
    account, true, growth = World(db).account(EVENTS, linked=2)
    h = build_investment_history(db, account_ids=[account.id], months=12, live_total=true[0])
    assert (h.basis, h.recorded_from) == ("recorded", str(ago(2)))
    assert h.comparison.since == str(ago(365)) and h.comparison.recorded_from == str(ago(2))
    assert h.change_pct == h.comparison.change_pct == pytest.approx((growth[0] / growth[365] - 1) * 100, abs=0.3)


def forget(db, name, days_ago):
    db.query(InvestmentTransaction).filter_by(name=name, date=ago(days_ago)).delete()
    db.commit()


@pytest.mark.parametrize("name, days_ago", [("sell", 150), ("deposit", 450), ("deposit", 300), ("buy", 150), ("sell", 220)])
def test_a_missing_transaction_gives_no_line_instead_of_a_wrong_one(db, name, days_ago):
    account, true, _ = World(db).account(EVENTS, linked=2)
    forget(db, name, days_ago)
    p = performance(db, account)
    assert p.points[0].date == ago(2)


def test_an_account_without_any_deposit_listed_is_not_rebuilt_from_phantom_cash(db):
    world = World(db)
    events = {450: [("deposit", 6_000), ("buy", "AAA", 6_000)]} | {n: [("deposit", 1_000), ("buy", "BBB", 1_000)] for n in range(400, 0, -40)}
    account, *_ = world.account(events)
    db.query(InvestmentTransaction).filter_by(name="deposit").delete()
    db.commit()
    assert performance(db, account).points[0].date == TODAY


def test_it_starts_later_when_something_held_has_no_price(db):
    account, true, _ = World(db).account(EVENTS | {200: [("sell", "CCC", 4_000)], 150: []}, linked=2)
    db.query(MarketPrice).filter_by(ticker="CCC").delete()
    db.commit()
    p = performance(db, account)
    held_ccc_until = 200 if true else 0
    assert ago(held_ccc_until) <= p.points[0].date <= ago(2)


def test_a_ticker_that_now_belongs_to_another_company_counts_as_no_price(db):
    account, *_ = World(db).account(EVENTS, linked=2)
    for row in db.query(MarketPrice).filter_by(ticker="AAA"):
        row.actual_close = 7
    db.commit()
    assert performance(db, account).points[0].date == ago(2)


def test_an_account_opened_later_is_new_money_and_one_that_cannot_be_rebuilt_holds_back_the_rest(db):
    world = World(db)
    first, true_first, _ = world.account(EVENTS)
    second, true_second, _ = world.account({120: [("deposit", 5_000), ("buy", "AAA", 5_000)]})
    p = performance(db, first, second)
    assert p.points[0].date == ago(365)
    assert p.gain == pytest.approx(true_first[0] - true_first[365] - 3_100 + true_second[0] - 5_000, abs=1)
    db.query(InvestmentTransaction).filter_by(account_id=second.id).delete()
    db.commit()
    assert performance(db, first, second).points[0].date == TODAY


def test_shares_moved_in_from_another_brokerage_are_not_a_gain(db):
    world = World(db)
    account, true, _ = world.account({450: [("deposit", 5_000), ("buy", "AAA", 5_000)], 200: [("deposit", 3_000), ("buy", "CCC", 3_000)]})
    deposit, buy = db.query(InvestmentTransaction).filter_by(date=ago(200)).order_by(InvestmentTransaction.name.desc()).all()
    deposit, buy = (deposit, buy) if deposit.name == "deposit" else (buy, deposit)
    db.delete(deposit)
    buy.type = buy.subtype = "transfer"
    db.commit()
    p = performance(db, account)
    assert p.points[0].date == ago(365)
    assert p.gain == pytest.approx(true[0] - true[365] - 3_000, abs=1)


def test_a_paycheck_contribution_counts_once(db):
    from app.services.returns_service import new_money

    def t(i, kind, amount, day=0):
        return InvestmentTransaction(id=i, type=kind, subtype="contribution", amount=amount, date=ago(day))

    assert new_money([t(1, "buy", 100)]) == {1: 100}
    assert new_money([t(1, "buy", 100), t(2, "cash", -100, 1)]) == {2: 100}
