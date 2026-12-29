from __future__ import annotations

import json

import numpy as np
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models import Base, TickerClassification, User
from app.services.sector_constraint_service import build_sector_exposure_matrix


@pytest.fixture
def db_session(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'test_sector_constraint.db'}")
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    session = SessionLocal()
    session.add(User(id=1, username="default_user"))
    session.commit()
    try:
        yield session
    finally:
        session.close()


def _classify(db_session, ticker, weights):
    db_session.add(TickerClassification(ticker=ticker, asset_class="etf", sector_weights_json=json.dumps(weights)))


def test_build_sector_exposure_matrix_shape_and_values(db_session):
    _classify(db_session, "AAPL", {"technology": 1.0})
    _classify(db_session, "VOO", {"technology": 0.3, "healthcare": 0.12})
    db_session.commit()

    matrix, sectors = build_sector_exposure_matrix(db_session, ["AAPL", "VOO"])

    assert "technology" in sectors and "healthcare" in sectors
    tech_col = sectors.index("technology")
    assert matrix[0, tech_col] == 1.0
    assert matrix[1, tech_col] == 0.3
