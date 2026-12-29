# backend/app/services/optimization_service.py
"""
Suggested weights for the portfolio already held. The arithmetic is in portfolio_engine.py; this module reads the accounts,
prices and settings, and turns the engine's answer into what the page, the API and the MCP tool show.

    expected return = cash + beta x the market's long-run premium + factor tilt      never a stock's own past return
    the market      = VOO and every other S&P 500 fund, one position, at a share the user sets
    what moves      = single stocks only, for the highest Sharpe ratio. Other funds keep their weight
    crypto          = left out before anything is computed

Beta, tilt and the premium come from the model file (model_file_service.py). The risk matrix is measured on the last three
years of daily prices. The efficient frontier behind the suggestion is in frontier_service.py.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta

import numpy as np
from sqlalchemy.orm import Session

from app.models import SectorConstraint, TickerClassification, TickerConstraint, User
from app.risk_free_rate import get_cached_risk_free_rate
from app.services import model_file_service
from app.services import portfolio_engine as engine
from app.services.frontier_service import frontier
from app.services.investment_service import _investment_accounts
from app.services.price_matrix_service import current_dollar_values, held_tickers, price_matrix, price_returns
from app.services.sector_constraint_service import build_sector_exposure_matrix

DEFAULT_LOOKBACK_DAYS = 1095
MIN_PRICED_DAYS = 120  # below this a holding's swings cannot be measured
MARKET_LABEL = "S&P 500"
# A column added to an existing database reads NULL, not its declared default (database._ensure_columns)
DEFAULT_POSITION_CAP_PCT = 10.0
DEFAULT_CONCENTRATION_STRENGTH = 0.5
# The same three rules as model/portfolio.py
MODEL_MAX_AGE_DAYS = 75  # before the model file is called old
INDUSTRY_WARNING = 0.20  # of the money, counting what is inside funds
RISK_WARNING = 1.5  # an industry's share of risk against its share of money


@dataclass(frozen=True)
class TickerWeight:
    ticker: str
    current_weight_pct: float
    suggested_weight_pct: float
    current_dollar: float
    suggested_dollar: float
    label: str | None = None  # set for the market position
    holds: list[str] = field(default_factory=list)  # the funds bundled into the market position
    current_risk_share_pct: float = 0.0  # of the portfolio's ups and downs
    suggested_risk_share_pct: float = 0.0
    cash_pct: float = 0.0  # expected return a year = cash + beta part + tilt
    beta_pct: float = 0.0
    tilt_pct: float = 0.0
    no_score: bool = False  # the model has no factor score for it, so its tilt is 0
    beta: float = 0.0
    volatility_pct: float = 0.0


@dataclass(frozen=True)
class ObjectiveResult:
    name: str
    tickers: list[TickerWeight]
    expected_return_pct: float
    volatility_pct: float
    sharpe: float | None


@dataclass(frozen=True)
class OptimizationData:
    tickers: list[TickerWeight] = field(default_factory=list)
    current_expected_return_pct: float | None = None
    current_volatility_pct: float | None = None
    current_sharpe: float | None = None
    suggested_expected_return_pct: float | None = None
    suggested_volatility_pct: float | None = None
    suggested_sharpe: float | None = None
    data_points: int = 0
    insufficient_data: bool = False
    position_cap_pct: float = 0.0
    position_cap_used_pct: float | None = None  # higher than the cap when the cap leaves too little room
    position_cap_note: str | None = None  # why; also in clip_log
    max_market_share_pct: float | None = None  # 100 minus the holdings that stay fixed
    model_as_of: str | None = None
    model_stale: bool = False
    industry_warnings: list[str] = field(default_factory=list)  # today's portfolio
    suggested_industry_warnings: list[str] = field(default_factory=list)
    objectives: list[ObjectiveResult] = field(default_factory=list)
    # The efficient frontier at the S&P 500 share that was set, without the user's limits. Points hold volatility_pct,
    # return_pct, sharpe and weights_pct
    frontier_points: list[dict] | None = None
    frontier_lower_points: list[dict] | None = None  # its lower half: more risk for less return
    highest_sharpe: dict | None = None
    possible_portfolios: list[list[float]] | None = None  # random mixes, as [volatility, return]
    sector_breakdown: list[dict] | None = None
    clip_log: list[dict] = field(default_factory=list)


def _empty_result(reason: str, data_points: int = 0, notes: list[str] = ()) -> OptimizationData:
    """The optimizer cannot say anything. The reason is shown to the user."""
    return OptimizationData(data_points=data_points, insufficient_data=True,
                            clip_log=[{"reason": r} for r in [reason, *notes]])


def engine_key(ticker: str) -> str:
    """The model file writes BRK-B where a brokerage may say BRK.B."""
    return ticker.strip().upper().replace(".", "-")


def _market_name(key: str) -> str:
    return "VOO" if key in engine.MARKET else key


@dataclass
class _Portfolio:
    """What is held, in the engine's terms. All lists are in the same order."""
    keys: list[str]  # engine tickers, "VOO" among them
    names: list[str]  # the user's own spelling
    dollars: np.ndarray
    returns: np.ndarray  # daily, one column per holding
    days: int
    market_funds: list[str]  # what was bundled into VOO
    notes: list[str]


