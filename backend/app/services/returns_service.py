# backend/app/services/returns_service.py
"""
Cash-flow-aware portfolio return calculations. Raw balance deltas overstate or
understate performance whenever money moves in/out (a deposit reads as a fake
gain, a withdrawal as a fake loss). Time-weighted return (TWR) isolates
investment-selection performance from the user's deposit/withdrawal timing;
money-weighted return (XIRR) is "what the user actually earned," sensitive to
that timing. risk_service.py (Task 7) uses the TWR series for
volatility/Sharpe/VaR/drawdown/beta; the /investments/risk/metrics endpoint
(Task 8) surfaces both TWR and XIRR side by side.

IMPORTANT: this assumes Plaid's InvestmentTransaction.amount sign convention
for type == "cash" mirrors buy/sell (positive = cash leaving the brokerage, so
a deposit is negative). Verify this against real data before trusting the
output — see the plan doc, Task 6 Step 1.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from scipy.optimize import brentq
from sqlalchemy.orm import Session, joinedload

from app.models import Account, BalanceSnapshot, InvestmentTransaction, Security

EXTERNAL_CASH_FLOW_TYPES = ("cash", "transfer")
SETTLEMENT_DAYS = 5  # how far a deposit's date may be from the day it shows in the balance
TINY = 0.01  # of the balance before or after. A return on less money than this says nothing
LARGE_FLOW = 0.05  # of the balance. Smaller ones cannot be told apart from the market moving

# Plaid's investment_transaction_type is a coarse enum: dividends, interest,
# and capital-gain distributions all share type == "cash" with deposits and
# withdrawals, distinguished only by `subtype`. Only these subtypes represent
# money genuinely crossing the brokerage boundary (external to the account);
# everything else with type in EXTERNAL_CASH_FLOW_TYPES (dividend, interest,
# qualified dividend, long-term/short-term capital gain, etc.) is investment
# income already reflected in the balance and must stay out of TWR/XIRR flows.
EXTERNAL_CASH_FLOW_SUBTYPES = {
    "deposit", "withdrawal", "contribution", "distribution", "transfer", "send", "request",
}


@dataclass(frozen=True)
class TWRPoint:
    date: date
    growth_index: float  # growth of $1 invested at the start of the series


@dataclass(frozen=True)
class CashFlow:
    date: date
    amount: float  # positive = money in (deposit), negative = money out (withdrawal)


@dataclass(frozen=True)
class Valuation:
    """All accounts together on one day that at least one of them was recorded."""
    date: date
    total: float
    flows: list[CashFlow]  # money that came in or went out since the day before in the list
    invested: float  # the money that could earn something in between: yesterday's total plus the flows, by time present
    recorded: bool = True  # False: rebuilt from transactions, before Ledger recorded anything


@dataclass(frozen=True)
class Performance:
    points: list[TWRPoint]
    totals: list[float]
    net_deposits: float
    gain: float  # dollars, deposits not counted
    recorded_from: date  # earlier points are rebuilt from transactions


def is_cash(security: Security | None) -> bool:
    return security is None or bool(security.is_cash_equivalent) or security.type == "cash"


def external_amount(t: InvestmentTransaction) -> float | None:
    """Money (or shares, at their value) that crossed the brokerage's border: positive = in. None: it stayed inside.
    Buys, sells and dividends are already in the balance and are not external."""
    kind, subtype = (t.type or "").lower(), (t.subtype or "").strip().lower()
    if kind == "buy" and subtype == "contribution":  # a 401(k) buys straight from the paycheck
        return abs(float(t.amount))
    if kind not in EXTERNAL_CASH_FLOW_TYPES or subtype not in EXTERNAL_CASH_FLOW_SUBTYPES:
        return None
    shares = float(t.quantity or 0)
    if kind == "transfer" and shares and not is_cash(t.security):  # shares moved between brokerages: their count has the sign
        value = abs(float(t.amount)) or abs(shares) * float(t.price or 0)
        return value if shares > 0 else -value
    return -float(t.amount)


def new_money(transactions: list[InvestmentTransaction]) -> dict[int, float]:
    """{transaction id: external amount} of one account."""
    found = {t.id: (t, amount) for t in transactions if (amount := external_amount(t)) is not None}
    paid_in = [(t.date, amount) for t, amount in found.values() if t.type != "buy" and amount > 0]
    # A contribution that is also listed as a deposit counts once
    twice = [
        t.id for t, amount in found.values()
        if t.type == "buy" and any(abs(a - amount) < 0.01 and abs((d - t.date).days) <= SETTLEMENT_DAYS for d, a in paid_in)
    ]
    return {i: amount for i, (_, amount) in found.items() if i not in twice}


def external_cash_flows(db: Session, account_ids: list[int], start: date, end: date) -> list[CashFlow]:
    """Deposits and withdrawals: the flows a TWR calculation must exclude and an
    XIRR calculation must use as its dated cashflows."""
    if not account_ids:
        return []
    rows = (
        db.query(InvestmentTransaction)
        .options(joinedload(InvestmentTransaction.security))
        .filter(
            InvestmentTransaction.account_id.in_(account_ids),
            InvestmentTransaction.type.in_((*EXTERNAL_CASH_FLOW_TYPES, "buy")),
            InvestmentTransaction.date >= start,
            InvestmentTransaction.date <= end,
        )
        .order_by(InvestmentTransaction.date.asc())
        .all()
    )
    amounts = {}
    for account_id in account_ids:
        amounts |= new_money([t for t in rows if t.account_id == account_id])
    return [CashFlow(date=t.date, amount=amounts[t.id]) for t in rows if t.id in amounts]


def _flow_day(flow: CashFlow, days: list[date], balances: dict[date, float], first_recorded: date, placed: dict[date, float]) -> date | None:
    """The recorded day a flow first shows up in the balance: normally the first one on or after its date. A brokerage may
    credit a deposit some days before or after the transaction's date, so a large flow goes to the nearby day whose jump in
    the balance fits it best, after the flows already `placed`. Rebuilt days are made from the transactions, so there the date is
    exact. None: it is already in the first balance, or not in one yet."""
    later = [d for d in days[1:] if d >= flow.date]
    usual = later[0] if later and flow.date > days[0] else None
    if usual is None:
        return None
    before = dict(zip(days[1:], days))
    if usual < first_recorded or abs(flow.amount) < LARGE_FLOW * abs(balances[before[usual]]):
        return usual

    def misfit(d: date) -> float:
        return abs(balances[d] - balances[before[d]] - placed.get(d, 0.0) - flow.amount)

    near = [d for d in days[1:] if d >= first_recorded and abs((d - flow.date).days) <= SETTLEMENT_DAYS]
    best = min(near, key=misfit, default=usual)
    return best if misfit(best) < misfit(usual) / 2 else usual


def _add_rebuilt(db: Session, balances: dict[int, dict[date, float]], today: date) -> None:
    """Put the days from before the first recorded one in `balances`, as far back as every account is known. An account that
    was still to be opened is known: it was empty. One that cannot be rebuilt holds the others back unless it is tiny."""
    from app.services.rebuild_service import SMALL, rebuild_balances

    rebuilt = rebuild_balances(db, balances, today)
    if not rebuilt:
        return
    latest = {i: abs(own[max(own)]) for i, own in balances.items()}
    known_from = [
        min(rebuilt[i].values) if i in rebuilt else min(own)
        for i, own in balances.items()
        if not (i in rebuilt and rebuilt[i].opened) and latest[i] > SMALL * sum(latest.values())
    ]
    start = min(max(known_from, default=date.min), min(min(own) for own in balances.values()))
    for i, r in rebuilt.items():
        balances[i] |= {d: v for d, v in r.values.items() if d >= start}


def _without_gaps(own: dict[date, float]) -> dict[date, float]:
    """Without a balance of 0 on a single recorded day between two others that are not 0: the bank did not report it. If the
    money really left and came back, its withdrawal and deposit cancel out on the next day."""
    days = sorted(own)
    gaps = {d for before, d, after in zip(days, days[1:], days[2:]) if own[d] == 0 and own[before] and own[after]}
    return {d: v for d, v in own.items() if d not in gaps}


def _valuations(db: Session, account_ids: list[int], end: date, live: bool) -> list[Valuation]:
    """One row per recorded day, over the whole history. Worked out per account, because accounts are recorded on different
    days: one that is missing keeps its last balance, and one that is linked later comes in as new money, not as a gain.
    live also uses today's balance, and what the transactions say from before Ledger recorded anything."""
    if not account_ids:
        return []
    balances: dict[int, dict[date, float]] = {}
    for row in db.query(BalanceSnapshot).filter(BalanceSnapshot.account_id.in_(account_ids), BalanceSnapshot.snapshot_date <= end):
        balances.setdefault(row.account_id, {})[row.snapshot_date] = float(row.balance)
    if live:
        for account in db.query(Account).filter(Account.id.in_(account_ids), Account.current_balance.isnot(None)):
            balances.setdefault(account.id, {})[end] = float(account.current_balance)
    if not balances:
        return []
    balances = {account_id: _without_gaps(own) for account_id, own in balances.items()}
    recorded_from = {account_id: min(own) for account_id, own in balances.items()}
    if live:
        _add_rebuilt(db, balances, end)

    first = min(min(b) for b in balances.values())
    change: dict[date, float] = {}
    flows: dict[date, list[CashFlow]] = {}
    weighted: dict[date, float] = {}
    for account_id, own in balances.items():
        days = sorted(own)
        for d, before in zip(days, [None, *days]):
            change[d] = change.get(d, 0.0) + own[d] - (own[before] if before else 0.0)
        if days[0] > first:
            flows.setdefault(days[0], []).append(CashFlow(days[0], own[days[0]]))
        before = dict(zip(days[1:], days))
        placed: dict[date, float] = {}
        for flow in external_cash_flows(db, [account_id], days[0], end):
            d = _flow_day(flow, days, own, recorded_from[account_id], placed)
            if d is None:
                continue
            placed[d] = placed.get(d, 0.0) + flow.amount
            flows.setdefault(d, []).append(flow)
            # Modified Dietz: money counts for the part of the period it was there. A deposit from the start of its day,
            # a withdrawal until the end of it. One that the balance shows before its date came in on the day it shows
            present = max((d - flow.date).days, 0) + (1 if flow.amount > 0 else 0)
            weighted[d] = weighted.get(d, 0.0) + flow.amount * min(present / (d - before[d]).days, 1.0)

    out: list[Valuation] = []
    total = 0.0
    for d in sorted(change):
        invested = total + weighted.get(d, 0.0)
        total += change[d]
        out.append(Valuation(d, total, flows.get(d, []), invested, d >= min(recorded_from.values())))
    return out


