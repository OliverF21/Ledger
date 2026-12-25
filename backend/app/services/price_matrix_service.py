# backend/app/services/price_matrix_service.py
"""
Price/weight data access + basic portfolio stats: resolves which held
tickers have usable price history, builds the date-aligned price matrix used
for mean/covariance estimation, computes current portfolio weights from
holdings, and derives annualized expected return/volatility/Sharpe from a
weight vector.

Extracted from optimization_service.py (previously private, `_`-prefixed
helpers) into its own module so other services can depend on this data-access
layer without reaching into optimization_service.py's private API.
"""
from __future__ import annotations

from datetime import date

import numpy as np
from sqlalchemy.orm import Session

from app.models import Holding, MarketPrice, Security
from app.services.investment_service import (
    _investment_accounts,
    account_gross_holdings,
    scaled_holding_market_value,
)
from app.services.portfolio_math_service import TRADING_DAYS_PER_YEAR

# NOTE: this is 252 (trading days), NOT risk_service.py's 365. That module's
# series is a daily BalanceSnapshot (observed every calendar day regardless
# of market hours -- see its own TRADING_DAYS_PER_YEAR comment). This
# module's series is MarketPrice rows, which for equities/ETFs exist only on
# actual trading days (confirmed via app/price_provider.py's yf.download()
# call, which returns no weekend/holiday rows) -- roughly 252/year, not 365.
# Annualizing a per-trading-day mean/variance by calendar days overstates
# both by ~365/252 (~1.45x return, ~1.20x volatility), which is exactly the
# bug that made this engine's Sharpe ratios implausible (50+) compared to
# the reference mockup script's pypfopt-based numbers (pypfopt defaults to
# 252 internally). Re-exported from portfolio_math_service so this and
# optimization_service.py/efficient_frontier_service.py can't drift apart
# from each other again the way they did before.


def priceable_tickers(db: Session, tickers: list[str], start: date, end: date) -> list[str]:
    """Held tickers that have at least one MarketPrice row in the lookback
    window. A single ticker yfinance can't resolve (money-market funds,
    unusual symbols) shouldn't disable optimization for the rest of the
    book — drop it here so `tickers` only contains names `price_matrix` can
    actually use."""
    if not tickers:
        return []
    rows = (
        db.query(MarketPrice.ticker)
        .filter(MarketPrice.ticker.in_(tickers), MarketPrice.price_date >= start, MarketPrice.price_date <= end)
        .distinct()
        .all()
    )
    priceable = {row[0] for row in rows}
    return [t for t in tickers if t in priceable]


def is_crypto(security: Security) -> bool:
    """Judged on the holding's security, not the ticker alone: some coins share a ticker with a company (COMP, LTC, SUI)."""
    return security.type == "cryptocurrency" or (security.ticker_symbol or "").upper().endswith("-USD")


def held_tickers(db: Session, account_ids: list[int], *, exclude_crypto: bool = False) -> list[str]:
    if not account_ids:
        return []
    rows = (
        db.query(Security)
        .join(Holding, Holding.security_id == Security.id)
        .filter(
            Holding.account_id.in_(account_ids),
            Security.ticker_symbol.isnot(None),
            Security.is_cash_equivalent.is_(False),
        )
        .all()
    )
    return sorted({s.ticker_symbol for s in rows if s.ticker_symbol and not (exclude_crypto and is_crypto(s))})


def price_matrix(db: Session, tickers: list[str], start: date, end: date) -> tuple[list[date], np.ndarray]:
    """Rows = the UNION of every ticker's available dates in [start, end],
    columns = tickers (in `tickers` order). A ticker with no price on a given
    date -- most commonly a date before that ticker's IPO/listing -- gets
    NaN there, not a dropped row: recently-listed tickers legitimately have
    less history than long-listed ones, and this must not let one such
    ticker silently truncate every OTHER ticker's estimation window down to
    its own inception date (previously an intersection of dates common to
    every ticker did exactly that -- a single ~30-day-old ticker collapsed a
    3-year lookback for the whole book to ~30 days). Downstream consumers
    (portfolio_math_service.ledoit_wolf_shrinkage, and the nanmean in
    optimization_service.py) are NaN-aware: covariance is estimated pairwise
    per asset pair, using only the dates where BOTH have a real observation.
    """
    rows = (
        db.query(MarketPrice.ticker, MarketPrice.price_date, MarketPrice.close_price)
        .filter(MarketPrice.ticker.in_(tickers), MarketPrice.price_date >= start, MarketPrice.price_date <= end)
        .all()
    )
    by_ticker: dict[str, dict[date, float]] = {t: {} for t in tickers}
    for ticker, price_date, close_price in rows:
        by_ticker[ticker][price_date] = float(close_price)

    if not by_ticker or not any(by_ticker.values()):
        return [], np.array([])
    all_dates = sorted(set.union(*(set(d.keys()) for d in by_ticker.values())))
    if not all_dates:
        return [], np.array([])

    matrix = np.array([[by_ticker[t].get(d, np.nan) for t in tickers] for d in all_dates])
    return all_dates, matrix


