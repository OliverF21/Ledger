# backend/tests/test_optimization_service.py
"""The optimizer as the app runs it, on made-up portfolios. The engine's own cases are in test_portfolio_engine.py."""
from __future__ import annotations

import os

from cryptography.fernet import Fernet

os.environ.setdefault("ENCRYPTION_KEY", Fernet.generate_key().decode())

import pytest  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app.models import Account, Base, SectorConstraint, TickerConstraint, User  # noqa: E402
from app.services import model_file_service  # noqa: E402
from app.services.optimization_service import build_current_risk, build_optimization_suggestion  # noqa: E402
from tests.optimizer_fixtures import MODEL, seed  # noqa: E402


@pytest.fixture(autouse=True)
def made_up_model(monkeypatch):
    monkeypatch.setattr(model_file_service, "load", lambda: MODEL)


@pytest.fixture
def new_db(tmp_path):
    """Call for a fresh database: tests that compare two portfolios need two."""
    opened = []

    def make():
        engine = create_engine(f"sqlite:///{tmp_path / f'opt{len(opened)}.db'}")
        Base.metadata.create_all(engine)
        session = sessionmaker(bind=engine, autoflush=False)()
        session.add(User(id=1, username="default_user"))
        session.commit()
        opened.append(session)
        return session

    yield make
    for session in opened:
        session.close()


def run(db):
    return build_optimization_suggestion(db)


def weights(data, which="suggested"):
    return {w.ticker: getattr(w, f"{which}_weight_pct") for w in data.tickers}


def notes(data):
    return " | ".join(e["reason"] for e in data.clip_log)


BOOK = {"VOO": 6000, "NVDA": 700, "KO": 700, "XOM": 700, "JPM": 700, "AMD": 600, "AAPL": 600}


def test_stock_inside_voo_counts_toward_the_company_limit(new_db):
    db = new_db()
    seed(db, BOOK)
    data = run(db)
    w = weights(data)
    assert w["NVDA"] + 0.08 * w["VOO"] <= 10.01  # 60% VOO already holds 4.8% NVDA
    assert w["VOO"] == 60.0 and "was used" not in notes(data)
    assert [o.name for o in data.objectives] == ["max_sharpe"]


def test_past_gains_do_not_change_the_expected_return(new_db):
    # Today's mix has the same weights both times, so its expected return may not move when every past return rises
    a, b = new_db(), new_db()
    seed(a, BOOK)
    seed(b, BOOK, shift=0.002)
    first, second = run(a), run(b)
    assert first.current_expected_return_pct == second.current_expected_return_pct
    share = {k: v / 100 for k, v in weights(first, "current").items()}
    by_hand = sum(share[k] * (MODEL["funds"][k]["beta"] if k == "VOO" else MODEL["stocks"][k]["beta"]) * 0.07
                  + share[k] * (0 if k == "VOO" else MODEL["stocks"][k]["tilt"]) for k in share)
    assert first.current_expected_return_pct == pytest.approx(100 * (by_hand + 0.05), abs=0.01)  # 5% cash, the default


def test_spy_and_voo_are_one_position(new_db):
    a, b = new_db(), new_db()
    seed(a, {"SPY": 4000, "VOO": 2000, "NVDA": 700, "KO": 3300})
    seed(b, {"VOO": 6000, "NVDA": 700, "KO": 3300})
    first, second = run(a), run(b)
    assert weights(first) == weights(second)
    assert first.current_volatility_pct == second.current_volatility_pct
    market = next(w for w in first.tickers if w.ticker == "VOO")
    assert market.label == "S&P 500" and market.holds == ["SPY", "VOO"]


def test_crypto_changes_nothing_even_a_coin_named_like_a_stock(new_db):
    a, b = new_db(), new_db()
    seed(a, BOOK)
    seed(b, {**BOOK, "COMP": 5000, "BTC-USD": 3000}, types={"COMP": "cryptocurrency", "BTC-USD": "cryptocurrency"})
    first, second = run(a), run(b)
    assert weights(first) == weights(second)
    assert weights(first, "current") == weights(second, "current")
    assert [w.current_dollar for w in first.tickers] == [w.current_dollar for w in second.tickers]
    assert first.current_volatility_pct == second.current_volatility_pct
    assert "Crypto is not included" in notes(second)


