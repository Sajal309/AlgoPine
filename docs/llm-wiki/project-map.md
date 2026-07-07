# Project Map

## Top-Level Layout

### Primary Python packages

- `alp/`
  Intraday engine for index/options trading with Dhan connectivity, backfill, replay backtest, reporting, and live runtime.

- `india_momentum/`
  Daily momentum system for universe prep, scan generation, intraday replay backtests, and paper/live session handling.

- `goc_backtest/`
  TradingView export parsing plus GoCharting/browser-based option-trade extraction and normalization.

- `algopine_platform/`
  Shared engine behind the local strategy lab. Handles strategy storage, compilation, Pine/Python compatibility, backtests, chart payloads, robustness, watchlists, and TradingView helpers.

### App surfaces

- `apps/api/`
  Thin FastAPI app entrypoint that exposes `algopine_platform.create_app()`.

- `apps/web/`
  Vite/React frontend for the AlgoPine strategy lab.

- `swing_autopilot/`
  Separate product with its own backend, worker, frontend, pinescript assets, runtime directory, and tests.

### Support areas

- `strategies/`
  Pine scripts and `.algst` assets. These are trading artifacts, not the main Python runtime.

- `scripts/`
  Research, replay, probing, and report-generation utilities. Useful for analysis tasks, but not usually the primary implementation surface.

- `tests/`
  Root regression coverage for `alp`, `india_momentum`, `goc_backtest`, browser helpers, and `algopine_platform`.

- `launchd/`
  macOS scheduled job definitions for root-level systems.

- `Trading View MCP/`
  Standalone helper area for TradingView-related tooling, separate from the main packages.

## Runtime And Generated Directories

These paths usually should not be edited unless the task explicitly targets generated artifacts or local environment state:

- `data/`
  Cached market data, browser profiles, watchlist state, and SQLite files.

- `output/`
  Generated backtests, reports, scans, analysis bundles, and chart exports.

- `logs/`
  Runtime logs.

- `runtime/`
  Additional local runtime state for root-level tooling.

- `swing_autopilot/runtime/`
  Local DB, browser profiles, exports, screenshots, logs, and artifacts for Swing Autopilot.

- `backtest_compare_output*`
  Generated comparison outputs.

## How The Systems Relate

- `alp` and `india_momentum` are standalone CLI-driven trading engines.
- `goc_backtest` is a support utility for option trade enrichment, not a live execution stack.
- `algopine_platform` powers the local API/UI product used to author and backtest strategies.
- `swing_autopilot` is intentionally isolated from the rest of the repo and does not share its runtime or database.

## Useful Mental Model

If a task is about:

- live intraday index/options execution: go to `alp/`
- end-of-day ranking, next-day paper execution, or Nifty 500 universe work: go to `india_momentum/`
- TradingView CSV enrichment or GoCharting automation: go to `goc_backtest/`
- strategy authoring, Pine/Python conversion, platform backtests, or the React dashboard: go to `algopine_platform/` and `apps/`
- cash swing trading candidates, manual approvals, watchlist export, or TradingView alert routing: go to `swing_autopilot/`

