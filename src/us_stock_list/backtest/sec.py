"""Fundamentals as they were known on a past day, from SEC company facts (XBRL).

`build(facts, day)` returns the same dictionary the daily list builds from Yahoo, so
`rules.evaluate_fundamentals` runs unchanged. Only facts filed strictly before `day` are used,
in the latest version filed by then; the period end alone never makes a number available.

Only US-GAAP filers in dollars (10-K and 10-Q). Foreign companies that file 20-F or 40-F
have no quarterly facts here and stay out.
"""

from __future__ import annotations

import difflib
import json
import logging
import re
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date
from itertools import pairwise
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from .. import storage

log = logging.getLogger(__name__)

FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
FRAMES_URL = "https://data.sec.gov/api/xbrl/frames/us-gaap/Assets/USD/{quarter}.json"
FILER_QUARTERS = ("CY2026Q3I", "CY2026Q2I", "CY2026Q1I", "CY2025Q4I")
USER_AGENT = "us-stock-list-backtest/1.0"
SECONDS_BETWEEN_REQUESTS = 0.15  # the SEC allows 10 requests per second; stay under 7

FORMS = ("10-K", "10-Q", "8-K")  # prefixes: amendments and transition reports included
MAX_AGE_DAYS = 200  # newest quarter older than this: the company stopped filing
FISCAL_YEARS = 4  # what Yahoo gives the daily list

REVENUE = (
    "Revenues",
    "RevenueFromContractWithCustomerExcludingAssessedTax",
    "RevenueFromContractWithCustomerIncludingAssessedTax",
    "SalesRevenueNet",
    "SalesRevenueGoodsNet",
    "SalesRevenueServicesNet",
    "RevenuesNetOfInterestExpense",
    "RegulatedAndUnregulatedOperatingRevenue",
    "RealEstateRevenueNet",
    "OilAndGasRevenue",
    "HealthCareOrganizationRevenue",
)
OPERATING_INCOME = ("OperatingIncomeLoss",)
PRETAX_INCOME = (
    "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
    "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments",
    "IncomeLossFromContinuingOperationsBeforeIncomeTaxesDomestic",
)
INTEREST_EXPENSE = (
    "InterestExpense",
    "InterestExpenseNonoperating",
    "InterestAndDebtExpense",
    "InterestExpenseDebt",
)
INCOME_TAX = ("IncomeTaxExpenseBenefit",)
NET_INCOME = (
    "NetIncomeLossAvailableToCommonStockholdersBasic",
    "NetIncomeLoss",
    "ProfitLoss",
)
DEPRECIATION = (
    "DepreciationDepletionAndAmortization",
    "DepreciationAmortizationAndAccretionNet",
    "DepreciationAndAmortization",
    "DepreciationAmortizationAndOther",
    "OtherDepreciationAndAmortization",
    "CostOfGoodsAndServicesSoldDepreciationAndAmortization",
)
DEPRECIATION_ONLY = ("Depreciation", "DepreciationNonproduction")
AMORTIZATION = ("AmortizationOfIntangibleAssets", "AdjustmentForAmortization")
OPERATING_CASH = (
    "NetCashProvidedByUsedInOperatingActivities",
    "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations",
)
CAPEX = (
    "PaymentsToAcquirePropertyPlantAndEquipment",
    "PaymentsToAcquireProductiveAssets",
    "PaymentsToAcquireOtherPropertyPlantAndEquipment",
    "PaymentsForCapitalImprovements",
    "PaymentsToAcquireOilAndGasPropertyAndEquipment",
    "PaymentsToExploreAndDevelopOilAndGasProperties",
    "PaymentsToAcquireOilAndGasProperty",
    "PaymentsToAcquireOtherProductiveAssets",
    "PaymentsToAcquireMachineryAndEquipment",
    "PaymentsForProceedsFromProductiveAssets",
    "PaymentsToDevelopRealEstateAssets",
)
DILUTED_SHARES = (
    "WeightedAverageNumberOfDilutedSharesOutstanding",
    "WeightedAverageNumberOfSharesOutstandingBasic",
)