def _read_portfolio(db: Session, lookback_days: int, least: int = 2) -> _Portfolio | OptimizationData:
    """Held tickers, their dollar values and daily returns. Returns an empty result instead when there is too little: fewer
    than `least` holdings (the market always counts as one) or too few prices."""
    account_ids = [a.id for a in _investment_accounts(db)]
    tickers = held_tickers(db, account_ids, exclude_crypto=True)
    notes = []
    if len(held_tickers(db, account_ids)) > len(tickers):
        notes.append("Crypto is not included: all percentages are shares of the portfolio without it.")
    values = current_dollar_values(db, account_ids, tickers, exclude_crypto=True)

    spellings: dict[str, list[str]] = {}
    dollars: dict[str, float] = {}
    for ticker, value in values.items():
        key = engine_key(ticker)
        spellings.setdefault(key, []).append(ticker)
        dollars[key] = dollars.get(key, 0.0) + value
    market_funds = sorted(t for key, names in spellings.items() if key in engine.MARKET for t in names)
    dollars = engine.bundle_market(dollars)  # before anything else: SPY and VOO are one investment
    spellings = {k: v for k, v in spellings.items() if k not in engine.MARKET}
    spellings["VOO"] = ["VOO"]  # the market is measured on VOO's prices only

    if len(dollars) < least:
        return _empty_result("Nothing to optimize: hold at least one stock or fund besides the market.", notes=notes)

    end = date.today()
    wanted = [t for names in spellings.values() for t in names]
    dates, prices = price_matrix(db, wanted, end - timedelta(days=lookback_days), end)
    if not dates:
        return _empty_result("No price history yet. It is downloaded in the background while Ledger is open.", notes=notes)
    priced = (~np.isnan(prices)).sum(axis=0)
    column = {key: max((wanted.index(t) for t in spellings[key]), key=lambda j: priced[j]) for key in dollars}
    if priced[column["VOO"]] < MIN_PRICED_DAYS:
        return _empty_result(f"Waiting for {MIN_PRICED_DAYS} days of VOO prices. They are downloaded in the background while Ledger is open.", len(dates), notes)

    keys = [k for k in sorted(dollars) if priced[column[k]] >= MIN_PRICED_DAYS]
    short = [spellings[k][0] for k in sorted(dollars) if k not in keys]
    if short:
        notes.append(f"Left out, under {MIN_PRICED_DAYS} days of prices: {', '.join(short)}. The percentages are of the rest.")
    held = np.array([dollars[k] for k in keys])
    if len(keys) < least or held.sum() <= 0:
        return _empty_result("Too few holdings have enough price history.", len(dates), notes)
    names = [spellings[k][0] for k in keys]
    returns = price_returns(prices[:, [column[k] for k in keys]])
    return _Portfolio(keys, names, held, returns, len(dates), market_funds, notes)


