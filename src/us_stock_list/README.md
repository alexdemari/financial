# us_stock_list

Builds the daily list of US stocks from the rules in the doc
"Regras para a lista de ações americanas" (version 2026-12-17).
The code is in English; the generated page is in Portuguese.

There are two separate steps:

1. `download`: the only part that uses the network. Uses yfinance (Yahoo Finance)
   to download the universe (screener), about 2 years of prices and each stock's
   fundamentals into `--data`. It can be resumed: fundamentals younger than
   `--max-fundamentals-age` days are not downloaded again.
2. `rules`: Python standard library only, deterministic. Reads the files in
   `--data`, applies rules 0 to 8 and writes to `--output`.

## Usage

```
just us-stock-list            # download + rules
just us-stock-list-download
just us-stock-list-rules      # optional: state=path/to/page.html

# without uv/just (for example, in the cloud routine):
pip install yfinance
PYTHONPATH=src python -m us_stock_list all --data data/us_stock_list --output reports/us_stock_list
```

Options: `--state FILE` (previous state: a `state.json` or the HTML page published
before, which keeps the state in a `<script id="state">` block; this is for the
routine, which has no persistent disk. The old routine's state is also accepted),
`--config rules.json` (overrides parameters in `config.py`),
`--limit N` (max fundamentals downloaded in the run), `--workers N`
(parallel fundamentals downloads, default 6; Yahoo rate-limits above that), `-v`.

Prices are adjusted for splits only (as on charts), not for dividends.

Dependency for `download` only: yfinance (already in pyproject).

## Data (`--data`)

- `universe.json`: tickers with exchange, name and market cap.
- `prices/<TICKER>.csv`: date, open, high, low, close, volume.
  `prices/<TICKER>.json` in IBKR's price history format is also accepted.
- `fundamentals/<TICKER>.json`: info, quarterly and annual statements
  (`income_*`, `cashflow_*`, `balance_*`), option expirations and expected
  earnings growth.

## Output (`--output`)

- `result-<date>.json`: everything, including why each stock was dropped (`failed_at`).
- `list-<date>.csv`: the three lists (`main`, `no_peg`, `loss_making`).
- `list.html`: single page, ready to publish, with the new state embedded.
- `state.json`: the latest run and the one before it, to tell what changed.
  Keys the scripts don't own (such as the page slug) are kept.

The command prints a JSON summary with `has_changes` and the HTML path.

## Rules with missing data

Each rule gives yes, no or no data. Rule 3 with no data passes, with a note.
Rule 4 with no PEG sends a profitable stock to the "no PEG" list. Every other
rule fails on missing data.

## Tests

```
uv run pytest tests/us_stock_list -x -q
```

## Cyclical stocks (rules version 2026-12-18)

A stock is cyclical when Yahoo's sector is Energy or Basic Materials, or its
industry is in `config.DEFAULTS["cyclical"]["industries"]` (semiconductors,
autos, homebuilders, heavy machinery, airlines, shipping, trucking). For these,
the profit of the last 12 months is replaced by a mid-cycle profit: the average
annual operating margin of the fiscal years Yahoo gives (usually 4, at least 3)
times the revenue of the last 12 months.

- Group: profitable or loss-making by the mid-cycle profit.
- R1: average annual free cash flow above zero, and current operating margin at
  most 1.5x the average margin (above that, profit is at a peak).
- R2: yearly revenue growth since the first fiscal year on file of 5% or more.
- R4: PEG = market cap / mid-cycle net income, divided by that revenue growth
  (not by analysts' next-year estimate).
- R5: ROIC on the mid-cycle operating income.

Four fiscal years are shorter than a full cycle, so the average can still be
high in sectors that boomed in 2022 to 2025 (shipping, energy).
Set `"cyclical": {"enabled": false}` in rules.json to go back to the old rules.

## Backtest (`us_stock_list.backtest`)

Tests a portfolio of 10 equal-weight stocks picked from the list every month: at the entry point,
strongest 6-month return first, at most 2 per sector. Signals use the last close of the month and
trades happen at the next session's close.

```
export PYTHONPATH=src
python -m us_stock_list.backtest prices --data DIR       # Yahoo, daily since 2009
python -m us_stock_list.backtest sec --data DIR          # SEC company facts, by filing date
python -m us_stock_list.backtest past-large --data DIR   # companies that were large and shrank
python -m us_stock_list.backtest run --data DIR --output reports/us_stock_list
```

`DIR` needs the `universe.json` and `fundamentals/` of the daily list (for sectors and industries).

What differs from the daily list:

- Fundamentals come from the SEC and count only from the day after they are filed. Companies that
  do not file 10-K and 10-Q stay out.
- The PEG uses realized profit growth, because past analyst estimates have no free history.
- Listed options, open interest and IV Rank are not checked, for the same reason.
- Companies no longer listed have no free prices. `large_companies_by_year` counts them.
- Without SEC facts the result says `"partial": true`: only the price rules were checked.
