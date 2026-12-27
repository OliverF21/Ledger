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
from sqlalchemy.orm import Session

from app.models import Account, BalanceSnapshot, InvestmentTransaction

EXTERNAL_CASH_FLOW_TYPES = ("cash", "transfer")
SETTLEMENT_DAYS = 5  # how far a deposit's date may be from the day it shows in the balance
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


@dataclass(frozen=True)
class Performance:
    points: list[TWRPoint]
    totals: list[float]
    net_deposits: float
    gain: float  # dollars, deposits not counted


def external_cash_flows(db: Session, account_ids: list[int], start: date, end: date) -> list[CashFlow]:
    """External deposits/withdrawals between the brokerage and outside accounts
    — the flows a TWR calculation must exclude and an XIRR calculation must use
    as its dated cashflows. Internal buys/sells/dividends are already reflected
    in the account's balance and must NOT be treated as external flows."""
    if not account_ids:
        return []
    rows = (
        db.query(InvestmentTransaction)
        .filter(
            InvestmentTransaction.account_id.in_(account_ids),
            InvestmentTransaction.type.in_(EXTERNAL_CASH_FLOW_TYPES),
            InvestmentTransaction.date >= start,
            InvestmentTransaction.date <= end,
        )
        .order_by(InvestmentTransaction.date.asc())
        .all()
    )
    return [
        CashFlow(date=t.date, amount=-float(t.amount))
        for t in rows
        if (t.subtype or "").strip().lower() in EXTERNAL_CASH_FLOW_SUBTYPES
    ]


def _flow_day(flow: CashFlow, days: list[date], balances: dict[date, float]) -> date | None:
    """The recorded day a flow first shows up in the balance: normally the first one on or after its date. A brokerage may
    credit a deposit some days before or after the transaction's date, so a large flow goes to the nearby day whose jump in
    the balance fits it best. None: it is already in the first balance, or not in one yet."""
    later = [d for d in days[1:] if d >= flow.date]
    usual = later[0] if later and flow.date > days[0] else None
    if usual is None:
        return None
    before = dict(zip(days[1:], days))
    if abs(flow.amount) < LARGE_FLOW * abs(balances[before[usual]]):
        return usual

    def misfit(d: date) -> float:
        return abs(balances[d] - balances[before[d]] - flow.amount)

    near = [d for d in days[1:] if abs((d - flow.date).days) <= SETTLEMENT_DAYS]
    best = min(near, key=misfit, default=usual)
    return best if misfit(best) < misfit(usual) / 2 else usual


def _valuations(db: Session, account_ids: list[int], end: date, live: bool) -> list[Valuation]:
    """One row per recorded day, over the whole history. Worked out per account, because accounts are recorded on different
    days: one that is missing keeps its last balance, and one that is linked later comes in as new money, not as a gain.
    live also uses today's balance."""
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
        for flow in external_cash_flows(db, [account_id], days[0], end):
            d = _flow_day(flow, days, own)
            if d is None:
                continue
            flows.setdefault(d, []).append(flow)
            # Modified Dietz: money counts for the part of the period it was there. A deposit from the start of its day,
            # a withdrawal until the end of it
            present = (d - flow.date).days + (1 if flow.amount > 0 else 0)
            weighted[d] = weighted.get(d, 0.0) + flow.amount * min(max(present / (d - before[d]).days, 0.0), 1.0)

    out: list[Valuation] = []
    total = 0.0
    for d in sorted(change):
        invested = total + weighted.get(d, 0.0)
        total += change[d]
        out.append(Valuation(d, total, flows.get(d, []), invested))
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
        if now.invested > 0:
            growth *= 1 + (now.total - flow - before.total) / now.invested
        points.append(TWRPoint(now.date, growth))
    return Performance(points, [v.total for v in window], deposits, window[-1].total - window[0].total - deposits)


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