CASH = (
    "CashAndCashEquivalentsAtCarryingValue",
    "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents",
    "Cash",
)
CASH_AND_SHORT_TERM = ("CashCashEquivalentsAndShortTermInvestments",)
SHORT_TERM_INVESTMENTS = (
    "ShortTermInvestments",
    "MarketableSecuritiesCurrent",
    "AvailableForSaleSecuritiesDebtSecuritiesCurrent",
    "AvailableForSaleSecuritiesCurrent",
)
DEBT_NONCURRENT = (
    "LongTermDebtNoncurrent",
    "LongTermDebtAndCapitalLeaseObligations",
    "ConvertibleNotesPayableNoncurrent",
    "SeniorLongTermNotes",
    "LongTermNotesPayable",
)
DEBT_ALL_MATURITIES = ("LongTermDebt", "DebtInstrumentCarryingAmount")
DEBT_CURRENT = ("DebtCurrent",)
LONG_TERM_DEBT_CURRENT = (
    "LongTermDebtCurrent",
    "LongTermDebtAndCapitalLeaseObligationsCurrent",
    "ConvertibleNotesPayableCurrent",
)
SHORT_TERM_DEBT = ("ShortTermBorrowings", "CommercialPaper")
LEASES = (
    "OperatingLeaseLiabilityNoncurrent",
    "OperatingLeaseLiabilityCurrent",
)  # finance leases are often inside the debt tags already; Yahoo leaves them out too
EQUITY = (
    "StockholdersEquity",
    "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
)
COVER_SHARES = "EntityCommonStockSharesOutstanding"
BALANCE_SHARES = "CommonStockSharesOutstanding"

_ALL_TAGS = {
    *REVENUE, *OPERATING_INCOME, *PRETAX_INCOME, *INTEREST_EXPENSE, *INCOME_TAX,
    *NET_INCOME, *DEPRECIATION, *DEPRECIATION_ONLY, *AMORTIZATION, *OPERATING_CASH, *CAPEX, *DILUTED_SHARES, *CASH,
    *CASH_AND_SHORT_TERM, *SHORT_TERM_INVESTMENTS, *DEBT_NONCURRENT,
    *DEBT_ALL_MATURITIES, *DEBT_CURRENT, *LONG_TERM_DEBT_CURRENT, *SHORT_TERM_DEBT,
    *LEASES, *EQUITY, COVER_SHARES, BALANCE_SHARES,
}  # fmt: skip

_NAME_NOISE = {
    "inc", "corp", "corporation", "co", "company", "companies", "ltd", "limited", "plc",
    "the", "nv", "sa", "ag", "lp", "llc", "incorporated", "class", "a", "de", "new", "and",
}  # fmt: skip

Periods = dict[tuple[int, int], float]  # (start, end) as ordinals -> value
Points = dict[int, float]  # end as ordinal -> value


@dataclass(frozen=True)
class Fact:
    start: int  # equal to `end` for balance sheet facts
    end: int
    value: float
    filed: int
    annual_report: bool


@dataclass
class Facts:
    """Facts of one company by tag, and its stock splits as {ordinal day: ratio}."""

    tags: dict[str, list[Fact]] = field(default_factory=dict)
    splits: dict[int, float] = field(default_factory=dict)

    def filed_before(self, day: int) -> Facts:
        return Facts(
            {t: [f for f in fs if f.filed < day] for t, fs in self.tags.items()},
            {d: r for d, r in self.splits.items() if d <= day},
        )