def _since(valuations: list[Valuation], start: date) -> list[Valuation]:
    """From the last day recorded on or before `start`, or from the first day when there is none."""
    earlier = sum(v.date <= start for v in valuations)
    return valuations[max(earlier - 1, 0):]


def build_performance(db: Session, account_ids: list[int], start: date, end: date, *, live: bool = False) -> Performance | None:
    """
    What the money did, without what was deposited or withdrawn. The percentage is time-weighted: the gain of each period
    between two recorded days, divided by the money that was there, linked together. It can be compared with an index.
    """
    window = _since(_valuations(db, account_ids, end, live), start)
    if not window:
        return None
    growth, deposits = 1.0, 0.0
    points = [TWRPoint(window[0].date, 1.0)]
    for before, now in zip(window, window[1:]):
        flow = sum(f.amount for f in now.flows)
        deposits += flow
        if now.invested > TINY * max(before.total, now.total, 0.0):
            growth *= 1 + (now.total - flow - before.total) / now.invested
        points.append(TWRPoint(now.date, growth))
    recorded_from = next((v.date for v in window if v.recorded), window[-1].date)
    return Performance(points, [v.total for v in window], deposits, window[-1].total - window[0].total - deposits, recorded_from)


def build_twr_series(db: Session, account_ids: list[int], start: date, end: date, *, live: bool = False) -> list[TWRPoint]:
    """Time-weighted return as a growth-of-$1 index."""
    performance = build_performance(db, account_ids, start, end, live=live)
    return performance.points if performance else []


