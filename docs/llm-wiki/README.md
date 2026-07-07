# AlgoPine LLM Wiki

This wiki is the repo map an LLM should read before making changes. It exists to prevent two common failures:

1. confusing source code with generated trading artifacts
2. mixing up the repo's multiple trading systems

## Read Order

1. [Project Map](project-map.md)
2. [Operations](operations.md)
3. [System Tree](system-tree.md)
4. The subsystem page that matches the task

## Subsystem Pages

- [ALP](subsystems/alp.md)
- [India Momentum](subsystems/india-momentum.md)
- [GoCharting Backtest Utilities](subsystems/goc-backtest.md)
- [AlgoPine Platform](subsystems/algopine-platform.md)
- [Swing Autopilot](subsystems/swing-autopilot.md)

## Working Rules For Agents

- Start from package code and tests, not from `output/` reports or `logs/`.
- Assume `swing_autopilot/` is intentionally isolated from the older root-level systems.
- Use the CLI entry points in `pyproject.toml` and the documented FastAPI/Vite commands instead of inventing new startup paths.
- When a task mentions TradingView, determine first whether it belongs to:
  - `goc_backtest/` browser enrichment,
  - `algopine_platform/` strategy lab integration, or
  - `swing_autopilot/` watchlist and alert routing.
- Prefer `tests/` and `swing_autopilot/tests/` for behavioral expectations.

## Canonical Vs Runtime Paths

Canonical source:

- `alp/`
- `india_momentum/`
- `goc_backtest/`
- `algopine_platform/`
- `apps/api/`
- `apps/web/`
- `swing_autopilot/backend/`
- `swing_autopilot/worker/`
- `swing_autopilot/frontend/`
- `strategies/`
- `tests/`
- `swing_autopilot/tests/`

Runtime or generated state:

- `data/sqlite/`
- `data/tradingview/profile/`
- `output/`
- `logs/`
- `runtime/`
- `swing_autopilot/runtime/`
- `backtest_compare_output*`
- `__pycache__/`
