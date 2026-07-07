# India Momentum

## Purpose

`india_momentum/` is the end-of-day scan plus next-day execution workflow for India cash momentum trading.

Core responsibilities:

- maintain the universe and benchmark data
- backfill daily and intraday bars
- rank candidates after market close
- run deterministic intraday replay backtests
- run paper sessions for a trade date
- store reports and run summaries

## Main Entry Point

- CLI: `india-momentum`
- Parser and command routing: `india_momentum/cli.py`

Supported commands:

- `doctor`
- `backfill-daily`
- `backfill-intraday`
- `scan`
- `backtest`
- `paper`
- `report`

## Key Files

- `india_momentum/config.py`
  Defines Dhan config, universe rules, scanner rules, risk, costs, runtime windows, and path defaults.

- `india_momentum/universe.py`
  Universe and benchmark resolution.

- `india_momentum/backfill.py`
  Daily and intraday historical data ingest.

- `india_momentum/scanner.py`
  Post-close ranking and candidate selection.

- `india_momentum/backtest.py`
  Deterministic replay backtest.

- `india_momentum/paper_runtime.py`
  Paper-trading session flow.

- `india_momentum/portfolio.py`
  Position sizing and portfolio-level state.

- `india_momentum/risk.py`
  Risk rules.

- `india_momentum/storage.py`
  SQLite run persistence.

- `india_momentum/reporting.py`
  Scan, backtest, and paper reports.

## Default Data And Output Paths

- reference data: `data/india_momentum/reference/`
- daily parquet: `data/india_momentum/parquet/daily`
- intraday parquet: `data/india_momentum/parquet/intraday`
- SQLite state: `data/india_momentum/sqlite/engine.db`
- scan outputs: `output/india_momentum/scans`
- backtests: `output/india_momentum/backtests`
- paper sessions: `output/india_momentum/paper`
- logs: `logs/india_momentum`

## Expected Workflow

1. Backfill daily data for the reference universe.
2. Backfill intraday data for scan-selected names and watchlists.
3. Run `scan` after market close.
4. Use scan output to drive backtests or next-day paper execution.
5. Persist reports and summaries for later retrieval.

## Tests

Primary coverage:

- `tests/test_india_momentum_cli.py`
- `tests/test_india_momentum_config.py`
- `tests/test_india_momentum_dhan_client.py`
- `tests/test_india_momentum_portfolio.py`
- `tests/test_india_momentum_reporting.py`
- `tests/test_india_momentum_risk.py`
- `tests/test_india_momentum_scanner.py`
- `tests/test_india_momentum_signals.py`

## Notes For Agents

- This subsystem is closer to end-of-day stock selection than intraday options trading.
- If the task mentions Nifty 500 reference data, scan outputs, or next-day paper runs, this is the right surface.
- Related automation at the repo level also appears in `launchd/com.algopine.india-momentum.*.plist`.

