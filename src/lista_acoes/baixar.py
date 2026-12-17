"""Download dos dados brutos pelo Yahoo Finance (yfinance) para a pasta de dados.

É a única parte que depende da rede. Tudo o que as regras usam fica salvo em disco,
então rodar as regras de novo sobre a mesma pasta dá sempre o mesmo resultado.

Etapas:
  1. universo.json: screener do Yahoo (EUA, NYSE/Nasdaq, valor > US$ 2 bi, preço > US$ 5)
  2. precos/: 2 anos de pregões diários (ajustados só por desdobramentos, como nos gráficos) em lote
  3. fundamentos/: só para quem passa nos filtros baratos da regra 0; reaproveita o que
     tiver menos de `--max-idade-fundamentos` dias (padrão 7), então pode ser retomado.
"""

from __future__ import annotations

import logging
import math
import time
from datetime import date, datetime, timedelta
from pathlib import Path

from . import dados, indicadores as ind

log = logging.getLogger(__name__)

DEMONSTRACOES = {
    "resultado_trimestral": "quarterly_income_stmt",
    "resultado_anual": "income_stmt",
    "caixa_trimestral": "quarterly_cashflow",
    "caixa_anual": "cashflow",
    "balanco_trimestral": "quarterly_balance_sheet",
    "balanco_anual": "balance_sheet",
}


def _yf():
    try:
        import yfinance as yf
    except ImportError as e:  # pragma: no cover
        raise SystemExit("Instale o yfinance: python3 -m pip install yfinance") from e
    return yf


def _tentar(func, *args, tentativas=4, espera=5, **kwargs):
    for i in range(tentativas):
        try:
            return func(*args, **kwargs)
        except Exception as e:  # yfinance levanta vários tipos
            if i == tentativas - 1:
                raise
            log.warning("falhou (%s), tentando de novo em %ss", e, espera * (i + 1))
            time.sleep(espera * (i + 1))


def baixar_universo(pasta: Path, cfg: dict) -> dict:
    yf = _yf()
    Q = yf.EquityQuery
    u = cfg["universo"]
    consulta = Q(
        "and",
        [
            Q("eq", ["region", "us"]),
            Q("is-in", ["exchange", *u["bolsas"]]),
            Q("gt", ["intradaymarketcap", u["valor_mercado_min"]]),
            Q("gt", ["intradayprice", u["preco_min"]]),
        ],
    )
    acoes, offset, total = {}, 0, None
    while True:
        r = _tentar(
            yf.screen,
            consulta,
            offset=offset,
            size=250,
            sortField="ticker",
            sortAsc=True,
        )
        cotas = r.get("quotes", [])
        total = r.get("total", total)
        for q in cotas:
            if q.get("quoteType") != "EQUITY":
                continue
            acoes[q["symbol"]] = {
                "ticker": q["symbol"],
                "nome": q.get("longName") or q.get("shortName"),
                "bolsa": q.get("exchange"),
                "valor_mercado": q.get("marketCap"),
            }
        offset += len(cotas)
        if not cotas or (total is not None and offset >= total):
            break
        time.sleep(1)
    out = {
        "data": date.today().isoformat(),
        "fonte": "Yahoo Finance (yfinance)",
        "total_screener": total,
        "acoes": [acoes[k] for k in sorted(acoes)],
    }
    dados.gravar_json(pasta / "universo.json", out)
    log.info("universo: %d ações", len(out["acoes"]))
    return out


def baixar_precos(pasta: Path, tickers: list[str], periodo="2y", lote=100) -> None:
    yf = _yf()
    for i in range(0, len(tickers), lote):
        grupo = tickers[i : i + lote]
        df = _tentar(
            yf.download,
            grupo,
            period=periodo,
            interval="1d",
            auto_adjust=False,
            group_by="ticker",
            threads=True,
            progress=False,
        )
        for tk in grupo:
            try:
                sub = df[tk] if len(grupo) > 1 else df
            except KeyError:
                log.warning("%s: sem preços", tk)
                continue
            sub = sub.dropna(subset=["Close"])
            linhas = [
                (
                    idx.date().isoformat(),
                    _r(b.Open),
                    _r(b.High),
                    _r(b.Low),
                    _r(b.Close),
                    int(b.Volume or 0),
                )
                for idx, b in sub.iterrows()
            ]
            if linhas:
                dados.gravar_precos_csv(pasta, tk, linhas)
        log.info("preços: %d/%d", min(i + lote, len(tickers)), len(tickers))
        time.sleep(1)


def _r(x):
    return (
        None
        if x is None or (isinstance(x, float) and math.isnan(x))
        else round(float(x), 4)
    )


def _df_para_dict(df) -> dict:
    if df is None or getattr(df, "empty", True):
        return {}
    out: dict = {}
    for linha, valores in df.iterrows():
        d = {}
        for col, v in valores.items():
            if v is None or (isinstance(v, float) and math.isnan(v)):
                continue
            chave = col.date().isoformat() if hasattr(col, "date") else str(col)[:10]
            d[chave] = float(v)
        if d:
            out[str(linha)] = d
    return out


