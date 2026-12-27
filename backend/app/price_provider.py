"""
Thin wrapper around yfinance for fetching historical daily close prices.
Isolated here (mirrors plaid_service.py's pattern) so the yfinance dependency
and its quirks (batch download, pandas return type) stay in one place — the
rest of the app never imports pandas or yfinance directly.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import NamedTuple

import yfinance as yf


class DailyPrice(NamedTuple):
    day: date
    close: Decimal  # dividends and splits taken out
    actual_close: Decimal | None = None  # only splits taken out
    split_factor: Decimal | None = None  # today's shares per share of that day


def _decimal(value) -> Decimal:
    return Decimal(str(round(float(value), 6)))


def fetch_daily_closes(tickers: list[str], start: date, end: date) -> dict[str, list[DailyPrice]]:
    """
    Batch-fetch daily close prices for `tickers` over [start, end). yfinance's
    `end` is exclusive, so callers wanting `end` included should pass end+1.
    Returns {ticker: [DailyPrice, ...]} sorted ascending by date; a ticker
    with no data (delisted, bad symbol, no trades in range) maps to [].
    """
    if not tickers:
        return {}

    data = yf.download(
        tickers,
        start=start.isoformat(),
        end=end.isoformat(),
        group_by="ticker",
        auto_adjust=False,
        actions=True,
        threads=True,
        progress=False,
    )

    result: dict[str, list[DailyPrice]] = {}
    for ticker in tickers:
        try:
            rows = data[ticker][["Adj Close", "Close", "Stock Splits"]]
        except KeyError:
            result[ticker] = []
            continue
        prices, factor = [], 1.0
        for idx, adjusted, actual, split in reversed(list(rows.itertuples(name=None))):
            if adjusted == adjusted and actual == actual:  # not NaN (no print that day for this ticker)
                prices.append(DailyPrice(idx.date(), _decimal(adjusted), _decimal(actual), _decimal(factor)))
            if split == split and split > 0:  # that day's price is already after the split
                factor *= float(split)
        result[ticker] = prices[::-1]
    return result
