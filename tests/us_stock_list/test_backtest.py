"""Backtest tests with synthetic prices and synthetic SEC facts (no network)."""

from datetime import date, timedelta
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest

from us_stock_list import config, rules, storage
from us_stock_list.backtest import (
    engine,
    history,
    past_large,
    run,
    sec,
    selection,
    signals,
)

DAYS = pd.bdate_range("2019-01-01", periods=900)


def price_frame(seed: int, drift: float = 0.0006, split_at: int | None = None):
    rng = np.random.default_rng(seed)
    close = 50 * np.exp(np.cumsum(rng.normal(drift, 0.015, len(DAYS))))
    split = np.zeros(len(DAYS))
    if split_at is not None:
        split[split_at] = 2.0
    return pd.DataFrame(
        {"close": close, "adj_close": close, "volume": 2e6, "split": split}, index=DAYS
    )


@pytest.fixture
def panel():
    frames = {"SPY": price_frame(0, 0.0003)}
    for i in range(1, 9):
        frames[f"T{i}"] = price_frame(i, split_at=600 if i == 3 else None)
    return history.panel_from_frames(frames, "SPY")


# --- SEC facts -------------------------------------------------------------------------------


def row(start, end, value, filed, form="10-Q"):
    return {
        "start": start and start.isoformat(),
        "end": end.isoformat(),
        "val": value,
        "filed": filed.isoformat(),
        "form": form,
    }