def _ticker_limits(db: Session, p: _Portfolio, movable: np.ndarray, notes: list[str]) -> tuple[np.ndarray, np.ndarray]:
    """The user's limits per ticker, as (floor, ceiling) with NaN where none is set."""
    floor, ceiling = np.full(len(p.keys), np.nan), np.full(len(p.keys), np.nan)
    for c in db.query(TickerConstraint).filter(TickerConstraint.user_id == 1).all():
        key = _market_name(engine_key(c.ticker))
        if key not in p.keys:
            continue
        i = p.keys.index(key)
        if not movable[i]:
            why = "you set the S&P 500 share yourself" if key == "VOO" else "it stays as it is"
            notes.append(f"The limit on {c.ticker} does nothing: {why}.")
            continue
        ceiling[i] = float(c.cap_pct) / 100
        floor[i] = min(float(c.floor_pct) / 100, ceiling[i])  # an old row may have them the wrong way round
    return floor, ceiling


def _sector_limits(db: Session) -> list[SectorConstraint]:
    rows = db.query(SectorConstraint).filter(SectorConstraint.user_id == 1).order_by(SectorConstraint.sector).all()
    return [c for c in rows if float(c.floor_pct) > 0 or float(c.cap_pct) < 100]


def _stats(w: np.ndarray, a: dict, cash: float, digits: int = 2) -> tuple[float, float, float | None]:
    """Expected return and volatility in percent, and the Sharpe ratio, of one mix of the holdings."""
    excess, swings = float(w @ a["mu"]), float(np.sqrt(w @ a["cov"] @ w))  # mu is already above cash
    sharpe = round(excess / swings, 2) if swings > 0 else None
    return round((excess + cash) * 100, digits), round(swings * 100, digits), sharpe


@dataclass(frozen=True)
class CurrentRisk:
    volatility: float  # a year, as a fraction, not rounded
    volatility_pct: float
    sharpe: float | None
    beta: float
    value: float  # dollars the numbers are about
    left_out: list[str]  # held, but not counted


def build_current_risk(db: Session) -> CurrentRisk | None:
    """The risk of what is held today: the "Current" dot on the efficient frontier, from the same prices, risk matrix, betas
    and expected returns. Unlike the optimizer it also answers when only the market is held."""
    model = model_file_service.load()
    if model is None:
        return None
    p = _read_portfolio(db, DEFAULT_LOOKBACK_DAYS, least=1)
    if isinstance(p, OptimizationData):
        return None
    a = engine.assemble(p.keys, p.returns, model)
    w = p.dollars / p.dollars.sum()
    _, volatility_pct, sharpe = _stats(w, a, get_cached_risk_free_rate(db) / 100)
    account_ids = [acc.id for acc in _investment_accounts(db)]
    no_crypto = held_tickers(db, account_ids, exclude_crypto=True)
    left_out = [t for t in held_tickers(db, account_ids) if t not in no_crypto or _market_name(engine_key(t)) not in p.keys]
    return CurrentRisk(float(np.sqrt(w @ a["cov"] @ w)), volatility_pct, sharpe, round(float(w @ a["beta"]), 2),
                       float(p.dollars.sum()), left_out)


def _risk_share(w: np.ndarray, cov: np.ndarray) -> np.ndarray:
    """How much of the portfolio's ups and downs comes from each holding. Adds up to 1."""
    variance = w @ cov @ w
    return w * (cov @ w) / variance if variance > 0 else np.zeros(len(w))


