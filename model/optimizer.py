"""The portfolio engine: you set the VOO share, and the single stocks you hold are optimized around it.

This is the file Ledger copies. It needs only numpy and scipy, and knows nothing about files, prices or databases. The risk
matrix is Ledger's own, unchanged (ledoit_wolf_shrinkage). What changes is where expected returns come from and what may move.

  expected return above cash = beta x market premium + factor tilt      never a stock's own past return
  VOO                        = a fixed share that you choose. Funds on the same index (SPY, IVV) count as VOO
  other funds                = stay as they are
  single stocks              = highest Sharpe ratio for the stock part on its own (Markowitz), within the limits
  limit per company          = 10% of everything, counting what is inside the funds. Funds are fixed, so this is
                               simply an upper limit per stock: 10% minus what the funds already hold of it

Everything is above cash and per year. Cash is added back only to show an expected return, and never subtracted twice.
"""
import numpy as np
from scipy.optimize import minimize

TRADING_DAYS_PER_YEAR = 252
CAP = 0.10         # most in one company, look-through
GAMMA = 1.0        # concentration penalty on the stock part. Ledger's slider: strength 0.5 x GAMMA_SHARPE_SCALE 2
MARKET = ("VOO", "SPY", "IVV", "SPLG", "SPYM", "VFIAX", "FXAIX", "SWPPX")  # all hold the S&P 500: one position, called VOO
BETA_SPREAD = 0.20  # variance of true betas across stocks: how far a beta may believably be from 1


def bundle_market(weights):
    """{ticker: weight} with every S&P 500 fund added up under "VOO", because they are the same investment. VOO is always
    there afterwards, with 0 if none is held. Do this first, before assemble()."""
    out = {"VOO": 0.0}
    for ticker, weight in weights.items():
        name = "VOO" if ticker in MARKET else ticker
        out[name] = out.get(name, 0.0) + weight
    return out


def ledoit_wolf_shrinkage(returns: np.ndarray) -> np.ndarray:
    """Ledger's covariance estimate (Ledoit-Wolf 2004, toward one common correlation), copied unchanged. Annualized as if
    the rows were daily. NaN is allowed: every pair of assets uses the dates both have."""
    values = np.asarray(returns, dtype=float)
    t_total, n = values.shape
    observed = ~np.isnan(values)

    sample_cov = np.zeros((n, n))
    phi_sum = np.zeros((n, n))
    pair_counts = np.zeros((n, n))
    for i in range(n):
        for j in range(i, n):
            both = observed[:, i] & observed[:, j]
            t_ij = int(both.sum())
            pair_counts[i, j] = pair_counts[j, i] = t_ij
            if t_ij == 0:
                continue
            xi = values[both, i] - values[both, i].mean()
            xj = values[both, j] - values[both, j].mean()
            c = float(xi @ xj) / t_ij
            sample_cov[i, j] = sample_cov[j, i] = c
            phi_sum[i, j] = phi_sum[j, i] = float((xi ** 2) @ (xj ** 2)) / t_ij

    var = np.diag(sample_cov)
    std = np.sqrt(var)
    # A constant price series has std 0: the floor keeps its 0/0 out of the average correlation
    std_safe = np.maximum(std, 1e-12)
    corr = sample_cov / np.outer(std_safe, std_safe)
    avg_corr = (corr.sum() - n) / (n * (n - 1)) if n > 1 else 0.0
    target = avg_corr * np.outer(std, std)
    np.fill_diagonal(target, var)

    # Shrinkage intensity. With histories of unequal length, the shortest overlap counts as the number of observations
    nonzero_counts = pair_counts[pair_counts > 0]
    t_eff = int(nonzero_counts.min()) if nonzero_counts.size else t_total

    phi_mat = phi_sum - sample_cov ** 2
    phi = phi_mat.sum()
    gamma = np.sum((target - sample_cov) ** 2)
    kappa = phi / gamma if gamma > 0 else 0.0
    shrinkage = max(0.0, min(1.0, kappa / t_eff))

    shrunk = shrinkage * target + (1 - shrinkage) * sample_cov
    return shrunk * TRADING_DAYS_PER_YEAR


