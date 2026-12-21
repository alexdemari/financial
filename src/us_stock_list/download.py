"""Download of the raw data from Yahoo Finance (yfinance) into the data folder.

This is the only part that touches the network. Everything the rules use is saved to
disk, so running the rules again on the same folder always gives the same result.

Steps:
  1. universe.json: Yahoo screener (US, NYSE/Nasdaq, market cap > US$2bn, price > US$5)
  2. prices/: 2 years of daily sessions (adjusted for splits only, as on charts), in batches
  3. fundamentals/: only for stocks that pass the cheap rule 0 filters; files younger than
     `--max-fundamentals-age` days (default 7) are reused, so a run can be resumed.
  4. options/: only for the stocks in the lists, after the rules (see options.py).
"""

from __future__ import annotations

import logging
import math
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta
from pathlib import Path

from . import indicators, storage
from . import options as opt

log = logging.getLogger(__name__)

STATEMENTS = {
    "income_quarterly": "quarterly_income_stmt",
    "income_annual": "income_stmt",
    "cashflow_quarterly": "quarterly_cashflow",
    "cashflow_annual": "cashflow",
    "balance_quarterly": "quarterly_balance_sheet",
    "balance_annual": "balance_sheet",
}

SOURCE = "Yahoo Finance (yfinance)"


def _yf():
    try:
        import yfinance as yf
    except ImportError as e:  # pragma: no cover
        raise SystemExit("Install yfinance: python3 -m pip install yfinance") from e
    return yf


def _retry(func, *args, attempts=4, wait=5, **kwargs):
    for i in range(attempts):
        try:
            return func(*args, **kwargs)
        except Exception as e:  # yfinance raises many exception types
            if i == attempts - 1:
                raise
            log.warning("failed (%s), retrying in %ss", e, wait * (i + 1))
            time.sleep(wait * (i + 1))


def download_universe(folder: Path, cfg: dict) -> dict:
    yf = _yf()
    Q = yf.EquityQuery
    u = cfg["universe"]
    query = Q(
        "and",
        [
            Q("eq", ["region", "us"]),
            Q("is-in", ["exchange", *u["exchanges"]]),
            Q("gt", ["intradaymarketcap", u["min_market_cap"]]),
            Q("gt", ["intradayprice", u["min_price"]]),
        ],
    )
    stocks, offset, total = {}, 0, None
    while True:
        response = _retry(
            yf.screen, query, offset=offset, size=250, sortField="ticker", sortAsc=True
        )
        quotes = response.get("quotes", [])
        total = response.get("total", total)
        for q in quotes:
            if q.get("quoteType") != "EQUITY":
                continue
            stocks[q["symbol"]] = {
                "ticker": q["symbol"],
                "name": q.get("longName") or q.get("shortName"),
                "exchange": q.get("exchange"),
                "market_cap": q.get("marketCap"),
            }
        offset += len(quotes)
        if not quotes or (total is not None and offset >= total):
            break
        time.sleep(1)
    out = {
        "date": date.today().isoformat(),
        "source": SOURCE,
        "screener_total": total,
        "stocks": [stocks[k] for k in sorted(stocks)],
    }
    storage.write_json(folder / "universe.json", out)
    log.info("universe: %d stocks", len(out["stocks"]))
    return out


def download_prices(
    folder: Path, tickers: list[str], period: str = "2y", batch: int = 100
) -> None:
    yf = _yf()
    for i in range(0, len(tickers), batch):
        group = tickers[i : i + batch]
        df = _retry(
            yf.download,
            group,
            period=period,
            interval="1d",
            auto_adjust=False,
            group_by="ticker",
            threads=True,
            progress=False,
        )
        for ticker in group:
            try:
                sub = df[ticker] if len(group) > 1 else df
            except KeyError:
                log.warning("%s: no prices", ticker)
                continue
            sub = sub.dropna(subset=["Close"])
            rows = [
                (
                    idx.date().isoformat(),
                    _round(bar.Open),
                    _round(bar.High),
                    _round(bar.Low),
                    _round(bar.Close),
                    int(bar.Volume or 0),
                )
                for idx, bar in sub.iterrows()
            ]
            if rows:
                storage.write_prices_csv(folder, ticker, rows)
        log.info("prices: %d/%d", min(i + batch, len(tickers)), len(tickers))
        time.sleep(1)


def _round(x):
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return None
    return round(float(x), 4)


def _frame_to_dict(df) -> dict:
    if df is None or getattr(df, "empty", True):
        return {}
    out: dict = {}
    for line_item, values in df.iterrows():
        d = {}
        for col, v in values.items():
            if v is None or (isinstance(v, float) and math.isnan(v)):
                continue
            key = col.date().isoformat() if hasattr(col, "date") else str(col)[:10]
            d[key] = float(v)
        if d:
            out[str(line_item)] = d
    return out


def _clean_info(info: dict) -> dict:
    return {
        k: v
        for k, v in (info or {}).items()
        if isinstance(v, (str, int, float, bool)) or v is None
    }


def download_ticker_fundamentals(ticker: str) -> dict:
    yf = _yf()
    t = yf.Ticker(ticker)
    f: dict = {
        "ticker": ticker,
        "downloaded_at": date.today().isoformat(),
        "source": SOURCE,
    }
    f["info"] = _clean_info(_retry(lambda: t.info))
    for key, attribute in STATEMENTS.items():
        f[key] = _frame_to_dict(_retry(lambda: getattr(t, attribute)))
    try:
        expirations = _retry(lambda: t.options) or ()
        if not expirations:  # Yahoo sometimes returns nothing while rate limiting
            time.sleep(3)
            expirations = _retry(lambda: t.options) or ()
        f["option_expirations"] = len(expirations)
    except Exception:
        f["option_expirations"] = None
    try:
        ge = t.growth_estimates
        f["growth_estimates"] = (
            {}
            if ge is None or ge.empty
            else {str(k): float(v) for k, v in ge["stockTrend"].items() if v == v}
        )
    except Exception:
        f["growth_estimates"] = {}
    return f


