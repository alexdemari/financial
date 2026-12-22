"""Tests with synthetic data (no network)."""

import contextlib
import io
import json
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from us_stock_list import cli, config, indicators, page, rules, storage
from us_stock_list import fundamentals as fd
from us_stock_list import options as opt


class Indicators(unittest.TestCase):
    def test_average_and_return(self):
        closes = list(range(1, 11))
        self.assertEqual(indicators.simple_moving_average(closes, 5), 8)
        self.assertEqual(indicators.simple_moving_average(closes, 5, offset=2), 6)
        self.assertIsNone(indicators.simple_moving_average(closes, 11))
        self.assertAlmostEqual(indicators.price_return(closes, 4), 10 / 6 - 1)

    def test_rsi(self):
        self.assertEqual(indicators.wilder_rsi(list(range(30))), 100.0)
        self.assertAlmostEqual(indicators.wilder_rsi([10, 11] * 20), 50, delta=5)
        self.assertAlmostEqual(indicators.wilder_rsi(list(range(30, 0, -1))), 0.0)


def quarters(values, end=date(2026, 9, 30)):
    """{date: value} from newest to oldest, 91 days apart."""
    return {(end - timedelta(days=91 * i)).isoformat(): v for i, v in enumerate(values)}


def profitable_fundamentals(**overrides):
    f = {
        "info": {
            "marketCap": 50e9,
            "industry": "Software - Application",
            "sector": "Technology",
            "forwardPE": 20.0,
        },
        "option_expirations": 10,
        "growth_estimates": {"+1y": 0.15},
        "income_quarterly": {
            "Operating Income": quarters([30, 28, 27, 26, 25, 24, 23, 22]),
            "Total Revenue": quarters([120, 115, 110, 105, 100, 98, 96, 94]),
            "EBITDA": quarters([40, 38, 37, 36, 35, 34, 33, 32]),
            "Tax Rate For Calcs": quarters([0.2] * 8),
        },
        "cashflow_quarterly": {"Free Cash Flow": quarters([20, 20, 20, 20])},
        "balance_quarterly": {
            "Total Debt": quarters([100]),
            "Cash Cash Equivalents And Short Term Investments": quarters([50]),
            "Ordinary Shares Number": quarters([100, 100, 100, 100, 99]),
            "Invested Capital": quarters([500]),
        },
    }
    f.update(overrides)
    return f


def trending_prices(n=300, start=50.0, step=0.1):
    closes = [start + step * i for i in range(n)]
    d0 = date(2025, 1, 1)
    dates = [(d0 + timedelta(days=i)).isoformat() for i in range(n)]
    return [(d, c, c, c, c, 1_000_000) for d, c in zip(dates, closes)]


