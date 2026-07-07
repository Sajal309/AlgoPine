---
name: tradingview-virtual-watchlist
description: TradingView virtual watchlist navigation workflow. Use when scanning, syncing, inventorying, or selecting symbols from a TradingView watchlist where rows are virtualized and the visible wrapper may not be the actual scroll container.
---

# TradingView Virtual Watchlist

Use this before navigating large TradingView watchlists. The watchlist DOM is virtualized; visible rows are only a window into the list, and the element that looks like the list wrapper may not be the scrollable container.

## Workflow

1. Verify TradingView/CDP health first. For this repo, `node scripts/tradingview_healthcheck.mjs --json` is the fast readiness gate.
2. Inspect the current watchlist panel before assuming selectors. Find the nearest element containing symbol rows with `scrollHeight > clientHeight`.
3. Do not assume `[data-name="symbol-list-wrap"]` is scrollable. In a verified session it had `scrollHeight == clientHeight == 865`; the real target was `DIV.listContainer-MgF6KBas` with `scrollHeight=9426`, `clientHeight=865`, and rendered rows inside it.
4. Activate a row with CDP mouse actions, preferably double-click when the chart must load the symbol.
5. Verify the selected target symbol after activation. In 4-pane layouts, confirm all panes sync to the target symbol.
6. When collecting inventory, scroll the real container and dedupe symbols until no new rows appear or the expected count is reached.
7. Use `--expected-count` or an equivalent guard when a complete inventory matters.

## Failure Modes

- `symbol-list-wrap` can report `overflowY=scroll` without actually scrolling.
- Arrow-key fallback can move backward or land on a different symbol. Treat it as success only when the intended target symbol is active.
- A visible subset such as 49 rows may not mean the watchlist has 49 symbols; it can mean the collector stopped at the virtualized window.
- CDP reachability is not enough. A healthy shell can still have wrong scroll targeting or stale chart selection.

## Repo Commands

- Health gate: `node scripts/tradingview_healthcheck.mjs --json`
- Scanner syntax: `node --check 'Trading View MCP/scripts/tv-quadrant-watchlist-scan.mjs'`
- Scanner regressions: `node 'Trading View MCP/scripts/test-tv-quadrant-scan.mjs'`

## Acceptance Checks

- Inventory count matches the expected watchlist size when known.
- The scanner fails non-zero on expected-count mismatch instead of silently scanning a partial list.
- Symbol activation is confirmed from the chart/panes, not only from a clicked DOM row.
