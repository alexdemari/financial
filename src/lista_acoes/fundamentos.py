"""Cálculos sobre as demonstrações salvas no formato {linha: {data_iso: valor}}.

Cada função devolve também a "base" usada, para a página dizer o que foi aproximado:
    "ttm"        soma dos últimos 4 trimestres contra os 4 anteriores
    "trimestre"  último trimestre contra o mesmo trimestre do ano anterior
    "anual"      último ano fiscal contra o anterior (ADRs que divulgam por semestre)
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date


def serie(demo: dict | None, *linhas: str) -> list[tuple[str, float]]:
    """Primeira linha existente, como [(data, valor)] do mais recente ao mais antigo, sem vazios."""
    for linha in linhas:
        valores = (demo or {}).get(linha)
        if valores:
            pares = [
                (d[:10], float(v))
                for d, v in valores.items()
                if v is not None and v == v
            ]
            if pares:
                return sorted(pares, reverse=True)
    return []


def _consecutivos(
    pares: list[tuple[str, float]], n: int, inicio: int = 0
) -> list[float] | None:
    """n trimestres seguidos (60 a 120 dias entre um e outro) a partir de `inicio`."""
    trecho = pares[inicio : inicio + n]
    if len(trecho) < n:
        return None
    for (d1, _), (d2, _) in zip(trecho[:-1], trecho[1:]):
        dias = (date.fromisoformat(d1) - date.fromisoformat(d2)).days
        if not 60 <= dias <= 120:
            return None
    return [v for _, v in trecho]


def ttm(f: dict, demo: str, *linhas: str, recuo: int = 0) -> float | None:
    """Soma de 4 trimestres seguidos; recuo=4 dá o período de um ano antes."""
    vals = _consecutivos(serie(f.get(f"{demo}_trimestral"), *linhas), 4, recuo)
    return sum(vals) if vals else None


@dataclass
class Comparacao:
    atual: float | None
    anterior: float | None
    base: str | None

    @property
    def variacao(self) -> float | None:
        if self.atual is None or self.anterior is None or self.anterior == 0:
            return None
        return (self.atual - self.anterior) / abs(self.anterior)


def _ano_antes(pares: list[tuple[str, float]], i: int) -> int | None:
    """Índice do período de 330 a 400 dias antes de pares[i] (tolera trimestre faltando)."""
    d0 = date.fromisoformat(pares[i][0])
    for j in range(i + 1, len(pares)):
        dias = (d0 - date.fromisoformat(pares[j][0])).days
        if 330 <= dias <= 400:
            return j
        if dias > 400:
            break
    return None


def ano_contra_ano(f: dict, demo: str, *linhas: str) -> Comparacao:
    """Compara com o mesmo período do ano anterior, usando a melhor base disponível."""
    atual, anterior = ttm(f, demo, *linhas), ttm(f, demo, *linhas, recuo=4)
    if atual is not None and anterior is not None:
        return Comparacao(atual, anterior, "ttm")
    tri = serie(f.get(f"{demo}_trimestral"), *linhas)
    if tri:
        j = _ano_antes(tri, 0)
        if j is not None:
            return Comparacao(tri[0][1], tri[j][1], "trimestre")
    anual = serie(f.get(f"{demo}_anual"), *linhas)
    if len(anual) >= 2:
        return Comparacao(anual[0][1], anual[1][1], "anual")
    return Comparacao(anual[0][1] if anual else None, None, "anual" if anual else None)


def nivel_12m(f: dict, demo: str, *linhas: str) -> tuple[float | None, str | None]:
    """Total dos últimos 12 meses: 4 trimestres seguidos ou, se faltar trimestre, o último ano fiscal."""
    v = ttm(f, demo, *linhas)
    if v is not None:
        return v, "ttm"
    anual = serie(f.get(f"{demo}_anual"), *linhas)
    return (anual[0][1], "anual") if anual else (None, None)


def ultimo(f: dict, demo: str, *linhas: str) -> float | None:
    """Valor mais recente do balanço trimestral (ou anual, se não houver trimestral)."""
    for periodo in ("trimestral", "anual"):
        s = serie(f.get(f"{demo}_{periodo}"), *linhas)
        if s:
            return s[0][1]
    return None


def trimestres_prejuizo_encolhendo(f: dict, n: int) -> tuple[bool | None, int]:
    """Prejuízo operacional menor que no mesmo trimestre do ano anterior em n trimestres seguidos.

    Devolve (resultado, quantos trimestres deu para comparar). Com menos de n comparações
    possíveis, o resultado vale para as que existem e a página marca como aproximado.
    """
    tri = serie(f.get("resultado_trimestral"), "Operating Income")
    comparaveis = 0
    for i in range(n):
        if i >= len(tri):
            break
        j = _ano_antes(tri, i)
        if j is None:
            break
        comparaveis += 1
        if not tri[i][1] > tri[j][1]:
            return False, comparaveis
    if comparaveis == 0:
        return None, 0
    return True, comparaveis


def acoes_em_circulacao(f: dict) -> Comparacao:
    """Número de ações hoje contra um ano antes (balanço; se faltar, média diluída)."""
    for demo, linhas in (
        ("balanco", ("Ordinary Shares Number", "Share Issued")),
        ("resultado", ("Diluted Average Shares", "Basic Average Shares")),
    ):
        tri = serie(f.get(f"{demo}_trimestral"), *linhas)
        j = _ano_antes(tri, 0) if tri else None
        if j is not None:
            return Comparacao(tri[0][1], tri[j][1], "trimestre")
        anual = serie(f.get(f"{demo}_anual"), *linhas)
        if len(anual) >= 2:
            return Comparacao(anual[0][1], anual[1][1], "anual")
    return Comparacao(None, None, None)
