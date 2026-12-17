"""Aplica as regras 0 a 8 aos dados salvos em disco. Mesmos dados, mesmo resultado.

Cada regra devolve True (passou), False (reprovou) ou None (sem dado). Tratamento do "sem dado":
    regra 3 (balanço)      passa, com aviso na página
    regra 4 nas lucrativas vai para a lista "lucrativas sem PEG"
    demais regras          reprova
"""

from __future__ import annotations

from pathlib import Path

from . import dados, fundamentos as fd, indicadores as ind

LISTAS = ("principal", "sem_peg", "prejuizo")


def _arred(x, casas=4):
    return None if x is None else round(x, casas)


def avaliar_universo(
    acao: dict, precos: dados.Precos | None, fund: dict | None, cfg: dict
) -> tuple[list, dict]:
    """Regra 0. Devolve [(etapa, passou)] na ordem do funil e as métricas usadas."""
    u = cfg["universo"]
    info = (fund or {}).get("info", {})
    preco = precos.fechamentos[-1] if precos and precos.fechamentos else None
    vol = (
        ind.volume_medio_dolar(precos.fechamentos, precos.volumes, u["volume_pregoes"])
        if precos
        else None
    )
    valor_mercado = info.get("marketCap") or acao.get("valor_mercado")
    industria = info.get("industry") or ""
    m = {
        "preco": preco,
        "volume_dolar": _arred(vol, 0),
        "valor_mercado": valor_mercado,
        "pregoes_historico": len(precos.fechamentos) if precos else 0,
        "bolsa": acao.get("bolsa"),
        "industria": industria,
        "setor": info.get("sector"),
        "opcoes_vencimentos": (fund or {}).get("opcoes_vencimentos"),
    }
    etapas = [
        ("Bolsa NYSE ou Nasdaq", acao.get("bolsa") in u["bolsas"]),
        (
            "Valor de mercado acima de US$ 2 bi",
            bool(valor_mercado and valor_mercado > u["valor_mercado_min"]),
        ),
        ("Preço acima de US$ 5", bool(preco and preco > u["preco_min"])),
        (
            "Volume médio acima de US$ 20 mi (3 meses)",
            bool(vol and vol > u["volume_dolar_min"]),
        ),
        (
            "Listada há 1 ano ou mais",
            m["pregoes_historico"] >= u["pregoes_min_listada"],
        ),
        (
            "Com opções listadas",
            (not u["exigir_opcoes"]) or bool(m["opcoes_vencimentos"]),
        ),
        (
            "Sem bancos, seguradoras e SPACs",
            fund is not None
            and not any(
                industria.startswith(p) for p in u["industrias_excluidas_prefixos"]
            ),
        ),
    ]
    return etapas, m