def _info_limpa(info: dict) -> dict:
    return {
        k: v
        for k, v in (info or {}).items()
        if isinstance(v, (str, int, float, bool)) or v is None
    }


def baixar_fundamentos_ticker(ticker: str) -> dict:
    yf = _yf()
    t = yf.Ticker(ticker)
    f: dict = {
        "ticker": ticker,
        "baixado_em": date.today().isoformat(),
        "fonte": "Yahoo Finance (yfinance)",
    }
    f["info"] = _info_limpa(_tentar(lambda: t.info))
    for chave, atributo in DEMONSTRACOES.items():
        f[chave] = _df_para_dict(_tentar(lambda: getattr(t, atributo)))
    try:
        venc = _tentar(lambda: t.options) or ()
        if not venc:  # o Yahoo às vezes devolve vazio quando limita requisições
            time.sleep(3)
            venc = _tentar(lambda: t.options) or ()
        f["opcoes_vencimentos"] = len(venc)
    except Exception:
        f["opcoes_vencimentos"] = None
    try:
        ge = t.growth_estimates
        f["crescimento_estimado"] = (
            {}
            if ge is None or ge.empty
            else {str(k): float(v) for k, v in ge["stockTrend"].items() if v == v}
        )
    except Exception:
        f["crescimento_estimado"] = {}
    return f


def precisa_fundamentos(acao: dict, precos: dados.Precos | None, cfg: dict) -> bool:
    """Filtros baratos da regra 0, para não baixar fundamentos de quem já está fora."""
    u = cfg["universo"]
    if not precos or len(precos.fechamentos) < u["pregoes_min_listada"]:
        return False
    vol = ind.volume_medio_dolar(
        precos.fechamentos, precos.volumes, u["volume_pregoes"]
    )
    vm = acao.get("valor_mercado")
    return (
        acao.get("bolsa") in u["bolsas"]
        and precos.fechamentos[-1] > u["preco_min"]
        and (vm is None or vm > u["valor_mercado_min"])
        and bool(vol and vol > u["volume_dolar_min"])
    )


def fundamentos_completos(f: dict) -> bool:
    """Um download que falhou no meio (limite de requisições) deixa partes vazias: baixa de novo."""
    return (
        bool(f.get("info"))
        and f.get("opcoes_vencimentos") is not None
        and bool(f.get("resultado_trimestral") or f.get("resultado_anual"))
        and bool(f.get("balanco_trimestral") or f.get("balanco_anual"))
    )


def baixar_tudo(
    pasta: Path,
    cfg: dict,
    max_idade_fundamentos=7,
    pausa=0.5,
    limite=None,
    trabalhadores=6,
) -> None:
    from concurrent.futures import ThreadPoolExecutor, as_completed

    pasta.mkdir(parents=True, exist_ok=True)
    universo = baixar_universo(pasta, cfg)
    tickers = [a["ticker"] for a in universo["acoes"]]
    baixar_precos(pasta, sorted(set(tickers + [cfg["benchmark"]])))
    limite_data = (
        (datetime.now() - timedelta(days=max_idade_fundamentos)).date().isoformat()
    )
    alvo = [
        a
        for a in universo["acoes"]
        if precisa_fundamentos(a, dados.ler_precos(pasta, a["ticker"]), cfg)
    ]
    log.info("fundamentos: %d ações passam nos filtros baratos da regra 0", len(alvo))
    pendentes = []
    for a in alvo:
        atual = dados.ler_fundamentos(pasta, a["ticker"])
        if not (
            atual
            and atual.get("baixado_em", "") >= limite_data
            and fundamentos_completos(atual)
        ):
            pendentes.append(a["ticker"])
    if limite:
        pendentes = pendentes[:limite]
    log.info("fundamentos a baixar nesta rodada: %d", len(pendentes))

    def um(tk: str) -> None:
        dados.gravar_json(
            pasta / "fundamentos" / f"{dados.nome_arquivo(tk)}.json",
            baixar_fundamentos_ticker(tk),
        )
        time.sleep(pausa)

    feitos = falhas = 0
    with ThreadPoolExecutor(max_workers=max(1, trabalhadores)) as ex:
        futuros = {ex.submit(um, tk): tk for tk in pendentes}
        for fut in as_completed(futuros):
            try:
                fut.result()
                feitos += 1
            except Exception as e:
                falhas += 1
                log.warning("%s: fundamentos não baixados (%s)", futuros[fut], e)
            if (feitos + falhas) % 50 == 0:
                log.info("fundamentos: %d/%d", feitos + falhas, len(pendentes))
    log.info("fundamentos baixados nesta rodada: %d (falhas: %d)", feitos, falhas)