def month_end(year, month):
    return date(year + month // 12, month % 12 + 1, 1) - timedelta(days=1)


def company(first_year=2017, years=5, growth=0.20, revenue=1e9, margin=0.25):
    """A calendar-year company: Q1 to Q3 year to date in 10-Qs, full year in the 10-K."""
    flows = {
        "Revenues": 1.0,
        "OperatingIncomeLoss": margin,
        "NetIncomeLoss": margin * 0.8,
        "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest": margin,
        "IncomeTaxExpenseBenefit": margin * 0.2,
        "DepreciationDepletionAndAmortization": 0.05,
        "NetCashProvidedByUsedInOperatingActivities": margin,
        "PaymentsToAcquirePropertyPlantAndEquipment": 0.05,
    }
    points = {
        "StockholdersEquity": 1e9,
        "CashAndCashEquivalentsAtCarryingValue": 5e8,
        "LongTermDebtNoncurrent": 3e8,
    }
    usd: dict[str, list] = {t: [] for t in (*flows, *points)}
    shares = []
    for y in range(first_year, first_year + years):
        quarter = revenue / 4 * (1 + growth) ** (y - first_year)
        for q in range(1, 5):
            end = month_end(y, 3 * q)
            filed = end + timedelta(days=60 if q == 4 else 35)
            form = "10-K" if q == 4 else "10-Q"
            for tag, share in flows.items():
                usd[tag].append(
                    row(date(y, 1, 1), end, quarter * q * share, filed, form)
                )
            for tag, value in points.items():
                usd[tag].append(row(None, end, value, filed, form))
            shares.append(row(None, filed - timedelta(days=5), 1e8, filed, form))
    return {
        "facts": {
            "us-gaap": {t: {"units": {"USD": rows}} for t, rows in usd.items()},
            "dei": {
                "EntityCommonStockSharesOutstanding": {"units": {"shares": shares}}
            },
        }
    }


INFO = {"sector": "Technology", "industry": "Software - Application"}


def test_quarters_come_from_year_to_date_differences():
    y = date(2020, 1, 1).toordinal()
    ends = [month_end(2020, m).toordinal() for m in (3, 6, 9, 12)]
    values = sec.quarters(
        {(y, ends[0]): 10, (y, ends[1]): 25, (y, ends[2]): 45, (y, ends[3]): 70}
    )
    assert [values[e] for e in ends] == [10, 15, 20, 25]


def test_fourth_quarter_from_full_year_minus_three_reported_quarters():
    starts = [date(2020, m, 1).toordinal() for m in (1, 4, 7)]
    ends = [month_end(2020, m).toordinal() for m in (3, 6, 9, 12)]
    periods = dict(zip(zip(starts, ends), (10, 15, 20)))
    periods[starts[0], ends[3]] = 70
    assert sec.quarters(periods)[ends[3]] == 25


def test_a_filing_counts_only_from_the_day_after_it_is_filed():
    facts = sec.parse(company())
    filed = month_end(2020, 6) + timedelta(days=35)
    on_the_day = sec.build(facts, filed, 100.0, INFO)
    day_after = sec.build(facts, filed + timedelta(days=1), 100.0, INFO)
    assert max(on_the_day["income_quarterly"]["Total Revenue"]) == "2020-03-31"
    assert max(day_after["income_quarterly"]["Total Revenue"]) == "2020-06-30"


def test_a_later_restatement_is_not_used_before_it_is_filed():
    document = company()
    rows = document["facts"]["us-gaap"]["Revenues"]["units"]["USD"]
    first = date(2019, 1, 1), month_end(2019, 3)
    rows.append(row(*first, 999.0, date(2020, 5, 5)))
    facts = sec.parse(document)
    before = sec.build(facts, date(2020, 5, 5), 100.0, INFO)
    after = sec.build(facts, date(2020, 5, 6), 100.0, INFO)
    assert before["income_quarterly"]["Total Revenue"]["2019-03-31"] == pytest.approx(
        1e9 / 4 * 1.2**2
    )
    assert after["income_quarterly"]["Total Revenue"]["2019-03-31"] == 999.0


def test_twelve_months_reported_in_a_10q_is_not_a_fiscal_year():
    document = company()
    rows = document["facts"]["us-gaap"]["Revenues"]["units"]["USD"]
    rows.append(row(date(2019, 7, 1), month_end(2020, 6), 5e9, date(2020, 8, 1)))
    fund = sec.build(sec.parse(document), date(2020, 9, 30), 100.0, INFO)
    assert "2020-06-30" not in fund["income_annual"]["Total Revenue"]


def test_market_cap_and_dilution_survive_a_split():
    split_day = date(2020, 8, 31)
    facts = sec.parse(company(), {split_day.toordinal(): 4.0})
    before = sec.build(facts, date(2020, 8, 28), 400.0, INFO)
    after = sec.build(facts, date(2020, 9, 1), 100.0, INFO)
    assert before["info"]["marketCap"] == pytest.approx(4e10)
    assert after["info"]["marketCap"] == pytest.approx(4e10)
    counts = after["balance_quarterly"]["Ordinary Shares Number"].values()
    assert set(counts) == {4e8}


def test_spin_off_ratios_are_not_splits():
    assert sec.simple_splits({1: 2.0, 2: 0.1, 3: 1.5, 4: 1.0457, 5: 1.0}) == {
        1: 2.0,
        2: 0.1,
        3: 1.5,
    }


def test_company_that_stopped_filing_is_out():
    facts = sec.parse(company(years=2))
    assert sec.build(facts, date(2019, 4, 1), 100.0, INFO) is not None
    assert sec.build(facts, date(2019, 12, 31), 100.0, INFO) is None


def test_a_line_no_longer_reported_is_missing_not_old():
    document = company()
    tags = document["facts"]["us-gaap"]
    for tag in ("DepreciationDepletionAndAmortization", "NetIncomeLoss"):
        unit = tags[tag]["units"]
        unit["USD"] = [r for r in unit["USD"] if r["end"] < "2019-12-01"]
    fund = sec.build(sec.parse(document), date(2020, 9, 30), 100.0, INFO)
    assert fund["income_quarterly"]["EBITDA"] == {}
    assert fund["info"]["forwardPE"] is None
    assert fund["growth_estimates"]["+1y"] is None


def test_amortization_is_added_when_only_depreciation_is_tagged():
    document = company()
    tags = document["facts"]["us-gaap"]
    joint = tags["DepreciationDepletionAndAmortization"]
    tags["Depreciation"] = joint
    tags["AmortizationOfIntangibleAssets"] = joint
    day = date(2020, 9, 30)
    both = sec.build(sec.parse(document), day, 100.0, INFO)["income_quarterly"]
    revenue = both["Total Revenue"]["2020-06-30"]
    assert both["EBITDA"]["2020-06-30"] == pytest.approx(revenue * (0.25 + 0.10))


def test_rules_run_on_sec_numbers():
    cfg = config.load(None)
    facts = sec.parse(company())
    fund = sec.build(facts, date(2020, 9, 30), 40.0, INFO)
    result = rules.evaluate_fundamentals(fund, cfg)
    m = result["metrics"]
    assert result["group"] == "profitable"
    assert m["revenue_growth"] == pytest.approx(0.20, abs=0.001)
    assert m["expected_earnings_growth"] == pytest.approx(0.20, abs=0.001)
    assert m["net_debt_ebitda"] < 0
    assert selection.passes_fundamentals(fund, cfg)
    shrinking = sec.build(
        sec.parse(company(growth=-0.1)), date(2020, 9, 30), 40.0, INFO
    )
    assert not selection.passes_fundamentals(shrinking, cfg)


def test_download_confirms_the_ticker_and_skips_companies_without_facts(tmp_path):
    from urllib.error import HTTPError

    names = {
        1: "BERKSHIRE\xa0HATHAWAY INC",
        2: "NEW THING CORP /DE/",
        3: "NEW THINGS LTD",
    }
    tickers = {1: ["BRK-B", "BRK-A"], 2: ["OTHER"], 3: ["NEW"]}

    def answer(url):
        cik = int(url.split("CIK")[1][:10]) if "/CIK" in url else None
        if "frames" in url:
            return {"data": [{"cik": c, "entityName": n} for c, n in names.items()]}
        if "submissions" in url:
            return {"tickers": tickers[cik]}
        if cik == 1:
            return company()
        raise HTTPError(url, 404, "not found", None, None)

    stocks = [
        {"ticker": "BRK.B", "name": "Berkshire Hathaway Inc. New"},
        {"ticker": "NEW", "name": "New Things, Ltd."},
        {"ticker": "NONE", "name": "Nobody Knows"},
    ]
    with patch.object(sec, "_get", side_effect=answer):
        assert sec.download(tmp_path, stocks) == ["NONE", "NEW"]
    assert storage.read_json(tmp_path / "sec" / "_ciks.json") == {"BRK.B": 1, "NEW": 3}
    assert sec.load(tmp_path, "BRK.B", {}).tags["Revenues"]
    assert "@" not in sec.USER_AGENT


def test_past_large_companies_are_added_or_counted_as_gone(tmp_path):
    storage.write_json(
        tmp_path / "universe.json", {"stocks": [{"ticker": "BIG"}, {"ticker": "GE"}]}
    )
    storage.write_json(tmp_path / "sec" / "_ciks.json", {"BIG": 1})
    records = {
        2: {"name": "Shrunk", "tickers": ["SHR"], "exchanges": ["NYSE"], "sic": "3674"},
        3: {"name": "Bought", "tickers": [], "exchanges": [], "sic": "7372"},
        4: {"name": "GE CO", "tickers": ["GE"], "exchanges": ["NYSE"], "sic": "3600"},
    }

    def answer(url):
        if "frames" in url:
            small = 5e9 if "2015" in url else 1e9
            return {"data": [{"cik": c, "val": small} for c in (1, 2, 3, 4)]}
        return records[int(url.split("CIK")[1][:10])]

    with patch.object(sec, "_get", side_effect=answer):
        result = past_large.collect(tmp_path)
    assert [r["ticker"] for r in result["listed"]] == ["SHR"]
    assert storage.read_json(tmp_path / "sec" / "_ciks.json") == {"BIG": 1, "GE": 4}
    assert result["large_companies_by_year"]["2015"] == {
        "all": 4,
        "no_longer_listed": 1,
    }
    cfg = config.load(None)
    assert rules.is_cyclical(past_large.info_from_sic(3674), cfg)
    assert selection.excluded_industry(past_large.info_from_sic(6022), cfg)
    assert not selection.excluded_industry(past_large.info_from_sic(7372), cfg)


# --- Prices and signals ----------------------------------------------------------------------


def test_signals_match_the_daily_list(panel):
    cfg = config.load(None)
    found = signals.compute(panel, cfg)
    for position in (300, 555, 899):
        day = panel.sessions[position]

        def prices(ticker):
            seen = panel.close[ticker].iloc[: position + 1]
            volume = panel.volume[ticker].iloc[: position + 1]
            return storage.Prices(
                [d.date().isoformat() for d in seen.index], list(seen), list(volume)
            )

        for ticker in panel.close.columns[1:]:
            daily = rules.evaluate_technical(prices(ticker), prices("SPY"), cfg)
            both = daily["rules"]["R6"] and daily["rules"]["R7"]
            assert found.trend.at[day, ticker] == both
            assert found.at_entry.at[day, ticker] == daily["at_entry"]
            assert found.return_6m.at[day, ticker] == pytest.approx(
                daily["metrics"]["return_6m"], abs=1e-4
            )


def test_rsi_matches_the_daily_list_for_a_recent_listing():
    from us_stock_list import indicators

    close = price_frame(5)["close"].copy()
    close.iloc[:700] = np.nan
    table = signals.wilder_rsi(close.to_frame("X"), 14)["X"]
    assert np.isnan(table.iloc[713])
    for position in (714, 720, 899):
        expected = indicators.wilder_rsi(list(close.iloc[700 : position + 1]), 14)
        assert table.iloc[position] == pytest.approx(expected)


def test_price_seen_undoes_later_splits(panel):
    seen = signals.compute(panel, config.load(None)).price_seen["T3"]
    close = panel.close["T3"]
    assert seen.iloc[599] == pytest.approx(2 * close.iloc[599])
    assert seen.iloc[600] == pytest.approx(close.iloc[600])
    past = panel.as_of(panel.sessions[599])
    assert past.close["T3"].iloc[-1] == pytest.approx(2 * close.iloc[599])


def test_nothing_after_the_signal_day_changes_the_list(panel):
    """Scramble every price and filing after the day: the list has to stay the same."""
    cfg = config.load(None)
    cfg["cyclical"]["enabled"] = False
    tickers = [f"T{i}" for i in range(1, 9)]
    documents = {t: company(growth=0.1 + 0.02 * i) for i, t in enumerate(tickers)}
    info = {t: INFO for t in tickers}

    def inputs(p, docs):
        facts = {t: sec.parse(d) for t, d in docs.items()}
        return run.Inputs(cfg, p, signals.compute(p, cfg), info, tickers, {}, facts)

    lists = 0
    for position in (450, 640, 800):
        day = panel.sessions[position]
        rng = np.random.default_rng(position)
        changed = {}
        for name in ("close", "adj_close", "volume"):
            frame = getattr(panel, name).copy()
            after = frame.index > day
            frame.loc[after] *= rng.uniform(0.2, 5, frame.loc[after].shape)
            changed[name] = frame
        other = history.Panel(**changed, split=panel.split)
        altered = {}
        for t in tickers:
            altered[t] = company(growth=0.1 + 0.02 * tickers.index(t))
            for taxonomy in altered[t]["facts"].values():
                for body in taxonomy.values():
                    for rows in body["units"].values():
                        for r in rows:
                            if date.fromisoformat(r["filed"]) >= day.date():
                                r["val"] *= -7
        full = run.monthly_lists(inputs(panel, documents), [day])
        assert full == run.monthly_lists(inputs(other, altered), [day])
        assert run.look_ahead_check(inputs(panel, documents), [day]) == []
        lists += len(full[0].tickers)
    assert lists > 0


# --- Selection and simulation ----------------------------------------------------------------


def test_pick_respects_entry_and_sector_limit():
    month = selection.Candidates(
        DAYS[0], list("ABCDE"), [True, True, True, False, True]
    )
    sector = {"A": "x", "B": "x", "C": "x", "D": "y", "E": "z"}
    assert selection.pick(month, sector) == ["A", "B", "E"]
    assert selection.pick(month, sector, entry_only=False) == ["A", "B", "D", "E"]
    assert selection.pick(month, sector, slots=2, max_per_sector=None) == ["A", "B"]


def test_trades_happen_the_session_after_the_signal(panel):
    sessions = selection.signal_sessions(panel, "2020-01-01")
    assert sessions[0] == pd.Timestamp("2020-01-31")
    assert selection.next_session(panel, sessions[0]) == pd.Timestamp("2020-02-03")


def test_simulation_by_hand():
    prices = pd.DataFrame(
        {"A": [10.0, 20.0, 20.0], "B": [10.0, 10.0, 5.0]}, index=DAYS[:3]
    )
    half = np.array([[0.5, 0.5]])
    result = engine.simulate(prices, list(DAYS[:3]), [half, half], cost_per_side=0.01)
    # Day 1: buys 1.0, pays 1%. A doubles: 0.99 * 1.5. The weights are then 2/3 and 1/3.
    # Day 2: trades 1/3 of the value, pays 1% of it. B halves: value * 0.75.
    first = 0.99 * 1.5
    second = first * (1 - 0.01 / 3) * 0.75
    assert result.equity[0].tolist() == pytest.approx([1.0, first, second])
    assert result.turnover[:, 0].tolist() == pytest.approx([0.5, 1 / 6])
    assert engine.period_returns(result, list(DAYS[:3]))[0].tolist() == pytest.approx(
        [first - 1, second / first - 1]
    )


def test_missing_names_leave_cash_and_drawdown_is_measured_from_the_peak():
    prices = pd.DataFrame({"A": [10.0, 20.0, 10.0]}, index=DAYS[:3])
    weights = engine.equal_weights([[0]], slots=2, tickers=1)
    result = engine.simulate(prices, [DAYS[0], DAYS[2]], [weights], 0.0)
    assert result.equity[0].tolist() == pytest.approx([1.0, 1.5, 1.0])
    assert engine.summary(result)["max_drawdown"][0] == pytest.approx(-1 / 3)


def test_no_edge_is_reported_as_no_edge():
    rng = np.random.default_rng(1)
    noise = rng.normal(0, 0.03, 170)
    assert abs(engine.newey_west_t(noise - noise.mean())) < 1e-9
    low, high = engine.bootstrap_mean(noise - noise.mean(), rng)
    assert low < 0 < high
    assert engine.newey_west_t(noise + 0.02) > 3


def test_run_without_sec_facts_is_marked_partial(panel):
    cfg = config.load(None)
    tickers = [f"T{i}" for i in range(1, 9)]
    inputs = run.Inputs(
        cfg,
        panel,
        signals.compute(panel, cfg),
        {t: INFO | {"sector": t} for t in tickers},
        tickers,
        {},
    )
    with patch.object(run, "RANDOM_PORTFOLIOS", 20):
        result = run.backtest(inputs, "2020-06-01")
        assert result["partial"] is True
        inputs.facts = {t: sec.parse(company()) for t in tickers}
        assert run.backtest(inputs, "2020-06-01")["partial"] is False
