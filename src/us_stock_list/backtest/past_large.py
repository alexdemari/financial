"""Companies that were large in the past and are not in today's universe.

Today's universe holds only companies above US$ 2 bn now, so a test on it never sees the ones
that shrank. Those still listed are added here. Those no longer listed have no free prices: they
stay out and are counted, because their absence flatters every result.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.error import HTTPError

from .. import storage
from . import sec

FLOAT_URL = (
    "https://data.sec.gov/api/xbrl/frames/dei/EntityPublicFloat/USD/CY{year}Q2I.json"
)
YEARS = range(2012, 2026)
MIN_FLOAT = 2e9
FILE = "past_large.json"

# SIC ranges in Yahoo's words; the last match wins. Industries are named only where a rule uses
# them (excluded or cyclical).
_SIC = (
    (100, 999, "Consumer Defensive", "Farm Products"),
    (1000, 1499, "Basic Materials", "Mining"),
    (1220, 1221, "Energy", "Coal"),
    (1311, 1389, "Energy", "Oil & Gas"),
    (1500, 1799, "Industrials", "Construction"),
    (1520, 1531, "Consumer Cyclical", "Residential Construction"),
    (2000, 2199, "Consumer Defensive", "Food & Tobacco"),
    (2200, 2399, "Consumer Cyclical", "Apparel"),
    (2400, 2499, "Basic Materials", "Lumber"),
    (2451, 2452, "Consumer Cyclical", "Residential Construction"),
    (2500, 2599, "Consumer Cyclical", "Furnishings"),
    (2600, 2699, "Consumer Cyclical", "Packaging"),
    (2700, 2799, "Communication Services", "Publishing"),
    (2800, 2829, "Basic Materials", "Chemicals"),
    (2833, 2836, "Healthcare", "Drugs"),
    (2840, 2844, "Consumer Defensive", "Household Products"),
    (2850, 2899, "Basic Materials", "Chemicals"),
    (2900, 2999, "Energy", "Refining"),
    (3000, 3199, "Consumer Cyclical", "Rubber & Leather"),
    (3200, 3399, "Basic Materials", "Metals & Glass"),
    (3400, 3569, "Industrials", "Machinery"),
    (3523, 3537, "Industrials", "Farm & Heavy Construction Machinery"),
    (3559, 3559, "Technology", "Semiconductor Equipment & Materials"),
    (3570, 3579, "Technology", "Computer Hardware"),
    (3580, 3659, "Industrials", "Electrical Equipment"),
    (3660, 3699, "Technology", "Electronic Components"),
    (3674, 3674, "Technology", "Semiconductors"),
    (3700, 3719, "Consumer Cyclical", "Auto Parts"),
    (3711, 3711, "Consumer Cyclical", "Auto Manufacturers"),
    (3713, 3715, "Consumer Cyclical", "Auto Parts"),
    (3720, 3789, "Industrials", "Aerospace & Defense"),
    (3790, 3799, "Consumer Cyclical", "Recreational Vehicles"),
    (3800, 3839, "Technology", "Instruments"),
    (3840, 3859, "Healthcare", "Medical Devices"),
    (3860, 3999, "Consumer Cyclical", "Leisure"),
    (4000, 4799, "Industrials", "Transportation"),
    (4210, 4213, "Industrials", "Trucking"),
    (4400, 4499, "Industrials", "Marine Shipping"),
    (4510, 4513, "Industrials", "Airlines"),
    (4600, 4619, "Energy", "Pipelines"),
    (4800, 4899, "Communication Services", "Telecom & Media"),
    (4900, 4999, "Utilities", "Utilities"),
    (4922, 4923, "Energy", "Pipelines"),
    (4950, 4959, "Industrials", "Waste Management"),
    (5000, 5199, "Industrials", "Distribution"),
    (5122, 5122, "Healthcare", "Medical Distribution"),
    (5140, 5149, "Consumer Defensive", "Food Distribution"),
    (5171, 5172, "Energy", "Fuel Distribution"),
    (5200, 5999, "Consumer Cyclical", "Retail"),
    (5331, 5331, "Consumer Defensive", "Discount Stores"),
    (5400, 5499, "Consumer Defensive", "Grocery Stores"),
    (5912, 5912, "Healthcare", "Pharmaceutical Retailers"),
    (6000, 6099, "Financial Services", "Banks"),
    (6100, 6299, "Financial Services", "Credit & Capital Markets"),
    (6300, 6411, "Financial Services", "Insurance"),
    (6500, 6599, "Real Estate", "Real Estate"),
    (6770, 6770, "Financial Services", "Shell Companies"),
    (6792, 6795, "Energy", "Royalties"),
    (6798, 6798, "Real Estate", "REIT"),
    (6799, 6799, "Financial Services", "Capital Markets"),
    (7000, 7299, "Consumer Cyclical", "Lodging & Personal Services"),
    (7300, 7369, "Industrials", "Business Services"),
    (7310, 7319, "Communication Services", "Advertising"),
    (7370, 7379, "Technology", "Software & Services"),
    (7380, 7399, "Industrials", "Business Services"),
    (7500, 7699, "Consumer Cyclical", "Auto Services"),
    (7800, 7999, "Communication Services", "Entertainment"),
    (7990, 7999, "Consumer Cyclical", "Resorts & Gambling"),
    (8000, 8099, "Healthcare", "Medical Care"),
    (8200, 8299, "Consumer Defensive", "Education"),
    (8300, 8799, "Industrials", "Consulting & Engineering"),
    (8731, 8734, "Healthcare", "Research"),
)  # fmt: skip


def info_from_sic(sic: int) -> dict:
    found = [(sector, name) for low, high, sector, name in _SIC if low <= sic <= high]
    sector, industry = found[-1] if found else (None, None)
    return {"sector": sector, "industry": industry}


def collect(data: Path) -> dict:
    """Find past large companies missing from the universe and save them to `past_large.json`."""
    index = data / "sec" / "_ciks.json"
    ciks = storage.read_json(index)
    in_universe = {s["ticker"] for s in storage.read_universe(data)["stocks"]}
    by_file_name = {storage.file_name(t): t for t in in_universe}
    large_in: dict[int, list[int]] = {}
    for year in YEARS:
        for line in sec._get(FLOAT_URL.format(year=year))["data"]:
            if line["val"] > MIN_FLOAT:
                large_in.setdefault(line["cik"], []).append(year)

    def describe(cik: int) -> dict | None:
        try:
            record = sec._get(sec.SUBMISSIONS_URL.format(cik=cik))
        except HTTPError as error:
            if error.code != 404:
                raise
            return None
        for t in record["tickers"]:  # in the universe under a name the search missed
            if storage.file_name(t) in by_file_name:
                ciks[by_file_name[storage.file_name(t)]] = cik
        listed = [
            t
            for t, x in zip(record["tickers"], record["exchanges"])
            if x in ("NYSE", "Nasdaq")
        ]
        return {
            "cik": cik,
            "name": record["name"],
            "ticker": listed[0] if listed else None,
            "sic": int(record["sic"] or 0),
        }

    known = set(ciks.values())
    unknown = [cik for cik in large_in if cik not in known]
    with ThreadPoolExecutor(6) as pool:
        records = [r for r in pool.map(describe, unknown) if r]
    storage.write_json(index, ciks)
    found = set(ciks.values())
    listed = [r for r in records if r["ticker"] and r["cik"] not in found]
    gone = {r["cik"] for r in records if not r["ticker"]}
    result = {
        "listed": listed,
        # Rough: the SEC has no size check on this field, and a few filers type it wrong.
        "large_companies_by_year": {
            str(y): {
                "all": sum(y in years for years in large_in.values()),
                "no_longer_listed": sum(y in large_in[cik] for cik in gone),
            }
            for y in YEARS
        },
    }
    storage.write_json(data / FILE, result)
    return result


def read(data: Path) -> dict:
    return storage.read_json(data / FILE, {"listed": [], "large_companies_by_year": {}})
