"""Option activity (volume and open interest) for the stocks that made the lists.

Only shown on the page, never used as a filter. Measures, per stock, summed over calls and
puts of the expirations up to `options.max_days` days after the session:

    volume         contracts traded in the session of the prices (price_date). Yahoo keeps,
                   for each contract, the volume of the last day it traded, so only contracts
                   whose last trade (New York time) fell on that session are counted.
    open_interest  open contracts as Yahoo reports them (OCC figure from the session before
                   the download, so the close of price_date when downloaded before the open).

If some contract already traded after the session (download made with the market open
again), the session's volume is no longer complete and the figures are marked partial.

Data folder: options/<TICKER>.json, one file per stock and session.
"""

from __future__ import annotations

import math
from datetime import date, timedelta
from pathlib import Path

from . import storage


def contract_rows(frame, new_york) -> list[tuple[str | None, float, float]]:
    """(last trade date in New York, volume, open interest) for each contract of a chain."""
    rows = []
    if frame is None or getattr(frame, "empty", True):
        return rows
    for last_trade, volume, open_interest in zip(
        frame["lastTradeDate"], frame["volume"], frame["openInterest"]
    ):
        day = None
        if not _missing(last_trade):
            day = last_trade.tz_convert(new_york).date().isoformat()
        rows.append((day, _number(volume), _number(open_interest)))
    return rows


def _missing(x) -> bool:
    return x is None or str(x) == "NaT" or (isinstance(x, float) and math.isnan(x))


def _number(x) -> float:
    return 0.0 if _missing(x) else float(x)


def summarize_side(
    rows: list[tuple[str | None, float, float]], session_date: str
) -> dict:
    """Volume of the session, open interest and how many contracts traded after it."""
    return {
        "volume": sum(v for day, v, _ in rows if day == session_date),
        "open_interest": sum(oi for _, _, oi in rows),
        "traded_after_session": sum(
            1 for day, _, _ in rows if day and day > session_date
        ),
    }


def expirations_to_count(
    expirations: list[str], session_date: str, max_days: int
) -> list[str]:
    last = (date.fromisoformat(session_date) + timedelta(days=max_days)).isoformat()
    return [e for e in expirations if session_date <= e <= last]


def path(folder: Path, ticker: str) -> Path:
    return folder / "options" / f"{storage.file_name(ticker)}.json"


def read(folder: Path, ticker: str, session_date: str | None) -> dict | None:
    """Saved figures for that session, or None (missing, or from another session)."""
    data = storage.read_json(path(folder, ticker))
    if not data or not session_date or data.get("session_date") != session_date:
        return None
    return data


def totals(data: dict) -> dict:
    expirations = data.get("expirations", [])
    call_volume = sum(e["calls"]["volume"] for e in expirations)
    put_volume = sum(e["puts"]["volume"] for e in expirations)
    return {
        "option_volume": round(call_volume + put_volume),
        "option_call_volume": round(call_volume),
        "option_put_volume": round(put_volume),
        "option_open_interest": round(
            sum(
                e["calls"]["open_interest"] + e["puts"]["open_interest"]
                for e in expirations
            )
        ),
        "option_expirations_counted": len(expirations),
        "option_volume_partial": any(
            e["calls"]["traded_after_session"] or e["puts"]["traded_after_session"]
            for e in expirations
        ),
    }


EMPTY = {
    "option_volume": None,
    "option_call_volume": None,
    "option_put_volume": None,
    "option_open_interest": None,
    "option_expirations_counted": None,
    "option_volume_partial": False,
}


def list_tickers(result: dict) -> list[str]:
    from .rules import LISTS

    return sorted({s["ticker"] for name in LISTS for s in result["lists"][name]})


def attach(result: dict, folder: Path) -> None:
    """Adds the option figures saved for the session to every stock in the lists."""
    session_date = result.get("price_date")
    for items in result["lists"].values():
        for s in items:
            data = read(folder, s["ticker"], session_date)
            s.update(totals(data) if data else EMPTY)
