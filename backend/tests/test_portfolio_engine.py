"""Hand-worked cases for app/services/portfolio_engine.py, taken from model/toy_check.py."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from app.services import portfolio_engine as engine

REPO = Path(__file__).resolve().parents[2]


def test_the_two_copies_of_the_engine_are_identical():
    # The monthly job runs model/optimizer.py without the backend. Change the two files only together.
    copy = (REPO / "backend" / "app" / "services" / "portfolio_engine.py").read_bytes()
    assert copy == (REPO / "model" / "optimizer.py").read_bytes()


def test_two_assets_match_the_closed_form():
    w, solved = engine.max_sharpe(np.array([0.08, 0.03]), np.diag([0.04, 0.01]), upper=1, gamma=0)
    assert solved and w == pytest.approx([0.4, 0.6], abs=1e-4)


def test_market_funds_are_one_position():
    one = engine.bundle_market({"SPY": 0.3, "AAA": 0.4, "VOO": 0.1, "FXAIX": 0.2})
    assert one == pytest.approx({"VOO": 0.6, "AAA": 0.4})
    assert engine.bundle_market({"AAA": 1.0})["VOO"] == 0


# A made-up model: market premium 6%, two scored stocks (AAA has a second share class), a fund and an unscored stock
MODEL = {
    "premium": 0.06, "cash": 0.04, "same_company": {"AAAB": "AAA"},
    "stocks": {"AAA": {"beta": 1.0, "tilt": 0.0, "industry": "Chips"}, "BBB": {"beta": 1.5, "tilt": -0.01, "industry": "Banks"},
               "NEW": {"beta": None, "tilt": None, "industry": "Banks"}, "HALF": {"beta": 0.9, "tilt": None, "industry": "Banks"}},
    "funds": {"VOO": {"beta": 1.0, "tilt": 0.0, "holdings": {"AAA": 0.05, "AAAB": 0.03}, "industries": {"Chips": 0.5, "Other": 0.5}},
              "FND": {"beta": 1.1, "tilt": 0.0, "holdings": {"AAA": 0.2}, "industries": {"Chips": 1.0}}},
}
NAMES = ["AAA", "BBB", "NEW", "FND", "GOLD", "VOO"]
HELD = np.array([0.20, 0.10, 0.10, 0.10, 0.05, 0.45])


@pytest.fixture(scope="module")
def returns():
    rng = np.random.default_rng(1)
    market = rng.normal(0.0004, 0.01, 750)
    return np.column_stack([market * b + rng.normal(0, 0.01, 750) for b in (1, 1.5, 1.2, 1.1, 0.1)] + [market])


@pytest.fixture(scope="module")
def a(returns):
    return engine.assemble(NAMES, returns, MODEL)


def parts(a):
    return [a["voo"], a["movable"], a["look"]]


def test_expected_return_is_beta_and_tilt_never_past_gains(a, returns):
    assert a["mu"][[0, 1, 3, 5]] == pytest.approx([0.06, 0.08, 0.066, 0.06])
    assert engine.assemble(NAMES, returns + 0.01, MODEL)["mu"] == pytest.approx(a["mu"])
    assert a["tilt"][[2, 4]] == pytest.approx([0, 0])
    half = engine.assemble(["HALF", "VOO"], returns[:, [2, 5]], MODEL)
    assert (half["beta"][0], half["tilt"][0]) == pytest.approx((0.9, 0))


def test_only_single_stocks_move_and_fund_holdings_are_counted(a):
    assert list(a["movable"]) == [True, True, True, False, False, False]
    assert a["look"][0, 5] == pytest.approx(0.08)


def test_voo_gets_its_share_and_the_limit_counts_funds(a):
    w, solved, _ = engine.suggest(HELD, a["mu"], a["cov"], *parts(a), voo_share=0.60, cap=0.15)
    assert solved and [w[5], w[3], w[4], w.sum()] == pytest.approx([0.60, 0.10, 0.05, 1])
    assert w[0] + 0.60 * 0.08 + 0.10 * 0.2 < 0.15 + 1e-6


def test_impossible_company_limit_is_raised_and_said(a):
    _, _, notes = engine.suggest(HELD, a["mu"], a["cov"], *parts(a), cap=0.05)
    assert len(notes) == 1 and "was used" in notes[0]


def test_trading_limit_is_respected(a):
    w, _, _ = engine.suggest(HELD, a["mu"], a["cov"], *parts(a), cap=0.5, max_trade=0.03)
    assert [np.abs(w - HELD).sum() / 2, w.sum(), w[5]] == pytest.approx([0.03, 1, 0.45], abs=1e-5)


def test_no_solution_returns_todays_weights(a, monkeypatch):
    monkeypatch.setattr(engine, "max_sharpe", lambda *x, **k: (x[0] * 0, False))
    w, solved, _ = engine.suggest(HELD, a["mu"], a["cov"], *parts(a))
    assert not solved and w == pytest.approx(HELD)


def test_second_share_class_is_a_stock_and_shares_one_limit(returns):
    two = engine.assemble(["AAA", "AAAB", "BBB", "NEW", "VOO"], returns[:, [0, 1, 2, 3, 5]], MODEL)
    assert two["movable"][1] and two["source"][1] == "model"
    w, _, _ = engine.suggest(np.full(5, 0.2), two["mu"], two["cov"], *parts(two), cap=0.30, company=two["company"])
    assert w[0] + w[1] + 0.2 * 0.08 < 0.30 + 1e-6


def test_share_classes_share_one_limit_when_one_has_its_own(returns):
    two = engine.assemble(["AAA", "AAAB", "BBB", "NEW", "VOO"], returns[:, [0, 1, 2, 3, 5]], MODEL)
    for own in (0, 1):
        ceiling = np.full(5, np.nan)
        ceiling[own] = 0.05
        w, solved, notes = engine.suggest(np.full(5, 0.2), two["mu"], two["cov"], *parts(two), cap=0.30, company=two["company"], ceiling=ceiling)
        assert solved and notes == [] and w[own] < 0.05 + 1e-6
        assert w[0] + w[1] + 0.2 * 0.08 < 0.30 + 1e-6


def test_limits_per_ticker(a):
    floor, ceiling = np.full(6, np.nan), np.full(6, np.nan)
    floor[1], ceiling[0] = 0.12, 0.05
    w, solved, _ = engine.suggest(HELD, a["mu"], a["cov"], *parts(a), cap=0.30, floor=floor, ceiling=ceiling)
    assert solved and w[1] > 0.12 - 1e-6 and w[0] < 0.05 + 1e-6


def test_sector_limits_count_funds_and_may_be_impossible(a):
    share = np.array([1, 0, 0, 1, 0, 0.5])
    w, solved, _ = engine.suggest(HELD, a["mu"], a["cov"], *parts(a), cap=0.30, groups=[("Chips", share, 0.0, 0.38)])
    assert solved and w[0] < 0.055 + 1e-6
    _, solved, _ = engine.suggest(HELD, a["mu"], a["cov"], *parts(a), cap=0.30, groups=[("Chips", share, 0.0, 0.2)])
    assert not solved
