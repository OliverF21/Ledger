"""
The efficient frontier for the Investments page: every point is the calmest mix for its expected return, at the S&P 500
share the user set. Only the single stocks move, and the user's limits are ignored on purpose. The suggestion itself,
with its limits, comes from portfolio_engine.py.
"""
from __future__ import annotations

import numpy as np

POINTS = 60
CLOUD = 1500  # random mixes drawn behind the curve
STEPS = 1500


def _to_simplex(x: np.ndarray, total: float) -> np.ndarray:
    """Each row moved to the nearest one with no negative weights that adds up to total."""
    down = -np.sort(-x, axis=1)
    over = (np.cumsum(down, axis=1) - total) / np.arange(1, x.shape[1] + 1)
    last = (down > over).sum(axis=1) - 1
    return np.maximum(x - over[np.arange(len(x)), last][:, None], 0)


def _best_mixes(pull: np.ndarray, mu: np.ndarray, cov: np.ndarray, fixed_cov: np.ndarray, total: float) -> np.ndarray:
    """One mix per value of pull: the lowest variance / 2 - pull x expected return. Accelerated projected gradient steps."""
    step = 1 / np.linalg.eigvalsh(cov)[-1]
    x = np.full((len(pull), len(mu)), total / len(mu))
    ahead, t = x, 1.0
    for _ in range(STEPS):
        new = _to_simplex(ahead - step * (ahead @ cov + fixed_cov - pull[:, None] * mu), total)
        if np.abs(new - x).max() < 1e-9:
            return new
        t_new = (1 + np.sqrt(1 + 4 * t * t)) / 2
        ahead = new + (t - 1) / t_new * (new - x)
        x, t = new, t_new
    return x


def frontier(fixed: np.ndarray, movable: np.ndarray, mu: np.ndarray, cov: np.ndarray) -> dict | None:
    """fixed: weights that do not move, with 0 for the stocks. What it leaves over is spread over the stocks.
    mu is above cash. Returns {"up", "down", "best", "cloud"}: rows of weights for the frontier, its lower half and the
    random mixes, and the weights with the highest Sharpe ratio. None when nothing can move."""
    who = np.flatnonzero(movable)
    total = 1 - fixed.sum()
    if len(who) == 0 or total < 1e-6:
        return None

    def whole(x: np.ndarray) -> np.ndarray:
        w = np.tile(fixed, (len(x), 1))
        w[:, who] = x
        return w

    own, own_mu, fixed_cov = cov[np.ix_(who, who)], mu[who], cov[who] @ fixed
    pull = np.r_[0, 0.002 * 3000 ** np.linspace(0, 1, POINTS - 1)]
    up = whole(_best_mixes(pull, own_mu, own, fixed_cov, total))
    down = whole(_best_mixes(-pull[::2], own_mu, own, fixed_cov, total))

    def sharpe(w: np.ndarray) -> np.ndarray:
        return w @ mu / np.sqrt(np.einsum("ij,jk,ik->i", w, cov, w))

    i = int(np.argmax(sharpe(up)))  # then a closer look between its neighbours
    near = np.linspace(pull[max(i - 1, 0)], pull[min(i + 1, len(pull) - 1)], POINTS)
    close = whole(_best_mixes(near, own_mu, own, fixed_cov, total))
    best = close[int(np.argmax(sharpe(close)))]

    # Fewer stocks per mix than an even draw would give: with many stocks those all look alike. Always the same draw
    rng = np.random.default_rng(0)
    draws = [rng.dirichlet(np.full(len(who), a / len(who)), CLOUD // 2) for a in (5, 1)]
    return {"up": up, "down": down, "best": best, "cloud": whole(total * np.vstack(draws))}