def parse(company_facts: dict, splits: dict[int, float] | None = None) -> Facts:
    """Keep the tags in use, in dollars or shares, from a companyfacts JSON document."""
    tags: dict[str, list[Fact]] = {}
    for taxonomy in ("us-gaap", "dei"):
        for tag, body in (company_facts.get("facts", {}).get(taxonomy) or {}).items():
            if tag not in _ALL_TAGS:
                continue
            for unit in ("USD", "shares"):
                for row in body.get("units", {}).get(unit, []):
                    if not str(row.get("form", "")).startswith(FORMS):
                        continue
                    end = date.fromisoformat(row["end"]).toordinal()
                    start = row.get("start")
                    tags.setdefault(tag, []).append(
                        Fact(
                            date.fromisoformat(start).toordinal() if start else end,
                            end,
                            float(row["val"]),
                            date.fromisoformat(row["filed"]).toordinal(),
                            str(row["form"]).startswith("10-K"),
                        )
                    )
    return Facts(tags, simple_splits(splits or {}))


def simple_splits(splits: dict[int, float]) -> dict[int, float]:
    """Drop the odd ratios Yahoo uses for spin-offs: they change the price, not the share count."""

    def is_simple(ratio: float) -> bool:
        ratio = max(ratio, 1 / ratio)
        return any(abs(ratio * d - round(ratio * d)) < 1e-3 * d for d in (1, 2, 3, 4))

    return {d: r for d, r in splits.items() if r > 0 and r != 1 and is_simple(r)}


def _latest_versions(facts: list[Fact], annual_only: bool = False) -> Periods:
    out: dict[tuple[int, int], Fact] = {}
    for fact in facts:
        if annual_only and not fact.annual_report:
            continue
        key = (fact.start, fact.end)
        if key not in out or fact.filed >= out[key].filed:
            out[key] = fact
    return {key: fact.value for key, fact in out.items()}


def quarters(periods: Periods) -> Points:
    """Quarterly values by period end. Missing quarters come from year-to-date differences."""
    out = {e: v for (s, e), v in periods.items() if 70 <= e - s <= 125}
    longer = sorted(
        (k for k in periods if 125 < k[1] - k[0] <= 385), key=lambda k: k[1]
    )
    for start, end in longer:
        if end in out:
            continue
        for (start2, end2), value2 in periods.items():
            if abs(start2 - start) <= 4 and 70 <= end - end2 <= 125 and end2 > start2:
                out[end] = periods[start, end] - value2
                break
    for start, end in longer:
        if end in out or end - start < 345:
            continue
        inside = [e for e in out if start + 60 < e < end - 60]
        if len(inside) == 3:
            out[end] = periods[start, end] - sum(out[e] for e in inside)
    return out


class _View:
    """Reads merged values from facts already cut at a given day."""

    def __init__(self, facts: Facts):
        self.facts = facts

    def _versions(self, tag: str, annual_only: bool = False) -> Periods:
        return _latest_versions(self.facts.tags.get(tag, []), annual_only)

    def flow(self, tags: tuple[str, ...]) -> tuple[Points, Points]:
        """(quarterly, annual) values. The first tag with a value for the period wins."""
        quarterly: Points = {}
        annual: Points = {}
        pooled: Periods = {}
        for tag in tags:
            periods = self._versions(tag)
            if not periods:
                continue
            for end, value in quarters(periods).items():
                quarterly.setdefault(end, value)
            for key, value in periods.items():
                pooled.setdefault(key, value)
            for (s, e), value in self._versions(tag, annual_only=True).items():
                if 345 <= e - s <= 385:
                    annual.setdefault(e, value)
        for end, value in quarters(pooled).items():  # tag changed within the year
            quarterly.setdefault(end, value)
        return quarterly, annual

    def points(self, tags: tuple[str, ...]) -> Points:
        out: Points = {}
        for tag in tags:
            for (_, end), value in self._versions(tag).items():
                out.setdefault(end, value)
        return out

    def at(self, tags: tuple[str, ...], day: int, carry: int = 0) -> float | None:
        """Balance on `day`, or the newest one at most `carry` days older."""
        points = self.points(tags)
        ends = [e for e in points if day - carry <= e <= day]
        return points[max(ends)] if ends else None

    def share_counts(self, tag: str) -> Points:
        """Share counts in today's (the view's) shares: later splits applied by filing date."""
        newest: dict[int, Fact] = {}
        for fact in self.facts.tags.get(tag, []):
            if fact.end - fact.start > 125 or fact.value <= 0:
                continue
            if fact.end not in newest or fact.filed >= newest[fact.end].filed:
                newest[fact.end] = fact
        out = {}
        for end, fact in newest.items():
            factor = 1.0
            for day, ratio in self.facts.splits.items():
                if day > fact.filed:
                    factor *= ratio
            out[end] = fact.value * factor
        return out


