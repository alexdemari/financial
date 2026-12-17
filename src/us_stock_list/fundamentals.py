"""Calculations on statements stored as {line_item: {iso_date: value}}.

Each function also returns the "basis" it used, so the page can say what was approximated:
    "ttm"      sum of the last 4 quarters against the 4 before them
    "quarter"  latest quarter against the same quarter a year earlier
    "annual"   latest fiscal year against the previous one (ADRs that report semiannually)

Statement names: "income", "cashflow" and "balance", each stored as
"<name>_quarterly" and "<name>_annual".
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date


def series(statement: dict | None, *line_items: str) -> list[tuple[str, float]]:
    """First line item present, as [(date, value)] from newest to oldest, without blanks."""
    for item in line_items:
        values = (statement or {}).get(item)
        if values:
            pairs = [
                (d[:10], float(v))
                for d, v in values.items()
                if v is not None and v == v
            ]
            if pairs:
                return sorted(pairs, reverse=True)
    return []


def _consecutive(
    pairs: list[tuple[str, float]], n: int, start: int = 0
) -> list[float] | None:
    """n quarters in a row (60 to 120 days apart) starting at `start`."""
    chunk = pairs[start : start + n]
    if len(chunk) < n:
        return None
    for (d1, _), (d2, _) in zip(chunk[:-1], chunk[1:]):
        days = (date.fromisoformat(d1) - date.fromisoformat(d2)).days
        if not 60 <= days <= 120:
            return None
    return [v for _, v in chunk]


def ttm(f: dict, statement: str, *line_items: str, offset: int = 0) -> float | None:
    """Sum of 4 consecutive quarters; offset=4 gives the period a year earlier."""
    values = _consecutive(
        series(f.get(f"{statement}_quarterly"), *line_items), 4, offset
    )
    return sum(values) if values else None


@dataclass
class Comparison:
    current: float | None
    previous: float | None
    basis: str | None

    @property
    def change(self) -> float | None:
        if self.current is None or self.previous is None or self.previous == 0:
            return None
        return (self.current - self.previous) / abs(self.previous)


def _year_before(pairs: list[tuple[str, float]], i: int) -> int | None:
    """Index of the period 330 to 400 days before pairs[i] (tolerates a missing quarter)."""
    d0 = date.fromisoformat(pairs[i][0])
    for j in range(i + 1, len(pairs)):
        days = (d0 - date.fromisoformat(pairs[j][0])).days
        if 330 <= days <= 400:
            return j
        if days > 400:
            break
    return None


def year_over_year(f: dict, statement: str, *line_items: str) -> Comparison:
    """Compare with the same period a year earlier, using the best basis available."""
    current = ttm(f, statement, *line_items)
    previous = ttm(f, statement, *line_items, offset=4)
    if current is not None and previous is not None:
        return Comparison(current, previous, "ttm")
    quarterly = series(f.get(f"{statement}_quarterly"), *line_items)
    if quarterly:
        j = _year_before(quarterly, 0)
        if j is not None:
            return Comparison(quarterly[0][1], quarterly[j][1], "quarter")
    annual = series(f.get(f"{statement}_annual"), *line_items)
    if len(annual) >= 2:
        return Comparison(annual[0][1], annual[1][1], "annual")
    return Comparison(
        annual[0][1] if annual else None, None, "annual" if annual else None
    )


def trailing_12m(
    f: dict, statement: str, *line_items: str
) -> tuple[float | None, str | None]:
    """Total of the last 12 months: 4 consecutive quarters or, if one is missing, the last fiscal year."""
    value = ttm(f, statement, *line_items)
    if value is not None:
        return value, "ttm"
    annual = series(f.get(f"{statement}_annual"), *line_items)
    return (annual[0][1], "annual") if annual else (None, None)


def latest(f: dict, statement: str, *line_items: str) -> float | None:
    """Most recent value from the quarterly statement (or annual, if there is no quarterly)."""
    for period in ("quarterly", "annual"):
        s = series(f.get(f"{statement}_{period}"), *line_items)
        if s:
            return s[0][1]
    return None


def shrinking_loss_quarters(f: dict, n: int) -> tuple[bool | None, int]:
    """Operating loss smaller than in the same quarter a year earlier for n quarters in a row.

    Returns (result, how many quarters could be compared). With fewer than n possible
    comparisons, the result covers the ones that exist and the page marks it as approximated.
    """
    quarterly = series(f.get("income_quarterly"), "Operating Income")
    comparable = 0
    for i in range(n):
        if i >= len(quarterly):
            break
        j = _year_before(quarterly, i)
        if j is None:
            break
        comparable += 1
        if not quarterly[i][1] > quarterly[j][1]:
            return False, comparable
    if comparable == 0:
        return None, 0
    return True, comparable


def shares_outstanding(f: dict) -> Comparison:
    """Share count now against a year earlier (balance sheet; if missing, diluted average)."""
    for statement, line_items in (
        ("balance", ("Ordinary Shares Number", "Share Issued")),
        ("income", ("Diluted Average Shares", "Basic Average Shares")),
    ):
        quarterly = series(f.get(f"{statement}_quarterly"), *line_items)
        j = _year_before(quarterly, 0) if quarterly else None
        if j is not None:
            return Comparison(quarterly[0][1], quarterly[j][1], "quarter")
        annual = series(f.get(f"{statement}_annual"), *line_items)
        if len(annual) >= 2:
            return Comparison(annual[0][1], annual[1][1], "annual")
    return Comparison(None, None, None)
