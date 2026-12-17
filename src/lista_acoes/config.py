"""Parâmetros das regras. Os valores padrão seguem o doc "Regras para a lista de ações
americanas" (versão de 17/12/2026). Um arquivo regras.json pode sobrescrever qualquer chave.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

PADRAO: dict = {
    "versao_regras": "2026-12-17",
    "link_regras": "https://claude.ai/artifact/5ezYos7k5dDgLhUobjTj2F",
    "benchmark": "SPY",
    "universo": {
        # Códigos de bolsa do Yahoo: NYQ = NYSE; NMS, NGM, NCM = Nasdaq (Global Select, Global, Capital)
        "bolsas": ["NYQ", "NMS", "NGM", "NCM"],
        "valor_mercado_min": 2e9,
        "volume_dolar_min": 20e6,
        "volume_pregoes": 63,  # ~3 meses
        "preco_min": 5.0,
        "pregoes_min_listada": 252,  # ~1 ano
        "exigir_opcoes": True,
        # Indústrias excluídas (prefixos dos nomes do Yahoo). SPACs: "Shell Companies".
        "industrias_excluidas_prefixos": ["Banks", "Insurance", "Shell Companies"],
    },
    "lucrativas": {
        "receita_crescimento_min": 0.05,
        "divida_liquida_ebitda_max": 3.0,
        "diluicao_max": 0.05,
        "peg_max": 2,
        "crescimento_esperado_max": 1.0,
        "roic_min": 0.10,
        "aliquota_padrao": 0.21,
    },
    "prejuizo": {
        "receita_crescimento_min": 0.20,
        "trimestres_prejuizo_encolhendo": 3,
        "anos_de_caixa_min": 2.0,
        "ev_receita_max": 10.0,
        "diluicao_max": 0.05,
    },
    "tecnicas": {
        "media_longa": 200,
        "media_longa_subindo_pregoes": 20,
        "retorno_pregoes": 126,  # ~6 meses
        "media_curta": 50,
        "distancia_media_curta_max": 0.10,
        "rsi_periodo": 14,
        "rsi_max": 70.0,
    },
}


def _mesclar(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in extra.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _mesclar(out[k], v)
        else:
            out[k] = v
    return out


def carregar(caminho: str | Path | None) -> dict:
    """Padrões mesclados com o regras.json, se existir."""
    if caminho and Path(caminho).is_file():
        with open(caminho, encoding="utf-8") as f:
            return _mesclar(PADRAO, json.load(f))
    return copy.deepcopy(PADRAO)