def _combine(a: Points, b: Points, sign: float) -> Points:
    return {e: a[e] + sign * b[e] for e in a.keys() & b.keys()}


def _dated(points: Points, newest: int | None = None) -> dict[str, float]:
    ends = sorted(points, reverse=True)[:newest]
    return {date.fromordinal(e).isoformat(): points[e] for e in ends}


def _depreciation(flow: Callable) -> Points:
    """Depreciation and amortization. Some companies tag only the first under the joint name."""
    joint, _ = flow(DEPRECIATION)
    alone, _ = flow(DEPRECIATION_ONLY)
    amortization, _ = flow(AMORTIZATION)
    out = {e: v + amortization.get(e, 0.0) for e, v in alone.items()}
    out.update({e: v for e, v in joint.items() if v != alone.get(e)})
    return out


def _debt(view: _View, day: int) -> tuple[float | None, float]:
    """(financial debt, leases) on a balance sheet date. Debt is None when nothing is tagged."""

    def read(tags: tuple[str, ...]) -> float | None:
        return view.at(tags, day)

    noncurrent, current = read(DEBT_NONCURRENT), read(DEBT_CURRENT)
    if current is None:
        parts = [read(LONG_TERM_DEBT_CURRENT), read(SHORT_TERM_DEBT)]
        known = [p for p in parts if p is not None]
        current = sum(known) if known else None
    if noncurrent is not None:
        debt = noncurrent + (current or 0.0)
    else:
        total = view.at(DEBT_ALL_MATURITIES, day, carry=380)
        debt = current if total is None else total + (read(SHORT_TERM_DEBT) or 0.0)
    leases = sum(view.at((tag,), day) or 0.0 for tag in LEASES)
    return debt, leases


