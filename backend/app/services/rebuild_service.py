"""
What an account was worth before Ledger first recorded it. Plaid gives no past balances, but it gives up to 24 months of
transactions: start from today's holdings and cash, undo one transaction after the other, and price what was held each day.

A transaction that is missing cannot be seen, only its traces. So a rebuilt history is thrown away when it does not match the
first balance Ledger recorded, or when it needs shares or cash that were never there. It starts later when something was held
that has no price. A wrong line would be worse than a short one.
"""
from __future__ import annotations

from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from statistics import median

from sqlalchemy.orm import Session, joinedload

from app.models import Account, Holding, InvestmentTransaction, MarketPrice, Security
from app.services.price_sync_service import price_ticker
from app.services.returns_service import SETTLEMENT_DAYS, external_amount, is_cash, new_money

SMALL = 0.02  # of the account. What cannot be priced or explained is ignored below this
MATCH = 0.02  # how close the rebuilt value must be to the first recorded balance
IDLE_CASH = 0.10  # of the account. More, in an account without a single deposit, means that deposits are missing
PRICE_MATCH = 0.15  # a ticker whose closes are further from the prices paid is another security
STALE_DAYS = 10


@dataclass(frozen=True)
class Rebuilt:
    values: dict[date, float]  # end of day, only before the first recorded day
    opened: bool  # the account was empty before its first transaction


class _Prices:
    """Closes as traded, on today's share count. (The other close in MarketPrice also has dividends taken out.)"""

    def __init__(self, db: Session, tickers: set[str], start: date):
        self.days: dict[str, list[date]] = defaultdict(list)
        self.rows: dict[str, list[tuple[float, float]]] = defaultdict(list)
        rows = (
            db.query(MarketPrice.ticker, MarketPrice.price_date, MarketPrice.actual_close, MarketPrice.split_factor)
            .filter(MarketPrice.ticker.in_(tickers), MarketPrice.price_date >= start, MarketPrice.actual_close.isnot(None))
            .order_by(MarketPrice.price_date)
        )
        for ticker, day, close, factor in rows:
            self.days[ticker].append(day)
            self.rows[ticker].append((float(close), float(factor or 1)))

    def _at(self, ticker: str, day: date) -> tuple[float, float] | None:
        i = bisect_right(self.days[ticker], day) - 1
        if i < 0 or (day - self.days[ticker][i]).days > STALE_DAYS:
            return None
        return self.rows[ticker][i]

    def close(self, ticker: str, day: date) -> float | None:
        row = self._at(ticker, day)
        return row[0] if row else None

    def shares_today(self, ticker: str, day: date) -> float:
        """How many of today's shares one share of that day became through splits."""
        row = self._at(ticker, day)
        return row[1] if row else 1.0


def _key(security: Security) -> str:
    return price_ticker(security) or f"#{security.id}"


