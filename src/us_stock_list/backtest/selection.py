"""The list of each month and the stocks picked from it."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
import pandas as pd

from .. import rules
from . import sec
from .history import Panel
from .signals import Signals

FundamentalFilter = Callable[[str, pd.Timestamp, float], bool]


@dataclass
class Candidates:
    """Stocks on the list on one signal day, strongest 6-month return first."""

    session: pd.Timestamp
    tickers: list[str]
    at_entry: list[bool]


def passes_fundamentals(fund: dict | None, cfg: dict, use_peg: bool = True) -> bool:
    """Rules 0 (market cap) to 5 of the main list, the one with a PEG."""
    if fund is None:
        return False
    market_cap = fund["info"]["marketCap"]
    if market_cap is None or market_cap <= cfg["universe"]["min_market_cap"]:
        return False
    result = rules.evaluate_fundamentals(fund, cfg)
    if result["group"] != "profitable":
        return False
    return all(
        rules._passed(result["rules"].get(rule), rule)
        for rule in ("R1", "R2", "R3", "R4", "R5")
        if use_peg or rule != "R4"
    )


def sec_filter(
    facts: dict[str, sec.Facts], info: dict[str, dict], cfg: dict, peg_growth: str
) -> FundamentalFilter:
    def check(ticker: str, session: pd.Timestamp, price: float) -> bool:
        if ticker not in facts:
            return False
        fund = sec.build(
            facts[ticker], session.date(), price, info.get(ticker, {}), peg_growth
        )
        return passes_fundamentals(fund, cfg, use_peg=peg_growth != "none")

    return check


def excluded_industry(info: dict, cfg: dict) -> bool:
    """Unknown industry is excluded too, as in the daily list."""
    industry = info.get("industry") or ""
    prefixes = tuple(cfg["universe"]["excluded_industry_prefixes"])
    return not industry or industry.startswith(prefixes)


def signal_sessions(panel: Panel, start: str, offset: int = 0) -> list[pd.Timestamp]:
    """Last session of each complete month, or `offset` sessions after it."""
    sessions = panel.sessions
    month = sessions.to_period("M")
    ends = np.flatnonzero(month[1:] != month[:-1]) + offset
    first = pd.Timestamp(start)
    # The trade is on the next session, which has to exist.
    return [sessions[i] for i in ends if i + 1 < len(sessions) and sessions[i] >= first]


def next_session(panel: Panel, session: pd.Timestamp) -> pd.Timestamp:
    return panel.sessions[panel.sessions.get_loc(session) + 1]


def candidates(
    signals: Signals,
    session: pd.Timestamp,
    allowed: list[str],
    fundamentals: FundamentalFilter | None,
) -> Candidates:
    """The list on `session`. Without a fundamental filter it is only the technical half."""
    passed = signals.tradable.loc[session] & signals.trend.loc[session]
    strength = signals.return_6m.loc[session]
    tickers = [
        t
        for t in allowed
        if passed[t]
        and (
            fundamentals is None
            or fundamentals(t, session, float(signals.price_seen.at[session, t]))
        )
    ]
    tickers.sort(key=lambda t: (-strength[t], t))
    entry = signals.at_entry.loc[session]
    return Candidates(session, tickers, [bool(entry[t]) for t in tickers])


def pick(
    month: Candidates,
    sector: dict[str, str | None],
    slots: int = 10,
    max_per_sector: int | None = 2,
    entry_only: bool = True,
    order: dict[str, float] | None = None,
) -> list[str]:
    """Strongest first, skipping sectors already full. `order` replaces the 6-month ranking."""
    names = [t for t, ok in zip(month.tickers, month.at_entry) if ok or not entry_only]
    if order is not None:
        names.sort(key=lambda t: (-order.get(t, float("-inf")), t))
    chosen: list[str] = []
    used: dict[str | None, int] = {}
    for ticker in names:
        if len(chosen) == slots:
            break
        s = sector.get(ticker)
        if max_per_sector is not None and used.get(s, 0) >= max_per_sector:
            continue
        chosen.append(ticker)
        used[s] = used.get(s, 0) + 1
    return chosen


def random_picks(
    month: Candidates,
    slots: int,
    portfolios: int,
    entry_only: bool,
    rng: np.random.Generator,
) -> list[list[str]]:
    names = [t for t, ok in zip(month.tickers, month.at_entry) if ok or not entry_only]
    size = min(slots, len(names))
    return [
        [names[i] for i in rng.permutation(len(names))[:size]]
        for _ in range(portfolios)
    ]
