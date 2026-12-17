"""Gera a página HTML (um arquivo único, sem dependências externas) a partir do resultado."""

from __future__ import annotations

from datetime import date
from html import escape
import json
import re

TITULO = "Lista diária de ações americanas"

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
td.tk{font-weight:700}.sim{color:var(--acc);font-weight:700}
.bar{display:grid;grid-template-columns:minmax(0,22em) minmax(0,1fr) 4em;gap:10px;align-items:center;margin:4px 0;font-size:14px}
.bar i{display:block;height:14px;background:var(--ink);border-radius:2px}.bar span:last-child{text-align:right}
ul{padding-left:20px}a{color:inherit}
@media(max-width:600px){.bar{grid-template-columns:minmax(0,1fr) 3.5em}.bar i{grid-column:1/-1;order:3}}
"""


def _pct(x, sinal=True):
    if x is None:
        return "–"
    s = f"{x * 100:+.1f}%" if sinal else f"{x * 100:.1f}%"
    return s.replace(".", ",")


def _num(x, casas=2):
    return (
        "–"
        if x is None
        else f"{x:,.{casas}f}".replace(",", "X").replace(".", ",").replace("X", ".")
    )


def _data_br(iso):
    return date.fromisoformat(iso).strftime("%d/%m/%Y") if iso else "–"


def _tabela(itens: list[dict], extra: tuple[str, str, callable] | None = None) -> str:
    if not itens:
        return '<p class="mut">Nenhuma ação nesta lista hoje.</p>'
    cab = [
        "#",
        "Ação",
        "Setor",
        "Preço (US$)",
        "6 meses",
        "Distância da MM50",
        "RSI14",
        "Ponto de entrada",
    ]
    if extra:
        cab.append(extra[0])
    linhas = []
    for i, a in enumerate(itens, 1):
        cel = [
            str(i),
            f'<span title="{escape(a.get("nome") or "")}">{escape(a["ticker"])}</span>',
            escape(a.get("industria") or a.get("setor") or "–"),
            _num(a.get("preco")),
            _pct(a.get("retorno_6m")),
            _pct(a.get("distancia_mm50")),
            _num(a.get("rsi14"), 1),
            '<span class="sim">Sim</span>' if a["ponto_entrada"] else "Não",
        ]
        if extra:
            cel.append(extra[2](a))
        tds = "".join(
            f'<td class="tk">{c}</td>' if j == 1 else f"<td>{c}</td>"
            for j, c in enumerate(cel)
        )
        linhas.append(f"<tr>{tds}</tr>")
    ths = "".join(f"<th>{escape(c)}</th>" for c in cab)
    return f'<div class="scroll"><table><thead><tr>{ths}</tr></thead><tbody>{"".join(linhas)}</tbody></table></div>'


def _funil(linhas: list[dict]) -> str:
    topo = max((e["sobram"] for e in linhas), default=1) or 1
    return "".join(
        f'<div class="bar"><span>{escape(e["etapa"])}</span><i style="width:{max(e["sobram"] / topo * 100, 0.5):.1f}%"></i>'
        f"<span>{e['sobram']}</span></div>"
        for e in linhas
    )


def _mudancas(m: dict) -> str:
    if m.get("primeira_execucao"):
        return "<p>Primeira execução dos scripts: ainda não há dia anterior para comparar.</p>"
    partes = []
    for chave, rotulo in (
        ("entraram", "Entraram na lista"),
        ("sairam", "Saíram da lista"),
        ("chegaram_ao_ponto", "Chegaram ao ponto de entrada"),
        ("sairam_do_ponto", "Saíram do ponto de entrada"),
    ):
        if m.get(chave):
            partes.append(f"<li>{rotulo}: {escape(', '.join(m[chave]))}</li>")
    if not partes:
        return f"<p>Nada mudou desde {_data_br(m.get('data_anterior'))}.</p>"
    return f'<p class="mut">Comparado com {_data_br(m.get("data_anterior"))}.</p><ul>{"".join(partes)}</ul>'


ESTADO_RE = re.compile(r'<script[^>]*\bid="state"[^>]*>(.*?)</script>', re.S)


def estado_embutido(estado: dict) -> str:
    """Estado como JSON dentro da página, para a rotina achar mesmo sem disco persistente."""
    txt = json.dumps(estado, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return (
        '<script type="application/json" id="state">'
        + txt.replace("</", "<\\/")
        + "</script>"
    )


def ler_estado_da_pagina(html: str) -> dict | None:
    m = ESTADO_RE.search(html)
    return json.loads(m.group(1)) if m else None


def gerar(
    resultado: dict, mudancas: dict, cfg: dict, estado: dict | None = None
) -> str:
    listas = resultado["listas"]
    princ = listas["principal"]
    no_ponto = sum(1 for a in princ if a["ponto_entrada"])
    data = _data_br(resultado["data_precos"])
    titulo = (
        f"{len(princ)} ações passam em todas as regras, {no_ponto} no ponto de entrada"
    )
    aprox = sorted({x for a in princ for x in a["aproximacoes"]})
    aviso_datas = ""
    if resultado.get("datas_preco_diferentes"):
        aviso_datas = (
            f'<p class="mut">Algumas ações tinham preço só até '
            f"{escape(', '.join(_data_br(d) for d in resultado['datas_preco_diferentes']))}.</p>"
        )
    corpo = f"""
