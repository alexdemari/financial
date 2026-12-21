"""Builds the HTML page (one file, no external dependencies besides web fonts) from a result.

The page is read by a Portuguese speaker, so every visible string here is in Portuguese.
"""

from __future__ import annotations

import json
import re
from datetime import date
from html import escape
from typing import Callable

TITLE = "Lista diária de ações americanas"

CSS = """
:root{color-scheme:light dark;--bg:light-dark(#dff1f7,#06222e);--ink:light-dark(#06222e,#dff1f7);
--soft:light-dark(#ffffff,#0c3242);--line:light-dark(#b9dbe6,#1d4a5c);--acc:#ff2e7e;--mut:light-dark(#3d5d69,#9cc3d1)}
:root[data-theme=light]{color-scheme:light}:root[data-theme=dark]{color-scheme:dark}
*{box-sizing:border-box;min-width:0}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.55 Inter,system-ui,sans-serif;overflow-x:clip}
main{max-width:1240px;margin:0 auto;padding:28px 18px 60px}
h1{font:600 clamp(30px,5vw,48px)/1.05 "Space Grotesk",Inter,system-ui,sans-serif;margin:0 0 10px}
h2{font:600 24px/1.2 "Space Grotesk",Inter,system-ui,sans-serif;margin:40px 0 10px}
p{max-width:70ch}.mut{color:var(--mut);font-size:14px}
.fig{display:flex;flex-wrap:wrap;gap:12px 36px;margin:22px 0}
.fig div{font-size:14px;color:var(--mut)}.fig b{display:block;font:600 34px/1.1 "Space Grotesk",Inter,sans-serif;color:var(--ink)}
.scroll{overflow-x:auto}
table{border-collapse:collapse;width:100%;background:var(--soft);font-size:15px}
th,td{padding:8px 10px;border-bottom:1px solid var(--line);text-align:right;white-space:nowrap}
th{font-weight:600;font-size:13px;color:var(--mut)}th:nth-child(-n+3),td:nth-child(-n+3){text-align:left}
td.tk{font-weight:700}.yes{color:var(--acc);font-weight:700}
.bar{display:grid;grid-template-columns:minmax(0,22em) minmax(0,1fr) 4em;gap:10px;align-items:center;margin:4px 0;font-size:14px}
.bar i{display:block;height:14px;background:var(--ink);border-radius:2px}.bar span:last-child{text-align:right}
ul{padding-left:20px}a{color:inherit}
@media(max-width:600px){.bar{grid-template-columns:minmax(0,1fr) 3.5em}.bar i{grid-column:1/-1;order:3}}
"""

STATE_RE = re.compile(r'<script[^>]*\bid="state"[^>]*>(.*?)</script>', re.S)


def _pct(x: float | None, signed: bool = True) -> str:
    if x is None:
        return "–"
    s = f"{x * 100:+.1f}%" if signed else f"{x * 100:.1f}%"
    return s.replace(".", ",")


def _num(x: float | None, digits: int = 2) -> str:
    if x is None:
        return "–"
    return f"{x:,.{digits}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _br_date(iso: str | None) -> str:
    return date.fromisoformat(iso).strftime("%d/%m/%Y") if iso else "–"


ExtraColumn = tuple[str, Callable[[dict], str]]


def _option_volume(s: dict) -> str:
    volume = s.get("option_volume")
    if volume is None:
        return "–"
    title = f"calls {_num(s.get('option_call_volume'), 0)}, puts {_num(s.get('option_put_volume'), 0)}"
    mark = "*" if s.get("option_volume_partial") else ""
    return f'<span title="{escape(title)}">{_num(volume, 0)}{mark}</span>'


OPTION_COLUMNS: list[ExtraColumn] = [
    ("Volume de opções", _option_volume),
    ("Contratos em aberto", lambda s: _num(s.get("option_open_interest"), 0)),
]


