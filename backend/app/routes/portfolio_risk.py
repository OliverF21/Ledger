"""
Portfolio risk & performance metrics + optimization suggestion, built on top
of app.services.risk_service / app.services.optimization_service. Kept
separate from routes/investments.py since it's a distinct analytical surface
(numpy/scipy-backed) rather than direct Plaid-holdings CRUD.
- GET /investments/risk/metrics  : volatility, Sharpe, VaR, max drawdown, beta, TWR/XIRR/CAGR
- GET /investments/risk/optimize : suggested max-Sharpe allocation vs. current (Task 10)
"""
from typing import Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.database import get_db
from app.errors import log_and_raise
from app.services.risk_service import build_risk_metrics
from app.services.optimization_service import DEFAULT_LOOKBACK_DAYS, build_optimization_suggestion

router = APIRouter(prefix="/investments/risk", tags=["investments"])


class VarHorizonResponse(BaseModel):
    days: int
    var_95_pct: Optional[float]
    var_95_dollar: Optional[float]
    var_99_pct: Optional[float]
    var_99_dollar: Optional[float]


class RiskMetricsResponse(BaseModel):
    lookback_days: int
    as_of: str
    volatility_pct: Optional[float]
    sharpe_ratio: Optional[float]
    max_drawdown_pct: Optional[float]
    drawdown_duration_days: Optional[int]
    beta_vs_spy: Optional[float]
    cagr_pct: Optional[float]
    twr_pct: Optional[float]
    mwr_pct: Optional[float]
    risk_free_rate_pct: float
    data_points: int
    # VaR — independent backtest of current holdings, see risk_service.py
    var_horizons: list[VarHorizonResponse]
    var_data_points: int
    var_excluded_tickers: list[str]
    var_coverage_pct: Optional[float]
    portfolio_value_used: Optional[float]


@router.get("/metrics", response_model=RiskMetricsResponse)
async def get_risk_metrics(lookback_days: int = Query(365, ge=30, le=1825), db: Session = Depends(get_db)):
    try:
        data = build_risk_metrics(db, lookback_days=lookback_days)
        return RiskMetricsResponse(
            **{k: v for k, v in vars(data).items() if k != "var_horizons"},
            var_horizons=[VarHorizonResponse(**vars(h)) for h in data.var_horizons],
        )
    except Exception as e:
        log_and_raise(e)


class AllocationWeight(BaseModel):
    ticker: str
    current_weight_pct: float
    suggested_weight_pct: float
    current_dollar: float
    suggested_dollar: float
    label: Optional[str] = None  # set for the market position
    holds: list[str] = []  # the funds bundled into the market position
    current_risk_share_pct: float = 0.0
    suggested_risk_share_pct: float = 0.0
    cash_pct: float = 0.0
    beta_pct: float = 0.0
    tilt_pct: float = 0.0
    no_score: bool = False


class ObjectiveResponse(BaseModel):
    name: str
    tickers: list[AllocationWeight]
    expected_return_pct: Optional[float]
    volatility_pct: Optional[float]
    sharpe: Optional[float]


class FrontierPoint(BaseModel):
    market_pct: float  # share in the market (S&P 500) this point was optimized for
    volatility_pct: float
    return_pct: float


class RandomPortfolioPoint(BaseModel):
    volatility_pct: float
    return_pct: float
    sharpe: float


class SectorBreakdownRow(BaseModel):
    sector: str
    weight_pct: float
    floor_pct: float
    cap_pct: float


class ClipLogEntry(BaseModel):
    """Shared by cap_relaxed (a single dict-or-None from
    relax_position_cap_if_needed) and clip_log (a list of dicts from
    clip_sector_bounds) -- two different producers with different shapes,
    hence every field is Optional rather than this being two models."""
    sector: Optional[str] = None
    requested_floor: Optional[float] = None
    clipped_to: Optional[float] = None
    requested_cap: Optional[float] = None
    relaxed_to: Optional[float] = None
    reason: Optional[str] = None


class OptimizationResponse(BaseModel):
    tickers: list[AllocationWeight]
    current_expected_return_pct: Optional[float]
    current_volatility_pct: Optional[float]
    current_sharpe: Optional[float]
    suggested_expected_return_pct: Optional[float]
    suggested_volatility_pct: Optional[float]
    suggested_sharpe: Optional[float]
    data_points: int
    insufficient_data: bool
    advanced_enabled: bool
    position_cap_pct: float
    max_market_share_pct: Optional[float] = None
    model_as_of: Optional[str] = None
    model_stale: bool = False
    industry_warnings: list[str] = []
    suggested_industry_warnings: list[str] = []
    cap_relaxed: Optional[ClipLogEntry]
    objectives: list[ObjectiveResponse]
    frontier_points: Optional[list[FrontierPoint]]
    random_portfolios: Optional[list[RandomPortfolioPoint]]
    sector_breakdown: Optional[list[SectorBreakdownRow]]
    clip_log: list[ClipLogEntry]


@router.get("/optimize", response_model=OptimizationResponse)
async def get_optimization(lookback_days: int = Query(DEFAULT_LOOKBACK_DAYS, ge=90, le=1825), db: Session = Depends(get_db)):
    try:
        data = build_optimization_suggestion(db, lookback_days=lookback_days)
        return OptimizationResponse(
            tickers=[AllocationWeight(**vars(w)) for w in data.tickers],
            current_expected_return_pct=data.current_expected_return_pct,
            current_volatility_pct=data.current_volatility_pct,
            current_sharpe=data.current_sharpe,
            suggested_expected_return_pct=data.suggested_expected_return_pct,
            suggested_volatility_pct=data.suggested_volatility_pct,
            suggested_sharpe=data.suggested_sharpe,
            data_points=data.data_points,
            insufficient_data=data.insufficient_data,
            advanced_enabled=data.advanced_enabled,
            position_cap_pct=data.position_cap_pct,
            max_market_share_pct=data.max_market_share_pct,
            model_as_of=data.model_as_of,
            model_stale=data.model_stale,
            industry_warnings=data.industry_warnings,
            suggested_industry_warnings=data.suggested_industry_warnings,
            cap_relaxed=ClipLogEntry(**data.cap_relaxed) if data.cap_relaxed is not None else None,
            objectives=[
                ObjectiveResponse(
                    name=o.name,
                    tickers=[AllocationWeight(**vars(w)) for w in o.tickers],
                    expected_return_pct=o.expected_return_pct,
                    volatility_pct=o.volatility_pct,
                    sharpe=o.sharpe,
                )
                for o in data.objectives
            ],
            frontier_points=(
                [FrontierPoint(**p) for p in data.frontier_points] if data.frontier_points is not None else None
            ),
            random_portfolios=(
                [RandomPortfolioPoint(**p) for p in data.random_portfolios] if data.random_portfolios is not None else None
            ),
            sector_breakdown=(
                [SectorBreakdownRow(**r) for r in data.sector_breakdown] if data.sector_breakdown is not None else None
            ),
            clip_log=[ClipLogEntry(**entry) for entry in data.clip_log],
        )
    except Exception as e:
        log_and_raise(e)