def needs_fundamentals(stock: dict, prices: storage.Prices | None, cfg: dict) -> bool:
    """Cheap rule 0 filters, so we don't download fundamentals for stocks already out."""
    u = cfg["universe"]
    if not prices or len(prices.closes) < u["min_listed_sessions"]:
        return False
    volume = indicators.average_dollar_volume(
        prices.closes, prices.volumes, u["volume_sessions"]
    )
    market_cap = stock.get("market_cap")
    return (
        stock.get("exchange") in u["exchanges"]
        and prices.closes[-1] > u["min_price"]
        and (market_cap is None or market_cap > u["min_market_cap"])
        and bool(volume and volume > u["min_dollar_volume"])
    )


def fundamentals_complete(f: dict) -> bool:
    """A download cut short by rate limiting leaves empty parts: download it again."""
    return (
        bool(f.get("info"))
        and f.get("option_expirations") is not None
        and bool(f.get("income_quarterly") or f.get("income_annual"))
        and bool(f.get("balance_quarterly") or f.get("balance_annual"))
    )


def download_all(
    folder: Path,
    cfg: dict,
    max_fundamentals_age: int = 7,
    pause: float = 0.5,
    limit: int | None = None,
    workers: int = 6,
) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    universe = download_universe(folder, cfg)
    tickers = [s["ticker"] for s in universe["stocks"]]
    download_prices(folder, sorted(set(tickers + [cfg["benchmark"]])))
    oldest_allowed = (
        (datetime.now() - timedelta(days=max_fundamentals_age)).date().isoformat()
    )
    targets = [
        s
        for s in universe["stocks"]
        if needs_fundamentals(s, storage.read_prices(folder, s["ticker"]), cfg)
    ]
    log.info("fundamentals: %d stocks pass the cheap rule 0 filters", len(targets))
    pending = []
    for s in targets:
        current = storage.read_fundamentals(folder, s["ticker"])
        if not (
            current
            and current.get("downloaded_at", "") >= oldest_allowed
            and fundamentals_complete(current)
        ):
            pending.append(s["ticker"])
    if limit:
        pending = pending[:limit]
    log.info("fundamentals to download in this run: %d", len(pending))

    def fetch_one(ticker: str) -> None:
        storage.write_json(
            folder / "fundamentals" / f"{storage.file_name(ticker)}.json",
            download_ticker_fundamentals(ticker),
        )
        time.sleep(pause)

    done = failed = 0
    with ThreadPoolExecutor(max_workers=max(1, workers)) as executor:
        futures = {executor.submit(fetch_one, tk): tk for tk in pending}
        for future in as_completed(futures):
            try:
                future.result()
                done += 1
            except Exception as e:
                failed += 1
                log.warning("%s: fundamentals not downloaded (%s)", futures[future], e)
            if (done + failed) % 50 == 0:
                log.info("fundamentals: %d/%d", done + failed, len(pending))
    log.info("fundamentals downloaded in this run: %d (failed: %d)", done, failed)


def download_ticker_options(
    ticker: str, session_date: str, max_days: int, pause: float = 0.3
) -> dict:
    """Volume and open interest of the expirations up to max_days after the session."""
    from zoneinfo import ZoneInfo

    yf = _yf()
    new_york = ZoneInfo("America/New_York")
    t = yf.Ticker(ticker)
    expirations = list(_retry(lambda: t.options) or ())
    if not expirations:  # Yahoo sometimes returns nothing while rate limiting
        time.sleep(3)
        expirations = list(_retry(lambda: t.options) or ())
    counted = []
    for expiration in opt.expirations_to_count(expirations, session_date, max_days):
        chain = _retry(t.option_chain, expiration)
        counted.append(
            {
                "expiration": expiration,
                "calls": opt.summarize_side(
                    opt.contract_rows(chain.calls, new_york), session_date
                ),
                "puts": opt.summarize_side(
                    opt.contract_rows(chain.puts, new_york), session_date
                ),
            }
        )
        time.sleep(pause)
    return {
        "ticker": ticker,
        "session_date": session_date,
        "downloaded_at": datetime.now(new_york).isoformat(timespec="minutes"),
        "max_days": max_days,
        "source": SOURCE,
        "expirations": counted,
    }


def download_options(
    folder: Path, tickers: list[str], session_date: str, cfg: dict, workers: int = 4
) -> None:
    """Option figures for the stocks in the lists; complete files of the session are reused."""
    max_days = cfg["options"]["max_days"]
    pending = []
    for ticker in tickers:
        current = opt.read(folder, ticker, session_date)
        if not (current and not opt.totals(current)["option_volume_partial"]):
            pending.append(ticker)
    log.info("options: %d of %d stocks to download", len(pending), len(tickers))

    def fetch_one(ticker: str) -> None:
        storage.write_json(
            opt.path(folder, ticker),
            download_ticker_options(ticker, session_date, max_days),
        )

    failed = 0
    with ThreadPoolExecutor(max_workers=max(1, workers)) as executor:
        futures = {executor.submit(fetch_one, tk): tk for tk in pending}
        for future in as_completed(futures):
            try:
                future.result()
            except Exception as e:
                failed += 1
                log.warning("%s: options not downloaded (%s)", futures[future], e)
    log.info("options downloaded: %d (failed: %d)", len(pending) - failed, failed)
