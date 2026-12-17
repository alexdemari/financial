# lista_acoes

Gera a lista diária de ações americanas pelas regras do doc
"Regras para a lista de ações americanas" (versão 2026-12-17).

São duas etapas separadas:

1. `baixar`: a única parte que usa a rede. Usa o yfinance (Yahoo Finance) para
   baixar o universo (screener), cerca de 2 anos de preços e os fundamentos de
   cada ação. Grava tudo em `--dados`. É retomável: fundamentos com menos de
   `--max-idade-fundamentos` dias não são baixados de novo.
2. `regras`: só biblioteca padrão do Python, determinística. Lê os arquivos de
   `--dados`, aplica as regras 0 a 8 e grava em `--saida`.

## Uso

```
just lista-acoes            # baixar + regras
just lista-acoes-baixar
just lista-acoes-regras     # opcional: estado=caminho/da/pagina.html

# sem uv/just (por exemplo, na rotina na nuvem):
pip install yfinance
PYTHONPATH=src python -m lista_acoes tudo --dados data/lista_acoes --saida reports/lista_acoes
```

Opções: `--estado ARQUIVO` (estado anterior: um `state.json` ou a página HTML
publicada antes, que guarda o estado num bloco `<script id="state">`; serve para a
rotina que não tem disco persistente. Aceita também o estado da rotina antiga),
`--config regras.json` (sobrescreve parâmetros de `config.py`),
`--limite N` (máximo de fundamentos baixados na rodada), `--trabalhadores N`
(downloads de fundamentos em paralelo, padrão 6; com mais o Yahoo limita), `-v`.

Preços são ajustados só por desdobramentos (como nos gráficos), não por dividendos.

Dependência só para `baixar`: yfinance (já está no pyproject).

## Dados (`--dados`)

- `universo.json`: tickers com bolsa, setor, indústria, valor de mercado.
- `precos/<TICKER>.csv`: data, abertura, maxima, minima, fechamento, volume.
  Também aceita `precos/<TICKER>.json` no formato do histórico da IBKR.
- `fundamentos/<TICKER>.json`: info, demonstrativos trimestrais e anuais,
  vencimentos de opções e crescimento esperado de lucro.

## Saída (`--saida`)

- `resultado-<data>.json`: tudo, inclusive o motivo de cada ação sair.
- `lista-<data>.csv`: as três listas (principal, sem PEG, no prejuízo).
- `lista.html`: página única, pronta para publicar, com o estado novo embutido.
- `state.json`: última execução e a anterior, para dizer o que mudou.
  Chaves que não são do script (como o slug da página) são preservadas.

O comando imprime um JSON com `houve_mudanca` e o caminho do HTML.

## Regras com dado faltando

Cada regra dá sim, não ou sem dado. Regra 3 sem dado passa com aviso.
Regra 4 sem PEG manda a ação lucrativa para a lista "sem PEG". As outras
sem dado reprovam.

## Testes

```
uv run pytest tests/lista_acoes -x -q
```