def _industry_warnings(w: np.ndarray, keys: list[str], model: dict, cov: np.ndarray) -> list[str]:
    """Industries with much of the money, counting funds, or whose single stocks cause much more risk than their money."""
    money: dict[str, float] = {}
    stocks: dict[str, list[float]] = {}  # industry: [money in single stocks, their share of risk]
    for key, x, r in zip(keys, w, _risk_share(w, cov)):
        fund = model["funds"].get(key)
        if fund:
            parts = fund["industries"]
        else:
            entry = model["stocks"].get(key) or model["stocks"].get(model["same_company"].get(key, key)) or {}
            parts = {entry.get("industry") or "Unknown": 1.0}
        for industry, part in parts.items():
            money[industry] = money.get(industry, 0.0) + x * part
            if not fund:
                own = stocks.setdefault(industry, [0.0, 0.0])
                own[0] += x
                own[1] += r

    out = []
    for industry, total in sorted(money.items(), key=lambda item: -item[1]):
        if industry == "Unknown":
            continue
        if total > INDUSTRY_WARNING:
            out.append(f"{industry}: {total:.0%} of the money, counting funds")
        held, risk = stocks.get(industry, (0.0, 0.0))
        if held >= 0.05 and risk > RISK_WARNING * held:
            out.append(f"{industry}: {held:.0%} of the money in single stocks, but {risk:.0%} of the risk")
    return out


