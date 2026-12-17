"""Indicadores técnicos em Python puro (sem pandas), para resultados reproduzíveis.

Todas as funções recebem listas de fechamentos em ordem cronológica
(o mais antigo primeiro, o mais recente por último).
"""

from __future__ import annotations

from typing import Sequence


def media_simples(fechamentos: Sequence[float], n: int, recuo: int = 0) -> float | None:
    """Média simples dos n fechamentos que terminam `recuo` pregões antes do último."""
    fim = len(fechamentos) - recuo
    if n <= 0 or fim - n < 0:
        return None
    janela = fechamentos[fim - n : fim]
    return sum(janela) / n


def retorno(fechamentos: Sequence[float], pregoes: int) -> float | None:
    """Retorno simples do fechamento de `pregoes` sessões atrás até o último (0.10 = +10%)."""
    if len(fechamentos) <= pregoes:
        return None
    base = fechamentos[-1 - pregoes]
    if not base:
        return None
    return fechamentos[-1] / base - 1


def rsi_wilder(fechamentos: Sequence[float], n: int = 14) -> float | None:
    """RSI de Wilder: média inicial simples das n primeiras variações, depois suavização."""
    if len(fechamentos) < n + 1:
        return None
    variacoes = [b - a for a, b in zip(fechamentos[:-1], fechamentos[1:])]
    ganho = sum(max(v, 0.0) for v in variacoes[:n]) / n
    perda = sum(max(-v, 0.0) for v in variacoes[:n]) / n
    for v in variacoes[n:]:
        ganho = (ganho * (n - 1) + max(v, 0.0)) / n
        perda = (perda * (n - 1) + max(-v, 0.0)) / n
    if perda == 0:
        return 100.0
    rs = ganho / perda
    return 100 - 100 / (1 + rs)


def volume_medio_dolar(
    fechamentos: Sequence[float], volumes: Sequence[float], pregoes: int
) -> float | None:
    """Média de fechamento x volume nos últimos `pregoes` pregões, em dólares."""
    if len(fechamentos) < pregoes or len(volumes) < pregoes:
        return None
    pares = zip(fechamentos[-pregoes:], volumes[-pregoes:])
    return sum(c * v for c, v in pares) / pregoes
