"""Long daily price history from Yahoo and the price panel the backtest reads.

One file per ticker, `history/<TICKER>.csv`: date, close, adj_close, volume, split.

- `close` and `volume` are adjusted for splits only, as in the daily list.
- `adj_close` also includes dividends: it is used for returns, never for signals.
- `split` is the ratio on the day it took effect (0 on the other days). Multiplying a past close
  by the splits that came after it gives the price people saw on that day.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from .. import storage

log = logging.getLogger(__name__)

COLUMNS = {
    "Close": "close",
    "Adj Close": "adj_close",
    "Volume": "volume",
    "Stock Splits": "split",
}


def folder(data: Path) -> Path:
    return data / "history"


def path(data: Path, ticker: str) -> Path:
    return folder(data) / f"{storage.file_name(ticker)}.csv"


def download(data: Path, tickers: list[str], start: str, batch: int = 50) -> list[str]:
    """Download what is not on disk yet. Returns the tickers Yahoo gave no prices for."""
    import yfinance as yf

    folder(data).mkdir(parents=True, exist_ok=True)
    pending = [t for t in tickers if not path(data, t).is_file()]
    missing = []
    for i in range(0, len(pending), batch):
        group = pending[i : i + batch]
        frame = yf.download(
            group,
            start=start,
            interval="1d",
            auto_adjust=False,
            actions=True,
            group_by="ticker",
            threads=8,
            progress=False,
        )
        for ticker in group:
            if ticker not in frame.columns.get_level_values(0):
                missing.append(ticker)
                continue
            one = frame[ticker].dropna(subset=["Close", "Adj Close"])
            if one.empty:
                missing.append(ticker)
                continue
            one = one[list(COLUMNS)].rename(columns=COLUMNS)
            one.index = pd.DatetimeIndex(one.index).strftime("%Y-%m-%d")
            one.to_csv(path(data, ticker), index_label="date", float_format="%.6g")
        log.info("history: %d/%d", min(i + batch, len(pending)), len(pending))
        time.sleep(1)
    return missing


@dataclass
class Panel:
    """Prices of every ticker on the benchmark's sessions (rows = sessions, columns = tickers)."""

    close: pd.DataFrame
    adj_close: pd.DataFrame
    volume: pd.DataFrame
    split: pd.DataFrame  # 1.0 on days without a split

    @property
    def sessions(self) -> pd.DatetimeIndex:
        return self.close.index

    @property
    def future_splits(self) -> pd.DataFrame:
        """Product of the splits after each session: close * future_splits = price seen that day."""
        after = self.split.iloc[::-1].cumprod().iloc[::-1]
        return after / self.split

    def as_of(self, session: pd.Timestamp) -> Panel:
        """The panel exactly as Yahoo would have shown it on `session`, without later splits.

        Used to prove that no decision depends on anything that happened later.
        """
        later = self.future_splits.loc[session]
        return Panel(
            close=self.close.loc[:session] * later,
            adj_close=self.adj_close.loc[:session],
            volume=self.volume.loc[:session] / later,
            split=self.split.loc[:session],
        )


def panel_from_frames(frames: dict[str, pd.DataFrame], benchmark: str) -> Panel:
    sessions = pd.DatetimeIndex(frames[benchmark].index)

    def wide(column: str) -> pd.DataFrame:
        return pd.DataFrame(
            {t: f[column].reindex(sessions) for t, f in frames.items()}, index=sessions
        )

    split = wide("split").fillna(0.0)
    return Panel(
        close=wide("close"),
        adj_close=wide("adj_close"),
        volume=wide("volume"),
        split=split.mask(split <= 0, 1.0),
    )


def load(data: Path, tickers: list[str], benchmark: str) -> Panel:
    frames = {}
    for ticker in dict.fromkeys([benchmark, *tickers]):
        file = path(data, ticker)
        if file.is_file():
            frame = pd.read_csv(file, index_col="date", parse_dates=True)
            frames[ticker] = frame[~frame.index.duplicated()]
    return panel_from_frames(frames, benchmark)


def suspicious_jumps(panel: Panel, factor: float = 4.0) -> dict[str, str]:
    """Tickers whose dividend-adjusted price jumps by `factor` in one session, up or down.

    In stocks above US$ 2 bn this is almost always a split Yahoo did not adjust.
    Returns {ticker: first date}, for a person to look at.
    """
    ratio = panel.adj_close / panel.adj_close.ffill().shift(1)
    bad = (ratio > factor) | (ratio < 1 / factor)
    return {
        t: bad.index[np.argmax(bad[t].to_numpy())].date().isoformat()
        for t in bad.columns
        if bad[t].any()
    }
