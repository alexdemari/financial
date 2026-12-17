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