@pytest.mark.parametrize("crypto", [{}, {"BTC-USD": 3000}])
@pytest.mark.parametrize("extra, scale", [(10_000, 1.0), (-2_000, 0.8)])  # cash that is not invested, and margin
def test_cash_does_not_inflate_the_dollars_but_margin_lowers_them(new_db, crypto, extra, scale):
    db = new_db()
    seed(db, {**BOOK, **crypto}, types={t: "cryptocurrency" for t in crypto})
    account = db.query(Account).one()
    account.current_balance = float(account.current_balance) + extra
    db.commit()
    data = run(db)
    assert {w.ticker: w.current_dollar for w in data.tickers} == pytest.approx({t: v * scale for t, v in BOOK.items()})
    assert sum(w.suggested_dollar for w in data.tickers) == pytest.approx(10_000 * scale, abs=0.1)
    assert build_current_risk(db).value == pytest.approx(10_000 * scale)


def test_no_voo_held(new_db):
    db = new_db()
    seed(db, {"KO": 1000, "XOM": 1000, "JPM": 1000})
    data = run(db)
    assert weights(data)["VOO"] == 0 and sum(weights(data).values()) == pytest.approx(100, abs=0.05)


def test_only_funds_held(new_db):
    db = new_db()
    seed(db, {"VOO": 5000, "QQQ": 3000, "GLD": 2000})
    data = run(db)
    assert weights(data) == weights(data, "current")
    assert "no single stocks" in notes(data)


def test_stock_without_a_score_and_two_share_classes(new_db):
    db = new_db()
    seed(db, {"VOO": 5000, "NEW": 1000, "GOOG": 1000, "GOOGL": 1000, "KO": 1000, "BRK.B": 1000})
    data = run(db)
    assert data.objectives
    w = weights(data)
    assert w["GOOG"] + w["GOOGL"] + 0.04 * w["VOO"] <= 10.01 or "was used" in notes(data)
    assert "BRK.B" in w  # the user's own spelling
    assert "not recognized" not in notes(data)


def test_empty_settings_from_an_old_database(new_db):
    db = new_db()
    seed(db, BOOK)
    user = db.query(User).one()  # the same object the service gets; not saved, since a new database forbids NULL here
    user.optimization_position_cap_pct = user.optimization_concentration_strength = None
    data = run(db)
    assert data.position_cap_pct == 10.0 and data.objectives


@pytest.mark.parametrize("sector,floor,cap", [("energy", 90, 100), ("technology", 0, 1), ("utilities", 5, 100)])
def test_impossible_limits_give_no_suggestion(new_db, sector, floor, cap):
    db = new_db()
    seed(db, BOOK)
    db.add(SectorConstraint(user_id=1, sector=sector, floor_pct=floor, cap_pct=cap))
    db.commit()
    data = run(db)
    assert data.objectives == [] and data.suggested_sharpe is None
    assert weights(data) == weights(data, "current")  # today's weights, never equal ones
    assert sector in notes(data) and data.current_sharpe is not None


def test_ticker_limits_apply_to_stocks_and_are_reported_otherwise(new_db):
    db = new_db()
    seed(db, {**BOOK, "SPY": 500, "QQQ": 500})
    db.add_all([TickerConstraint(user_id=1, ticker="KO", floor_pct=0, cap_pct=3),
                TickerConstraint(user_id=1, ticker="SPY", floor_pct=0, cap_pct=10),
                TickerConstraint(user_id=1, ticker="QQQ", floor_pct=0, cap_pct=1)])
    db.commit()
    data = run(db)
    assert weights(data)["KO"] <= 3.01
    assert "The limit on SPY does nothing" in notes(data) and "The limit on QQQ does nothing" in notes(data)
    assert weights(data)["QQQ"] == weights(data, "current")["QQQ"]


def test_short_history_is_left_out_and_named(new_db):
    db = new_db()
    seed(db, BOOK, days={"XOM": 60})
    data = run(db)
    assert "XOM" not in weights(data) and "XOM" in notes(data)
    assert sum(weights(data, "current").values()) == pytest.approx(100, abs=0.05)


def test_waits_for_voo_prices(new_db):
    db = new_db()
    seed(db, BOOK, days={"VOO": 60})
    data = run(db)
    assert data.insufficient_data and "VOO" in notes(data)


def test_an_unrecognized_holding_stays_fixed(new_db):
    db = new_db()
    seed(db, {**BOOK, "MYSTX": 1000}, types={"MYSTX": "mutual fund"})
    data = run(db)
    assert weights(data)["MYSTX"] == weights(data, "current")["MYSTX"] and "MYSTX" in notes(data)


