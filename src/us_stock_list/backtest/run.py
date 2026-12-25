"""Runs the monthly backtest and writes `backtest.json`.

Without SEC facts on disk only the technical half of the rules can be checked, and the result
is marked `partial`: it is not the backtest of the list.
"""

from __future__ import annotations

import logging
import multiprocessing
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from .. import storage
from . import engine, history, past_large, sec, selection, signals

log = logging.getLogger(__name__)

GAUGES = (
    "RSP",
    "MDY",
)  # equal-weight S&P 500 and mid caps, to size the survivorship bias
COST = 0.001  # per dollar traded, each side
RANDOM_PORTFOLIOS = 1000
SEED = 20261225


@dataclass
class Inputs:
    cfg: dict
    panel: history.Panel
    signals: signals.Signals
    info: dict[str, dict]
    allowed: list[str]
    price_jumps: dict[str, str]  # left out: one-day jumps too large to trust
    facts: dict[str, sec.Facts] = field(default_factory=dict)
    past_large: dict = field(default_factory=dict)

    @property
    def sector(self) -> dict[str, str | None]:
        return {t: i.get("sector") for t, i in self.info.items()}


def load(data: Path, cfg: dict) -> Inputs:
    tickers = [s["ticker"] for s in storage.read_universe(data)["stocks"]]
    info = {
        t: (storage.read_fundamentals(data, t) or {}).get("info", {}) for t in tickers
    }
    past = past_large.read(data)
    for record in past["listed"]:
        tickers.append(record["ticker"])
        info[record["ticker"]] = past_large.info_from_sic(record["sic"])
    panel = history.load(data, [*tickers, *GAUGES], cfg["benchmark"])
    jumps = history.suspicious_jumps(panel)
    second_class = _other_share_classes(data, past, panel)
    allowed = [
        t
        for t in tickers
        if t in panel.close.columns
        and t not in jumps
        and t not in second_class
        and not selection.excluded_industry(info[t], cfg)
    ]
    log.info(
        "%d of %d tickers in use; left out for price jumps: %s",
        len(allowed),
        len(tickers),
        jumps,
    )
    facts = {}
    for t in allowed:
        ratios = panel.split[t]
        splits = {d.toordinal(): r for d, r in ratios[ratios != 1].items()}
        loaded = sec.load(data, t, splits)
        if loaded:
            facts[t] = loaded
    return Inputs(
        cfg, panel, signals.compute(panel, cfg), info, allowed, jumps, facts, past
    )


def _other_share_classes(data: Path, past: dict, panel: history.Panel) -> set[str]:
    """Tickers of companies already in the test through a more traded share class."""
    ciks = storage.read_json(data / "sec" / "_ciks.json", {})
    ciks = ciks | {r["ticker"]: r["cik"] for r in past["listed"]}
    traded = (panel.close * panel.volume).sum()
    out, seen = set(), set()
    for ticker in sorted(ciks, key=lambda t: -traded.get(t, 0.0)):
        if ciks[ticker] in seen:
            out.add(ticker)
        seen.add(ciks[ticker])
    return out


_shared: tuple[Inputs, str] | None = None


def _month(session: pd.Timestamp) -> selection.Candidates:
    inputs, peg_growth = _shared
    check = None
    if inputs.facts:
        check = selection.sec_filter(inputs.facts, inputs.info, inputs.cfg, peg_growth)
    return selection.candidates(inputs.signals, session, inputs.allowed, check)


def monthly_lists(
    inputs: Inputs, sessions: list[pd.Timestamp], peg_growth: str = "ttm"
) -> list[selection.Candidates]:
    global _shared
    _shared = (inputs, peg_growth)
    if not inputs.facts:
        return [_month(s) for s in sessions]
    with multiprocessing.get_context("fork").Pool() as pool:
        return pool.map(_month, sessions, chunksize=4)


def simulate_picks(
    inputs: Inputs,
    sessions: list[pd.Timestamp],
    picks: list[list[list[str]]],
    slots: int,
    cost: float,
) -> tuple[engine.Run, pd.DataFrame]:
    """`picks[month][portfolio]` = tickers. Trades happen one session after each signal."""
    column = {t: i for i, t in enumerate(inputs.panel.adj_close.columns)}
    trades = [selection.next_session(inputs.panel, s) for s in sessions]
    trades.append(inputs.panel.sessions[-1])
    weights = [
        engine.equal_weights(
            [[column[t] for t in p] for p in month], slots, len(column)
        )
        for month in picks
    ]
    run = engine.simulate(inputs.panel.adj_close, trades, weights, cost)
    return run, engine.period_returns(run, trades)