def pulled_beta(stock, market):
    """Beta from returns, pulled toward 1 by its own uncertainty (Vasicek). For holdings the model has no beta for."""
    ok = ~(np.isnan(stock) | np.isnan(market))
    y, m = stock[ok] - stock[ok].mean(), market[ok] - market[ok].mean()
    raw = (y @ m) / (m @ m)
    noise = ((y - raw * m) ** 2).sum() / (ok.sum() - 2) / (m @ m)  # squared standard error of raw
    keep = BETA_SPREAD / (BETA_SPREAD + noise)
    return keep * raw + (1 - keep)


def sharpe(w, mu, cov):
    return w @ mu / np.sqrt(w @ cov @ w)


def max_sharpe(mu, cov, upper, total=1.0, gamma=GAMMA, penalized=None, lower=0.0, rows=(), start=None, current=None, max_trade=None):
    """Weights that add up to `total` with the highest Sharpe ratio, minus gamma x the sum of squared weights.
    lower, upper  least and most per holding
    penalized     False for holdings the penalty should ignore (all count by default)
    rows          [(share of each holding, low, high)]: limits on groups, like a sector or two share classes
    max_trade     most that may be sold (and bought) in the whole portfolio, starting from `current`. What already breaks a
                  limit may then stay, but not get worse
    Returns (weights, solved). If it cannot be solved the weights are the starting ones: never show those as a suggestion."""
    n = len(mu)
    lower, upper = (np.broadcast_to(np.asarray(x, dtype=float), n) for x in (lower, upper))
    if (lower > upper).any():
        return (np.full(n, total / n) if current is None else current), False
    penalized = np.ones(n, bool) if penalized is None else np.asarray(penalized, bool)

    def objective(w):
        vol = np.sqrt(w @ cov @ w)
        excess = w @ mu
        grad = -(mu / vol - excess * (cov @ w) / vol**3) + 2 * gamma * w * penalized / total**2
        return -excess / vol + gamma * (w[penalized] @ w[penalized]) / total**2, grad

    def at_least(coef, low, base=0.0):
        return {"type": "ineq", "fun": lambda x: coef @ x + base - low, "jac": lambda x: coef}

    if max_trade is None:
        start = np.full(n, total / n) if start is None else start
        limits = [{"type": "eq", "fun": lambda w: w.sum() - total, "jac": lambda w: np.ones(n)}]
        for coef, low, high in rows:
            limits += [at_least(coef, low)] if np.isfinite(low) else []
            limits += [at_least(-coef, -high)] if np.isfinite(high) else []
        res = minimize(objective, start, jac=True, method="SLSQP", bounds=list(zip(lower, upper)), options={"maxiter": 500},
                       constraints=limits)
        return (res.x.clip(0), True) if res.success else (start, False)

    # with a trading limit the unknowns are what to buy and what to sell
    change = total - current.sum()  # what moves between VOO and the stocks counts as trading too
    must, may = np.maximum(lower - current, 0), np.maximum(upper - current, 0)
    sellable = np.maximum(current - lower, 0)

    def trades(z):
        value, grad = objective(current + z[:n] - z[n:])
        return value, np.concatenate([grad, -grad])

    sign = np.concatenate([np.ones(n), -np.ones(n)])
    limits = [{"type": "eq", "fun": lambda z: sign @ z - change, "jac": lambda z: sign},
              at_least(-np.ones(2 * n), abs(change) - 2 * max_trade)]
    for coef, low, high in rows:
        now, both = coef @ current, np.concatenate([coef, -coef])
        limits += [at_least(both, min(low, now), now)] if np.isfinite(low) else []
        limits += [at_least(-both, -max(high, now), -now)] if np.isfinite(high) else []
    # start: sell or buy evenly to reach the total
    z0 = np.concatenate([may / max(may.sum(), 1e-12) * max(change, 0), sellable / max(sellable.sum(), 1e-12) * max(-change, 0)])
    res = minimize(trades, z0, jac=True, method="SLSQP", options={"maxiter": 500},
                   bounds=list(zip(must, may)) + [(0, x) for x in sellable], constraints=limits)
    return ((current + res.x[:n] - res.x[n:]).clip(0), True) if res.success else (current, False)


