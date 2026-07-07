---
name: tradingview-quadrant-scanner
description: AlgoPine 4-pane TradingView quadrant scanner workflow. Use when running, debugging, or validating tv-quadrant-watchlist-scan, enriched output files, chart-visible trade extraction, or watchlist resume behavior.
---

# TradingView Quadrant Scanner

Use this for the repo's 4-pane watchlist backtest scanner. The workflow assumes scripts/settings are already applied to each pane unless the user says otherwise.

## Contract

- Scanner path: `Trading View MCP/scripts/tv-quadrant-watchlist-scan.mjs`
- Wrapper: `Trading View MCP/bin/tv-quadrant-watchlist-scan`
- Shared helpers: `Trading View MCP/scripts/tv-quadrant-scan-utils.mjs`
- Output root: `data/tradingview_quadrant_scans/YYYY-MM-DD/run_<timestamp>/`
- Preferred extraction source: chart-visible strategy marks and TradingView chart surfaces, not Strategy Tester rows, when the user says Strategy Tester is unreliable.

## Workflow

1. Run `node scripts/tradingview_healthcheck.mjs --json` before live scans.
2. Confirm the layout has the expected panes and each pane is on the intended strategy/settings.
3. If the user already positioned the chart/date, do not start replay.
4. For live smoke tests that should not mutate repo artifacts, direct output to `/tmp`.
5. For watchlist scans, use the virtual-watchlist skill and verify expected inventory count when known.
6. For resume work, verify the manifest-backed date is restored and `raw_strategy_reports.jsonl` is rebuilt intentionally.
7. Analyze outputs after scan when requested, and confirm enriched fields survive checkpoint rebuilds.

## Known Good Evidence

- A strong extraction smoke case used `--date 2026-05-04 --symbols NSE:AUBANK,NSE:AUROPHARMA,NSE:HAL,NSE:ALKEM --debug-screenshots`.
- The successful run directory was `data/tradingview_quadrant_scans/2026-05-04/run_2026-05-17T09-04-29-112Z`.
- That run produced `raw_strategy_reports.jsonl` with 16 rows, `trades.csv` with 8 rows, and analytics showing `Scan date: 2026-05-04`, `net_pnl_inr=44.0`, and `win_rate=75.0`.

## Validation

- Syntax: `node --check 'Trading View MCP/scripts/tv-quadrant-scan-utils.mjs' && node --check 'Trading View MCP/scripts/tv-quadrant-watchlist-scan.mjs'`
- Regression gate: `node 'Trading View MCP/scripts/test-tv-quadrant-scan.mjs'`
- Current enriched workflow expectation: tests reached `88 passed, 0 failed` after the enriched integration.
- Live validation must include actual chart/CDP readiness and at least one known extraction case before claiming the scanner works end to end.