def price_returns(prices: np.ndarray) -> np.ndarray:
    """Per-ticker returns aligned to `prices[1:]` dates.

    `price_matrix` uses the UNION of every ticker's dates, so a crypto
    weekend row (or any interior gap) is NaN for equities. Naively doing
    `prices[1:]/prices[:-1]-1` then turns the *next* equity close into NaN
    too (Monday / SaturdayNaN), wiping out that name's whole weekend-spanning
    return. Use each ticker's previous *valid* price instead.
    """
    values = np.asarray(prices, dtype=float)
    if values.ndim != 2 or values.shape[0] < 2:
        return np.empty((0, 0 if values.ndim < 2 else values.shape[1]))
    rows, cols = values.shape
    out = np.full((rows - 1, cols), np.nan)
    for j in range(cols):
        last_px = np.nan
        for i in range(rows):
            px = values[i, j]
            if not np.isfinite(px) or px == 0:
                continue
            if np.isfinite(last_px):
                out[i - 1, j] = px / last_px - 1.0
            last_px = px
    return out


def current_dollar_values(
    db: Session, account_ids: list[int], tickers: list[str], *, exclude_crypto: bool = False
) -> dict[str, float]:
    """Current market value per ticker, in dollars -- the raw figure
    `current_weights` below normalizes into a percentage. Exposed separately
    so callers that need the dollar amount (e.g. showing "$X -> $Y" next to
    a suggested reallocation) aren't stuck re-deriving it from a percentage
    and a total they'd otherwise have to recompute themselves."""
    accounts_by_id = {a.id: a for a in _investment_accounts(db) if a.id in account_ids}
    holdings = (
        db.query(Holding)
        .join(Security)
        .filter(Holding.account_id.in_(account_ids), Security.ticker_symbol.isnot(None))
        .all()
        if account_ids else []
    )
    # With crypto excluded, take its value out of the account's balance too, so that owning it changes no other number
    crypto_by_account: dict[int, float] = {}
    if exclude_crypto:
        for h in holdings:
            if is_crypto(h.security):
                crypto_by_account[h.account_id] = crypto_by_account.get(h.account_id, 0.0) + float(h.institution_value or 0)
        holdings = [h for h in holdings if not is_crypto(h.security)]
    holdings = [h for h in holdings if h.security.ticker_symbol in tickers]
    gross_by_account = account_gross_holdings(holdings)
    value_by_ticker: dict[str, float] = {t: 0.0 for t in tickers}
    for h in holdings:
        value = scaled_holding_market_value(h, accounts_by_id[h.account_id], gross_by_account)
        crypto = crypto_by_account.get(h.account_id, 0.0)
        balance = float(accounts_by_id[h.account_id].current_balance or 0)
        if crypto and gross_by_account[h.account_id] > 0:
            net = balance - crypto if balance > crypto else gross_by_account[h.account_id]
            value = float(h.institution_value or 0) * net / gross_by_account[h.account_id]
        value_by_ticker[h.security.ticker_symbol] += value
    return value_by_ticker


def current_weights(db: Session, account_ids: list[int], tickers: list[str]) -> dict[str, float]:
    value_by_ticker = current_dollar_values(db, account_ids, tickers)
    total = sum(value_by_ticker.values())
    if total <= 0:
        return {t: 0.0 for t in tickers}
    return {t: v / total * 100 for t, v in value_by_ticker.items()}


def portfolio_stats(
    weights: np.ndarray, mean_returns: np.ndarray, cov: np.ndarray, risk_free_rate_pct: float
) -> tuple[float, float, float | None]:
    expected_return = float(np.dot(weights, mean_returns)) * TRADING_DAYS_PER_YEAR
    volatility = float(np.sqrt(weights @ cov @ weights)) * np.sqrt(TRADING_DAYS_PER_YEAR)
    sharpe = (expected_return - risk_free_rate_pct / 100) / volatility if volatility > 0 else None
    return expected_return * 100, volatility * 100, sharpe