@pytest.mark.parametrize("holdings", [{}, {"VOO": 1000}])
def test_nothing_to_optimize(new_db, holdings):
    db = new_db()
    seed(db, holdings)
    assert run(db).insufficient_data


def test_market_ends_at_the_share_set_and_funds_do_not_move(new_db):
    db = new_db()
    seed(db, {**BOOK, "QQQ": 1000}, market_share_pct=30)
    data = run(db)
    w = weights(data)
    assert w["VOO"] == 30.0 and w["QQQ"] == weights(data, "current")["QQQ"]
    assert data.max_market_share_pct == pytest.approx(100 - w["QQQ"], abs=0.01)


def test_a_market_share_that_does_not_fit_becomes_the_most_possible(new_db):
    db = new_db()
    seed(db, {"VOO": 5000, "QQQ": 5000, "KO": 1000}, market_share_pct=80)
    data = run(db)
    assert data.objectives and "You set 80% in the S&P 500, but only 55% is possible" in notes(data)
    assert weights(data)["VOO"] == pytest.approx(data.max_market_share_pct, abs=0.01)
    assert weights(data)["QQQ"] == weights(data, "current")["QQQ"]

    db.query(User).one().optimization_market_share_pct = 55  # where the slider ends: 54.55 rounded
    db.commit()
    data = run(db)
    assert data.objectives and "You set" not in notes(data)


def test_each_holding_shows_its_risk_and_what_its_expected_return_is_made_of(new_db):
    db = new_db()
    seed(db, {**BOOK, "NEW": 500})
    data = run(db)
    assert sum(w.current_risk_share_pct for w in data.tickers) == pytest.approx(100, abs=0.1)
    assert sum(w.suggested_risk_share_pct for w in data.tickers) == pytest.approx(100, abs=0.1)
    total = sum(w.current_weight_pct * (w.cash_pct + w.beta_pct + w.tilt_pct) for w in data.tickers) / 100
    assert total == pytest.approx(data.current_expected_return_pct, abs=0.02)
    rows = {w.ticker: w for w in data.tickers}
    assert rows["NEW"].no_score and rows["NEW"].tilt_pct == 0
    assert not rows["NVDA"].no_score and rows["NVDA"].beta_pct == pytest.approx(1.9 * 7)


def test_industry_warnings_and_model_age(new_db, monkeypatch):
    db = new_db()
    seed(db, {"VOO": 2000, "NVDA": 4000, "AMD": 2000, "KO": 2000})
    data = run(db)
    assert any(w.startswith("Chips:") and "counting funds" in w for w in data.industry_warnings)
    assert data.model_as_of == MODEL["as_of"] and not data.model_stale
    monkeypatch.setattr(model_file_service, "load", lambda: {**MODEL, "as_of": "2020-01-31"})
    assert run(db).model_stale


def test_the_curve_keeps_the_market_share_and_the_funds(new_db):
    db = new_db()
    seed(db, {**BOOK, "QQQ": 1000}, market_share_pct=30)
    data = run(db)
    qqq = weights(data)["QQQ"]
    for p in [*data.frontier_points, *data.frontier_lower_points, data.highest_sharpe]:
        assert p["weights_pct"]["VOO"] == 30 and p["weights_pct"]["QQQ"] == pytest.approx(qqq, abs=0.06)
        assert sum(p["weights_pct"].values()) == pytest.approx(100, abs=0.5)
    assert data.highest_sharpe["sharpe"] >= max(data.suggested_sharpe, *(p["sharpe"] for p in data.frontier_points)) - 0.01
    assert len(data.possible_portfolios) == 1500
    calmest = min(v for v, _ in data.possible_portfolios)
    assert calmest >= data.frontier_points[0]["volatility_pct"] - 0.01


def test_no_curve_when_everything_is_in_the_market(new_db):
    db = new_db()
    seed(db, BOOK, market_share_pct=100)
    data = run(db)
    assert data.frontier_points is None and data.highest_sharpe is None and weights(data)["VOO"] == 100


def test_a_loosened_cap_says_what_was_used(new_db):
    db = new_db()
    seed(db, {"VOO": 6000, "KO": 2000, "XOM": 2000})
    data = run(db)
    assert data.position_cap_pct == 10 and 20 < data.position_cap_used_pct < 21
    assert f"{data.position_cap_used_pct}% was used" in data.position_cap_note and data.position_cap_note in notes(data)
    db.query(User).one().optimization_position_cap_pct = 40
    db.commit()
    assert run(db).position_cap_used_pct is None and run(db).position_cap_note is None
