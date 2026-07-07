# Operations

## Python Entrypoints

Root `pyproject.toml` exposes three CLI commands:

- `alp`
- `india-momentum`
- `goc-backtest`

The root package set is:

- `alp`
- `india_momentum`
- `goc_backtest`
- `algopine_platform`

## Local Services

### AlgoPine Platform API

Run the FastAPI backend:

```bash
python -m uvicorn apps.api.main:app --host 127.0.0.1 --port 8000
```

### AlgoPine Platform Web UI

Run the React/Vite frontend:

```bash
cd apps/web
npm run dev
```

Notes:

- default frontend API base is `http://127.0.0.1:8000`
- build command is `npm run build`

### Swing Autopilot

Bootstrap:

```bash
cd swing_autopilot
./scripts/bootstrap.sh
```

Run services:

```bash
./scripts/run_api.sh
./scripts/run_worker.sh
./scripts/run_frontend.sh
./scripts/run_tunnel.sh
```

Notes:

- backend default port is `8010`
- frontend default dev port is `5179`
- frontend API base defaults to `http://127.0.0.1:8010`

## Config Surfaces

### `alp`

- CLI accepts `--config`
- config loader: `alp/config.py`
- supports TOML file plus environment overrides
- main path defaults:
  - `data/sqlite/engine.db`
  - `data/parquet/`
  - `output/backtests/`
  - `logs/`

### `india_momentum`

- CLI accepts `--config`
- config loader: `india_momentum/config.py`
- repo examples:
  - `india_momentum/example.toml`
  - `india_momentum/local.toml`
- main path defaults:
  - `data/india_momentum/reference/`
  - `data/india_momentum/parquet/daily`
  - `data/india_momentum/parquet/intraday`
  - `data/india_momentum/sqlite/engine.db`
  - `output/india_momentum/`
  - `logs/india_momentum/`

### `swing_autopilot`

- env file: `swing_autopilot/.env`
- settings loader: `swing_autopilot/backend/config.py`
- runtime root: `swing_autopilot/runtime/`
- default SQLite DB lives under that runtime directory

## Tests

Root tests:

```bash
python -m unittest discover -s tests
```

Swing Autopilot tests:

```bash
cd swing_autopilot
python -m unittest discover -s tests
```

Frontend validation:

```bash
cd apps/web && npm run build
cd swing_autopilot/frontend && npm run build
```

## Scheduled Jobs

Root macOS `launchd` jobs live in `launchd/`:

- `com.algopine.alp.paper.plist`
- `com.algopine.india-momentum.scan.plist`
- `com.algopine.india-momentum.paper.plist`

Swing Autopilot also has an internal scheduler loop in `swing_autopilot/worker/scheduler.py` with default times:

- `18:10` chart capture
- `18:20` enrichment
- `09:00` watchlist sync

## Agent Heuristics

- Prefer package CLIs and FastAPI apps over ad hoc script entrypoints.
- Prefer tests for expected behavior and `README.md` plus this wiki for operational intent.
- Avoid treating SQLite files, browser profiles, exports, or generated reports as authoritative source unless the task is debugging runtime artifacts.

