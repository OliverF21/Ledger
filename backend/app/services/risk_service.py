# backend/app/services/risk_service.py
"""
Portfolio risk and performance, in two independent halves:

- Risk of what is held today: volatility, Sharpe, beta and value at risk. The same calculation as the "Current" dot on the
  efficient frontier (optimization_service.build_current_risk), so the page cannot show two different answers. Sharpe uses
  the model's expected return, not past returns.
- What the accounts really did: max drawdown, CAGR, TWR and MWR, from the balance history (app.services.returns_service).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

import numpy as np
from sqlalchemy.orm import Session

from app.services.investment_service import _investment_accounts
from app.services.optimization_service import build_current_risk
from app.services.portfolio_engine import TRADING_DAYS_PER_YEAR
from app.services.returns_service import TWRPoint, build_cagr, build_mwr_xirr, build_twr_series

MIN_DATA_POINTS = 5
VAR_HORIZON_DAYS = [1, 5, 21]  # trading days: a day, a week, a month
Z_95, Z_99 = 1.645, 2.326  # normal distribution


@dataclass(frozen=True)
class VarHorizon:
    """The loss that is passed only 5% or 1% of the time over this many trading days."""
    days: int
    var_95_pct: float
    var_95_dollar: float
    var_99_pct: float
    var_99_dollar: float


@dataclass(frozen=True)
class RiskMetricsData:
    lookback_days: int  # for the balance history only
    as_of: str
    data_points: int  # days of balance history
    # what is held today
    volatility_pct: float | None
    sharpe_ratio: float | None
    beta: float | None  # to the S&P 500
    var_horizons: list[VarHorizon]
    left_out: list[str]  # held, but not counted: crypto and too few prices
    portfolio_value_used: float | None
    # what the accounts did
    max_drawdown_pct: float | None
    drawdown_duration_days: int | None
    cagr_pct: float | None
    twr_pct: float | None
    mwr_pct: float | None


def _round(x: float | None) -> float | None:
    return None if x is None else round(x, 2)


def _max_drawdown(twr_series: list[TWRPoint]) -> tuple[float | None, int | None]:
    if len(twr_series) < 2:
        return None, None
    arr = np.array([p.growth_index for p in twr_series], dtype=float)
    running_max = np.maximum.accumulate(arr)
    drawdowns = (arr - running_max) / running_max
    max_dd = float(drawdowns.min())

    trough_idx = int(drawdowns.argmin())
    peak_idx = int(np.argmax(arr[: trough_idx + 1]))
    # BalanceSnapshot rows only exist on days a sync ran, so the index gap
    # between peak and trough can undercount elapsed time whenever a sync was
    # missed — use the actual calendar-day difference instead.
    duration_days = (twr_series[trough_idx].date - twr_series[peak_idx].date).days
    return max_dd * 100, duration_days


def _var_horizons(volatility: float, value: float) -> list[VarHorizon]:
    """Loss = z x volatility x square root of time, assuming no gain to soften it."""
    rows = []
    for days in VAR_HORIZON_DAYS:
        loss_95, loss_99 = (min(z * volatility * (days / TRADING_DAYS_PER_YEAR) ** 0.5, 1.0) for z in (Z_95, Z_99))
        rows.append(VarHorizon(days, round(loss_95 * 100, 2), round(loss_95 * value, 2),
                               round(loss_99 * 100, 2), round(loss_99 * value, 2)))
    return rows


def build_risk_metrics(db: Session, *, lookback_days: int = 365) -> RiskMetricsData:
    lookback_days = max(30, min(int(lookback_days), 1825))
    end = date.today()
    start = end - timedelta(days=lookback_days)
    account_ids = [a.id for a in _investment_accounts(db)]

    risk = build_current_risk(db)
    today = {
        "volatility_pct": risk.volatility_pct if risk else None,
        "sharpe_ratio": risk.sharpe if risk else None,
        "beta": risk.beta if risk else None,
        "var_horizons": _var_horizons(risk.volatility, risk.value) if risk else [],
        "left_out": risk.left_out if risk else [],
        "portfolio_value_used": round(risk.value, 2) if risk else None,
    }

    twr_series = build_twr_series(db, account_ids, start, end, live=True)
    past = dict.fromkeys(("max_drawdown_pct", "drawdown_duration_days", "cagr_pct", "twr_pct", "mwr_pct"))
    if len(twr_series) >= MIN_DATA_POINTS:
        first, last = twr_series[0].growth_index, twr_series[-1].growth_index
        drawdown, days = _max_drawdown(twr_series)
        past = {
            "max_drawdown_pct": _round(drawdown),
            "drawdown_duration_days": days,
            "cagr_pct": _round(build_cagr(twr_series)),
            "twr_pct": _round((last / first - 1) * 100 if first else None),
            "mwr_pct": _round(build_mwr_xirr(db, account_ids, start, end, live=True)),
        }
    return RiskMetricsData(lookback_days=lookback_days, as_of=end.isoformat(), data_points=len(twr_series), **today, **past)
