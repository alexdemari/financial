"""Testes com dados sintéticos: python -m unittest discover -s tests (de dentro de scripts/)."""

import json
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from lista_acoes import config, dados, fundamentos as fd, indicadores as ind, regras


class Indicadores(unittest.TestCase):
    def test_media_e_retorno(self):
        c = list(range(1, 11))
        self.assertEqual(ind.media_simples(c, 5), 8)
        self.assertEqual(ind.media_simples(c, 5, recuo=2), 6)
        self.assertIsNone(ind.media_simples(c, 11))
        self.assertAlmostEqual(ind.retorno(c, 4), 10 / 6 - 1)

    def test_rsi(self):
        self.assertEqual(ind.rsi_wilder(list(range(30))), 100.0)
        alterna = [10, 11] * 20
        self.assertAlmostEqual(ind.rsi_wilder(alterna), 50, delta=5)
        caindo = list(range(30, 0, -1))
        self.assertAlmostEqual(ind.rsi_wilder(caindo), 0.0)


def trimestres(valores, fim=date(2026, 9, 30)):
    """{data: valor} do mais recente ao mais antigo, de 91 em 91 dias."""
    return {
        (fim - timedelta(days=91 * i)).isoformat(): v for i, v in enumerate(valores)
    }


def fundamentos_lucrativa(**kw):
    f = {
        "info": {
            "marketCap": 50e9,
            "industry": "Software - Application",
            "sector": "Technology",
            "forwardPE": 20.0,
        },
        "opcoes_vencimentos": 10,
        "crescimento_estimado": {"+1y": 0.15},
        "resultado_trimestral": {
            "Operating Income": trimestres([30, 28, 27, 26, 25, 24, 23, 22]),
            "Total Revenue": trimestres([120, 115, 110, 105, 100, 98, 96, 94]),
            "EBITDA": trimestres([40, 38, 37, 36, 35, 34, 33, 32]),
            "Tax Rate For Calcs": trimestres([0.2] * 8),
        },
        "caixa_trimestral": {"Free Cash Flow": trimestres([20, 20, 20, 20])},
        "balanco_trimestral": {
            "Total Debt": trimestres([100]),
            "Cash Cash Equivalents And Short Term Investments": trimestres([50]),
            "Ordinary Shares Number": trimestres([100, 100, 100, 100, 99]),
            "Invested Capital": trimestres([500]),
        },
    }
    f.update(kw)
    return f


def precos_tendencia(n=300, inicio=50.0, passo=0.1, fim_recuo=0.0):
    fech = [inicio + passo * i for i in range(n)]
    if fim_recuo:
        fech[-1] = fech[-1] * (1 - fim_recuo)
    d0 = date(2025, 1, 1)
    datas = [(d0 + timedelta(days=i)).isoformat() for i in range(n)]
    return [(d, c, c, c, c, 1_000_000) for d, c in zip(datas, fech)]


