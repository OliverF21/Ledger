"""The curve on the Investments page, checked against scipy and a case worked out by hand."""
import numpy as np
import pytest
from scipy.optimize import minimize

from app.services.frontier_service import CLOUD, POINTS, frontier

SHARE = 0.4


def market(n, seed=1):
    """Position 0 is the market, 1..n-1 are stocks."""
    rng = np.random.default_rng(seed)
    beta = np.r_[1, rng.uniform(0.3, 1.9, n - 1)]
    cov = 0.16**2 * np.outer(beta, beta) + np.diag(np.r_[0, rng.uniform(0.15, 0.4, n - 1) ** 2])
    fixed = np.zeros(n)
    fixed[0] = SHARE
    return fixed, np.arange(n) > 0, 0.07 * beta, cov


def test_two_unrelated_stocks_by_hand():
    # Swings 20% and 40%, no overlap. Lowest variance: weights as 1/0.04 to 1/0.16 = 4 to 1.
    # Highest Sharpe: weights as 0.05/0.04 to 0.10/0.16 = 2 to 1
    out = frontier(np.zeros(2), np.array([True, True]), np.array([0.05, 0.10]), np.diag([0.04, 0.16]))
    assert out["up"][0] == pytest.approx([0.8, 0.2], abs=1e-6)
    assert out["best"] == pytest.approx([2 / 3, 1 / 3], abs=0.002)
    assert out["up"][-1] == pytest.approx([0, 1], abs=1e-6)


@pytest.mark.parametrize("n", [6, 41])
def test_every_point_is_the_calmest_mix_for_its_return(n):
    fixed, movable, mu, cov = market(n)
    out = frontier(fixed, movable, mu, cov)
    for w in out["up"][[0, POINTS // 3, 2 * POINTS // 3]]:
        target = w @ mu
        best = minimize(lambda x: 1e3 * np.r_[SHARE, x] @ cov @ np.r_[SHARE, x], np.full(n - 1, (1 - SHARE) / (n - 1)),
                        bounds=[(0, 1)] * (n - 1), method="SLSQP", options={"maxiter": 500, "ftol": 1e-12},
                        constraints=[{"type": "eq", "fun": lambda x: x.sum() - (1 - SHARE)},
                                     {"type": "ineq", "fun": lambda x: 100 * (x @ mu[1:] + SHARE * mu[0] - target)}])
        assert np.sqrt(w @ cov @ w) == pytest.approx(np.sqrt(best.fun / 1e3), abs=1e-4)


def test_weights_add_up_and_nothing_beats_the_highest_sharpe():
    fixed, movable, mu, cov = market(12)
    out = frontier(fixed, movable, mu, cov)
    every = np.vstack([out["up"], out["down"], out["cloud"]])
    assert len(out["cloud"]) == CLOUD
    assert (every >= 0).all() and every.sum(axis=1) == pytest.approx(1) and every[:, 0] == pytest.approx(SHARE)
    sharpe = every @ mu / np.sqrt(np.einsum("ij,jk,ik->i", every, cov, every))
    best = out["best"] @ mu / np.sqrt(out["best"] @ cov @ out["best"])
    assert best >= sharpe.max() - 1e-9
    assert (np.diff(out["up"] @ mu) >= -1e-9).all() and (np.diff(out["down"] @ mu) <= 1e-9).all()


def test_nothing_to_draw():
    fixed, movable, mu, cov = market(4)
    assert frontier(np.array([1.0, 0, 0, 0]), movable, mu, cov) is None
    assert frontier(fixed, np.zeros(4, bool), mu, cov) is None
