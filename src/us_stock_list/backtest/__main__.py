"""Command line: python -m us_stock_list.backtest {prices,sec,past-large,run} --data DIR."""

from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path

import numpy as np

from .. import config, storage
from . import history, past_large, run, sec, selection


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m us_stock_list.backtest")
    parser.add_argument("step", choices=("prices", "sec", "past-large", "run"))
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=Path("reports/us_stock_list"))
    parser.add_argument("--config", help="rules.json that overrides config.py")
    parser.add_argument("--start", default="2012-06-30", help="first signal month end")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    cfg = config.load(args.config)
    stocks = storage.read_universe(args.data)["stocks"]

    if args.step == "prices":
        wanted = [cfg["benchmark"], *run.GAUGES, *(s["ticker"] for s in stocks)]
        missing = history.download(args.data, wanted, "2009-01-01")
        print(json.dumps({"without_prices": missing}))
    elif args.step == "sec":
        print(json.dumps({"without_facts": sec.download(args.data, stocks)}))
    elif args.step == "past-large":
        found = past_large.collect(args.data)
        added = {r["ticker"]: r["cik"] for r in found["listed"]}
        prices = history.download(args.data, list(added), "2009-01-01")
        ciks = storage.read_json(args.data / "sec" / "_ciks.json") | added
        without_facts = sec.download_facts(args.data, ciks)
        print(json.dumps({"added": len(added), "without_prices": prices}))
        print(json.dumps({"without_facts": without_facts}))
    else:
        inputs = run.load(args.data, cfg)
        result = run.backtest(inputs, args.start)
        sessions = selection.signal_sessions(inputs.panel, args.start)
        sample = np.linspace(0, len(sessions) - 1, 6).astype(int)
        result["look_ahead_check"] = {
            "days_checked": [sessions[i].date().isoformat() for i in sample],
            "days_that_differ": run.look_ahead_check(
                inputs, [sessions[i] for i in sample]
            ),
        }
        target = args.output / "backtest.json"
        storage.write_json(target, result)
        print(target)


if __name__ == "__main__":
    main()