def _numbers(run: engine.Run) -> dict:
    return {k: round(float(v), 4) for k, v in engine.summary(run).iloc[0].items()}


def versus(portfolio: pd.Series, other: pd.Series, rng: np.random.Generator) -> dict:
    """Is the monthly difference between two portfolios distinguishable from zero?"""
    excess = (portfolio - other).to_numpy()
    low, high = engine.bootstrap_mean(excess, rng)
    return {
        "mean_monthly_excess": round(float(excess.mean()), 5),
        "t_newey_west": round(engine.newey_west_t(excess), 2),
        "interval_90": [round(low, 5), round(high, 5)],
        "months_ahead": round(float((excess > 0).mean()), 3),
    }


def _t(portfolio: pd.Series, benchmark: pd.Series) -> float | None:
    """t-statistic against the benchmark, only when the months are the same."""
    if not portfolio.index.equals(benchmark.index):
        return None
    return round(engine.newey_west_t((portfolio - benchmark).to_numpy()), 2)


def _against_draws(inputs, months, sessions, entry_only, portfolio_run, cost) -> dict:
    rng = np.random.default_rng(SEED)
    draws = [
        selection.random_picks(m, 10, RANDOM_PORTFOLIOS, entry_only, rng)
        for m in months
    ]
    run, _ = simulate_picks(inputs, sessions, draws, 10, cost)
    table = engine.summary(run)
    mine = engine.summary(portfolio_run).iloc[0]
    quantiles = table.quantile([0.05, 0.5, 0.95]).round(4)
    return {
        "quantiles": {
            name: dict(zip(("p5", "p50", "p95"), map(float, quantiles[name])))
            for name in quantiles
        },
        "share_of_draws_beaten": {
            "cagr": round(float((table["cagr"] < mine["cagr"]).mean()), 3),
            "return_over_risk": round(
                float((table["return_over_risk"] < mine["return_over_risk"]).mean()), 3
            ),
        },
    }


