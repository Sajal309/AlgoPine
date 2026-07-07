# AlgoPine Platform

## Purpose

`algopine_platform/` plus `apps/api/` and `apps/web/` form the local strategy lab. This stack is for:

- creating and versioning strategies
- authoring Pine or Python strategies
- creating and versioning indicators
- generating alternate-language strategy variants
- running backtests and robustness analysis
- viewing charts, metrics, trades, and saved runs
- syncing or applying TradingView-linked indicators and layouts

## App Surfaces

- API entrypoint: `apps/api/main.py`
- React frontend: `apps/web/`
- backend implementation: `algopine_platform/api.py`

Default local addresses:

- API: `http://127.0.0.1:8000`
- Vite frontend: default Vite dev server from `apps/web`

## Core Storage

- SQLite store: `data/sqlite/algopine_platform.db`

This DB backs saved strategies, versions, indicators, instances, layouts, and backtest run bundles.

## Key Files

- `algopine_platform/api.py`
  FastAPI routes for strategies, indicators, TradingView session control, watchlists, backtests, metrics, layouts, and market data.

- `algopine_platform/store.py`
  Persistence layer around the platform SQLite database.

- `algopine_platform/models.py`
  Shared request/response models.

- `algopine_platform/strategy_runtime.py`
  Strategy compilation and Pine/Python runtime compatibility.

- `algopine_platform/runtime_api.py`
  Local Python strategy runtime helpers and simple TA primitives.

- `algopine_platform/strategy_conversion.py`
  Alternate-language generation and wrapper handling.

- `algopine_platform/execution.py`
  Backtest execution orchestration.

- `algopine_platform/robustness.py`
  Parameter sensitivity, walk-forward, Monte Carlo, and related analytics.

- `algopine_platform/tradingview_service.py`
  TradingView session and indicator-search integration.

- `algopine_platform/chartink_watchlists.py`
  ChartInk watchlist ingest, state, and export handling.

- `apps/web/src/App.tsx`
  Main dashboard shell for strategy creation, runs, comparison, and chart views.

- `apps/web/src/lib/api.ts`
  Frontend API contract definitions and request wrappers.

## API Areas

The FastAPI app exposes grouped capabilities for:

- strategies and versions
- indicators and indicator instances
- TradingView session control and indicator application
- ChartInk watchlists and tunnel control
- backtests, saved runs, metrics, series, robustness, and trades
- instrument lists and option chain snapshots
- per-strategy saved layouts

## Tests

Primary regression coverage:

- `tests/platform/test_api.py`

## Notes For Agents

- Do not confuse this platform with the older `alp` runtime. They solve different problems.
- If the task mentions React UI, strategy editor, Pine/Python conversion, or backtest bundles exposed over HTTP, this is the correct subsystem.
- The frontend types in `apps/web/src/lib/api.ts` are a fast way to understand the backend contract.

