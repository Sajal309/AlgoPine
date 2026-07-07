# ALP

## Purpose

`alp/` is the direct Dhan-backed intraday engine for index/options workflows. It supports:

- spot and rolling ATM backfill
- minute replay backtesting
- single-day replay
- live or paper runtime
- TradingView trade comparison

## Main Entry Point

- CLI: `alp`
- Parser and command routing: `alp/cli.py`

Supported commands:

- `live`
- `backfill`
- `backtest`
- `replay-day`
- `token-check`
- `compare-tv-trades`
- `doctor`

## Key Files

- `alp/config.py`
  App config, TOML parsing, environment overrides, default paths, and session settings.

- `alp/runtime.py`
  Live runtime orchestration.

- `alp/backfill.py`
  Historical spot and rolling option backfill.

- `alp/backtest.py`
  Replay backtest engine and TradingView overlay helpers.

- `alp/dhan_auth.py`
  Access token handling.

- `alp/dhan_market_data.py`
  Historical market-data client.

- `alp/strategy_engine.py`
  Strategy execution logic.

- `alp/reporting.py`
  Backtest output/report generation.

## Data And Output Paths

Default locations come from `alp/config.py`:

- parquet data: `data/parquet/`
- SQLite state: `data/sqlite/engine.db`
- reports/backtests: `output/backtests/`
- logs: `logs/`

## Expected Flow

1. Load config from TOML plus env.
2. Authenticate to Dhan.
3. Backfill or load underlying and option data.
4. Run live engine or replay engine.
5. Write JSON/report outputs under `output/backtests/` or print structured summaries.

## Tests

Main coverage is in:

- `tests/test_alp_backtest.py`
- `tests/test_alp_config.py`
- `tests/test_alp_indicators.py`
- `tests/test_alp_market_data.py`
- `tests/test_alp_strategy.py`

## Notes For Agents

- `alp` is not the same thing as `algopine_platform`.
- If the task is about the local React strategy lab, switch to `algopine_platform` and `apps/`.
- If the task is about intraday index/options execution or Dhan historical replay, stay in `alp/`.

