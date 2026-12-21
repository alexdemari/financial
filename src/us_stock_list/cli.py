"""Command line.

    python -m us_stock_list download --data DIR
    python -m us_stock_list rules    --data DIR --output DIR [--state FILE]
    python -m us_stock_list all      --data DIR --output DIR [--state FILE] [--skip-options]

`all` also downloads option volume and open interest for the stocks in the lists (after the
rules, so only for them). `rules` uses whatever option figures are on disk for the session.

`rules` writes to --output: result-YYYY-MM-DD.json, list-YYYY-MM-DD.csv, list.html and
state.json, and prints a JSON summary (with "has_changes") so the caller can decide
whether to send a notice.
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import sys
from pathlib import Path

from . import config, page, rules, storage
from . import options as opt

CSV_COLUMNS = (
    "price",
    "return_6m",
    "return_6m_benchmark",
    "distance_sma50",
    "rsi14",
    "at_entry",
    "peg",
    "roic",
    "ev_revenue",
    "option_volume",
    "option_open_interest",
)


def read_state(path: str) -> dict | None:
    """Previous state from a state.json or from a page rendered before (id="state" block)."""
    p = Path(path)
    if not p.exists():
        return None
    text = p.read_text(encoding="utf-8")
    if p.suffix.lower() in (".html", ".htm"):
        state = page.read_state_from_page(text)
    else:
        state = json.loads(text) if text.strip() else None
    return normalize_state(state)


def compact_lists(lists: dict) -> dict:
    """Only what the next day's comparison uses, so the state embedded in the page stays small."""
    return {
        "main": [
            {"ticker": s["ticker"], "at_entry": bool(s.get("at_entry"))}
            for s in lists.get("main", [])
        ]
    }


def normalize_state(state: dict | None) -> dict | None:
    """Also accepts the state of the old routine (keys data_date, final, entry)."""
    if not state or "lists" in state or "final" not in state:
        return state
    entry = set(state.get("entry") or [])
    main = [{"ticker": t, "at_entry": t in entry} for t in state["final"]]
    return {"price_date": state.get("data_date"), "lists": {"main": main}}


def _write_csv(path: Path, result: dict) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "list",
                "position",
                "ticker",
                "name",
                "industry",
                *CSV_COLUMNS,
                "approximations",
            ]
        )
        for name in rules.LISTS:
            for i, s in enumerate(result["lists"][name], 1):
                w.writerow(
                    [
                        name,
                        i,
                        s["ticker"],
                        s["name"],
                        s["industry"],
                        *(s[c] for c in CSV_COLUMNS),
                        "; ".join(s["approximations"]),
                    ]
                )


def _next_state(current: dict, result: dict, changes: dict) -> dict:
    """New state, keeping keys the scripts don't own (such as the page slug)."""
    state = {
        k: v
        for k, v in current.items()
        if k not in ("price_date", "lists", "changes", "previous")
    }
    previous = None
    if current.get("price_date") and current["price_date"] != result["price_date"]:
        previous = {
            "price_date": current["price_date"],
            "lists": compact_lists(current.get("lists", {})),
        }
    elif current.get("previous"):
        previous = current["previous"]
    state.update(
        {
            "price_date": result["price_date"],
            "lists": compact_lists(result["lists"]),
            "changes": changes,
            "previous": previous,
        }
    )
    return state


def cmd_rules(args: argparse.Namespace, cfg: dict) -> dict:
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    result = rules.run(Path(args.data), cfg)
    if args.command == "all" and not args.skip_options and result["price_date"]:
        from . import download  # imports yfinance only when needed

        download.download_options(
            Path(args.data),
            opt.list_tickers(result),
            result["price_date"],
            cfg,
            workers=args.workers,
        )
    opt.attach(result, Path(args.data))
    state_path = output / "state.json"
    given = read_state(args.state) if args.state else None
    previous = given if given is not None else storage.read_json(state_path)
    if previous and previous.get("price_date") == result["price_date"]:
        # Running again on the same session compares with the session before it.
        previous = previous.get("previous")
    changes = rules.changes(previous, result)
    day = result["price_date"] or "no-date"

    storage.write_json(output / f"result-{day}.json", result)
    _write_csv(output / f"list-{day}.csv", result)

    # Re-read the state just before writing it.
    current = (
        read_state(args.state) if args.state else storage.read_json(state_path)
    ) or {}
    state = _next_state(current, result, changes)
    storage.write_json(state_path, state)
    (output / "list.html").write_text(
        page.render(result, changes, cfg, state=state), encoding="utf-8"
    )

    main = result["lists"]["main"]
    summary = {
        "price_date": result["price_date"],
        "main": [s["ticker"] for s in main],
        "at_entry": [s["ticker"] for s in main if s["at_entry"]],
        "no_peg": len(result["lists"]["no_peg"]),
        "loss_making": len(result["lists"]["loss_making"]),
        "changes": changes,
        "has_changes": rules.has_changes(changes),
        "html": str(output / "list.html"),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    return summary


def cmd_download(args: argparse.Namespace, cfg: dict) -> None:
    from . import download  # imports yfinance only when needed

    download.download_all(
        Path(args.data),
        cfg,
        max_fundamentals_age=args.max_fundamentals_age,
        limit=args.limit,
        workers=args.workers,
    )


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="us_stock_list", description="Daily list of US stocks by the rules doc"
    )
    p.add_argument("command", choices=["download", "rules", "all"])
    p.add_argument("--data", required=True, help="raw data folder")
    p.add_argument("--output", help="output folder (rules/all)")
    p.add_argument(
        "--state", help="previous state: a state.json or the page rendered before"
    )
    p.add_argument("--config", help="rules.json overriding parameters (optional)")
    p.add_argument(
        "--max-fundamentals-age",
        type=int,
        default=7,
        help="days before fundamentals are downloaded again",
    )
    p.add_argument("--limit", type=int, help="max fundamentals downloaded in this run")
    p.add_argument(
        "--workers", type=int, default=6, help="parallel fundamentals downloads"
    )
    p.add_argument(
        "--skip-options",
        action="store_true",
        help="all: don't download option volume (the page shows what is on disk)",
    )
    p.add_argument("-v", "--verbose", action="store_true")
    args = p.parse_args(argv)
    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.WARNING,
        format="%(asctime)s %(levelname)s %(message)s",
        stream=sys.stderr,
    )
    cfg = config.load(args.config)
    if args.command in ("rules", "all") and not args.output:
        p.error("--output is required for rules and all")
    if args.command in ("download", "all"):
        cmd_download(args, cfg)
    if args.command in ("rules", "all"):
        cmd_rules(args, cfg)
    return 0
