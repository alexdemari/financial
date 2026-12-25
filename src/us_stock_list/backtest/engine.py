"""Portfolio simulation on daily closes and the numbers that describe it."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

SESSIONS_PER_YEAR = 252


@dataclass
class Run:
    """One or more portfolios simulated side by side (one column each)."""

    equity: (
        pd.DataFrame
    )  # daily value, from 1.0 before the first trade (its cost shows on the next day)
    turnover: np.ndarray  # (rebalances, portfolios): half the sum of the weight changes


def simulate(
    adj_close: pd.DataFrame,
    trade_sessions: list[pd.Timestamp],
    weights: list[np.ndarray],
    cost_per_side: float,
) -> Run:
    """Trade to `weights[k]` (portfolios x tickers) at the close of `trade_sessions[k]`.

    Weights drift between trades. What is not invested stays in cash at zero interest. Every
    dollar bought or sold pays `cost_per_side`. A price that disappears stays at its last value.
    The last trade session only closes the period: `weights` has one item less.
    """
    prices = adj_close.ffill()
    portfolios = weights[0].shape[0]
    value = np.ones(portfolios)
    held = np.zeros_like(weights[0], dtype=float)
    days, values, turnover = [trade_sessions[0]], [value], []
    for k, target in enumerate(weights):
        start, end = trade_sessions[k], trade_sessions[k + 1]
        window = prices.loc[start:end].to_numpy()
        traded = np.abs(target - held).sum(axis=1)
        turnover.append(traded / 2)
        value = value * (1 - cost_per_side * traded)
        used = np.flatnonzero((target != 0).any(axis=0))
        growth = window[1:, used] / window[0, used]
        if np.isnan(growth).any():
            raise ValueError(f"{start.date()}: a chosen ticker has no price")
        cash = 1 - target.sum(axis=1)
        path = cash[:, None] + target[:, used] @ growth.T  # portfolios x days
        days.extend(prices.loc[start:end].index[1:])
        values.extend((value[:, None] * path).T)
        held = np.zeros_like(target, dtype=float)
        held[:, used] = target[:, used] * growth[-1] / path[:, -1:]
        value = value * path[:, -1]
    return Run(pd.DataFrame(np.array(values), index=days), np.array(turnover))


def equal_weights(picks: list[list[int]], slots: int, tickers: int) -> np.ndarray:
    """One row per portfolio. Fewer names than slots leaves the rest in cash."""
    out = np.zeros((len(picks), tickers))
    for row, names in enumerate(picks):
        out[row, names] = 1 / max(slots, len(names))
    return out


def summary(run: Run, periods_per_year: float = 12) -> pd.DataFrame:
    """One row per portfolio: return, risk and turnover, per year."""
    equity = run.equity
    years = (equity.index[-1] - equity.index[0]).days / 365.25
    daily = equity.pct_change().iloc[1:]
    volatility = daily.std() * np.sqrt(SESSIONS_PER_YEAR)
    return pd.DataFrame(
        {
            "cagr": equity.iloc[-1] ** (1 / years) - 1,
            "volatility": volatility,
            "return_over_risk": daily.mean() * SESSIONS_PER_YEAR / volatility,
            "max_drawdown": (equity / equity.cummax() - 1).min(),
            "turnover_per_year": run.turnover[1:].mean(axis=0) * periods_per_year,
        }
    )


def period_returns(run: Run, trade_sessions: list[pd.Timestamp]) -> pd.DataFrame:
    """Return of each holding period (months in rows)."""
    return run.equity.loc[trade_sessions].pct_change().iloc[1:]


def newey_west_t(excess: np.ndarray, lags: int = 3) -> float:
    """t-statistic of the mean, allowing for correlation between neighbouring months."""
    n = len(excess)
    centred = excess - excess.mean()
    variance = centred @ centred / n
    for lag in range(1, lags + 1):
        variance += 2 * (1 - lag / (lags + 1)) * (centred[lag:] @ centred[:-lag]) / n
    return float(excess.mean() / np.sqrt(variance / n))


def bootstrap_mean(
    excess: np.ndarray, rng: np.random.Generator, draws: int = 5000, block: int = 6
) -> tuple[float, float]:
    """90% interval of the mean from resampled blocks of months (circular)."""
    n = len(excess)
    starts = rng.integers(0, n, size=(draws, int(np.ceil(n / block))))
    index = (starts[:, :, None] + np.arange(block)) % n
    means = excess[index.reshape(draws, -1)[:, :n]].mean(axis=1)
    low, high = np.quantile(means, [0.05, 0.95])
    return float(low), float(high)
