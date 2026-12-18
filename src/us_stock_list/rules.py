"""Applies rules 0 to 8 to the data saved on disk. Same data, same result.

Each rule returns True (passed), False (failed) or None (no data). Handling of "no data":
    rule 3 (balance sheet)       passes, with a note on the page
    rule 4 for profitable stocks goes to the "no PEG" list
    every other rule             fails

Funnel labels are page text, so they are in Portuguese.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

from . import fundamentals as fd
from . import indicators, storage

LISTS = ("main", "no_peg", "loss_making")

# (key, page label) for each rule 0 step, in funnel order.
UNIVERSE_STEPS = (
    ("exchange", "Bolsa NYSE ou Nasdaq"),
    ("market_cap", "Valor de mercado acima de US$ 2 bi"),
    ("price", "Preço acima de US$ 5"),
    ("dollar_volume", "Volume médio acima de US$ 20 mi (3 meses)"),
    ("listed_one_year", "Listada há 1 ano ou mais"),
    ("options", "Com opções listadas"),
    ("excluded_industry", "Sem bancos, seguradoras e SPACs"),
)

GROUP_RULES = {
    "profitable": ("R1", "R2", "R3", "R4", "R5", "R6", "R7"),
    "loss_making": ("R1", "R2", "R3", "R4", "R6", "R7"),
}


def _round(x, digits=4):
    return None if x is None else round(x, digits)


def _combine(parts: list) -> bool | None:
    """False if any part failed, None if any part has no data, True otherwise."""
    if False in parts:
        return False
    return None if None in parts else True


def evaluate_universe(
    stock: dict, prices: storage.Prices | None, fund: dict | None, cfg: dict
) -> tuple[list[tuple[str, bool]], dict]:
    """Rule 0. Returns [(step key, passed)] in funnel order and the metrics used."""
    u = cfg["universe"]
    info = (fund or {}).get("info", {})
    price = prices.closes[-1] if prices and prices.closes else None
    volume = (
        indicators.average_dollar_volume(
            prices.closes, prices.volumes, u["volume_sessions"]
        )
        if prices
        else None
    )
    market_cap = info.get("marketCap") or stock.get("market_cap")
    industry = info.get("industry") or ""
    m = {
        "price": price,
        "dollar_volume": _round(volume, 0),
        "market_cap": market_cap,
        "history_sessions": len(prices.closes) if prices else 0,
        "exchange": stock.get("exchange"),
        "industry": industry,
        "sector": info.get("sector"),
        "option_expirations": (fund or {}).get("option_expirations"),
    }
    checks = {
        "exchange": stock.get("exchange") in u["exchanges"],
        "market_cap": bool(market_cap and market_cap > u["min_market_cap"]),
        "price": bool(price and price > u["min_price"]),
        "dollar_volume": bool(volume and volume > u["min_dollar_volume"]),
        "listed_one_year": m["history_sessions"] >= u["min_listed_sessions"],
        "options": (not u["require_options"]) or bool(m["option_expirations"]),
        "excluded_industry": fund is not None
        and not any(industry.startswith(p) for p in u["excluded_industry_prefixes"]),
    }
    return [(key, checks[key]) for key, _ in UNIVERSE_STEPS], m


def is_cyclical(info: dict, cfg: dict) -> bool:
    c = cfg.get("cyclical") or {}
    if not c.get("enabled"):
        return False
    return info.get("sector") in c["sectors"] or info.get("industry") in c["industries"]


def _cycle(
    fund: dict, cfg: dict, operating_12m: float, approx: list[str]
) -> dict | None:
    """Mid-cycle figures for a cyclical stock, or None when there are too few fiscal years."""
    c = cfg["cyclical"]
    mid = fd.mid_cycle(fund)
    revenue_12m, _ = fd.trailing_12m(
        fund, "income", "Total Revenue", "Operating Revenue"
    )
    if mid.years < c["min_years"] or mid.operating_margin is None or not revenue_12m:
        approx.append(
            f"cíclica com menos de {c['min_years']} anos fiscais: regra normal"
        )
        return None
    end = fd.latest_date(fund, "income", "Total Revenue", "Operating Revenue")
    years = (date.fromisoformat(end) - date.fromisoformat(mid.first_date)).days / 365.25
    cagr = (
        None
        if not mid.first_revenue or mid.first_revenue <= 0 or years < 1
        else (revenue_12m / mid.first_revenue) ** (1 / years) - 1
    )
    approx.append(f"cíclica: lucro de meio de ciclo, média de {mid.years} anos fiscais")
    return {
        "years": mid.years,
        "operating_margin": mid.operating_margin,
        "current_margin": operating_12m / revenue_12m,
        "operating_income": mid.operating_margin * revenue_12m,
        "net_income": None if mid.net_margin is None else mid.net_margin * revenue_12m,
        "free_cash_flow": mid.free_cash_flow,
        "revenue_cagr": cagr,
    }


def evaluate_fundamentals(fund: dict, cfg: dict) -> dict:
    """Rules 1 to 5. Returns group, result per rule, metrics and approximations."""
    info = fund.get("info", {})
    approx: list[str] = []
    m: dict = {}
    operating = fd.year_over_year(fund, "income", "Operating Income")
    revenue = fd.year_over_year(fund, "income", "Total Revenue", "Operating Revenue")
    for label, comp in (("lucro operacional", operating), ("receita", revenue)):
        if comp.basis and comp.basis != "ttm":
            approx.append(f"{label} comparado por {_BASIS_LABEL[comp.basis]}")
    operating_12m, operating_basis = fd.trailing_12m(fund, "income", "Operating Income")
    if operating_basis == "annual":
        approx.append("lucro operacional de 12 meses pelo último ano fiscal")
    m["operating_income"] = operating_12m
    m["operating_income_growth"] = _round(operating.change)
    m["revenue_growth"] = _round(revenue.change)
    if operating_12m is None:
        return {
            "group": None,
            "rules": {"R1": None},
            "metrics": m,
            "approximations": approx,
        }

    cycle = _cycle(fund, cfg, operating_12m, approx) if is_cyclical(info, cfg) else None
    m["cyclical"] = is_cyclical(info, cfg)
    if cycle:
        m["mid_cycle_years"] = cycle["years"]
        m["mid_cycle_operating_margin"] = _round(cycle["operating_margin"])
        m["current_operating_margin"] = _round(cycle["current_margin"])
        m["mid_cycle_operating_income"] = cycle["operating_income"]
        m["revenue_cagr"] = _round(cycle["revenue_cagr"])
    # A cyclical stock goes to a group by its mid-cycle profit, not by the last 12 months.
    profit = cycle["operating_income"] if cycle else operating_12m
    group = "profitable" if profit > 0 else "loss_making"
    c = cfg[group]
    r: dict = {}
    fcf, fcf_basis = fd.trailing_12m(fund, "cashflow", "Free Cash Flow")
    if fcf_basis == "annual":
        approx.append("fluxo de caixa livre de 12 meses pelo último ano fiscal")
    m["free_cash_flow"] = fcf
    cash = fd.latest(
        fund,
        "balance",
        "Cash Cash Equivalents And Short Term Investments",
        "Cash And Cash Equivalents",
    )
    debt = fd.latest(fund, "balance", "Total Debt") or 0.0

    # Rule 1: profit
    if group == "profitable":
        if cycle:
            # Positive average free cash flow and margin not far above its average (not at a peak).
            peak_ok = cycle["current_margin"] <= (
                cfg["cyclical"]["max_peak_ratio"] * cycle["operating_margin"]
            )
            r["R1"] = (
                None
                if cycle["free_cash_flow"] is None
                else cycle["free_cash_flow"] > 0 and peak_ok
            )
        elif fcf is None or operating.previous is None:
            r["R1"] = None
        else:
            r["R1"] = fcf > 0 and operating.current > operating.previous
    else:
        shrinking, compared = fd.shrinking_loss_quarters(
            fund, c["shrinking_loss_quarters"]
        )
        if compared and compared < c["shrinking_loss_quarters"]:
            approx.append(f"prejuízo encolhendo checado em {compared} trimestre(s)")
        burn = -fcf if fcf is not None and fcf < 0 else 0.0
        m["cash_years"] = None if not burn or cash is None else _round(cash / burn, 2)
        cash_ok = (
            None
            if fcf is None or cash is None
            else (burn == 0 or cash >= c["min_cash_years"] * burn)
        )
        revenue_up = None if revenue.change is None else revenue.change > 0
        r["R1"] = _combine([shrinking, cash_ok, revenue_up])

    # Rule 2: revenue
    if cycle and group == "profitable":
        # Growth through the cycle: yearly revenue growth since the first fiscal year on file.
        r["R2"] = (
            None
            if cycle["revenue_cagr"] is None
            else cycle["revenue_cagr"] >= cfg["cyclical"]["min_revenue_cagr"]
        )
    else:
        r["R2"] = (
            None
            if revenue.change is None
            else revenue.change >= c["min_revenue_growth"]
        )

    # Rule 3: balance sheet (debt for profitable stocks only; dilution for both)
    shares = fd.shares_outstanding(fund)
    m["dilution"] = _round(shares.change)
    dilution_ok = None if shares.change is None else shares.change <= c["max_dilution"]
    if group == "profitable":
        ebitda = fd.ttm(fund, "income", "EBITDA", "Normalized EBITDA")
        net_debt = None if cash is None else debt - cash
        m["net_debt_ebitda"] = (
            None
            if net_debt is None or not ebitda or ebitda <= 0
            else _round(net_debt / ebitda, 2)
        )
        if net_debt is None:
            debt_ok = None
        elif net_debt <= 0:
            debt_ok = True
        else:
            debt_ok = (
                None
                if ebitda is None
                else (ebitda > 0 and net_debt <= c["max_net_debt_ebitda"] * ebitda)
            )
        r["R3"] = _combine([debt_ok, dilution_ok])
    else:
        r["R3"] = _combine([dilution_ok])

    # Rule 4: valuation
    if group == "profitable" and cycle:
        # P/E on mid-cycle net income and growth through the cycle (not analysts' next year).
        market_cap = info.get("marketCap")
        net = cycle["net_income"]
        forward_pe = None if not market_cap or not net or net <= 0 else market_cap / net
        growth = cycle["revenue_cagr"]
        if forward_pe is None or growth is None:
            r["R4"] = None
        elif growth <= 0:
            r["R4"] = False
        elif growth > c["max_expected_growth"]:
            r["R4"] = None
        else:
            m["peg"] = _round(forward_pe / (growth * 100), 2)
            r["R4"] = m["peg"] <= c["max_peg"]
        m["mid_cycle_pe"] = _round(forward_pe, 2) if forward_pe else None
    elif group == "profitable":
        forward_pe = info.get("forwardPE")
        growth = (fund.get("growth_estimates") or {}).get("+1y")
        if forward_pe is None or growth is None:
            r["R4"] = None
        elif growth <= 0 or forward_pe <= 0:
            r["R4"] = False
        elif growth > c["max_expected_growth"]:
            # Growth of several times (depressed base) gives a meaningless PEG: treat as no PEG.
            r["R4"] = None
            approx.append("crescimento esperado acima de 100%, PEG não usado")
        else:
            m["peg"] = _round(forward_pe / (growth * 100), 2)
            r["R4"] = m["peg"] <= c["max_peg"]
        m["forward_pe"] = _round(forward_pe, 2) if forward_pe else None
        m["expected_earnings_growth"] = _round(growth)
    else:
        revenue_12m, _ = fd.trailing_12m(
            fund, "income", "Total Revenue", "Operating Revenue"
        )
        market_cap = info.get("marketCap")
        ev = None if market_cap is None or cash is None else market_cap + debt - cash
        m["ev_revenue"] = (
            None if ev is None or not revenue_12m else _round(ev / revenue_12m, 2)
        )
        r["R4"] = (
            None if m["ev_revenue"] is None else m["ev_revenue"] <= c["max_ev_revenue"]
        )

    # Rule 5: ROIC (profitable stocks only)
    if group == "profitable":
        capital = fd.latest(fund, "balance", "Invested Capital")
        tax_rate = fd.latest(fund, "income", "Tax Rate For Calcs")
        if tax_rate is None or not 0 <= tax_rate <= 0.5:
            tax_rate = c["default_tax_rate"]
        roic = (
            None if not capital or capital <= 0 else profit * (1 - tax_rate) / capital
        )
        m["roic"] = _round(roic)
        r["R5"] = None if roic is None else roic > c["min_roic"]
    return {"group": group, "rules": r, "metrics": m, "approximations": approx}


_BASIS_LABEL = {"quarter": "trimestre", "annual": "ano fiscal"}


def evaluate_technical(
    prices: storage.Prices | None, benchmark: storage.Prices, cfg: dict
) -> dict:
    """Rules 6, 7 and 8."""
    t = cfg["technical"]
    if not prices:
        return {"rules": {"R6": None, "R7": None}, "metrics": {}, "at_entry": False}
    c = prices.closes
    long_sma = indicators.simple_moving_average(c, t["long_sma"])
    long_sma_before = indicators.simple_moving_average(
        c, t["long_sma"], offset=t["long_sma_rising_sessions"]
    )
    short_sma = indicators.simple_moving_average(c, t["short_sma"])
    rsi = indicators.wilder_rsi(c, t["rsi_period"])
    ret = indicators.price_return(c, t["return_sessions"])
    ret_benchmark = indicators.price_return(benchmark.closes, t["return_sessions"])
    distance = None if not short_sma else c[-1] / short_sma - 1
    r6 = (
        None
        if long_sma is None or long_sma_before is None
        else (c[-1] > long_sma and long_sma > long_sma_before)
    )
    r7 = None if ret is None or ret_benchmark is None else ret > ret_benchmark
    at_entry = (
        distance is not None
        and rsi is not None
        and distance <= t["max_short_sma_distance"]
        and rsi < t["max_rsi"]
    )
    return {
        "rules": {"R6": r6, "R7": r7},
        "at_entry": at_entry,
        "metrics": {
            "price_date": prices.last_date,
            "price": c[-1],
            "sma200": _round(long_sma, 2),
            "sma200_20_sessions_ago": _round(long_sma_before, 2),
            "sma50": _round(short_sma, 2),
            "distance_sma50": _round(distance),
            "rsi14": _round(rsi, 1),
            "return_6m": _round(ret),
            "return_6m_benchmark": _round(ret_benchmark),
        },
    }


def _passed(value: bool | None, rule: str) -> bool:
    if value is None:
        return rule == "R3"
    return bool(value)


def run(data_folder: Path, cfg: dict) -> dict:
    """Run every rule and return the full result (writes nothing)."""
    universe = storage.read_universe(data_folder)
    benchmark = storage.read_prices(data_folder, cfg["benchmark"])
    if not benchmark:
        raise FileNotFoundError(f"no prices for benchmark {cfg['benchmark']}")
    stocks, price_dates = [], set()
    universe_counts: dict[str, int] = {}

    for stock in sorted(universe["stocks"], key=lambda s: s["ticker"]):
        ticker = stock["ticker"]
        prices = storage.read_prices(data_folder, ticker)
        fund = storage.read_fundamentals(data_folder, ticker)
        steps, m0 = evaluate_universe(stock, prices, fund, cfg)
        rec = {
            "ticker": ticker,
            "name": stock.get("name"),
            "metrics": dict(m0),
            "rules": {},
            "group": None,
            "list": None,
            "at_entry": False,
            "approximations": [],
            "failed_at": None,
        }
        stocks.append(rec)
        for key, ok in steps:
            if not ok:
                rec["failed_at"] = f"R0:{key}"
                break
            universe_counts[key] = universe_counts.get(key, 0) + 1
        if rec["failed_at"]:
            continue
        rec["rules"]["R0"] = True
        price_dates.add(prices.last_date)
        fr = evaluate_fundamentals(fund, cfg)
        rec["group"] = fr["group"]
        rec["metrics"].update(fr["metrics"])
        rec["rules"].update(fr["rules"])
        rec["approximations"] = fr["approximations"]
        tr = evaluate_technical(prices, benchmark, cfg)
        rec["metrics"].update(tr["metrics"])
        rec["rules"].update(tr["rules"])
        rec["at_entry"] = tr["at_entry"]
        if rec["group"] is None:
            rec["failed_at"] = "R1:no_operating_income"
            continue
        no_peg = False
        for rule in GROUP_RULES[rec["group"]]:
            value = rec["rules"].get(rule)
            if rule == "R4" and value is None and rec["group"] == "profitable":
                no_peg = True
                continue
            if not _passed(value, rule):
                rec["failed_at"] = rule + (":no_data" if value is None else "")
                break
        if not rec["failed_at"]:
            if rec["group"] == "loss_making":
                rec["list"] = "loss_making"
            else:
                rec["list"] = "no_peg" if no_peg else "main"
            if rec["rules"].get("R3") is None:
                rec["approximations"].append("regra 3 sem dado")

    lists = {
        name: sorted(
            (s for s in stocks if s["list"] == name),
            key=lambda s: (-(s["metrics"].get("return_6m") or -9), s["ticker"]),
        )
        for name in LISTS
    }
    main = lists["main"]
    return {
        "price_date": max(price_dates) if price_dates else None,
        "other_price_dates": sorted(price_dates)[:-1],
        "rules_version": cfg["rules_version"],
        "source": universe.get("source"),
        "return_6m_benchmark": main[0]["metrics"]["return_6m_benchmark"]
        if main
        else None,
        "funnel": _funnel(universe, stocks, universe_counts),
        "lists": {name: [_summary(s) for s in items] for name, items in lists.items()},
        "stocks": stocks,
    }


def _funnel(universe: dict, stocks: list[dict], universe_counts: dict) -> dict:
    """Stocks left after each step, in rule order. Labels are page text."""
    funnel = {
        "universe": [
            {"step": "Ações vindas do screener", "remaining": len(universe["stocks"])}
        ]
        + [
            {"step": label, "remaining": universe_counts.get(key, 0)}
            for key, label in UNIVERSE_STEPS
        ]
    }
    for group, group_rules in GROUP_RULES.items():
        in_group = [s for s in stocks if s["group"] == group]
        rows = [{"step": "Entram no grupo", "remaining": len(in_group)}]
        alive = in_group
        for rule in group_rules:
            alive = [s for s in alive if not (s["failed_at"] or "").startswith(rule)]
            label = (
                "R4 (com PEG ou sem dado)"
                if group == "profitable" and rule == "R4"
                else rule
            )
            rows.append({"step": label, "remaining": len(alive)})
        rows.append(
            {
                "step": "No ponto de entrada (R8)",
                "remaining": sum(1 for s in alive if s["at_entry"]),
            }
        )
        funnel[group] = rows
    return funnel


def _summary(s: dict) -> dict:
    m = s["metrics"]
    keys = (
        "price",
        "return_6m",
        "return_6m_benchmark",
        "distance_sma50",
        "rsi14",
        "sma200",
        "peg",
        "roic",
        "net_debt_ebitda",
        "dilution",
        "revenue_growth",
        "ev_revenue",
        "cash_years",
    )
    return {
        "ticker": s["ticker"],
        "name": s["name"],
        "sector": m.get("sector"),
        "industry": m.get("industry"),
        "at_entry": s["at_entry"],
        "approximations": s["approximations"],
        **{k: m.get(k) for k in keys},
    }


def changes(previous: dict | None, current: dict) -> dict:
    """What changed in the main list since the previous run."""
    if not previous:
        return {"first_run": True}
    before = {s["ticker"]: s for s in previous.get("lists", {}).get("main", [])}
    now = {s["ticker"]: s for s in current["lists"]["main"]}
    both = set(now) & set(before)
    return {
        "first_run": False,
        "previous_date": previous.get("price_date"),
        "entered": sorted(set(now) - set(before)),
        "left": sorted(set(before) - set(now)),
        "reached_entry": sorted(
            t for t in both if now[t]["at_entry"] and not before[t]["at_entry"]
        ),
        "lost_entry": sorted(
            t for t in both if before[t]["at_entry"] and not now[t]["at_entry"]
        ),
    }


def has_changes(c: dict) -> bool:
    return bool(c.get("first_run")) or any(
        c.get(k) for k in ("entered", "left", "reached_entry", "lost_entry")
    )