def assemble(tickers, returns, model, stocks=()):
    """Everything suggest() needs, from the holdings' daily returns (one column per ticker, VOO included) and the model file
    (model_file.py, data/ledger_model.json).

    beta: the model's when it has one (for a fund the average of its stocks), otherwise from the daily returns.
    tilt: the same, but 0 without a score: no opinion, not a bad one. VOO is the yardstick: beta 1, tilt 0.
    A second share class (GOOG) uses the numbers of the one in the model (GOOGL).
    A holding that is neither a known stock nor a known fund stays fixed, unless you name it in `stocks`."""
    n, voo = len(tickers), tickers.index("VOO")
    same, funds, known = model["same_company"], model["funds"], model["stocks"]
    company = [same.get(t, t) for t in tickers]
    beta, tilt, movable, source = np.ones(n), np.zeros(n), np.zeros(n, bool), ["yardstick"] * n
    look = np.eye(n)
    for j, t in enumerate(tickers):
        if t == "VOO":
            pass
        elif (entry := funds.get(t) or known.get(t) or known.get(company[j]) or {}).get("beta") is not None:
            beta[j], tilt[j], source[j] = entry["beta"], entry["tilt"] or 0, "model" if entry["tilt"] is not None else "model, no score"
        else:
            beta[j], source[j] = pulled_beta(returns[:, j], returns[:, voo]), "prices, no score"
        movable[j] = t not in funds and (t in known or company[j] in known or t in stocks)
        inside = {}
        for held, weight in funds.get(t, {}).get("holdings", {}).items():
            inside[same.get(held, held)] = inside.get(same.get(held, held), 0) + weight
        for i in range(n):
            if i != j:
                look[i, j] = inside.get(company[i], 0)
    return {"beta": beta, "tilt": tilt, "mu": beta * model["premium"] + tilt, "cov": ledoit_wolf_shrinkage(returns), "voo": voo,
            "movable": movable, "look": look, "company": company, "source": source}


def company_limit(inside, total, cap, least=0.0):
    """The lowest limit per company, at least `cap`, that leaves enough room for `total` in stocks. inside = what the fixed
    funds already hold of each company, least = room a company always has, from your own limit on one of its share classes."""
    room = lambda c: np.maximum(c - inside, least).sum()
    if room(cap) >= total * 1.02:  # 2% slack, so the optimizer still has a choice
        return cap
    low, high = cap, 1.0 + inside.max()
    for _ in range(60):
        mid = (low + high) / 2
        low, high = (low, mid) if room(mid) >= total * 1.02 else (mid, high)
    return high


