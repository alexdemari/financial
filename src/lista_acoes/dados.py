"""Leitura e gravação dos dados brutos em disco.

Layout da pasta de dados (--dados):
    universo.json              lista de ações candidatas (saída do screener)
    precos/<TICKER>.csv        data,abertura,maxima,minima,fechamento,volume (mais antigo primeiro)
    precos/<TICKER>.json       alternativa: histórico no formato do get_price_history da IBKR
    fundamentos/<TICKER>.json  info, demonstrações trimestrais e anuais, opções e crescimento estimado
"""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Precos:
    datas: list[str]
    fechamentos: list[float]
    volumes: list[float]

    @property
    def ultima_data(self) -> str | None:
        return self.datas[-1] if self.datas else None


def nome_arquivo(ticker: str) -> str:
    return ticker.replace("/", "-").replace(".", "-").upper()


def _ler_csv(caminho: Path) -> Precos:
    datas, fech, vol = [], [], []
    with open(caminho, newline="", encoding="utf-8") as f:
        for linha in csv.DictReader(f):
            if not linha.get("fechamento"):
                continue
            datas.append(linha["data"][:10])
            fech.append(float(linha["fechamento"]))
            vol.append(float(linha.get("volume") or 0))
    return Precos(datas, fech, vol)


def _ler_ibkr(caminho: Path) -> Precos:
    with open(caminho, encoding="utf-8") as f:
        d = json.load(f)
    return Precos(
        [t[:10] for t in d["time"]],
        [float(x) for x in d["close"]],
        [float(x) for x in d.get("volume", [0] * len(d["close"]))],
    )


def ler_precos(pasta: Path, ticker: str) -> Precos | None:
    base = pasta / "precos" / nome_arquivo(ticker)
    if base.with_suffix(".csv").is_file():
        p = _ler_csv(base.with_suffix(".csv"))
    elif base.with_suffix(".json").is_file():
        p = _ler_ibkr(base.with_suffix(".json"))
    else:
        return None
    validar_precos(p, ticker)
    return p


def validar_precos(p: Precos, ticker: str) -> None:
    if not (len(p.datas) == len(p.fechamentos) == len(p.volumes)):
        raise ValueError(f"{ticker}: colunas de preço com tamanhos diferentes")
    if any(b <= a for a, b in zip(p.datas[:-1], p.datas[1:])):
        raise ValueError(f"{ticker}: datas fora de ordem ou repetidas")


def gravar_precos_csv(pasta: Path, ticker: str, linhas: list[tuple]) -> None:
    """linhas: (data, abertura, maxima, minima, fechamento, volume)."""
    destino = pasta / "precos" / f"{nome_arquivo(ticker)}.csv"
    destino.parent.mkdir(parents=True, exist_ok=True)
    tmp = destino.with_suffix(".tmp")
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["data", "abertura", "maxima", "minima", "fechamento", "volume"])
        w.writerows(linhas)
    tmp.replace(destino)


def ler_json(caminho: Path, padrao=None):
    if not caminho.is_file():
        return padrao
    with open(caminho, encoding="utf-8") as f:
        return json.load(f)


def gravar_json(caminho: Path, dados) -> None:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    tmp = caminho.with_suffix(caminho.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(dados, f, ensure_ascii=False, indent=1, sort_keys=True, default=str)
    tmp.replace(caminho)


def ler_fundamentos(pasta: Path, ticker: str) -> dict | None:
    return ler_json(pasta / "fundamentos" / f"{nome_arquivo(ticker)}.json")


def ler_universo(pasta: Path) -> dict:
    u = ler_json(pasta / "universo.json")
    if not u:
        raise FileNotFoundError(
            f"{pasta / 'universo.json'} não existe; rode o download antes"
        )
    return u