class EndToEnd(unittest.TestCase):
    def build(self, folder: Path):
        stocks = [
            {"ticker": t, "name": t, "exchange": "NMS", "market_cap": 50e9}
            for t in ("GOOD", "PRICEY", "BANK", "WEAK", "NOPEG")
        ]
        storage.write_json(
            folder / "universe.json", {"source": "test", "stocks": stocks}
        )
        storage.write_prices_csv(folder, "SPY", trending_prices(step=0.01, start=500))
        for t in ("GOOD", "PRICEY", "BANK", "NOPEG"):
            storage.write_prices_csv(folder, t, trending_prices())
        storage.write_prices_csv(folder, "WEAK", trending_prices(step=-0.05, start=100))
        storage.write_json(folder / "fundamentals/GOOD.json", profitable_fundamentals())
        pricey = profitable_fundamentals()
        pricey["info"]["forwardPE"] = 80.0
        storage.write_json(folder / "fundamentals/PRICEY.json", pricey)
        bank = profitable_fundamentals()
        bank["info"]["industry"] = "Banks - Regional"
        storage.write_json(folder / "fundamentals/BANK.json", bank)
        storage.write_json(folder / "fundamentals/WEAK.json", profitable_fundamentals())
        storage.write_json(
            folder / "fundamentals/NOPEG.json",
            profitable_fundamentals(growth_estimates={}),
        )

    def test_result(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            self.build(folder)
            cfg = config.load(None)
            result = rules.run(folder, cfg)
            by_ticker = {s["ticker"]: s for s in result["stocks"]}
            self.assertEqual([s["ticker"] for s in result["lists"]["main"]], ["GOOD"])
            self.assertEqual(
                [s["ticker"] for s in result["lists"]["no_peg"]], ["NOPEG"]
            )
            self.assertEqual(by_ticker["PRICEY"]["failed_at"], "R4")
            self.assertEqual(by_ticker["BANK"]["failed_at"], "R0:excluded_industry")
            self.assertEqual(by_ticker["WEAK"]["failed_at"], "R6")
            self.assertAlmostEqual(by_ticker["GOOD"]["metrics"]["peg"], 1.33, places=2)
            self.assertFalse(by_ticker["GOOD"]["at_entry"])  # only rises: RSI 100
            # Deterministic: running again gives the same JSON.
            self.assertEqual(
                json.dumps(result, sort_keys=True),
                json.dumps(rules.run(folder, cfg), sort_keys=True),
            )

    def test_state_in_page(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            self.build(data)
            output = Path(tmp) / "output"
            # Page published before, with another session's state and the page slug.
            old_page = Path(tmp) / "old.html"
            old_page.write_text(
                "<html><body>"
                + page.embedded_state(
                    {
                        "slug": "abc",
                        "price_date": "2020-01-01",
                        "lists": {"main": [{"ticker": "XYZ", "at_entry": True}]},
                    }
                )
                + "</body></html>"
            )
            with contextlib.redirect_stdout(io.StringIO()) as out:
                cli.main(
                    [
                        "rules",
                        "--data",
                        str(data),
                        "--output",
                        str(output),
                        "--state",
                        str(old_page),
                    ]
                )
            summary = json.loads(out.getvalue())
            self.assertEqual(summary["changes"]["entered"], ["GOOD"])
            self.assertEqual(summary["changes"]["left"], ["XYZ"])
            self.assertTrue(summary["has_changes"])
            html = (output / "list.html").read_text()
            self.assertIn(config.DEFAULTS["glossary_link"], html)
            new_state = page.read_state_from_page(html)
            self.assertEqual(new_state["slug"], "abc")
            self.assertEqual(new_state["previous"]["price_date"], "2020-01-01")
            self.assertEqual(
                new_state["lists"], {"main": [{"ticker": "GOOD", "at_entry": False}]}
            )

    def test_old_routine_state(self):
        state = cli.normalize_state(
            {"data_date": "2026-12-16", "final": ["A", "B"], "entry": ["A"]}
        )
        self.assertEqual(state["price_date"], "2026-12-16")
        self.assertEqual(
            state["lists"]["main"],
            [{"ticker": "A", "at_entry": True}, {"ticker": "B", "at_entry": False}],
        )

    def test_changes(self):
        previous = {
            "price_date": "2026-12-15",
            "lists": {
                "main": [
                    {"ticker": "A", "at_entry": True},
                    {"ticker": "B", "at_entry": False},
                ]
            },
        }
        current = {
            "lists": {
                "main": [
                    {"ticker": "B", "at_entry": True},
                    {"ticker": "C", "at_entry": True},
                ]
            }
        }
        c = rules.changes(previous, current)
        self.assertEqual(
            (c["entered"], c["left"], c["reached_entry"]), (["C"], ["A"], ["B"])
        )
        self.assertTrue(rules.has_changes(c))
        self.assertFalse(rules.has_changes(rules.changes(current, current)))


class Fundamentals(unittest.TestCase):
    def test_ttm_and_fallback(self):
        f = profitable_fundamentals()
        c = fd.year_over_year(f, "income", "Operating Income")
        self.assertEqual((c.current, c.previous, c.basis), (111, 94, "ttm"))
        f["income_quarterly"]["Operating Income"] = quarters([30, 28, 27, 26, 25])
        c = fd.year_over_year(f, "income", "Operating Income")
        self.assertEqual(c.basis, "quarter")
        self.assertEqual(c.previous, 25)

    def test_quarter_against_quarter_with_gap(self):
        # A missing quarter in the middle: no TTM, so compare quarter with quarter.
        f = {
            "income_quarterly": {
                "Operating Revenue": {
                    "2025-09-30": 100.0,
                    "2025-12-31": 105.0,
                    "2026-03-31": 108.0,
                    "2026-09-30": 112.0,
                }
            }
        }
        c = fd.year_over_year(f, "income", "Total Revenue", "Operating Revenue")
        self.assertEqual(c.basis, "quarter")
        self.assertAlmostEqual(c.change, 0.12)


def cyclical_fundamentals(margins, quarterly_operating):
    """Steel-like stock: 4 fiscal years with the given operating margins."""
    years = ["2022-12-31", "2023-12-31", "2024-12-31", "2025-12-31"]
    revenue = [400.0, 420.0, 440.0, 460.0]
    f = profitable_fundamentals()
    f["info"].update(
        {"sector": "Basic Materials", "industry": "Steel", "forwardPE": 5.0}
    )
    f["income_quarterly"]["Operating Income"] = quarters(quarterly_operating)
    f["income_annual"] = {
        "Total Revenue": dict(zip(years, revenue)),
        "Operating Income": {d: r * m for d, r, m in zip(years, revenue, margins)},
        "Net Income": {d: r * m * 0.75 for d, r, m in zip(years, revenue, margins)},
    }
    f["cashflow_annual"] = {"Free Cash Flow": dict(zip(years, [20.0] * 4))}
    return f


class Cyclicals(unittest.TestCase):
    def test_classification(self):
        cfg = config.load(None)
        self.assertTrue(
            rules.is_cyclical({"sector": "Energy", "industry": "Oil & Gas E&P"}, cfg)
        )
        self.assertTrue(
            rules.is_cyclical(
                {"sector": "Technology", "industry": "Semiconductors"}, cfg
            )
        )
        self.assertFalse(
            rules.is_cyclical(
                {"sector": "Technology", "industry": "Software - Application"}, cfg
            )
        )

    def test_peak_profit_fails(self):
        # Last 12 months: margin 111/450 = 25%, against a 10% average: profit at a peak.
        f = cyclical_fundamentals([0.10] * 4, [30, 28, 27, 26, 25, 24, 23, 22])
        out = rules.evaluate_fundamentals(f, config.load(None))
        self.assertTrue(out["metrics"]["cyclical"])
        self.assertAlmostEqual(out["metrics"]["mid_cycle_operating_margin"], 0.10)
        self.assertFalse(out["rules"]["R1"])

    def test_mid_cycle_replaces_current_profit(self):
        # Margin now (8%) below its average (20%): passes R1; ROIC uses the average margin.
        f = cyclical_fundamentals([0.2] * 4, [9, 9, 9, 9, 8, 8, 8, 8])
        out = rules.evaluate_fundamentals(f, config.load(None))
        m = out["metrics"]
        self.assertEqual(out["group"], "profitable")
        self.assertTrue(out["rules"]["R1"])
        revenue = 450.0  # last 4 quarters
        self.assertAlmostEqual(m["mid_cycle_operating_income"], 0.2 * revenue)
        self.assertAlmostEqual(m["roic"], round(0.2 * revenue * 0.8 / 500, 4))
        self.assertIn(
            "cíclica: lucro de meio de ciclo, média de 4 anos fiscais",
            out["approximations"],
        )

    def test_disabled(self):
        cfg = config.load(None)
        cfg["cyclical"]["enabled"] = False
        f = cyclical_fundamentals([0.10] * 4, [30, 28, 27, 26, 25, 24, 23, 22])
        self.assertNotIn(
            "mid_cycle_operating_margin", rules.evaluate_fundamentals(f, cfg)["metrics"]
        )


class OptionActivity(unittest.TestCase):
    def test_counts_only_the_session(self):
        rows = [
            ("2026-12-18", 100.0, 500.0),
            (
                "2026-12-16",
                1112.0,
                339.0,
            ),  # Yahoo keeps the volume of the last trade day
            (None, 0.0, 7.0),
        ]
        self.assertEqual(
            opt.summarize_side(rows, "2026-12-18"),
            {"volume": 100.0, "open_interest": 846.0, "traded_after_session": 0},
        )
        rows.append(("2026-12-21", 5.0, 0.0))
        self.assertEqual(
            opt.summarize_side(rows, "2026-12-18")["traded_after_session"], 1
        )

    def test_contract_rows_use_new_york_date(self):
        from zoneinfo import ZoneInfo

        import pandas as pd

        frame = pd.DataFrame(
            {
                # 01:30 UTC on the 19th is still the 18th in New York.
                "lastTradeDate": pd.to_datetime(
                    ["2026-12-19 01:30", "2026-12-18 15:00"], utc=True
                ),
                "volume": [3.0, float("nan")],
                "openInterest": [10, 20],
            }
        )
        self.assertEqual(
            opt.contract_rows(frame, ZoneInfo("America/New_York")),
            [("2026-12-18", 3.0, 10.0), ("2026-12-18", 0.0, 20.0)],
        )

    def test_expirations_window(self):
        self.assertEqual(
            opt.expirations_to_count(
                ["2026-12-18", "2026-12-24", "2027-02-16", "2027-02-17", "2027-03-19"],
                "2026-12-18",
                60,
            ),
            ["2026-12-18", "2026-12-24", "2027-02-16"],
        )

    def test_page_shows_option_columns(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            EndToEnd().build(data)
            session = storage.read_prices(data, "GOOD").last_date
            side = {
                "volume": 1234.0,
                "open_interest": 5000.0,
                "traded_after_session": 0,
            }
            storage.write_json(
                opt.path(data, "GOOD"),
                {
                    "ticker": "GOOD",
                    "session_date": session,
                    "expirations": [
                        {"expiration": session, "calls": side, "puts": side}
                    ],
                },
            )
            # Another session's file is ignored.
            storage.write_json(
                opt.path(data, "NOPEG"),
                {"ticker": "NOPEG", "session_date": "2000-01-01", "expirations": []},
            )
            output = Path(tmp) / "output"
            with contextlib.redirect_stdout(io.StringIO()):
                cli.main(["rules", "--data", str(data), "--output", str(output)])
            result = storage.read_json(output / f"result-{session}.json")
            good = result["lists"]["main"][0]
            self.assertEqual(good["option_volume"], 2468)
            self.assertEqual(good["option_open_interest"], 10000)
            self.assertIsNone(result["lists"]["no_peg"][0]["option_volume"])
            html = (output / "list.html").read_text()
            self.assertIn("Volume de opções", html)
            self.assertIn('title="calls 1.234, puts 1.234">2.468</span>', html)
            self.assertIn("<td>10.000</td>", html)
            self.assertNotIn("parcial", html)

    def test_page_tables_can_be_sorted_and_filtered(self):
        result = {
            "lists": {
                "main": [
                    {
                        "ticker": "GOOD",
                        "name": "Good Inc",
                        "sector": "Tech",
                        "at_entry": True,
                        "approximations": [],
                    }
                ],
                "no_peg": [],
                "loss_making": [
                    {
                        "ticker": "LOSS",
                        "name": "Loss Inc",
                        "sector": "Bio",
                        "at_entry": False,
                        "approximations": [],
                    }
                ],
            },
            "price_date": "2026-12-21",
            "funnel": {"universe": [], "profitable": [], "loss_making": []},
            "rules_version": "test",
        }
        html = page.render(
            result,
            {"first_run": True},
            {"rules_link": "https://example.com"},
            state={"a": 1},
        )
        self.assertIn('<table data-group="main">', html)
        self.assertIn('<table data-group="loss_making">', html)
        # An empty list has no table to sort or filter.
        self.assertNotIn('data-group="no_peg"', html)
        self.assertIn("Limpar filtros", html)
        self.assertEqual(page.read_state_from_page(html), {"a": 1})


class CompactState(unittest.TestCase):
    def test_keeps_only_ticker_and_entry(self):
        lists = {
            "main": [{"ticker": "AAA", "at_entry": True, "price": 10.0}],
            "no_peg": [{"ticker": "BBB"}],
        }
        self.assertEqual(
            cli.compact_lists(lists), {"main": [{"ticker": "AAA", "at_entry": True}]}
        )


if __name__ == "__main__":
    unittest.main()
