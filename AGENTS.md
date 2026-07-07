# AlgoPine Agent Notes

Analyze more, talk less, conserve token usage.

## Operating Rules

- Treat live TradingView state, API status, and generated artifacts as the source of truth. Do not claim a workflow works from static inspection alone when runtime behavior is the question.
- Preserve unrelated local changes. Check `git status --short --branch` before editing and keep documentation-only work scoped to agent docs unless the task asks for code.
- For Pine edits, patch only the requested behavior. If the user pasted an exact script, treat that pasted body as authoritative even when repo files differ.
- For TradingView UI work, verify the actual UI surface in the current session. Selectors, panels, and virtualized rows drift.

## Repo-Local Skills

Use `.agents/skills/*/SKILL.md` before broad repo exploration when a task matches one of these workflows:

- `tradingview-custom-date-backtest`: custom Strategy Tester date ranges where the report must be refreshed manually with the Update report button before reading metrics.
- `tradingview-virtual-watchlist`: navigating TradingView watchlists whose DOM is virtualized and whose visible wrapper may not be the real scroll container.
- `tradingview-replay-bar`: using TradingView Bar Replay controls without disturbing a chart the user has already positioned manually.
- `tradingview-quadrant-scanner`: running or debugging the 4-pane watchlist scanner and enriched output workflow.

Keep these skills updated whenever a new reliable TradingView UI navigation trick is discovered.
