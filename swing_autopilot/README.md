# Swing Autopilot

Swing Autopilot is a new, isolated local-first platform for India cash swing trading. It does not import or share code, config, or storage with the existing systems in this repo.

## What it does

- Ingests candidate setups from `ChartInk`
- Enriches them through `Screener` and `Chittorgarh`
- Requires manual approval before symbols reach live watchlists
- Syncs approved symbols into TradingView watchlist manifests
- Accepts TradingView alerts and forwards validated execution payloads to Dhan
- Tracks open and closed positions locally in SQLite
- Exposes a local dashboard for review, health checks, watchlist sync, and kill switch control

## Folder layout

- `backend/`
  FastAPI API, SQLAlchemy models, service layer, SQLite bootstrap
- `worker/`
  Scheduled jobs and Playwright-based connector scaffolding
- `frontend/`
  Vite/React dashboard
- `pinescript/`
  TradingView strategy files for `leaders_52wh` and `recent_ipo`
- `runtime/`
  Local database, export manifests, screenshots, browser profiles, logs, and audit artifacts
- `scripts/`
  Bootstrap and run helpers
- `tests/`
  Unit and API-level regression coverage

## Quick start

1. Bootstrap the environment:

```bash
cd /Users/sajal/Documents/AlgoPine/swing_autopilot
./scripts/bootstrap.sh
```

2. Fill in `.env`:

- `CHARTINK_WEBHOOK_SECRET`
- `TRADINGVIEW_WEBHOOK_SECRET`
- `DHAN_WEBHOOK_URL`
- `DHAN_WEBHOOK_SECRET`
- `CLOUDFLARE_TUNNEL_TOKEN`

Notes:

- `DHAN_WEBHOOK_SECRET` is optional.
- `TRADINGVIEW_WEBHOOK_SECRET` is only needed if TradingView posts to this app.
- `CLOUDFLARE_TUNNEL_TOKEN` is only needed if ChartInk or TradingView must reach your local machine over the internet.

3. Fill in `runtime/connector_config.json` from the example and add your actual ChartInk screen URLs.

4. Start the API:

```bash
./scripts/run_api.sh
```

5. Start the worker:

```bash
./scripts/run_worker.sh
```

6. Start the frontend:

```bash
./scripts/run_frontend.sh
```

7. Start the Cloudflare tunnel if you want live webhooks to hit the local receiver:

```bash
./scripts/run_tunnel.sh
```

## Manual gate

No candidate should trade automatically until all four approval fields are true:

- `fundamentals_ok`
- `peer_pe_ok`
- `story_ok`
- `manual_approval`

The dashboard approval action sets those flags and marks the candidate as `approved`. Watchlist sync then exports the approved names into:

- `SWING_LEADERS_LIVE`
- `SWING_IPO_LIVE`

## Worker jobs

Run a single job:

```bash
source .venv/bin/activate
python -m worker.scheduler run-once chartink
python -m worker.scheduler run-once enrich
python -m worker.scheduler run-once watchlists
```

Import a manually exported ChartInk CSV:

```bash
source .venv/bin/activate
python -m worker.import_chartink_csv "/absolute/path/to/export.csv" --track leaders_52wh --scan-name "Backtest 52 weeks high"
```

Use `--track recent_ipo` for IPO exports. Imported rows are marked `review_ready` by default.

Run the scheduler loop:

```bash
python -m worker.scheduler serve
```

Default schedule:

- `18:10` ChartInk scan capture
- `18:20` Screener and Chittorgarh enrichment
- `09:00` TradingView watchlist sync

## TradingView and Dhan

- The Pine scripts emit structured JSON alerts matching the backend webhook schema.
- If TradingView posts directly to Dhan, this app will not see those entry/exit alerts unless you route them through an intermediate receiver first.
- The backend validates:
  - secret
  - duplicate checksum
  - approval gate
  - market hours
  - max open positions
  - max positions per track
  - re-entry cooldown
  - global kill switch
- If `PAPER_TRADING=true`, Dhan forwarding is skipped but the alert still updates local state.
- If `DHAN_WEBHOOK_URL` is configured and `PAPER_TRADING=false`, the backend forwards TradingView alerts to Dhan.
- If you instead set the Dhan webhook URL directly in TradingView, this app becomes a research/watchlist system rather than the execution router.

## Browser automation notes

- Playwright browser profiles live under `runtime/browser_profiles/`.
- The connector implementations are meant to run against your logged-in sessions.
- ChartInk, Screener, Chittorgarh, and TradingView selectors are intentionally conservative and may need tuning after first live use.

## Tests

```bash
source .venv/bin/activate
python -m unittest discover -s tests
```
