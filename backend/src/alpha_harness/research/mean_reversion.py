"""IIITH five-session reversal prototype on an aligned panel of adjusted closing prices."""

import numpy as np


def evaluate(prices: np.ndarray, bps: float = 5.0, lookback: int = 5) -> dict[str, np.ndarray]:
    """Signals at close t, orders at close t+1, PnL begins at t+2.

    Fixed gross dollar book. Positions drift before rebalancing. Turnover includes
    opening, closing and reversing positions. Costs apply per dollar traded.
    """
    prices = np.asarray(prices, dtype=float)
    if prices.ndim != 2 or prices.shape[1] < 2 or len(prices) < lookback + 3:
        raise ValueError("Provide at least two aligned instruments with sufficient dates.")
    if (
        lookback < 1
        or not np.isfinite(bps)
        or bps < 0
        or not np.isfinite(prices).all()
        or (prices <= 0).any()
    ):
        raise ValueError("Prices must be finite and positive, and costs nonnegative.")
    weights = np.zeros_like(prices)
    turnover = np.zeros(len(prices))
    gross = np.zeros(len(prices))
    for t in range(lookback + 1, len(prices)):
        movement = prices[t] / prices[t - 1] - 1
        gross[t] = weights[t - 1] @ movement
        drifted = weights[t - 1] * (1 + movement)
        # Closing the book on its final date includes liquidation cost.
        if t + 1 < len(prices):
            reversal = 1 - prices[t - 1] / prices[t - 1 - lookback]
            centered = reversal - reversal.mean()
            exposure = np.abs(centered).sum()
            if exposure:
                weights[t] = centered / exposure
        turnover[t] = np.abs(weights[t] - drifted).sum()
    return {
        "weights": weights,
        "turnover": turnover,
        "gross": gross,
        "net": gross - turnover * bps / 10_000,
    }
