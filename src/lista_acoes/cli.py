"""Linha de comando.

    python -m lista_acoes baixar --dados DIR
    python -m lista_acoes regras --dados DIR --saida DIR
    python -m lista_acoes tudo   --dados DIR --saida DIR

`regras` grava em --saida: resultado-AAAA-MM-DD.json, lista-AAAA-MM-DD.csv, lista.html e
state.json, e imprime um resumo em JSON (com "houve_mudanca") para quem chamou decidir o aviso.
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import sys
from pathlib import Path

from . import config, dados, pagina, regras


def ler_estado(caminho: str) -> dict | None:
    """Estado anterior de um state.json ou de uma página HTML gerada antes (bloco id="state")."""
    p = Path(caminho)
    if not p.exists():
        return None
    txt = p.read_text(encoding="utf-8")
    if p.suffix.lower() in (".html", ".htm"):
        estado = pagina.ler_estado_da_pagina(txt)
    else:
        estado = json.loads(txt) if txt.strip() else None
    return normalizar_estado(estado)


def normalizar_estado(estado: dict | None) -> dict | None:
    """Aceita também o estado da rotina antiga (chaves data_date, final, entry)."""
    if not estado or "listas" in estado or "final" not in estado:
        return estado
    entrada = set(estado.get("entry") or [])
    principal = [{"ticker": t, "ponto_entrada": t in entrada} for t in estado["final"]]
    return {"data_precos": estado.get("data_date"), "listas": {"principal": principal}}


def cmd_regras(args, cfg) -> dict:
    saida = Path(args.saida)
    saida.mkdir(parents=True, exist_ok=True)
    resultado = regras.rodar(Path(args.dados), cfg)
    estado_path = saida / "state.json"
    inicial = ler_estado(args.estado) if args.estado else None
    anterior = inicial if inicial is not None else dados.ler_json(estado_path)
    if anterior and anterior.get("data_precos") == resultado["data_precos"]:
        # Rodar de novo sobre o mesmo pregão compara com o pregão anterior ao dele.
        anterior = anterior.get("anterior")
    mud = regras.mudancas(anterior, resultado)
    data = resultado["data_precos"] or "sem-data"

    dados.gravar_json(saida / f"resultado-{data}.json", resultado)
    with open(saida / f"lista-{data}.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "lista",
                "posicao",
                "ticker",
                "nome",
                "industria",
                "preco",
                "retorno_6m",
                "retorno_6m_spy",
                "distancia_mm50",
                "rsi14",
                "ponto_entrada",
                "peg",
                "roic",
                "ev_receita",
                "aproximacoes",
            ]
        )
        for nome in regras.LISTAS:
            for i, a in enumerate(resultado["listas"][nome], 1):
                w.writerow(
                    [
                        nome,
                        i,
                        a["ticker"],
                        a["nome"],
                        a["industria"],
                        a["preco"],
                        a["retorno_6m"],
                        a["retorno_6m_benchmark"],
                        a["distancia_mm50"],
                        a["rsi14"],
                        a["ponto_entrada"],
                        a["peg"],
                        a["roic"],
                        a["ev_receita"],
                        "; ".join(a["aproximacoes"]),
                    ]
                )
    # Relê o estado logo antes de gravar e preserva chaves de fora (ex.: slug da página).
    atual = (
        ler_estado(args.estado) if args.estado else dados.ler_json(estado_path, {})
    ) or {}
    novo = {
        k: v
        for k, v in atual.items()
        if k not in ("data_precos", "listas", "mudancas", "anterior")
    }
    resumo_anterior = None
    if (
        atual.get("data_precos")
        and atual.get("data_precos") != resultado["data_precos"]
    ):
        resumo_anterior = {
            "data_precos": atual["data_precos"],
            "listas": atual.get("listas", {}),
        }
    elif atual.get("anterior"):
        resumo_anterior = atual["anterior"]
    novo.update(
        {
            "data_precos": resultado["data_precos"],
            "listas": resultado["listas"],
            "mudancas": mud,
            "anterior": resumo_anterior,
        }
    )
    dados.gravar_json(estado_path, novo)
    (saida / "lista.html").write_text(
        pagina.gerar(resultado, mud, cfg, estado=novo), encoding="utf-8"
    )

    resumo = {
        "data_precos": resultado["data_precos"],
        "principal": [a["ticker"] for a in resultado["listas"]["principal"]],
        "no_ponto_de_entrada": [
            a["ticker"] for a in resultado["listas"]["principal"] if a["ponto_entrada"]
        ],
        "sem_peg": len(resultado["listas"]["sem_peg"]),
        "prejuizo": len(resultado["listas"]["prejuizo"]),
        "mudancas": mud,
        "houve_mudanca": regras.houve_mudanca(mud),
        "html": str(saida / "lista.html"),
    }
    print(json.dumps(resumo, ensure_ascii=False, indent=1))
    return resumo


def cmd_baixar(args, cfg) -> None:
    from . import baixar  # só importa yfinance quando precisa

    baixar.baixar_tudo(
        Path(args.dados),
        cfg,
        max_idade_fundamentos=args.max_idade_fundamentos,
        limite=args.limite,
        trabalhadores=args.trabalhadores,
    )


def main(argv=None) -> int:
    p = argparse.ArgumentParser(
        prog="lista_acoes", description="Lista de ações americanas pelas regras"
    )
    p.add_argument("comando", choices=["baixar", "regras", "tudo"])
    p.add_argument("--dados", required=True, help="pasta dos dados brutos")
    p.add_argument("--saida", help="pasta de saída (regras/tudo)")
    p.add_argument(
        "--estado", help="estado anterior: state.json ou a página HTML publicada antes"
    )
    p.add_argument("--config", help="regras.json com parâmetros (opcional)")
    p.add_argument(
        "--max-idade-fundamentos",
        type=int,
        default=7,
        help="dias até baixar fundamentos de novo",
    )
    p.add_argument(
        "--limite", type=int, help="máximo de fundamentos baixados nesta rodada"
    )
    p.add_argument(
        "--trabalhadores",
        type=int,
        default=6,
        help="downloads de fundamentos em paralelo",
    )
    p.add_argument("-v", "--verbose", action="store_true")
    args = p.parse_args(argv)
    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.WARNING,
        format="%(asctime)s %(levelname)s %(message)s",
        stream=sys.stderr,
    )
    cfg = config.carregar(args.config)
    if args.comando in ("regras", "tudo") and not args.saida:
        p.error("--saida é obrigatório para regras e tudo")
    if args.comando in ("baixar", "tudo"):
        cmd_baixar(args, cfg)
    if args.comando in ("regras", "tudo"):
        cmd_regras(args, cfg)
    return 0