def build(
    facts: Facts, day: date, price: float, info: dict, peg_growth: str = "ttm"
) -> dict | None:
    """The `fund` dictionary of the daily list as known on `day`, or None without fresh filings.

    `price` is the price seen that day. Analyst estimates have no free history, so the PEG uses
    realized numbers: P/E on the last 12 months, and growth of that profit over a year ("ttm")
    or per year over 3 fiscal years ("3y").
    """
    today = day.toordinal()
    view = _View(facts.filed_before(today))
    revenue_q, revenue_y = view.flow(REVENUE)
    if not revenue_q or today - max(revenue_q) > MAX_AGE_DAYS:
        return None
    newest = max(revenue_q)

    def flow(tags: tuple[str, ...]) -> tuple[Points, Points]:
        """Leaves out a line the company stopped reporting, instead of using its old values."""
        quarterly, annual = view.flow(tags)
        return (
            quarterly if quarterly and max(quarterly) >= newest - 10 else {},
            annual if annual and max(annual) >= newest - 460 else {},
        )

    if (
        _trailing(revenue_q) or 1
    ) <= 0:  # derivative losses booked as revenue: no margin to judge
        return None

    operating_q, operating_y = flow(OPERATING_INCOME)
    pretax_q, pretax_y = flow(PRETAX_INCOME)
    tax_q, tax_y = flow(INCOME_TAX)
    net_q, net_y = flow(NET_INCOME)
    if newest not in operating_q:
        # No operating line in the filing: rebuild it from the bottom of the statement.
        interest_q, interest_y = flow(INTEREST_EXPENSE)
        if newest not in pretax_q:
            pretax_q = {e: v + tax_q.get(e, 0.0) for e, v in net_q.items()}
            pretax_y = {e: v + tax_y.get(e, 0.0) for e, v in net_y.items()}
        operating_q = {e: v + interest_q.get(e, 0.0) for e, v in pretax_q.items()}
        operating_y = {e: v + interest_y.get(e, 0.0) for e, v in pretax_y.items()}
    if newest not in operating_q:
        return None

    ebitda_q = _combine(operating_q, _depreciation(flow), 1)
    cash_q, cash_y = flow(OPERATING_CASH)
    capex_q, capex_y = flow(CAPEX)
    if capex_q or capex_y:
        free_q = _combine(cash_q, capex_q, -1)
        free_y = _combine(cash_y, capex_y, -1)
    else:
        free_q, free_y = cash_q, cash_y

    balance: dict[str, dict[str, float]] = {}
    equity = view.points(EQUITY)
    if equity and max(equity) >= newest - 10:
        balance_day = max(equity)
        cash = view.at(CASH_AND_SHORT_TERM, balance_day)
        if cash is None:
            cash = view.at(CASH, balance_day)
            if cash is not None:
                cash += view.at(SHORT_TERM_INVESTMENTS, balance_day) or 0.0
        debt, leases = _debt(view, balance_day)
        items = {
            "Cash Cash Equivalents And Short Term Investments": cash,
            "Total Debt": (debt or 0.0) + leases,
            "Invested Capital": equity[balance_day] + (debt or 0.0),
        }
        balance = {
            k: _dated({balance_day: v}) for k, v in items.items() if v is not None
        }

    counts = {}
    for tags in ((COVER_SHARES,), (BALANCE_SHARES,), DILUTED_SHARES):
        for tag in tags:
            points = view.share_counts(tag)
            if points and today - max(points) <= MAX_AGE_DAYS:
                counts = points
                break
        if counts:
            break
    if counts:
        balance["Ordinary Shares Number"] = _dated(counts)
    market_cap = counts[max(counts)] * price if counts else None

    return {
        "info": {
            "sector": info.get("sector"),
            "industry": info.get("industry"),
            "marketCap": market_cap,
            "forwardPE": _trailing_pe(market_cap, net_q),
        },
        "growth_estimates": {"+1y": _realized_growth(net_q, net_y, peg_growth)},
        "option_expirations": 1,  # no free history: assumed listed
        "income_quarterly": {
            "Total Revenue": _dated(revenue_q),
            "Operating Income": _dated(operating_q),
            "EBITDA": _dated(ebitda_q),
            "Tax Rate For Calcs": _dated(
                {e: tax_q[e] / v for e, v in pretax_q.items() if v > 0 and e in tax_q}
            ),
        },
        "income_annual": {
            "Total Revenue": _dated(revenue_y, FISCAL_YEARS),
            "Operating Income": _dated(operating_y, FISCAL_YEARS),
            "Net Income": _dated(net_y, FISCAL_YEARS),
        },
        "cashflow_quarterly": {"Free Cash Flow": _dated(free_q)},
        "cashflow_annual": {"Free Cash Flow": _dated(free_y, FISCAL_YEARS)},
        "balance_quarterly": balance,
    }


def _trailing(points: Points, skip: int = 0) -> float | None:
    """Sum of 4 quarters in a row, `skip` quarters before the newest."""
    ends = sorted(points, reverse=True)[skip : skip + 4]
    if len(ends) < 4 or any(not 60 <= a - b <= 125 for a, b in pairwise(ends)):
        return None
    return sum(points[e] for e in ends)


def _trailing_pe(market_cap: float | None, net: Points) -> float | None:
    total = _trailing(net)
    if market_cap is None or total is None:
        return None
    return market_cap / total if total > 0 else -1.0


def _realized_growth(net_q: Points, net_y: Points, basis: str) -> float | None:
    if basis == "3y":
        ends = sorted(net_y, reverse=True)
        if len(ends) < 4 or net_y[ends[3]] <= 0 or net_y[ends[0]] <= 0:
            return None
        return (net_y[ends[0]] / net_y[ends[3]]) ** (1 / 3) - 1
    now, before = _trailing(net_q), _trailing(net_q, 4)
    if now is None or before is None or before <= 0:
        return None
    return now / before - 1