class Ponta(unittest.TestCase):
    def montar(self, pasta: Path):
        acoes = [
            {"ticker": t, "nome": t, "bolsa": "NMS", "valor_mercado": 50e9}
            for t in ("BOA", "CARA", "BANCO", "FRACA", "SEMPEG")
        ]
        dados.gravar_json(pasta / "universo.json", {"fonte": "teste", "acoes": acoes})
        dados.gravar_precos_csv(pasta, "SPY", precos_tendencia(passo=0.01, inicio=500))
        for t in ("BOA", "CARA", "BANCO", "SEMPEG"):
            dados.gravar_precos_csv(pasta, t, precos_tendencia())
        dados.gravar_precos_csv(
            pasta, "FRACA", precos_tendencia(passo=-0.05, inicio=100)
        )
        dados.gravar_json(pasta / "fundamentos/BOA.json", fundamentos_lucrativa())
        cara = fundamentos_lucrativa()
        cara["info"]["forwardPE"] = 80.0
        dados.gravar_json(pasta / "fundamentos/CARA.json", cara)
        banco = fundamentos_lucrativa()
        banco["info"]["industry"] = "Banks - Regional"
        dados.gravar_json(pasta / "fundamentos/BANCO.json", banco)
        dados.gravar_json(pasta / "fundamentos/FRACA.json", fundamentos_lucrativa())
        dados.gravar_json(
            pasta / "fundamentos/SEMPEG.json",
            fundamentos_lucrativa(crescimento_estimado={}),
        )

    def test_resultado(self):
        with tempfile.TemporaryDirectory() as tmp:
            pasta = Path(tmp)
            self.montar(pasta)
            cfg = config.carregar(None)
            r = regras.rodar(pasta, cfg)
            por = {a["ticker"]: a for a in r["acoes"]}
            self.assertEqual([a["ticker"] for a in r["listas"]["principal"]], ["BOA"])
            self.assertEqual([a["ticker"] for a in r["listas"]["sem_peg"]], ["SEMPEG"])
            self.assertEqual(por["CARA"]["reprovada_em"], "R4")
            self.assertTrue(por["BANCO"]["reprovada_em"].startswith("Sem bancos"))
            self.assertEqual(por["FRACA"]["reprovada_em"], "R6")
            self.assertAlmostEqual(por["BOA"]["metricas"]["peg"], 1.33, places=2)
            self.assertFalse(por["BOA"]["ponto_entrada"])  # só sobe: RSI 100
            # Determinismo: rodar de novo dá o mesmo JSON
            self.assertEqual(
                json.dumps(r, sort_keys=True),
                json.dumps(regras.rodar(pasta, cfg), sort_keys=True),
            )

    def test_estado_na_pagina(self):
        import contextlib
        import io
        from lista_acoes import cli, pagina

        with tempfile.TemporaryDirectory() as tmp:
            pasta = Path(tmp) / "dados"
            self.montar(pasta)
            saida = Path(tmp) / "saida"
            # Página publicada antes, com estado de outro pregão e o slug da página.
            antiga = Path(tmp) / "antiga.html"
            antiga.write_text(
                "<html><body>"
                + pagina.estado_embutido(
                    {
                        "slug": "abc",
                        "data_precos": "2020-01-01",
                        "listas": {
                            "principal": [{"ticker": "XYZ", "ponto_entrada": True}]
                        },
                    }
                )
                + "</body></html>"
            )
            with contextlib.redirect_stdout(io.StringIO()) as out:
                cli.main(
                    [
                        "regras",
                        "--dados",
                        str(pasta),
                        "--saida",
                        str(saida),
                        "--estado",
                        str(antiga),
                    ]
                )
            resumo = json.loads(out.getvalue())
            self.assertEqual(resumo["mudancas"]["entraram"], ["BOA"])
            self.assertEqual(resumo["mudancas"]["sairam"], ["XYZ"])
            nova = pagina.ler_estado_da_pagina((saida / "lista.html").read_text())
            self.assertEqual(nova["slug"], "abc")
            self.assertEqual(nova["anterior"]["data_precos"], "2020-01-01")

    def test_estado_da_rotina_antiga(self):
        from lista_acoes import cli

        e = cli.normalizar_estado(
            {"data_date": "2026-12-16", "final": ["A", "B"], "entry": ["A"]}
        )
        self.assertEqual(e["data_precos"], "2026-12-16")
        self.assertEqual(
            e["listas"]["principal"],
            [
                {"ticker": "A", "ponto_entrada": True},
                {"ticker": "B", "ponto_entrada": False},
            ],
        )

    def test_mudancas(self):
        ant = {
            "data_precos": "2026-12-15",
            "listas": {
                "principal": [
                    {"ticker": "A", "ponto_entrada": True},
                    {"ticker": "B", "ponto_entrada": False},
                ]
            },
        }
        atual = {
            "listas": {
                "principal": [
                    {"ticker": "B", "ponto_entrada": True},
                    {"ticker": "C", "ponto_entrada": True},
                ]
            }
        }
        m = regras.mudancas(ant, atual)
        self.assertEqual(
            (m["entraram"], m["sairam"], m["chegaram_ao_ponto"]), (["C"], ["A"], ["B"])
        )
        self.assertTrue(regras.houve_mudanca(m))


class Fundamentos(unittest.TestCase):
    def test_ttm_e_fallback(self):
        f = fundamentos_lucrativa()
        c = fd.ano_contra_ano(f, "resultado", "Operating Income")
        self.assertEqual((c.atual, c.anterior, c.base), (111, 94, "ttm"))
        f["resultado_trimestral"]["Operating Income"] = trimestres([30, 28, 27, 26, 25])
        c = fd.ano_contra_ano(f, "resultado", "Operating Income")
        self.assertEqual(c.base, "trimestre")
        self.assertEqual(c.anterior, 25)


class FallbackTrimestre(unittest.TestCase):
    def test_trimestre_contra_trimestre_com_buraco(self):
        # 5 trimestres com um faltando no meio: não dá TTM; compara trimestre com trimestre.
        f = {
            "resultado_trimestral": {
                "Operating Revenue": {
                    "2025-09-30": 100.0,
                    "2025-12-31": 105.0,
                    "2026-03-31": 108.0,
                    "2026-09-30": 112.0,
                }
            }
        }
        c = fd.ano_contra_ano(f, "resultado", "Total Revenue", "Operating Revenue")
        self.assertEqual(c.base, "trimestre")
        self.assertAlmostEqual(c.variacao, 0.12)


if __name__ == "__main__":
    unittest.main()