def avaliar_fundamentos(fund: dict, cfg: dict) -> dict:
    """Regras 1 a 5. Devolve grupo, resultado por regra, métricas e aproximações."""
    info = fund.get("info", {})
    aprox: list[str] = []
    m: dict = {}
    op = fd.ano_contra_ano(fund, "resultado", "Operating Income")
    receita = fd.ano_contra_ano(fund, "resultado", "Total Revenue", "Operating Revenue")
    for nome, comp in (("lucro_operacional", op), ("receita", receita)):
        if comp.base and comp.base != "ttm":
            aprox.append(f"{nome} comparado por {comp.base}")
    op_12m, base_op = fd.nivel_12m(fund, "resultado", "Operating Income")
    if base_op == "anual":
        aprox.append("lucro operacional de 12 meses pelo último ano fiscal")
    m["lucro_operacional"] = op_12m
    m["lucro_operacional_variacao"] = _arred(op.variacao)
    m["receita_variacao"] = _arred(receita.variacao)
    if op_12m is None:
        return {
            "grupo": None,
            "regras": {"R1": None},
            "metricas": m,
            "aproximacoes": aprox,
        }

    grupo = "lucrativa" if op_12m > 0 else "prejuizo"
    c = cfg["lucrativas" if grupo == "lucrativa" else "prejuizo"]
    r: dict = {}
    fcl, base_fcl = fd.nivel_12m(fund, "caixa", "Free Cash Flow")
    if base_fcl == "anual":
        aprox.append("fluxo de caixa livre de 12 meses pelo último ano fiscal")
    m["fluxo_caixa_livre"] = fcl
    caixa = fd.ultimo(
        fund,
        "balanco",
        "Cash Cash Equivalents And Short Term Investments",
        "Cash And Cash Equivalents",
    )
    divida = fd.ultimo(fund, "balanco", "Total Debt") or 0.0

    # Regra 1: lucro
    if grupo == "lucrativa":
        if fcl is None or op.anterior is None:
            r["R1"] = None
        else:
            r["R1"] = fcl > 0 and op.atual > op.anterior
    else:
        encolhendo, n = fd.trimestres_prejuizo_encolhendo(
            fund, c["trimestres_prejuizo_encolhendo"]
        )
        if n and n < c["trimestres_prejuizo_encolhendo"]:
            aprox.append(f"prejuízo encolhendo checado em {n} trimestre(s)")
        queima = -fcl if fcl is not None and fcl < 0 else 0.0
        m["anos_de_caixa"] = (
            None if not queima or caixa is None else _arred(caixa / queima, 2)
        )
        caixa_ok = (
            None
            if fcl is None or caixa is None
            else (queima == 0 or caixa >= c["anos_de_caixa_min"] * queima)
        )
        receita_sobe = None if receita.variacao is None else receita.variacao > 0
        partes = [encolhendo, caixa_ok, receita_sobe]
        r["R1"] = False if False in partes else (None if None in partes else True)

    # Regra 2: receita
    r["R2"] = (
        None
        if receita.variacao is None
        else receita.variacao >= c["receita_crescimento_min"]
    )

    # Regra 3: balanço (dívida só para lucrativas; diluição para as duas)
    acoes = fd.acoes_em_circulacao(fund)
    m["diluicao"] = _arred(acoes.variacao)
    diluicao_ok = (
        None if acoes.variacao is None else acoes.variacao <= c["diluicao_max"]
    )
    if grupo == "lucrativa":
        ebitda = fd.ttm(fund, "resultado", "EBITDA", "Normalized EBITDA")
        liquida = None if caixa is None else divida - caixa
        m["divida_liquida_ebitda"] = (
            None
            if liquida is None or not ebitda or ebitda <= 0
            else _arred(liquida / ebitda, 2)
        )
        if liquida is None:
            divida_ok = None
        elif liquida <= 0:
            divida_ok = True
        else:
            divida_ok = (
                None
                if ebitda is None
                else (ebitda > 0 and liquida <= c["divida_liquida_ebitda_max"] * ebitda)
            )
        partes = [divida_ok, diluicao_ok]
    else:
        partes = [diluicao_ok]
    r["R3"] = False if False in partes else (None if None in partes else True)

    # Regra 4: preço
    if grupo == "lucrativa":
        pl = info.get("forwardPE")
        cres = (fund.get("crescimento_estimado") or {}).get("+1y")
        if pl is None or cres is None:
            r["R4"] = None
        elif cres <= 0 or pl <= 0:
            r["R4"] = False
        elif cres > c["crescimento_esperado_max"]:
            # Crescimento de várias vezes (base deprimida) dá PEG sem sentido: trata como sem PEG.
            r["R4"] = None
            aprox.append("crescimento esperado acima de 100%, PEG não usado")
        else:
            m["peg"] = _arred(pl / (cres * 100), 2)
            r["R4"] = m["peg"] <= c["peg_max"]
        m["pl_projetado"] = _arred(pl, 2) if pl else None
        m["crescimento_lucro_esperado"] = _arred(cres)
    else:
        receita_ttm, _ = fd.nivel_12m(
            fund, "resultado", "Total Revenue", "Operating Revenue"
        )
        valor = info.get("marketCap")
        ev = None if valor is None or caixa is None else valor + divida - caixa
        m["ev_receita"] = (
            None if ev is None or not receita_ttm else _arred(ev / receita_ttm, 2)
        )
        r["R4"] = (
            None if m["ev_receita"] is None else m["ev_receita"] <= c["ev_receita_max"]
        )

    # Regra 5: ROIC (só lucrativas)
    if grupo == "lucrativa":
        capital = fd.ultimo(fund, "balanco", "Invested Capital")
        aliquota = fd.ultimo(fund, "resultado", "Tax Rate For Calcs")
        if aliquota is None or not 0 <= aliquota <= 0.5:
            aliquota = c["aliquota_padrao"]
        roic = (
            None if not capital or capital <= 0 else op_12m * (1 - aliquota) / capital
        )
        m["roic"] = _arred(roic)
        r["R5"] = None if roic is None else roic > c["roic_min"]
    return {"grupo": grupo, "regras": r, "metricas": m, "aproximacoes": aprox}


