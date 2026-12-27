from __future__ import annotations

from datetime import date
from decimal import Decimal

import pandas as pd
import pytest

from app.price_provider import fetch_daily_closes


def _multi_ticker_frame() -> pd.DataFrame:
    idx = pd.to_datetime(["2026-01-02", "2026-01-03", "2026-01-04"])
    columns = pd.MultiIndex.from_tuples([
        ("AAPL", "Adj Close"), ("AAPL", "Close"), ("AAPL", "Stock Splits"),
        ("SPY", "Adj Close"), ("SPY", "Close"), ("SPY", "Stock Splits"),
    ])
    data = [
        [192.53, 193.0, 0.0, 470.10, 471.0, 0.0],
        [float("nan"), float("nan"), 0.0, 471.20, 472.0, 0.0],  # AAPL had no print this day in the fixture
        [194.00, 194.5, 4.0, 472.50, 473.0, 0.0],
    ]
    return pd.DataFrame(data, index=idx, columns=columns)


def _single_ticker_frame() -> pd.DataFrame:
    """yfinance always returns MultiIndex even for single ticker."""
    idx = pd.to_datetime(["2026-01-02", "2026-01-03", "2026-01-04"])
    # Single-ticker DataFrame created via pd.concat, matching yfinance's actual behavior
    single_df = pd.DataFrame(
        {"Adj Close": [192.53, 193.10, 194.00], "Close": [193.0, 193.5, 194.0], "Stock Splits": [0.0, 0.0, 0.0]},
        index=idx
    )
    return pd.concat([single_df], axis=1, keys=["AAPL"], names=["Ticker", "Price"])


def test_fetch_daily_closes_parses_multi_ticker_frame(monkeypatch):
    monkeypatch.setattr("app.price_provider.yf.download", lambda *a, **k: _multi_ticker_frame())

    result = fetch_daily_closes(["AAPL", "SPY"], start=date(2026, 1, 2), end=date(2026, 1, 5))

    assert [p[:2] for p in result["AAPL"]] == [
        (date(2026, 1, 2), Decimal("192.53")),
        (date(2026, 1, 4), Decimal("194.0")),
    ]
    assert [p[:2] for p in result["SPY"]] == [
        (date(2026, 1, 2), Decimal("470.1")),
        (date(2026, 1, 3), Decimal("471.2")),
        (date(2026, 1, 4), Decimal("472.5")),
    ]


def test_fetch_daily_closes_empty_tickers_returns_empty_dict():
    assert fetch_daily_closes([], start=date(2026, 1, 1), end=date(2026, 1, 2)) == {}


def test_fetch_daily_closes_missing_ticker_returns_empty_list(monkeypatch):
    monkeypatch.setattr("app.price_provider.yf.download", lambda *a, **k: _multi_ticker_frame())

    result = fetch_daily_closes(["AAPL", "DOESNOTEXIST"], start=date(2026, 1, 2), end=date(2026, 1, 5))

    assert result["DOESNOTEXIST"] == []


def test_fetch_daily_closes_single_ticker_returns_parsed_closes(monkeypatch):
    """Verify single-ticker requests work correctly with yfinance's MultiIndex format."""
    monkeypatch.setattr("app.price_provider.yf.download", lambda *a, **k: _single_ticker_frame())

    result = fetch_daily_closes(["AAPL"], start=date(2026, 1, 2), end=date(2026, 1, 5))

    assert [p[:2] for p in result["AAPL"]] == [
        (date(2026, 1, 2), Decimal("192.53")),
        (date(2026, 1, 3), Decimal("193.1")),
        (date(2026, 1, 4), Decimal("194.0")),
    ]


def test_a_split_counts_for_the_days_before_it(monkeypatch):
    monkeypatch.setattr("app.price_provider.yf.download", lambda *a, **k: _multi_ticker_frame())
    result = fetch_daily_closes(["AAPL", "SPY"], start=date(2026, 1, 2), end=date(2026, 1, 5))
    assert result["AAPL"] == [  # 4-for-1 on January 4, whose own price is already the new one
        (date(2026, 1, 2), Decimal("192.53"), Decimal("193.0"), Decimal("4.0")),
        (date(2026, 1, 4), Decimal("194.0"), Decimal("194.5"), Decimal("1.0")),
    ]
    assert {p.split_factor for p in result["SPY"]} == {Decimal("1.0")}
