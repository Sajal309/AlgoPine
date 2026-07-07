---
name: tradingview-custom-date-backtest
description: TradingView Strategy Tester custom-date backtest workflow. Use when setting or validating custom date ranges, reading Strategy Tester metrics, or comparing backtest output where TradingView requires clicking Update report and waiting for the refreshed report before reading data.
---

# TradingView Custom-Date Backtest

Use this when the task depends on Strategy Tester metrics for a chosen date range. The key contract is that changing custom dates is not enough: click `Update report`, wait for the report to refresh, then read the data.

## Workflow

1. Confirm the chart, symbol, timeframe, and strategy are the intended ones.
2. Open Strategy Tester settings or properties and set the custom start/end dates.
3. Click `Update report` after every date change.
4. Wait until the report is visibly refreshed before reading metrics. Do not read stale numbers immediately after changing dates.
5. Read the required fields from the refreshed report or exported data.
6. If results look impossible, re-check the visible date range and report timestamps before concluding there were no trades.

## Guardrails

- Do not treat a changed input field as proof that Strategy Tester recalculated.
- Do not reuse metrics after switching symbols, timeframes, scripts, or dates until `Update report` has been clicked again.
- If the user rejects Strategy Tester reliability for a workflow, switch to chart-visible marks or the quadrant scanner instead of forcing this path.
- For custom-date comparisons, record the exact date range and whether the report refresh completed.

## Validation

- Visual validation: the report updates after `Update report` and no loading state remains.
- Data validation: check that trade timestamps fall inside the requested custom range.
- If automating through browser/CDP, use an explicit wait for changed report content rather than a fixed sleep alone.