def build_cagr(series: list[TWRPoint]) -> float | None:
    """Annualized return of a TWR growth-index series, as a percentage."""
    if len(series) < 2:
        return None
    days = (series[-1].date - series[0].date).days
    if days <= 0 or series[0].growth_index <= 0:
        return None
    total_growth = series[-1].growth_index / series[0].growth_index
    if total_growth <= 0:
        return None
    return (total_growth ** (365.0 / days) - 1) * 100


def build_mwr_xirr(db: Session, account_ids: list[int], start: date, end: date, *, live: bool = False) -> float | None:
    """
    Money-weighted return (XIRR): the discount rate that zeroes the NPV of the
    starting balance (as an outflow), every external cash flow in between, and
    the ending balance (as an inflow). Unlike TWR, this IS sensitive to when
    the user deposited/withdrew — "what did the user's money actually earn,"
    not "how did the strategy perform."
    """
    window = _since(_valuations(db, account_ids, end, live), start)
    if not window:
        return None
    dates = [v.date for v in window]
    start_value, end_value = window[0].total, window[-1].total

    dated_flows = [CashFlow(date=dates[0], amount=-start_value)]
    # The flows' signs are the portfolio's (positive = money in). XIRR needs the
    # investor's (negative = money the investor put in), so flip them here.
    # Flows of the last day count: that day's balance already has them in it.
    dated_flows += [
        CashFlow(date=min(max(f.date, dates[0]), dates[-1]), amount=-f.amount)
        for v in window[1:]
        for f in v.flows
    ]
    dated_flows.append(CashFlow(date=dates[-1], amount=end_value))

    if all(f.amount <= 0 for f in dated_flows) or all(f.amount >= 0 for f in dated_flows):
        return None  # no sign change - XIRR undefined (e.g. zero balance throughout)

    def npv(rate: float) -> float:
        return sum(
            f.amount / ((1 + rate) ** ((f.date - dates[0]).days / 365.0))
            for f in dated_flows
        )

    try:
        return brentq(npv, -0.99, 10.0) * 100
    except ValueError:
        return None
