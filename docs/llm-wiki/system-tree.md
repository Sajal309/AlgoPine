# System Tree

This page turns the LLM wiki into a single interconnected node map. It shows:

- the major runtime systems
- which source directories power them
- where shared support areas fit
- which paths are runtime/generated state rather than canonical source

```mermaid
flowchart TD
    A["AlgoPine Repo"]

    A --> B["alp<br/>Intraday Dhan index/options engine"]
    A --> C["india_momentum<br/>EOD scan + next-day paper/live workflow"]
    A --> D["goc_backtest<br/>TradingView CSV -> GoCharting option enrichment"]
    A --> E["algopine_platform<br/>Local strategy lab backend"]
    A --> F["swing_autopilot<br/>Isolated swing trading platform"]
    A --> G["Shared Support Areas"]
    A --> H["Runtime / Generated State"]

    B --> B1["alp/cli.py<br/>Commands: live, backfill, backtest, replay-day"]
    B --> B2["alp/runtime.py<br/>Live or paper runtime"]
    B --> B3["alp/backfill.py + alp/backtest.py"]
    B --> B4["Dhan auth + market data"]
    B --> B5["Outputs: output/backtests/"]
    B --> B6["Tests: tests/test_alp_*.py"]

    C --> C1["india_momentum/cli.py<br/>Commands: scan, backtest, paper, report"]
    C --> C2["universe.py + scanner.py"]
    C --> C3["backfill.py + backtest.py"]
    C --> C4["paper_runtime.py + portfolio.py + risk.py"]
    C --> C5["Outputs: output/india_momentum/"]
    C --> C6["Tests: tests/test_india_momentum_*.py"]
    C --> C7["launchd jobs"]

    D --> D1["goc_backtest/cli.py<br/>Commands: capture-auth, run"]
    D --> D2["tradingview.py<br/>CSV parsing + underlying inference"]
    D --> D3["resolver.py<br/>Option contract resolution"]
    D --> D4["browser.py<br/>GoCharting / Edge automation"]
    D --> D5["Tests: resolver, tradingview, browser smoke"]

    E --> E1["apps/api/main.py<br/>FastAPI entrypoint"]
    E --> E2["apps/web/<br/>React + Vite frontend"]
    E --> E3["algopine_platform/api.py<br/>Strategies, indicators, backtests, layouts"]
    E --> E4["store.py<br/>SQLite-backed persistence"]
    E --> E5["strategy_runtime.py + runtime_api.py"]
    E --> E6["strategy_conversion.py<br/>Pine/Python alternate generation"]
    E --> E7["execution.py + robustness.py"]
    E --> E8["TradingView + ChartInk integrations"]
    E --> E9["Tests: tests/platform/test_api.py"]

    F --> F1["backend/<br/>FastAPI API + service layer"]
    F --> F2["worker/<br/>Scheduler + connectors"]
    F --> F3["frontend/<br/>React + Vite dashboard"]
    F --> F4["pinescript/<br/>TradingView assets"]
    F --> F5["runtime/<br/>Local DB, exports, profiles, logs"]
    F --> F6["tests/<br/>API, execution controls, worker jobs"]

    G --> G1["strategies/<br/>Pine scripts + .algst assets"]
    G --> G2["scripts/<br/>Research, replay, probes, reporting helpers"]
    G --> G3["tests/<br/>Root regression suite"]
    G --> G4["launchd/<br/>macOS scheduled jobs"]
    G --> G5["Trading View MCP/<br/>Standalone helper area"]

    H --> H1["data/sqlite/<br/>SQLite state"]
    H --> H2["data/parquet/ + data/india_momentum/<br/>Market data caches"]
    H --> H3["data/tradingview/profile/<br/>Browser profile state"]
    H --> H4["output/<br/>Reports, bundles, backtests, scans"]
    H --> H5["logs/<br/>Runtime logs"]
    H --> H6["runtime/ + swing_autopilot/runtime/<br/>Local runtime artifacts"]
    H --> H7["backtest_compare_output*/<br/>Generated comparison outputs"]

    E2 --> E1
    E1 --> E3
    E3 --> E4
    E3 --> E5
    E3 --> E6
    E3 --> E7
    E3 --> E8

    B4 --> H2
    B2 --> H1
    C2 --> H2
    C4 --> H1
    D4 --> H3
    E4 --> H1
    F1 --> F5
    F2 --> F5

    G1 --> B
    G1 --> F
    G2 --> B
    G2 --> C
    G2 --> D
    G4 --> B
    G4 --> C

    C7 --> G4
```

## Reading Guide

- `alp` and `india_momentum` are standalone trading engines.
- `goc_backtest` is a support utility, not a live execution stack.
- `algopine_platform` is the strategy-lab product and is surfaced through `apps/api` and `apps/web`.
- `swing_autopilot` is a separate product inside the repo and should be treated as isolated.
- `strategies/` and `scripts/` support multiple systems, but they are not the main application runtime by themselves.
- `data/`, `output/`, `logs/`, and `runtime/` mostly represent state or artifacts, not the primary source of truth.