def backtest(inputs: Inputs, start: str) -> dict:
    sessions = selection.signal_sessions(inputs.panel, start)
    months = monthly_lists(inputs, sessions)
    sector = inputs.sector
    rng = np.random.default_rng(SEED)

    def go(picks, slots=10, cost=COST, at=sessions):
        return simulate_picks(inputs, at, picks, slots, cost)

    def choose(at=months, **kwargs):
        return [[selection.pick(m, sector, **kwargs)] for m in at]

    base = choose()
    run, returns = go(base)
    gross, _ = go(base, cost=0.0)
    fixed = {
        name: go([[[name]]] * len(months), slots=1)
        for name in (inputs.cfg["benchmark"], *GAUGES)
        if name in inputs.panel.close.columns
    }
    whole = go([[m.tickers] for m in months], slots=1)
    tradable = inputs.signals.tradable
    everything = go(
        [[[t for t in inputs.allowed if tradable.at[s, t]]] for s in sessions], slots=1
    )
    spy = fixed[inputs.cfg["benchmark"]][1][0]

    result = {
        "partial": not inputs.facts,
        "rules_checked": "0 to 8"
        if inputs.facts
        else "price part of 0, 6, 7 and 8 only",
        "first_trade": run.equity.index[0].date().isoformat(),
        "signal_sessions": [
            sessions[0].date().isoformat(),
            sessions[-1].date().isoformat(),
        ],
        "last_price": inputs.panel.sessions[-1].date().isoformat(),
        "months": len(months),
        "cost_per_side": COST,
        "companies_with_sec_facts": len(inputs.facts),
        "left_out_for_price_jumps": inputs.price_jumps,
        "past_large_added": len(inputs.past_large.get("listed", [])),
        "large_companies_by_year": inputs.past_large.get("large_companies_by_year"),
        "list_size": _spread([len(m.tickers) for m in months]),
        "entry_size": _spread([sum(m.at_entry) for m in months]),
        "months_with_fewer_than_10": sum(len(p[0]) < 10 for p in base),
        "portfolio": _numbers(run),
        "portfolio_without_costs": _numbers(gross),
        "comparisons": {name: _numbers(r) for name, (r, _) in fixed.items()},
        "whole_list_equal_weight": _numbers(whole[0]),
        "whole_universe_equal_weight": _numbers(everything[0]),
        "versus_benchmark": versus(returns[0], spy, rng),
        "versus_whole_list": versus(returns[0], whole[1][0], rng),
        "draws_from_list": _against_draws(inputs, months, sessions, False, run, COST),
        "draws_from_list_without_costs": _against_draws(
            inputs, months, sessions, False, gross, 0.0
        ),
        "draws_from_entry": _against_draws(inputs, months, sessions, True, run, COST),
        "by_year": _by_year(run, fixed[inputs.cfg["benchmark"]][0]),
        "picks": {m.session.date().isoformat(): p[0] for m, p in zip(months, base)},
    }

    close = inputs.panel.close
    skip_month = close.shift(21) / close.shift(252) - 1

    def ranked_12_1():
        return [
            [selection.pick(m, sector, order=skip_month.loc[m.session].to_dict())]
            for m in months
        ]

    variants = {
        "5 stocks": lambda: go(choose(slots=5), slots=5),
        "20 stocks": lambda: go(choose(slots=20, max_per_sector=4), slots=20),
        "no sector limit": lambda: go(choose(max_per_sector=None)),
        "without rule 8": lambda: go(choose(entry_only=False)),
        "12-month return, skipping the last": lambda: go(ranked_12_1()),
        "cost 0": lambda: go(base, cost=0.0),
        "cost 0.25% per side": lambda: go(base, cost=0.0025),
    }
    for offset in (5, 10, 15):
        at = selection.signal_sessions(inputs.panel, start, offset)
        variants[f"trade {offset} sessions later in the month"] = lambda at=at: go(
            choose(monthly_lists(inputs, at)), at=at
        )
    if inputs.facts:
        for name, peg in (("PEG on 3-year growth", "3y"), ("without the PEG", "none")):
            variants[name] = lambda peg=peg: go(
                choose(monthly_lists(inputs, sessions, peg))
            )
    result["sensitivity"] = {}
    for name, make in variants.items():
        variant_run, variant_returns = make()
        result["sensitivity"][name] = _numbers(variant_run) | {
            "versus_benchmark_t": _t(variant_returns[0], spy)
        }
        log.info("%s: %s", name, result["sensitivity"][name])
    half = len(months) // 2
    result["halves"] = {
        f"{returns.index[part][0].date()} to {returns.index[part][-1].date()}": {
            "portfolio": _annual(returns[0][part]),
            "benchmark": _annual(spy[part]),
        }
        for part in (slice(0, half), slice(half, None))
    }
    return result


def _spread(sizes: list[int]) -> dict:
    return {"min": min(sizes), "median": float(np.median(sizes)), "max": max(sizes)}


def _annual(monthly: pd.Series) -> float:
    return round(float((1 + monthly).prod() ** (12 / len(monthly)) - 1), 4)


def _by_year(run: engine.Run, benchmark: engine.Run) -> dict:
    def yearly(r: engine.Run) -> pd.Series:
        last = r.equity[0].groupby(r.equity.index.year).last()
        return last / last.shift(1, fill_value=1.0) - 1

    table = pd.DataFrame({"portfolio": yearly(run), "benchmark": yearly(benchmark)})
    return {str(y): row.round(4).to_dict() for y, row in table.iterrows()}


def look_ahead_check(inputs: Inputs, sessions: list[pd.Timestamp]) -> list[str]:
    """Rebuild each day's list from data cut at that day. Returns the days that differ."""
    different = []
    for session in sessions:
        day = session.toordinal()
        panel = inputs.panel.as_of(session)
        cut = Inputs(
            inputs.cfg,
            panel,
            signals.compute(panel, inputs.cfg),
            inputs.info,
            inputs.allowed,
            inputs.price_jumps,
            {t: f.filed_before(day) for t, f in inputs.facts.items()},
        )
        full, past = (monthly_lists(i, [session])[0] for i in (inputs, cut))
        if full != past:
            different.append(session.date().isoformat())
    return different
