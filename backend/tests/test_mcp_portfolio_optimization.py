# backend/tests/test_mcp_portfolio_optimization.py
from __future__ import annotations

import os
from contextlib import contextmanager

from cryptography.fernet import Fernet

# mcp_server.server imports app.services.optimization_service, which imports
# get_cached_risk_free_rate -> app_config -> app.security, which raises at
# import time if ENCRYPTION_KEY is unset. Match the same workaround used by
# other tests that transitively touch app.security (e.g.
# tests/test_optimization_service.py) so this file passes when run
# standalone, not just as part of the full suite.
os.environ.setdefault("ENCRYPTION_KEY", Fernet.generate_key().decode())

import pytest  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import Session, sessionmaker  # noqa: E402

from app.models import Base, User  # noqa: E402
from app.services import model_file_service  # noqa: E402
from app.services.optimization_service import build_optimization_suggestion  # noqa: E402
from mcp_server import server as mcp_server_module  # noqa: E402
from tests.optimizer_fixtures import DAYS, MODEL, seed  # noqa: E402


@pytest.fixture
def db_session(tmp_path) -> Session:
    db_path = tmp_path / "test-optimization.db"
    engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)

    session = SessionLocal()
    session.add(User(id=1, username="default_user"))
    session.commit()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def patch_ledger_session(db_session, monkeypatch):
    """Mirrors test_mcp_spending.py's fake_ledger_session pattern (see
    test_database_diagnostics_reports_active_paths_and_counts /
    test_chart_cash_flow_returns_inline_svg_image there): redirect the MCP
    server's read-only ledger_session() to yield this test's db_session
    instead of opening the real ledger.db."""

    @contextmanager
    def fake_ledger_session():
        yield db_session

    monkeypatch.setattr(mcp_server_module, "ledger_session", fake_ledger_session)


BOOK = {"VOO": 6000, "NVDA": 700, "KO": 700, "XOM": 700, "JPM": 700, "AMD": 600, "AAPL": 600}


@pytest.fixture(autouse=True)
def made_up_model(monkeypatch):
    monkeypatch.setattr(model_file_service, "load", lambda: MODEL)


def test_portfolio_optimization_tool_returns_structured_result(db_session, patch_ledger_session):
    seed(db_session, BOOK)

    result = mcp_server_module.portfolio_optimization()

    assert result.advanced_enabled is True and result.insufficient_data is False
    assert [o.name for o in result.objectives] == ["max_sharpe"]
    assert {t["ticker"] for t in result.objectives[0].tickers} == set(BOOK)
    assert result.data_points == DAYS and result.position_cap_pct == 10
    assert any(row["sector"] == "technology" for row in result.sector_breakdown)


def test_portfolio_optimization_tool_reports_insufficient_data_with_no_holdings(db_session, patch_ledger_session):
    """No investment holdings at all, advanced mode on -- the tool must
    still return a valid PortfolioOptimizationResult (empty objectives),
    not raise."""
    db_session.query(User).filter_by(id=1).one().optimization_advanced_enabled = True
    db_session.commit()

    result = mcp_server_module.portfolio_optimization()

    assert result.advanced_enabled is True
    assert result.insufficient_data is True
    assert result.objectives == []
    assert result.frontier_points is None
    assert result.sector_breakdown is None


def test_portfolio_optimization_tool_disabled_toggle_returns_empty_result(db_session, patch_ledger_session):
    """optimization_advanced_enabled defaults to False -- there is no
    separate weaker engine underneath it, so off means no optimizer output
    at all, distinct from insufficient_data (which means the engine ran and
    didn't have enough data)."""
    seed(db_session, BOOK)
    db_session.query(User).one().optimization_advanced_enabled = False
    db_session.commit()

    result = mcp_server_module.portfolio_optimization()

    assert result.advanced_enabled is False
    assert result.insufficient_data is False
    assert result.objectives == []


def test_tool_shows_the_same_numbers_as_the_service(db_session, patch_ledger_session):
    seed(db_session, BOOK)

    tool, data = mcp_server_module.portfolio_optimization(), build_optimization_suggestion(db_session)

    assert tool.holdings == [vars(t) for t in data.tickers]
    assert (tool.current_sharpe, tool.objectives[0].sharpe) == (data.current_sharpe, data.suggested_sharpe)
    assert tool.frontier_points == data.frontier_points
    assert (tool.model_as_of, tool.industry_warnings) == (data.model_as_of, data.industry_warnings)
