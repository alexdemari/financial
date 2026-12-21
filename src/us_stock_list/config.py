"""Rule parameters.

Defaults follow the doc "Regras para a lista de ações americanas" (version 2026-12-17).
A rules.json file passed with --config can override any key.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

DEFAULTS: dict = {
    "rules_version": "2026-12-18",
    "rules_link": "https://claude.ai/artifact/5ezYos7k5dDgLhUobjTj2F",
    "glossary_link": "https://claude.ai/artifact/BpkiQ3zHXrxjTg3xnjLfBb",
    "benchmark": "SPY",
    "universe": {
        # Yahoo exchange codes: NYQ = NYSE; NMS, NGM, NCM = Nasdaq (Global Select, Global, Capital)
        "exchanges": ["NYQ", "NMS", "NGM", "NCM"],
        "min_market_cap": 2e9,
        "min_dollar_volume": 20e6,
        "volume_sessions": 63,  # ~3 months
        "min_price": 5.0,
        "min_listed_sessions": 252,  # ~1 year
        "require_options": True,
        # Excluded industries (prefixes of Yahoo's industry names). SPACs are "Shell Companies".
        "excluded_industry_prefixes": ["Banks", "Insurance", "Shell Companies"],
    },
    "profitable": {
        "min_revenue_growth": 0.05,
        "max_net_debt_ebitda": 3.0,
        "max_dilution": 0.05,
        "max_peg": 2,
        "max_expected_growth": 1.0,
        "min_roic": 0.10,
        "default_tax_rate": 0.21,
    },
    # Cyclical stocks: judged by mid-cycle profit (average margin of the fiscal years on file
    # applied to current revenue) instead of the profit of the last 12 months.
    # Matched against Yahoo's sector (whole sector) or industry (exact name).
    "cyclical": {
        "enabled": True,
        "sectors": ["Energy", "Basic Materials"],
        "industries": [
            "Semiconductors",
            "Semiconductor Equipment & Materials",
            "Auto Manufacturers",
            "Auto Parts",
            "Recreational Vehicles",
            "Residential Construction",
            "Farm & Heavy Construction Machinery",
            "Airlines",
            "Marine Shipping",
            "Trucking",
        ],
        "min_years": 3,
        # Current operating margin above this multiple of the mid-cycle margin = profit at a peak.
        "max_peak_ratio": 1.5,
        "min_revenue_cagr": 0.05,
    },
    "loss_making": {
        "min_revenue_growth": 0.20,
        "shrinking_loss_quarters": 3,
        "min_cash_years": 2.0,
        "max_ev_revenue": 10.0,
        "max_dilution": 0.05,
    },
    # Option activity shown on the page (not a filter): expirations up to max_days after the
    # session (100 days always takes in the next three monthly expirations).
    "options": {"max_days": 100},
    "technical": {
        "long_sma": 200,
        "long_sma_rising_sessions": 20,
        "return_sessions": 126,  # ~6 months
        "short_sma": 50,
        "max_short_sma_distance": 0.10,
        "rsi_period": 14,
        "max_rsi": 70.0,
    },
}


def _merge(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def load(path: str | Path | None) -> dict:
    """Defaults merged with the rules.json file, when given and present."""
    if path and Path(path).is_file():
        with open(path, encoding="utf-8") as f:
            return _merge(DEFAULTS, json.load(f))
    return copy.deepcopy(DEFAULTS)
