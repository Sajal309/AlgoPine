# AlgoPine

AlgoPine is a trading research and execution workspace with three main Python systems plus a library of TradingView/Pine strategy files, cached market data, and generated analysis outputs.

## Main systems

- `alp/`
  Direct Dhan trading engine for index/pivot-based workflows.
  Includes live runtime, historical backfill, minute-replay backtests, signal generation, reporting, and trade comparison utilities.
  CLI entry point: `alp`

- `india_momentum/`
  End-of-day scan and next-day execution workflow for an India momentum strategy.
  Includes universe loading, daily/intraday backfill, scanner, backtest engine, paper runtime, reporting, and Dhan connectivity.
  CLI entry point: `india-momentum`

- `goc_backtest/`
  GoCharting and TradingView utility package.
  Resolves option contracts from TradingView exports and enriches trades by extracting chart data through browser automation.
  CLI entry point: `goc-backtest`

## Support areas

- `scripts/`
  One-off and research scripts for replaying option trades, generating reports, and analyzing exported trade CSVs.

- `tests/`
  Unit and smoke tests for the Python packages and browser-related helpers.

- `launchd/`
  macOS `launchd` job definitions for scheduled paper/scan workflows.

- `data/`
  Cached market data and reference datasets.
  Main areas:
  `data/parquet/` for index and option minute data used by `alp`
  `data/india_momentum/` for reference files plus daily/intraday momentum datasets

- `output/`
  Generated backtests, analysis reports, scan outputs, and paper-trading run artifacts.

- `logs/`
  Runtime logs.

- `.secrets/`
  Local secrets and auth material.

## Strategy files

The previously loose root-level strategy artifacts are now grouped under `strategies/`:

- `strategies/pinescript/live_dhan_alerts/`
  Pine scripts intended for Dhan-linked live alert flows.

- `strategies/pinescript/backtests/`
  Pine scripts primarily used for TradingView/backtest variants.

- `strategies/pinescript/research/`
  Experimental or research-oriented Pine scripts that are not part of the main Python packages.

- `strategies/algopine/`
  Non-Pine strategy artifacts such as `.algst` files.

## Root layout

Only repo-level control files should remain at the root:

- `pyproject.toml`
- `README.md`
- top-level source and data folders (`alp/`, `india_momentum/`, `goc_backtest/`, `scripts/`, `tests/`, `data/`, `output/`, `logs/`, `launchd/`, `strategies/`)

## Typical usage

- Use `alp` for index/options execution, backfill, and replay backtests.
- Use `india-momentum` for scan, backtest, and paper-trading workflows.
- Use `goc-backtest` to normalize TradingView trades and enrich them with GoCharting/browser-extracted option data.
- Use `scripts/` for deeper post-processing and custom analysis runs.

## LLM Wiki

For repo-wide machine-readable project context, start with:

- `llms.txt`
- `docs/llm-wiki/README.md`
