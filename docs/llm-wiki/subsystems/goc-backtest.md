# GoCharting Backtest Utilities

## Purpose

`goc_backtest/` converts TradingView trade exports into option-enriched outputs using contract resolution and browser automation against GoCharting.

Use this subsystem when the task is about:

- parsing TradingView CSV exports
- inferring underlying from export filenames
- resolving option contracts
- extracting option price paths through GoCharting
- producing enriched CSV output and exception logs

## Main Entry Point

- CLI: `goc-backtest`
- Parser and command routing: `goc_backtest/cli.py`

Supported commands:

- `capture-auth`
- `run`

## Key Files

- `goc_backtest/tradingview.py`
  TradingView CSV parsing and underlying inference.

- `goc_backtest/resolver.py`
  Option contract resolution and strike selection logic.

- `goc_backtest/browser.py`
  Browser automation against GoCharting or a live Edge tab.

- `goc_backtest/models.py`
  Core dataclasses for trades, contracts, exceptions, and run summaries.

- `goc_backtest/snippets.py`
  Browser-side helper snippets.

## Operational Shape

Typical usage:

1. capture or provide GoCharting auth state
2. parse TradingView CSV
3. infer or override underlying
4. resolve the option contract for each trade
5. open charts and extract option entry/exit/MFE/MAE data
6. write enriched output CSV plus exceptions CSV

## Caveats

- This package is automation-heavy and depends on browser/session state.
- `--edge-live` switches from managed session automation to the frontmost live Edge tab.
- Failures often come from auth/session drift, selector drift, or contract resolution gaps.

## Tests

Main coverage:

- `tests/test_resolver.py`
- `tests/test_tradingview.py`
- `tests/test_browser_smoke.py`

## Notes For Agents

- This is a utility subsystem, not the main live engine.
- If a task is about GoCharting enrichment of existing trade exports, use `goc_backtest/`.
- If the task is about live Dhan execution, move to `alp/` or `india_momentum/` instead.

