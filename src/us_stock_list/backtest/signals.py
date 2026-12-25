"""Rules 0 (price side), 6, 7 and 8 for every ticker and session at once.

Same formulas as `rules.evaluate_technical`, written for a panel. Each row uses only that
session and the ones before it.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .history import Panel


@dataclass
class Signals:
    price_seen: pd.DataFrame  # the price on the screen that day, before later splits
    return_6m: pd.DataFrame
    tradable: pd.DataFrame  # price, volume and one year of history
    trend: pd.DataFrame  # rules 6 and 7
    at_entry: pd.DataFrame  # rule 8


def wilder_rsi(close: pd.DataFrame, n: int) -> pd.DataFrame:
    """Wilder's RSI, seeded with the simple average of the first n changes of each ticker."""
    change = close.diff()
    count = change.notna().cumsum()

    def smooth(x: pd.DataFrame) -> pd.DataFrame:
        seed = x.rolling(n).mean().where(count == n)
        started = x.where(count > n).fillna(seed)
        return started.ewm(alpha=1 / n, adjust=False, ignore_na=True).mean()

    gain, loss = smooth(change.clip(lower=0)), smooth(-change.clip(upper=0))
    rsi = 100 - 100 / (1 + gain / loss)
    return rsi.where(loss > 0, 100.0).where(gain.notna() & close.notna())


def compute(panel: Panel, cfg: dict) -> Signals:
    u, t = cfg["universe"], cfg["technical"]
    close = panel.close
    price_seen = close * panel.future_splits
    dollar_volume = (close * panel.volume).rolling(u["volume_sessions"]).mean()
    tradable = (
        (price_seen > u["min_price"])
        & (dollar_volume > u["min_dollar_volume"])
        & (close.notna().cumsum() >= u["min_listed_sessions"])
    )
    long_sma = close.rolling(t["long_sma"]).mean()
    short_sma = close.rolling(t["short_sma"]).mean()
    return_6m = close / close.shift(t["return_sessions"]) - 1
    benchmark = return_6m[cfg["benchmark"]].to_numpy()[:, np.newaxis]
    trend = (
        (close > long_sma)
        & (long_sma > long_sma.shift(t["long_sma_rising_sessions"]))
        & (return_6m > benchmark)
    )
    at_entry = (close / short_sma - 1 <= t["max_short_sma_distance"]) & (
        wilder_rsi(close, t["rsi_period"]) < t["max_rsi"]
    )
    return Signals(price_seen, return_6m, tradable, trend, at_entry)
