from __future__ import annotations

import os

from cryptography.fernet import Fernet

os.environ.setdefault("ENCRYPTION_KEY", Fernet.generate_key().decode())

import pytest  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app.models import Base, SectorConstraint, User  # noqa: E402
from app.services import model_file_service  # noqa: E402
from app.services.optimization_service import build_optimization_suggestion  # noqa: E402
from tests.optimizer_fixtures import MODEL, seed  # noqa: E402


@pytest.fixture()
def memdb(tmp_path, monkeypatch):
    from app import database

    engine = create_engine(
        f"sqlite:///{tmp_path / 'ledger.db'}", connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(engine)
    TestSession = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    monkeypatch.setattr(database, "SessionLocal", TestSession)
    yield TestSession


@pytest.fixture()
def client(memdb):
    import main
    from app import database
    from app.auth import require_auth
    from fastapi.testclient import TestClient

    main.app.dependency_overrides[require_auth] = lambda: 1

    def _get_db():
        s = memdb()
        try:
            yield s
        finally:
            s.close()
    main.app.dependency_overrides[database.get_db] = _get_db
    yield TestClient(main.app)
    main.app.dependency_overrides.clear()


def test_get_risk_metrics_with_no_data_returns_nulls(client):
    resp = client.get("/api/investments/risk/metrics")
    assert resp.status_code == 200
    body = resp.json()
    assert body["volatility_pct"] is None
    assert body["data_points"] == 0
    assert body["lookback_days"] == 365


def test_get_risk_metrics_respects_lookback_days_param(client):
    resp = client.get("/api/investments/risk/metrics?lookback_days=90")
    assert resp.status_code == 200
    assert resp.json()["lookback_days"] == 90


def test_get_risk_metrics_rejects_out_of_range_lookback(client):
    resp = client.get("/api/investments/risk/metrics?lookback_days=5")
    assert resp.status_code == 422


def test_get_optimization_with_no_holdings_returns_insufficient_data(client, db_session):
    # Advanced mode must be on to reach the insufficient-data path at all --
    # off (the default) returns the disabled result instead, which is a
    # different case (see test_get_optimization_disabled_toggle_returns_empty_result).
    db_session.query(User).filter_by(id=1).one().optimization_advanced_enabled = True
    db_session.commit()

    resp = client.get("/api/investments/risk/optimize")
    assert resp.status_code == 200
    body = resp.json()
    assert body["insufficient_data"] is True
    assert body["tickers"] == []


def test_get_optimization_disabled_toggle_returns_empty_result(client, db_session):
    # optimization_advanced_enabled defaults to False -- there is no
    # separate "basic" engine underneath it, so off means no optimizer
    # output at all, distinct from insufficient_data (which means the
    # engine ran and didn't have enough data).
    resp = client.get("/api/investments/risk/optimize")
    assert resp.status_code == 200
    body = resp.json()
    assert body["advanced_enabled"] is False
    assert body["insufficient_data"] is False
    assert body["tickers"] == []
    assert body["objectives"] == []


def test_get_optimization_rejects_out_of_range_lookback(client):
    resp = client.get("/api/investments/risk/optimize?lookback_days=10")
    assert resp.status_code == 422


def test_optimize_response_is_not_cacheable(client, db_session):
    """Run optimization repeats one URL. A stored GET would keep the first
    allocation after the user changed caps and clicked Run again. `run` is
    the cache-buster the page appends; it must not 422."""
    resp = client.get("/api/investments/risk/optimize?run=2")
    assert resp.status_code == 200
    assert resp.headers["cache-control"] == "no-store"


@pytest.fixture()
def db_session(memdb):
    """On the same database as `client`, with the one user the app expects."""
    session = memdb()
    session.add(User(id=1, username="default_user"))
    session.commit()
    try:
        yield session
    finally:
        session.close()


# Mirrors test_optimization_service.py's _GOOD_TICKERS/_FLAT_TICKERS: enough
# tickers (12) that the default 10% position cap stays binding rather than
# being auto-relaxed away by relax_position_cap_if_needed (which only kicks
# in below n=11 at a 10% cap). See that file's seeded_price_history
# docstring for the full empirical rationale (correlation structure, why the
# cap binds on specific flat tickers rather than the "good" ones, etc.).


BOOK = {"VOO": 6000, "NVDA": 700, "KO": 700, "XOM": 700, "JPM": 700, "AMD": 600, "AAPL": 600}


@pytest.fixture()
def book(db_session, monkeypatch):
    monkeypatch.setattr(model_file_service, "load", lambda: MODEL)
    seed(db_session, BOOK)


def _suggested(body: dict) -> dict[str, float]:
    return {t["ticker"]: t["suggested_weight_pct"] for t in body["objectives"][0]["tickers"]}


def test_changing_position_cap_changes_suggested_weights(client, db_session, book):
    tight = client.get("/api/investments/risk/optimize").json()
    db_session.query(User).one().optimization_position_cap_pct = 30
    db_session.commit()
    loose = client.get("/api/investments/risk/optimize").json()
    assert _suggested(tight) != _suggested(loose)
    assert max(v for t, v in _suggested(tight).items() if t != "VOO") <= 10.01


def test_optimize_endpoint_shape(client, book):
    response = client.get("/api/investments/risk/optimize")
    assert response.status_code == 200
    body = response.json()
    assert [o["name"] for o in body["objectives"]] == ["max_sharpe"]
    for row in body["objectives"][0]["tickers"]:
        assert set(row) == {"ticker", "current_weight_pct", "suggested_weight_pct", "current_dollar", "suggested_dollar",
                            "label", "holds", "current_risk_share_pct", "suggested_risk_share_pct", "cash_pct", "beta_pct",
                            "tilt_pct", "no_score"}
    assert body["frontier_points"] and set(body["frontier_points"][0]) == {"market_pct", "volatility_pct", "return_pct"}
    assert body["model_as_of"] == MODEL["as_of"] and body["model_stale"] is False
    market = next(t for t in body["tickers"] if t["ticker"] == "VOO")
    assert market["label"] == "Market (S&P 500)" and market["holds"] == ["VOO"]
    assert body["max_market_share_pct"] == 100  # nothing but stocks and the market
    for row in body["sector_breakdown"]:
        assert set(row) == {"sector", "weight_pct", "floor_pct", "cap_pct"}


def test_optimize_endpoint_explains_a_limit_that_cannot_be_met(client, db_session, book):
    db_session.add(SectorConstraint(user_id=1, sector="unheldsector", floor_pct=5.0, cap_pct=50.0))
    db_session.commit()
    body = client.get("/api/investments/risk/optimize").json()
    assert body["objectives"] == [] and body["suggested_sharpe"] is None
    assert any("unheldsector" in (e["reason"] or "") for e in body["clip_log"])


def test_api_shows_the_same_numbers_as_the_service(client, db_session, book):
    body = client.get("/api/investments/risk/optimize").json()
    data = build_optimization_suggestion(db_session)
    assert body["tickers"] == [vars(t) for t in data.tickers]
    assert body["suggested_sharpe"] == data.suggested_sharpe and body["frontier_points"] == data.frontier_points
