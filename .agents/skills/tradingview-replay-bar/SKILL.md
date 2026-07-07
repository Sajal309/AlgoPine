---
name: tradingview-replay-bar
description: TradingView Bar Replay workflow. Use when starting, stepping, pausing, or inspecting Bar Replay state, especially when the user has already positioned the chart to a date and replay controls should not be changed unnecessarily.
---

# TradingView Replay Bar

Use this for Bar Replay tasks. Replay is useful for controlled stepping, but it should not be injected into workflows where the user has already placed the chart on the required date.

## Workflow

1. Inspect current chart state first: symbol, timeframe, visible date, active replay state, and applied scripts.
2. If the user says the chart is already set to the target date, do not start or reposition replay. Read from the prepared chart.
3. If replay is required, use TradingView MCP replay tools when available: `replay_start`, `replay_step`, `replay_status`, and `replay_stop`.
4. After each replay action, wait for the chart state to settle before reading labels, tables, trades, or indicator values.
5. When collecting trade outcomes, prefer chart-visible labels or the workflow-specific data source the user requested.

## Guardrails

- Do not start replay just because a task mentions a historical date.
- Do not mix replay-driven extraction with a prepared-chart scanner unless the task explicitly asks for it.
- Do not trust a single post-step read if chart labels or tables are still rendering. Re-read after the chart settles.
- If Strategy Tester data conflicts with chart-visible marks, follow the task contract. For the quadrant scanner, chart-visible trade marks are preferred.

## Validation

- Before action: record current symbol/timeframe/date and whether replay is already active.
- After action: confirm the chart visibly moved or the replay status changed as intended.
- For automated stepping, verify the expected candle/date changed before extracting data.