def _table(items: list[dict], extra: ExtraColumn | None = None) -> str:
    if not items:
        return '<p class="mut">Nenhuma ação nesta lista hoje.</p>'
    headers = [
        "#",
        "Ação",
        "Setor",
        "Preço (US$)",
        "6 meses",
        "Distância da MM50",
        "RSI14",
        "Ponto de entrada",
    ]
    columns = ([extra] if extra else []) + OPTION_COLUMNS
    headers += [c[0] for c in columns]
    rows = []
    for i, s in enumerate(items, 1):
        cells = [
            str(i),
            f'<span title="{escape(s.get("name") or "")}">{escape(s["ticker"])}</span>',
            escape(s.get("industry") or s.get("sector") or "–"),
            _num(s.get("price")),
            _pct(s.get("return_6m")),
            _pct(s.get("distance_sma50")),
            _num(s.get("rsi14"), 1),
            '<span class="yes">Sim</span>' if s["at_entry"] else "Não",
        ]
        cells += [c[1](s) for c in columns]
        tds = "".join(
            f'<td class="tk">{c}</td>' if j == 1 else f"<td>{c}</td>"
            for j, c in enumerate(cells)
        )
        rows.append(f"<tr>{tds}</tr>")
    ths = "".join(f"<th>{escape(h)}</th>" for h in headers)
    return (
        f'<div class="scroll"><table><thead><tr>{ths}</tr></thead>'
        f"<tbody>{''.join(rows)}</tbody></table></div>"
    )


def _funnel(rows: list[dict]) -> str:
    top = max((r["remaining"] for r in rows), default=1) or 1
    return "".join(
        f'<div class="bar"><span>{escape(r["step"])}</span>'
        f'<i style="width:{max(r["remaining"] / top * 100, 0.5):.1f}%"></i>'
        f"<span>{r['remaining']}</span></div>"
        for r in rows
    )


def _changes(c: dict) -> str:
    if c.get("first_run"):
        return "<p>Primeira execução dos scripts: ainda não há dia anterior para comparar.</p>"
    parts = []
    for key, label in (
        ("entered", "Entraram na lista"),
        ("left", "Saíram da lista"),
        ("reached_entry", "Chegaram ao ponto de entrada"),
        ("lost_entry", "Saíram do ponto de entrada"),
    ):
        if c.get(key):
            parts.append(f"<li>{label}: {escape(', '.join(c[key]))}</li>")
    if not parts:
        return f"<p>Nada mudou desde {_br_date(c.get('previous_date'))}.</p>"
    return (
        f'<p class="mut">Comparado com {_br_date(c.get("previous_date"))}.</p>'
        f"<ul>{''.join(parts)}</ul>"
    )


