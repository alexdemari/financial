"""Reading and writing the raw data on disk.

Data folder layout (--data):
    universe.json               candidate stocks (screener output)
    prices/<TICKER>.csv         date,open,high,low,close,volume (oldest first)
    prices/<TICKER>.json        alternative: history in IBKR get_price_history format
    fundamentals/<TICKER>.json  info, quarterly and annual statements, options, growth estimates
    options/<TICKER>.json       option volume and open interest of one session (stocks in the lists)
"""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Prices:
    dates: list[str]
    closes: list[float]
    volumes: list[float]

    @property
    def last_date(self) -> str | None:
        return self.dates[-1] if self.dates else None


def file_name(ticker: str) -> str:
    return ticker.replace("/", "-").replace(".", "-").upper()


def _read_csv(path: Path) -> Prices:
    dates, closes, volumes = [], [], []
    with open(path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if not row.get("close"):
                continue
            dates.append(row["date"][:10])
            closes.append(float(row["close"]))
            volumes.append(float(row.get("volume") or 0))
    return Prices(dates, closes, volumes)


def _read_ibkr(path: Path) -> Prices:
    with open(path, encoding="utf-8") as f:
        d = json.load(f)
    return Prices(
        [t[:10] for t in d["time"]],
        [float(x) for x in d["close"]],
        [float(x) for x in d.get("volume", [0] * len(d["close"]))],
    )


def read_prices(folder: Path, ticker: str) -> Prices | None:
    base = folder / "prices" / file_name(ticker)
    if base.with_suffix(".csv").is_file():
        prices = _read_csv(base.with_suffix(".csv"))
    elif base.with_suffix(".json").is_file():
        prices = _read_ibkr(base.with_suffix(".json"))
    else:
        return None
    validate_prices(prices, ticker)
    return prices


def validate_prices(prices: Prices, ticker: str) -> None:
    if not (len(prices.dates) == len(prices.closes) == len(prices.volumes)):
        raise ValueError(f"{ticker}: price columns have different lengths")
    if any(b <= a for a, b in zip(prices.dates[:-1], prices.dates[1:])):
        raise ValueError(f"{ticker}: dates out of order or repeated")


def write_prices_csv(folder: Path, ticker: str, rows: list[tuple]) -> None:
    """rows: (date, open, high, low, close, volume)."""
    target = folder / "prices" / f"{file_name(ticker)}.csv"
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["date", "open", "high", "low", "close", "volume"])
        w.writerows(rows)
    tmp.replace(target)


def read_json(path: Path, default=None):
    if not path.is_file():
        return default
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1, sort_keys=True, default=str)
    tmp.replace(path)


def read_fundamentals(folder: Path, ticker: str) -> dict | None:
    return read_json(folder / "fundamentals" / f"{file_name(ticker)}.json")


def read_universe(folder: Path) -> dict:
    universe = read_json(folder / "universe.json")
    if not universe:
        raise FileNotFoundError(
            f"{folder / 'universe.json'} not found; run the download first"
        )
    return universe