# --- Network and disk -------------------------------------------------------------------------

_rate = threading.Lock()


def _get(url: str) -> dict:
    with _rate:  # one start at a time, evenly spaced, however many threads wait
        time.sleep(SECONDS_BETWEEN_REQUESTS)
    request = Request(url, headers={"User-Agent": USER_AGENT})
    with urlopen(request, timeout=60) as response:
        return json.load(response)


def facts_path(data: Path, ticker: str) -> Path:
    return data / "sec" / f"{storage.file_name(ticker)}.json"


def plain_name(name: str) -> str:
    words = re.sub(r"/[a-z]+/?$", "", name.lower())
    words = re.sub(r"[.,'’]", "", words)
    words = re.sub(r"[^a-z0-9]", " ", words).split()  # also non-breaking spaces
    return " ".join(w for w in words if w not in _NAME_NOISE)


def candidates(name: str, filers: dict[str, list[int]], limit: int = 4) -> list[int]:
    """CIKs whose filer name looks like `name`, best first. The ticker still has to confirm."""
    plain = plain_name(name)
    if plain in filers:
        return filers[plain]
    close = difflib.get_close_matches(plain, filers, n=limit, cutoff=0.6)
    first = plain.split(" ")[0]
    starts = [f for f in filers if first and f.split(" ")[0] == first][:limit]
    return [cik for f in dict.fromkeys([*close, *starts]) for cik in filers[f]]


def find_ciks(stocks: list[dict]) -> dict[str, int]:
    """Ticker -> CIK, using only data.sec.gov.

    Names come from everyone who reported total assets in recent quarters; a match counts only
    when the company's own SEC record shows the ticker.
    """
    filers: dict[str, list[int]] = {}
    for quarter in FILER_QUARTERS:
        for line in _get(FRAMES_URL.format(quarter=quarter))["data"]:
            ciks = filers.setdefault(plain_name(line["entityName"]), [])
            if line["cik"] not in ciks:
                ciks.append(line["cik"])

    def confirm(stock: dict) -> int | None:
        wanted = storage.file_name(stock["ticker"])
        for cik in candidates(stock["name"] or "", filers):
            record = _get(SUBMISSIONS_URL.format(cik=cik))
            if wanted in {storage.file_name(t) for t in record["tickers"]}:
                return cik
        return None

    with ThreadPoolExecutor(6) as pool:
        found = pool.map(confirm, stocks)
        return {s["ticker"]: cik for s, cik in zip(stocks, found) if cik is not None}


def download(data: Path, stocks: list[dict]) -> list[str]:
    """Download the facts not on disk yet. Returns the tickers without facts."""
    index = data / "sec" / "_ciks.json"
    ciks = storage.read_json(index)
    if ciks is None:
        ciks = find_ciks(stocks)
        storage.write_json(index, ciks)
        log.info("sec: %d of %d companies found", len(ciks), len(stocks))
    unknown = [s["ticker"] for s in stocks if s["ticker"] not in ciks]
    return unknown + download_facts(data, ciks)


def download_facts(data: Path, ciks: dict[str, int]) -> list[str]:
    def fetch(ticker: str) -> bool:
        target = facts_path(data, ticker)
        if target.is_file():
            return True
        try:
            document = _get(FACTS_URL.format(cik=ciks[ticker]))
        except HTTPError as error:
            if error.code != 404:
                raise
            return False  # no XBRL facts for this company
        document["facts"] = {
            taxonomy: {t: v for t, v in tags.items() if t in _ALL_TAGS}
            for taxonomy, tags in document.get("facts", {}).items()
            if taxonomy in ("us-gaap", "dei")
        }
        storage.write_json(target, document)
        return True

    tickers = list(ciks)
    with ThreadPoolExecutor(6) as pool:
        return [t for t, ok in zip(tickers, pool.map(fetch, tickers)) if not ok]


def load(data: Path, ticker: str, splits: dict[int, float]) -> Facts | None:
    document = storage.read_json(facts_path(data, ticker))
    return parse(document, splits) if document else None
