"""Technical indicators in plain Python (no pandas), for reproducible results.

Every function takes closing prices in chronological order (oldest first, latest last).
"""

from __future__ import annotations

from typing import Sequence


def simple_moving_average(
    closes: Sequence[float], n: int, offset: int = 0
) -> float | None:
    """Simple average of the n closes that end `offset` sessions before the latest."""
    end = len(closes) - offset
    if n <= 0 or end - n < 0:
        return None
    window = closes[end - n : end]
    return sum(window) / n


def price_return(closes: Sequence[float], sessions: int) -> float | None:
    """Simple return from the close `sessions` ago to the latest (0.10 = +10%)."""
    if len(closes) <= sessions:
        return None
    base = closes[-1 - sessions]
    if not base:
        return None
    return closes[-1] / base - 1


def wilder_rsi(closes: Sequence[float], n: int = 14) -> float | None:
    """Wilder's RSI: simple average of the first n changes, then smoothing."""
    if len(closes) < n + 1:
        return None
    changes = [b - a for a, b in zip(closes[:-1], closes[1:])]
    gain = sum(max(c, 0.0) for c in changes[:n]) / n
    loss = sum(max(-c, 0.0) for c in changes[:n]) / n
    for c in changes[n:]:
        gain = (gain * (n - 1) + max(c, 0.0)) / n
        loss = (loss * (n - 1) + max(-c, 0.0)) / n
    if loss == 0:
        return 100.0
    rs = gain / loss
    return 100 - 100 / (1 + rs)


def average_dollar_volume(
    closes: Sequence[float], volumes: Sequence[float], sessions: int
) -> float | None:
    """Average of close x volume over the last `sessions` sessions, in dollars."""
    if len(closes) < sessions or len(volumes) < sessions:
        return None
    pairs = zip(closes[-sessions:], volumes[-sessions:])
    return sum(c * v for c, v in pairs) / sessions