<h1>{escape(titulo)}</h1>
<p>Fechamento de {data}. Ações americanas que dão lucro, em ordem de retorno em 6 meses.
No mesmo período o S&amp;P 500 (SPY) fez {_pct(resultado.get("retorno_6m_benchmark"))}.</p>
<div class="fig"><div><b>{len(princ)}</b>na lista principal</div><div><b>{no_ponto}</b>no ponto de entrada</div>
<div><b>{len(listas["sem_peg"])}</b>lucrativas sem PEG</div><div><b>{len(listas["prejuizo"])}</b>no prejuízo</div></div>
{aviso_datas}
{_tabela(princ, ("PEG", "", lambda a: _num(a.get("peg"))))}
<h2>O que mudou</h2>
{_mudancas(mudancas)}
<h2>Lucrativas sem PEG</h2>
<p>Passam em todas as regras, mas o Yahoo não tem a previsão de crescimento do lucro, então a regra 4 não foi testada.</p>
{_tabela(listas["sem_peg"])}
<h2>No prejuízo</h2>
<p>Empresas que ainda dão prejuízo e passam nas regras próprias desse grupo (prejuízo encolhendo, caixa para 2 anos, receita +20%, valor da empresa até 10 vezes a receita).</p>
{_tabela(listas["prejuizo"], ("EV/receita", "", lambda a: _num(a.get("ev_receita"))))}
<h2>Funil</h2>
<p class="mut">Regra 0 (universo)</p>{_funil(resultado["funil"]["universo"])}
<p class="mut">Lucrativas</p>{_funil(resultado["funil"]["lucrativa"])}
<p class="mut">No prejuízo</p>{_funil(resultado["funil"]["prejuizo"])}
<h2>Como foi calculado</h2>
<ul>
<li>Dados: {escape(resultado.get("fonte") or "–")}. Médias simples de 200 e 50 pregões, RSI de 14 pregões (Wilder), retorno de 126 pregões contra o SPY.</li>
<li>Comparações de lucro e receita usam a soma dos últimos 4 trimestres contra os 4 anteriores; quando o Yahoo não tem trimestres suficientes, o último trimestre contra o mesmo do ano anterior (ou o ano fiscal, para quem divulga por semestre).</li>
<li>PEG = P/L projetado dividido pelo crescimento de lucro esperado para o próximo ano. ROIC = lucro operacional após imposto dividido pelo capital investido.</li>
{"<li>Aproximações nesta lista: " + escape("; ".join(aprox)) + ".</li>" if aprox else ""}
<li>Bancos e seguradoras ficam fora. <a href="{escape(cfg["link_regras"])}">Regras completas</a>.</li>
</ul>
<p class="mut">Gerado pelos scripts lista_acoes, regras versão {escape(resultado["versao_regras"])}.</p>
"""
    meta = (
        "Página diária com a lista de ações americanas que passam em regras de lucro, receita, balanço, "
        "preço, tendência e força relativa. Mostra tabelas por grupo, o que mudou desde o dia anterior e o funil de filtros. "
        "Parecido com um relatório de screener de ações."
    )
    return f"""<!DOCTYPE html>
<html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{TITULO}</title>
<meta name="claude:search" content="{escape(meta)}">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;600;700&family=Space+Grotesk:wght@500;600&display=swap" rel="stylesheet">
<style>{CSS}</style></head><body><main>{corpo}</main>{estado_embutido(estado) if estado is not None else ""}</body></html>
"""