def _rebuild(account: Account, holdings: list[Holding], transactions: list[InvestmentTransaction], prices: _Prices,
             market_days: list[date], first_recorded: date, recorded_value: float, today: date) -> Rebuilt | None:
    if not transactions or account.current_balance is None:
        return None
    shares: dict[str, float] = defaultdict(float)
    last_price: dict[str, float] = {}  # for what Yahoo has no price for
    evidence: dict[str, list[float]] = defaultdict(list)
    cash = float(account.current_balance)

    def note_price(key: str, price, day: date) -> None:
        if not price:
            return
        on_todays_shares = float(price) / prices.shares_today(key, day)
        last_price.setdefault(key, on_todays_shares)
        close = prices.close(key, day)
        if close:
            evidence[key].append(on_todays_shares / close)

    for h in holdings:
        if is_cash(h.security):
            continue
        shares[_key(h.security)] += float(h.quantity)
        cash -= float(h.institution_value or 0)
        note_price(_key(h.security), h.institution_price, today)
    transactions = sorted(transactions, key=lambda t: t.date, reverse=True)
    for t in transactions:
        if not is_cash(t.security) and t.quantity:
            note_price(_key(t.security), t.price, t.date)
    wrong_ticker = {k for k, ratios in evidence.items() if abs(median(ratios) - 1) > PRICE_MATCH}
    sold_short = {k for k, n in shares.items() if n < 0}
    cash_today = cash_then = cash

    def value(day: date) -> tuple[float, float]:
        """The value on a day, and how much of it is guessed from an old price."""
        total, guessed = cash, 0.0
        for key, n in shares.items():
            if abs(n) < 1e-6:
                continue
            close = None if key in wrong_ticker else prices.close(key, day)
            total += n * (close if close is not None else last_price.get(key, 0.0))
            if close is None:
                guessed += abs(n) * last_price.get(key, float("inf"))
        return total, guessed

    external = new_money(transactions)
    has_deposits = any(amount > 0 for amount in external.values())
    by_day: dict[date, list[InvestmentTransaction]] = defaultdict(list)
    for t in transactions:
        by_day[t.date].append(t)
    start = transactions[-1].date
    days = sorted({d for d in market_days if start <= d <= today} | set(by_day) | {first_recorded, today}, reverse=True)

    values: dict[date, float] = {}
    matches = stop = False
    short_since: date | None = None
    most = 0.0
    for day in days:
        worth, guessed = value(day)
        size = max(abs(worth), 1.0)
        most = max(most, abs(worth))
        if guessed > SMALL * size:
            if day >= first_recorded:
                return None
            break
        # A purchase can be dated some days before the deposit that paid for it, so cash may be short for a moment
        if cash < min(cash_today, 0.0) - SMALL * most:
            short_since = short_since or day
            if (short_since - day).days > SETTLEMENT_DAYS:
                return None
        else:
            short_since = None
        if day < first_recorded:
            values[day] = worth
            cash_then = cash
        # The balance may be from before or after that day's trades, at that day's or the day before's prices
        if abs((day - first_recorded).days) <= 4 and abs(worth - recorded_value) <= MATCH * abs(recorded_value):
            matches = True

        for t in by_day.get(day, []):
            key, amount, quantity = _key(t.security) if t.security else "", float(t.amount), float(t.quantity or 0)
            kind, subtype = (t.type or "").lower(), (t.subtype or "").strip().lower()
            now = quantity * prices.shares_today(key, day)
            if is_cash(t.security) or not quantity or kind in ("cash", "fee"):
                if t.id in external:
                    cash -= external[t.id]
                elif kind not in ("buy", "sell") or not is_cash(t.security):  # moving cash into a money fund changes nothing
                    cash += amount
            elif kind in ("buy", "sell"):
                shares[key] -= abs(now) if kind == "buy" else -abs(now)
                if t.id not in external:
                    cash += abs(amount) if kind == "buy" else -abs(amount)
            elif subtype == "split":
                pass  # shares_today has it
            elif t.id in external and external[t.id]:
                shares[key] -= now
            elif abs(now) * last_price.get(key, float("inf")) <= SMALL * size:  # mergers, spin-offs, assignments
                shares[key] -= now
                cash += amount
            else:
                stop = True  # what it did to the account is not known
                break
        if stop:
            break
        for key in {_key(t.security) for t in by_day.get(day, []) if t.security} - sold_short:
            if -shares.get(key, 0.0) * last_price.get(key, 0.0) > SMALL * size:
                return None  # more was bought than was ever held: a sale is missing

    if not matches or not values:
        return None
    # Selling one stock and buying another leaves cash for a while. Cash that is still there at the very start, in an account
    # without a single deposit, means that the deposits are missing
    if not has_deposits and cash_then > max(cash_today, 0.0) + IDLE_CASH * abs(values[min(values)]):
        return None
    empty = all(abs(n) * last_price.get(k, 0.0) <= SMALL * most for k, n in shares.items())
    reached_start = min(values) == start
    if reached_start and empty and cash > SMALL * most:
        return None  # only cash, from nowhere: the deposits are missing
    return Rebuilt(values, reached_start and empty)


def rebuild_balances(db: Session, recorded: dict[int, dict[date, float]], today: date) -> dict[int, Rebuilt]:
    """{account id: its values before the first recorded day}, for the accounts where the transactions add up."""
    ids = list(recorded)
    accounts = db.query(Account).filter(Account.id.in_(ids)).all()
    holdings: dict[int, list[Holding]] = defaultdict(list)
    for h in db.query(Holding).options(joinedload(Holding.security)).filter(Holding.account_id.in_(ids)):
        holdings[h.account_id].append(h)
    transactions: dict[int, list[InvestmentTransaction]] = defaultdict(list)
    query = db.query(InvestmentTransaction).options(joinedload(InvestmentTransaction.security))
    for t in query.filter(InvestmentTransaction.account_id.in_(ids), InvestmentTransaction.date <= today):
        transactions[t.account_id].append(t)
    # Nothing to add when an account's transactions begin after its first recorded day
    accounts = [a for a in accounts if transactions[a.id] and min(t.date for t in transactions[a.id]) < min(recorded[a.id])]
    if not accounts:
        return {}

    securities = [x.security for a in accounts for x in (*holdings[a.id], *transactions[a.id]) if x.security]
    start = min(t.date for a in accounts for t in transactions[a.id])
    prices = _Prices(db, {_key(s) for s in securities} | {"VOO"}, start - timedelta(days=STALE_DAYS))
    out = {}
    for a in accounts:
        first = min(recorded[a.id])
        rebuilt = _rebuild(a, holdings[a.id], transactions[a.id], prices, prices.days["VOO"], first, recorded[a.id][first], today)
        if rebuilt:
            out[a.id] = rebuilt
    return out
