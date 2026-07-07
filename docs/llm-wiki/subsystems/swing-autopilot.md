# Swing Autopilot

## Purpose

`swing_autopilot/` is a separate, local-first swing trading platform for India cash equities. It is intentionally isolated from the root-level systems.

Primary responsibilities:

- ingest candidate setups from ChartInk
- enrich candidates through Screener and Chittorgarh
- require manual approval before live watchlist export
- sync approved symbols into TradingView watchlists
- accept TradingView alerts and optionally forward validated payloads to Dhan
- track positions locally in SQLite
- expose a dashboard for review, health, watchlist sync, and kill switch control

## Important Isolation Rule

This app does not share code, config, or storage with the older root-level systems. Treat it as its own product inside the monorepo.

## Main Components

- `backend/`
  FastAPI app, models, schemas, config, DB bootstrap, and service layer.

- `worker/`
  Scheduled jobs plus connector implementations for ChartInk, Screener, Chittorgarh, and TradingView.

- `frontend/`
  Vite/React dashboard.

- `pinescript/`
  TradingView strategy files used by the swing workflows.

- `runtime/`
  Local DB, browser profiles, exports, screenshots, logs, and artifacts.

## Key Files

- `swing_autopilot/backend/app.py`
  FastAPI routes for ChartInk and TradingView webhooks, candidates, approvals, watchlist sync, positions, kill switch, and connector health.

- `swing_autopilot/backend/config.py`
  `.env` loading and runtime settings.

- `swing_autopilot/backend/services/`
  Business logic for candidates, connectors, execution, risk, and scoring.

- `swing_autopilot/worker/scheduler.py`
  CLI and scheduler loop.

- `swing_autopilot/worker/jobs.py`
  Job orchestration.

- `swing_autopilot/worker/connectors/`
  Site-specific automation helpers.

- `swing_autopilot/frontend/src/api.ts`
  Frontend API wrapper.

## Main Flows

### Candidate flow

1. ChartInk webhook creates or updates a candidate.
2. Enrichment jobs attach more context.
3. Manual approval sets the required approval flags.
4. Watchlist sync exports approved symbols into TradingView manifests.

### Execution flow

1. TradingView alert hits `/webhooks/tradingview`.
2. Backend validates secrets, approval state, duplicate checksum, market hours, and risk constraints.
3. If paper trading is on, only local state is updated.
4. If Dhan forwarding is configured and paper trading is off, the payload is forwarded outward.

## Commands

Bootstrap:

```bash
cd swing_autopilot
./scripts/bootstrap.sh
```

Single jobs:

```bash
python -m worker.scheduler run-once chartink
python -m worker.scheduler run-once enrich
python -m worker.scheduler run-once watchlists
python -m worker.scheduler run-once daily
```

Long-lived worker:

```bash
python -m worker.scheduler serve
```

## Tests

Primary coverage:

- `swing_autopilot/tests/test_api.py`
- `swing_autopilot/tests/test_execution_controls.py`
- `swing_autopilot/tests/test_import_chartink_csv.py`
- `swing_autopilot/tests/test_scoring.py`
- `swing_autopilot/tests/test_worker_jobs.py`

## Notes For Agents

- If a task involves candidate approvals, swing watchlists, or TradingView alert routing for equities, stay inside `swing_autopilot/`.
- Default runtime artifacts live under `swing_autopilot/runtime/`; do not treat them as canonical source.
- The frontend is small and its API wrapper is the fastest way to understand the UI contract.