def suggest(held, mu, cov, voo, movable, look, voo_share=None, cap=CAP, gamma=GAMMA, max_trade=None, company=None,
            floor=None, ceiling=None, groups=()):
    """New weights for a portfolio that somebody already holds.

    held       today's weights, adding up to 1
    mu, cov    expected return above cash and covariance of the holdings, both a year
    voo        position of VOO in the list (its weight may be 0)
    movable    True for the single stocks to optimize. Everything else except VOO keeps its weight
    look       look[i, j] = share of holding j that is really company i: 1 on the diagonal, and a fund's weights in its column
    voo_share  the share you want in VOO; today's when left out
    max_trade  most to sell, as a share of the portfolio
    company    a name per holding: two share classes with the same name share one limit, also when one has its own ceiling
    floor, ceiling  your own limits per holding, as a share of everything; NaN = none. A ceiling replaces the company limit
    groups     [(name, share of each holding in the group, low, high)], such as sector limits. Fixed holdings count
    Returns (weights, solved, notes). When solved is False the weights are today's and there is no suggestion."""
    held, mu, movable = np.asarray(held, float), np.asarray(mu, float), np.asarray(movable, bool)
    voo_share = held[voo] if voo_share is None else voo_share
    notes = []
    fixed = ~movable
    fixed[voo] = False
    total = 1 - voo_share - held[fixed].sum()
    if total < -1e-9:
        raise ValueError(f"VOO can be at most {1 - held[fixed].sum():.1%}: the rest is in holdings that stay fixed")
    new = np.where(fixed, held, 0.0)
    who = np.flatnonzero(movable)
    if len(who) == 0:
        new[voo] = 1 - held[fixed].sum()
        return new, True, ["there are no single stocks to optimize"]
    new[voo] = voo_share
    if total < 1e-6:
        return new, True, notes

    inside = look[np.ix_(who, np.arange(len(held)))] @ new  # stocks are still 0 here, so this is only what funds hold
    names = [str(i) for i in who] if company is None else [str(company[i]) for i in who]
    own = np.full(len(who), np.nan) if ceiling is None else np.asarray(ceiling, float)[who]
    free = np.isnan(own)
    seen = [x if f else None for x, f in zip(names, free)]
    lines = np.array([j for j, x in enumerate(seen) if x is not None and seen.index(x) == j], int)  # one line per company
    # what your own ceilings allow in the other share classes of each of those companies
    beside = np.array([sum(own[i] for i, x in enumerate(names) if x == names[j] and not free[i]) for j in lines])
    limit = cap
    if len(lines):
        limit = company_limit(inside[lines], total - (own[~free].sum() - beside.sum()), cap, beside)
    if limit > cap + 1e-9:
        notes.append(f"the {cap:.0%} limit per company leaves too little room for {total:.0%} in {len(lines)} companies, so {limit:.1%} was used")
    upper = np.where(free, np.maximum(limit - inside, 0), own)
    lower = np.zeros(len(who)) if floor is None else np.nan_to_num(np.asarray(floor, float)[who])
    rows = []
    for j, other in zip(lines, beside):
        same = np.array([x == names[j] for x in names])
        if same.sum() > 1:
            rows.append((same.astype(float), -np.inf, max(upper[j], other)))
    for _, part, low, high in groups:
        already = np.asarray(part, float) @ new
        rows.append((np.asarray(part, float)[who], low - already, high - already))
    if max_trade is not None and max_trade < abs(voo_share - held[voo]):
        max_trade = abs(voo_share - held[voo])
        notes.append(f"changing VOO's share alone means trading {max_trade:.1%}, so the trading limit was raised to that")

    m = mu[who]
    if m.max() <= 0:
        m = np.full(len(who), 1e-6)  # nothing is expected to beat cash: a Sharpe ratio is meaningless, so take the calmest mix
        notes.append("no stock is expected to beat cash, so this is the mix with the lowest swings")
    x, ok = max_sharpe(m, cov[np.ix_(who, who)], upper, total, gamma, lower=lower, rows=rows, current=held[who], max_trade=max_trade)
    if not ok:
        return held.copy(), False, notes + ["no mix fits all the limits, so nothing is suggested and today's weights are shown"]
    new[who] = x
    if max_trade is not None and (x > upper + 1e-4).any():
        notes.append("some holdings are still above their limit, because the trading limit does not allow selling enough")
    return new, True, notes


def dial(shares, held, mu, cov, voo, movable, look, **options):
    """The same stocks, optimized for several VOO shares: [(share, weights, solved)]. Shares that do not fit are left out."""
    most = 1 - np.asarray(held, float)[~np.asarray(movable, bool) & (np.arange(len(held)) != voo)].sum()
    return [(x, *suggest(held, mu, cov, voo, movable, look, voo_share=x, **options)[:2]) for x in shares if x <= most + 1e-9]
