# Trading View MCP

Local wrappers for the TradingView MCP Jackson setup used by Codex.

Commands:

- `tv-launch` — launch TradingView with CDP enabled
- `tv-health` — verify TradingView CDP + current chart state
- `tv-brief` — run the morning brief using `/Users/sajal/tradingview-mcp-jackson/rules.json`
- `tv-trades-daily-archive` — archive the current day’s Liquidity Sweep trades, capture screenshots, and mark them on the chart
- `tv-session-get` — read the saved session brief for today
- `tv-session-save --brief '...'` — save a brief manually
- `tv-morning-workflow` — ensure TradingView is reachable, run the brief, and save it

Notes:

- `tv-morning-workflow --no-save` runs the brief without writing a session file.
- Edit `/Users/sajal/tradingview-mcp-jackson/rules.json` to set your watchlist and rules.
- Saved session files are written under `~/.tradingview-mcp/sessions/`.
- Daily trade archives are written under `/Users/sajal/Documents/AlgoPine/Trading View MCP/trade-archive/`.

Daily trade archive output:

- Per-day files go to `/Users/sajal/Documents/AlgoPine/Trading View MCP/trade-archive/daily/YYYY-MM-DD/`
- `trades.csv` contains one row per archived trade with screenshot paths
- `trades.json` stores the same archive in JSON form
- `screenshots/` contains one Strategy Tester screenshot and one chart screenshot per trade
- `all_trades.csv` is the cumulative archive across all saved days
- `manifest.json` tracks archived trades and the TradingView drawing IDs used to mark them on the chart

Usage:

- `tv-trades-daily-archive`
- `tv-trades-daily-archive --date 2026-04-10`

Archive workflow assumptions:

- Run it on the chart and layout you want to preserve.
- Leave `Liquidity Sweep Confirm Nifty50 Live` on the chart before running it.
- The command reads the Strategy Tester `List of trades` UI as the source of truth.
- It does not change strategy settings for you; run it from the mode you want archived, typically `Same Day`.
- When trades are present, it draws a labeled line and text marker for each archived trade, then clicks `Save` so the chart keeps those drawings with the layout.
