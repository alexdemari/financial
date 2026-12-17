"""Tests with synthetic data (no network)."""

import contextlib
import io
import json
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from us_stock_list import cli, config, page, rules, storage
from us_stock_list import fundamentals as fd
from us_stock_list import indicators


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