def avaliar_tecnicas(
    precos: dados.Precos | None, bench: dados.Precos, cfg: dict
) -> dict:
    """Regras 6, 7 e 8."""
    t = cfg["tecnicas"]
    if not precos:
        return {
            "regras": {"R6": None, "R7": None},
            "metricas": {},
            "ponto_entrada": False,
        }
    c = precos.fechamentos
    mm_l = ind.media_simples(c, t["media_longa"])
    mm_l_antes = ind.media_simples(
        c, t["media_longa"], recuo=t["media_longa_subindo_pregoes"]
    )
    mm_c = ind.media_simples(c, t["media_curta"])
    rsi = ind.rsi_wilder(c, t["rsi_periodo"])
    ret = ind.retorno(c, t["retorno_pregoes"])
    ret_b = ind.retorno(bench.fechamentos, t["retorno_pregoes"])
    dist = None if not mm_c else c[-1] / mm_c - 1
    r6 = (
        None
        if mm_l is None or mm_l_antes is None
        else (c[-1] > mm_l and mm_l > mm_l_antes)
    )
    r7 = None if ret is None or ret_b is None else ret > ret_b
    entrada = (
        dist is not None
        and rsi is not None
        and dist <= t["distancia_media_curta_max"]
        and rsi < t["rsi_max"]
    )
    return {
        "regras": {"R6": r6, "R7": r7},
        "ponto_entrada": entrada,
        "metricas": {
            "data_preco": precos.ultima_data,
            "preco": c[-1],
            "mm200": _arred(mm_l, 2),
            "mm200_20_pregoes_antes": _arred(mm_l_antes, 2),
            "mm50": _arred(mm_c, 2),
            "distancia_mm50": _arred(dist),
            "rsi14": _arred(rsi, 1),
            "retorno_6m": _arred(ret),
            "retorno_6m_benchmark": _arred(ret_b),
        },
    }


def _passou(v, regra: str, grupo: str) -> bool:
    if v is None:
        return regra == "R3"
    return bool(v)