def build_optimization_suggestion(db: Session, *, lookback_days: int = DEFAULT_LOOKBACK_DAYS) -> OptimizationData:
    user = db.query(User).filter_by(id=1).one()
    model = model_file_service.load()
    if model is None:
        return _empty_result("The model file is missing or unreadable. Reinstalling the app restores it.")
    p = _read_portfolio(db, max(200, min(int(lookback_days), 1825)))
    if isinstance(p, OptimizationData):
        return p
    notes = p.notes

    classes = {c.ticker: c for c in db.query(TickerClassification).filter(TickerClassification.ticker.in_(p.names)).all()}
    # "equity" alone is not enough: the classifier gives it to everything that is not an ETF, mutual funds included
    stocks = {k for k, name in zip(p.keys, p.names)
              if (c := classes.get(name)) and c.asset_class == "equity" and c.sector_weights_json}
    a = engine.assemble(p.keys, p.returns, model, stocks)
    unknown = [n for k, n, moves in zip(p.keys, p.names, a["movable"])
               if not moves and k != "VOO" and k not in model["funds"]
               and not ((c := classes.get(n)) and c.asset_class in ("etf", "commodity_etf"))]
    if unknown:
        notes.append(f"Kept as they are, not recognized as a stock or a fund: {', '.join(unknown)}.")

    total = p.dollars.sum()
    held = p.dollars / total
    cap_pct = user.optimization_position_cap_pct
    cap = float(DEFAULT_POSITION_CAP_PCT if cap_pct is None else cap_pct) / 100
    strength = user.optimization_concentration_strength
    gamma = 2 * float(DEFAULT_CONCENTRATION_STRENGTH if strength is None else strength)

    share = user.optimization_market_share_pct
    most = float(1 - held[[not moves and k != "VOO" for k, moves in zip(p.keys, a["movable"])]].sum())
    if share is not None:
        share = float(share) / 100
        if share > most + 0.005:  # a share saved before a fund was bought. Below that it is only rounding
            notes.append(f"You set {share:.0%} in the S&P 500, but only {most:.0%} is possible because other funds keep their weight. {most:.0%} was used.")
        share = min(share, most)

    exposure, sectors = build_sector_exposure_matrix(db, p.names)
    limits = _sector_limits(db)
    groups = [(c.sector, exposure[:, sectors.index(c.sector)] if c.sector in sectors else np.zeros(len(p.keys)),
               float(c.floor_pct) / 100, float(c.cap_pct) / 100) for c in limits]
    floor, ceiling = _ticker_limits(db, p, a["movable"], notes)
    options = {"voo_share": share, "cap": cap, "gamma": gamma, "company": a["company"], "floor": floor, "ceiling": ceiling, "groups": groups}
    inputs = (a["mu"], a["cov"], a["voo"], a["movable"], a["look"])

    try:
        new, solved, engine_notes = engine.suggest(held, *inputs, **options)
    except ValueError as e:
        new, solved, engine_notes = held, False, [str(e)]
    notes += engine_notes
    loosened = next((n for n in engine_notes if "limit per company leaves too little room" in n), None)
    if not solved and limits:
        listed = ", ".join(f"{c.sector} {float(c.floor_pct):.0f}-{float(c.cap_pct):.0f}%" for c in limits)
        notes.append(f"Your sector limits, which count what funds hold: {listed}. Loosen them if they cannot all be met.")

    cash = get_cached_risk_free_rate(db) / 100

    def stats(w: np.ndarray, digits: int = 2) -> tuple[float, float, float | None]:
        return _stats(w, a, cash, digits)

    risk, new_risk = _risk_share(held, a["cov"]), _risk_share(new, a["cov"])
    rows = [
        TickerWeight(
            ticker=name,
            current_weight_pct=round(float(held[i]) * 100, 2),
            suggested_weight_pct=round(float(new[i]) * 100, 2),
            current_dollar=round(float(p.dollars[i]), 2),
            suggested_dollar=round(float(new[i] * total), 2),
            label=MARKET_LABEL if p.keys[i] == "VOO" else None,
            holds=p.market_funds if p.keys[i] == "VOO" else [],
            current_risk_share_pct=round(float(risk[i]) * 100, 2),
            suggested_risk_share_pct=round(float(new_risk[i]) * 100, 2),
            cash_pct=round(cash * 100, 2),
            beta_pct=round(float(a["beta"][i]) * model["premium"] * 100, 2),
            tilt_pct=round(float(a["tilt"][i]) * 100, 2),
            no_score=a["source"][i].endswith("no score"),
            beta=round(float(a["beta"][i]), 2),
            volatility_pct=round(float(np.sqrt(a["cov"][i, i])) * 100, 2),
        )
        for i, name in enumerate(p.names)
    ]
    current = stats(held)

    def point(w: np.ndarray) -> dict:
        expected, swings, sharpe = stats(w, digits=4)  # the chart zooms in: two digits would draw steps
        weights = {name: round(float(x) * 100, 1) for name, x in zip(p.names, w) if x >= 0.0005}
        return {"volatility_pct": swings, "return_pct": expected, "sharpe": sharpe, "weights_pct": weights}

    market = np.array([k == "VOO" for k in p.keys])
    fixed = np.where(a["movable"], 0, held)
    if share is not None:
        fixed[market] = share
    curve = frontier(fixed, a["movable"], a["mu"], a["cov"])
    suggested = stats(new) if solved else (None, None, None)
    set_limits = {c.sector: c for c in limits}
    sector_breakdown = [
        {"sector": s, "weight_pct": float(exposure[:, j] @ new * 100),
         "floor_pct": float(set_limits[s].floor_pct) if s in set_limits else 0.0,
         "cap_pct": float(set_limits[s].cap_pct) if s in set_limits else 100.0}
        for j, s in enumerate(sectors)
    ]
    return OptimizationData(
        tickers=rows,
        current_expected_return_pct=current[0], current_volatility_pct=current[1], current_sharpe=current[2],
        suggested_expected_return_pct=suggested[0], suggested_volatility_pct=suggested[1], suggested_sharpe=suggested[2],
        data_points=p.days,
        frontier_points=[point(w) for w in curve["up"]] if curve else None,
        frontier_lower_points=[point(w) for w in curve["down"]] if curve else None,
        highest_sharpe=point(curve["best"]) if curve else None,
        possible_portfolios=[[swings, expected] for expected, swings, _ in map(stats, curve["cloud"])] if curve else None,
        model_as_of=model["as_of"],
        model_stale=(date.today() - date.fromisoformat(model["as_of"])).days > MODEL_MAX_AGE_DAYS,
        industry_warnings=_industry_warnings(held, p.keys, model, a["cov"]),
        suggested_industry_warnings=_industry_warnings(new, p.keys, model, a["cov"]) if solved else [],
        position_cap_pct=round(cap * 100, 2),
        position_cap_used_pct=float(re.search(r"([\d.]+)% was used", loosened)[1]) if loosened else None,
        position_cap_note=loosened,
        max_market_share_pct=round(most * 100, 2),
        objectives=[ObjectiveResult("max_sharpe", rows, *suggested)] if solved else [],
        sector_breakdown=sector_breakdown,
        clip_log=[{"reason": note} for note in notes],
    )
