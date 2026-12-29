"""Which share of each held ticker is in which sector, from TickerClassification. Sector limits are applied with it."""
from __future__ import annotations

import json

import numpy as np
from sqlalchemy.orm import Session

from app.models import TickerClassification


def build_sector_exposure_matrix(db: Session, tickers: list[str]) -> tuple[np.ndarray, list[str]]:
    rows = db.query(TickerClassification).filter(TickerClassification.ticker.in_(tickers)).all()
    weights_by_ticker = {
        r.ticker: json.loads(r.sector_weights_json) if r.sector_weights_json else {}
        for r in rows
    }
    sector_names = sorted({s for w in weights_by_ticker.values() for s in w})
    matrix = np.zeros((len(tickers), len(sector_names)))
    for i, ticker in enumerate(tickers):
        for sector, frac in weights_by_ticker.get(ticker, {}).items():
            j = sector_names.index(sector)
            matrix[i, j] = frac
    return matrix, sector_names