def rodar(pasta_dados: Path, cfg: dict) -> dict:
    """Roda todas as regras e devolve o resultado completo (sem gravar nada)."""
    universo = dados.ler_universo(pasta_dados)
    bench = dados.ler_precos(pasta_dados, cfg["benchmark"])
    if not bench:
        raise FileNotFoundError(f"sem preços do benchmark {cfg['benchmark']}")
    funil: dict[str, list] = {"universo": [], "lucrativa": [], "prejuizo": []}
    acoes, datas_preco = [], set()

    contagem_universo: dict[str, int] = {}
    nomes_etapas: list[str] = []
    for acao in sorted(universo["acoes"], key=lambda a: a["ticker"]):
        tk = acao["ticker"]
        precos = dados.ler_precos(pasta_dados, tk)
        fund = dados.ler_fundamentos(pasta_dados, tk)
        etapas, m0 = avaliar_universo(acao, precos, fund, cfg)
        nomes_etapas = nomes_etapas or [e for e, _ in etapas]
        reg = {
            "ticker": tk,
            "nome": acao.get("nome"),
            "metricas": dict(m0),
            "regras": {},
            "grupo": None,
            "lista": None,
            "ponto_entrada": False,
            "aproximacoes": [],
            "reprovada_em": None,
        }
        acoes.append(reg)
        for nome, ok in etapas:
            if not ok:
                reg["reprovada_em"] = nome
                break
            contagem_universo[nome] = contagem_universo.get(nome, 0) + 1
        if reg["reprovada_em"]:
            continue
        reg["regras"]["R0"] = True
        datas_preco.add(precos.ultima_data)
        fr = avaliar_fundamentos(fund, cfg)
        reg["grupo"] = fr["grupo"]
        reg["metricas"].update(fr["metricas"])
        reg["regras"].update(fr["regras"])
        reg["aproximacoes"] = fr["aproximacoes"]
        tr = avaliar_tecnicas(precos, bench, cfg)
        reg["metricas"].update(tr["metricas"])
        reg["regras"].update(tr["regras"])
        reg["ponto_entrada"] = tr["ponto_entrada"]
        if reg["grupo"] is None:
            reg["reprovada_em"] = "Sem dado de lucro operacional"
            continue
        sem_peg = False
        for regra in ("R1", "R2", "R3", "R4", "R5", "R6", "R7"):
            if regra not in reg["regras"]:
                continue
            v = reg["regras"][regra]
            if regra == "R4" and v is None and reg["grupo"] == "lucrativa":
                sem_peg = True
                continue
            if not _passou(v, regra, reg["grupo"]):
                reg["reprovada_em"] = regra + (" (sem dado)" if v is None else "")
                break
        if not reg["reprovada_em"]:
            reg["lista"] = (
                "prejuizo"
                if reg["grupo"] == "prejuizo"
                else ("sem_peg" if sem_peg else "principal")
            )
            if reg["regras"].get("R3") is None:
                reg["aproximacoes"].append("regra 3 sem dado")

    # Funil, na ordem das regras
    funil["universo"] = [
        {"etapa": "Ações vindas do screener", "sobram": len(universo["acoes"])}
    ] + [{"etapa": n, "sobram": contagem_universo.get(n, 0)} for n in nomes_etapas]
    for grupo, regras in (
        ("lucrativa", ("R1", "R2", "R3", "R4", "R5", "R6", "R7")),
        ("prejuizo", ("R1", "R2", "R3", "R4", "R6", "R7")),
    ):
        do_grupo = [a for a in acoes if a["grupo"] == grupo]
        linhas = [{"etapa": "Entram no grupo", "sobram": len(do_grupo)}]
        vivos = do_grupo
        for regra in regras:
            vivos = [
                a for a in vivos if not (a["reprovada_em"] or "").startswith(regra)
            ]
            rotulo = (
                regra
                if not (grupo == "lucrativa" and regra == "R4")
                else "R4 (com PEG ou sem dado)"
            )
            linhas.append({"etapa": rotulo, "sobram": len(vivos)})
        linhas.append(
            {
                "etapa": "No ponto de entrada (R8)",
                "sobram": sum(1 for a in vivos if a["ponto_entrada"]),
            }
        )
        funil[grupo] = linhas

    listas = {
        n: sorted(
            (a for a in acoes if a["lista"] == n),
            key=lambda a: (-(a["metricas"].get("retorno_6m") or -9), a["ticker"]),
        )
        for n in LISTAS
    }
    return {
        "data_precos": max(datas_preco) if datas_preco else None,
        "datas_preco_diferentes": sorted(datas_preco)[:-1],
        "versao_regras": cfg["versao_regras"],
        "fonte": universo.get("fonte"),
        "retorno_6m_benchmark": listas["principal"][0]["metricas"][
            "retorno_6m_benchmark"
        ]
        if listas["principal"]
        else None,
        "funil": funil,
        "listas": {n: [_resumo(a) for a in v] for n, v in listas.items()},
        "acoes": acoes,
    }


def _resumo(a: dict) -> dict:
    m = a["metricas"]
    chaves = (
        "preco",
        "retorno_6m",
        "retorno_6m_benchmark",
        "distancia_mm50",
        "rsi14",
        "mm200",
        "peg",
        "roic",
        "divida_liquida_ebitda",
        "diluicao",
        "receita_variacao",
        "ev_receita",
        "anos_de_caixa",
    )
    return {
        "ticker": a["ticker"],
        "nome": a["nome"],
        "setor": m.get("setor"),
        "industria": m.get("industria"),
        "ponto_entrada": a["ponto_entrada"],
        "aproximacoes": a["aproximacoes"],
        **{k: m.get(k) for k in chaves},
    }


def mudancas(anterior: dict | None, atual: dict) -> dict:
    """O que mudou na lista principal desde a execução anterior."""
    if not anterior:
        return {"primeira_execucao": True}
    antes = {a["ticker"]: a for a in anterior.get("listas", {}).get("principal", [])}
    agora = {a["ticker"]: a for a in atual["listas"]["principal"]}
    return {
        "primeira_execucao": False,
        "data_anterior": anterior.get("data_precos"),
        "entraram": sorted(set(agora) - set(antes)),
        "sairam": sorted(set(antes) - set(agora)),
        "chegaram_ao_ponto": sorted(
            t
            for t in set(agora) & set(antes)
            if agora[t]["ponto_entrada"] and not antes[t]["ponto_entrada"]
        ),
        "sairam_do_ponto": sorted(
            t
            for t in set(agora) & set(antes)
            if antes[t]["ponto_entrada"] and not agora[t]["ponto_entrada"]
        ),
    }


def houve_mudanca(m: dict) -> bool:
    return m.get("primeira_execucao") or any(
        m.get(k) for k in ("entraram", "sairam", "chegaram_ao_ponto", "sairam_do_ponto")
    )