def embedded_state(state: dict) -> str:
    """State as JSON inside the page, so a run without persistent disk can find it."""
    text = json.dumps(state, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return (
        '<script type="application/json" id="state">'
        + text.replace("</", "<\\/")
        + "</script>"
    )


def read_state_from_page(html: str) -> dict | None:
    m = STATE_RE.search(html)
    return json.loads(m.group(1)) if m else None


def render(result: dict, changes: dict, cfg: dict, state: dict | None = None) -> str:
    lists = result["lists"]
    main = lists["main"]
    at_entry = sum(1 for s in main if s["at_entry"])
    price_date = _br_date(result["price_date"])
    heading = (
        f"{len(main)} ações passam em todas as regras, {at_entry} no ponto de entrada"
    )
    approx = sorted({x for s in main for x in s["approximations"]})
    dates_note = ""
    if result.get("other_price_dates"):
        dates_note = (
            '<p class="mut">Algumas ações tinham preço só até '
            f"{escape(', '.join(_br_date(d) for d in result['other_price_dates']))}.</p>"
        )
    max_days = cfg.get("options", {}).get("max_days")
    listed = [s for items in lists.values() for s in items]
    options_note = ""
    if any(s.get("option_volume_partial") for s in listed):
        options_note = (
            '<p class="mut">* Volume de opções parcial: o mercado já tinha voltado a '
            "negociar quando os dados de opções foram baixados.</p>"
        )
    options_item = (
        f"<li>Opções (só informação, não é regra): soma de calls e puts dos vencimentos até "
        f"{max_days} dias depois do fechamento. Volume de opções = contratos negociados no pregão "
        f"de {price_date}; contratos em aberto = posições abertas informadas pelo Yahoo. "
        "Passe o mouse no volume para ver calls e puts.</li>"
    )
    approx_item = (
        f"<li>Aproximações nesta lista: {escape('; '.join(approx))}.</li>"
        if approx
        else ""
    )
    glossary = cfg.get("glossary_link")
    glossary_sentence = (
        f' O significado de cada termo está no <a href="{escape(glossary)}">glossário</a>.'
        if glossary
        else ""
    )
    glossary_item = (
        f' <a href="{escape(glossary)}">Glossário dos termos</a>.' if glossary else ""
    )
    body = f"""
<h1>{escape(heading)}</h1>
<p>Fechamento de {price_date}. Ações americanas que dão lucro, em ordem de retorno em 6 meses.
No mesmo período o S&amp;P 500 (SPY) fez {_pct(result.get("return_6m_benchmark"))}.{glossary_sentence}</p>
<div class="fig"><div><b>{len(main)}</b>na lista principal</div><div><b>{at_entry}</b>no ponto de entrada</div>
<div><b>{len(lists["no_peg"])}</b>lucrativas sem PEG</div><div><b>{len(lists["loss_making"])}</b>no prejuízo</div></div>
{dates_note}{options_note}
{_table(main, ("PEG", lambda s: _num(s.get("peg"))))}
<h2>O que mudou</h2>
{_changes(changes)}
<h2>Lucrativas sem PEG</h2>
<p>Passam em todas as regras, mas o Yahoo não tem a previsão de crescimento do lucro, então a regra 4 não foi testada.</p>
{_table(lists["no_peg"])}
<h2>No prejuízo</h2>
<p>Empresas que ainda dão prejuízo e passam nas regras próprias desse grupo (prejuízo encolhendo, caixa para 2 anos, receita +20%, valor da empresa até 10 vezes a receita).</p>
{_table(lists["loss_making"], ("EV/receita", lambda s: _num(s.get("ev_revenue"))))}
<h2>Funil</h2>
<p class="mut">Regra 0 (universo)</p>{_funnel(result["funnel"]["universe"])}
<p class="mut">Lucrativas</p>{_funnel(result["funnel"]["profitable"])}
<p class="mut">No prejuízo</p>{_funnel(result["funnel"]["loss_making"])}
<h2>Como foi calculado</h2>
<ul>
<li>Dados: {escape(result.get("source") or "–")}. Médias simples de 200 e 50 pregões, RSI de 14 pregões (Wilder), retorno de 126 pregões contra o SPY.</li>
<li>Comparações de lucro e receita usam a soma dos últimos 4 trimestres contra os 4 anteriores; quando o Yahoo não tem trimestres suficientes, o último trimestre contra o mesmo do ano anterior (ou o ano fiscal, para quem divulga por semestre).</li>
<li>PEG = P/L projetado dividido pelo crescimento de lucro esperado para o próximo ano. ROIC = lucro operacional após imposto dividido pelo capital investido.</li>
{options_item}
{approx_item}
<li>Bancos e seguradoras ficam fora. <a href="{escape(cfg["rules_link"])}">Regras completas</a>.{glossary_item}</li>
</ul>
<p class="mut">Gerado pelo pacote us_stock_list, regras versão {escape(result["rules_version"])}.</p>
"""
    search_meta = (
        "Página diária com a lista de ações americanas que passam em regras de lucro, receita, balanço, "
        "preço, tendência e força relativa. Mostra tabelas por grupo, o que mudou desde o dia anterior "
        "e o funil de filtros. Parecido com um relatório de screener de ações."
    )
    state_html = embedded_state(state) if state is not None else ""
    return f"""<!DOCTYPE html>
<html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{TITLE}</title>
<meta name="claude:search" content="{escape(search_meta)}">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;600;700&family=Space+Grotesk:wght@500;600&display=swap" rel="stylesheet">
<style>{CSS}</style></head><body><main>{body}</main>{state_html}</body></html>
"""
