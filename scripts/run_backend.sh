#!/bin/bash
set -euo pipefail

ROOT="/Users/sajal/Documents/AlgoPine"
PYTHON="/Users/sajal/AlgoPine/.venv/bin/python"
PORT="${ALGOPINE_PORT:-8000}"

cd "$ROOT"
export PYTHONPATH="$ROOT${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONUNBUFFERED=1
export PYDANTIC_DISABLE_PLUGINS=1
export ALGOPINE_WATCHLIST_APPLY_TO_TRADINGVIEW="${ALGOPINE_WATCHLIST_APPLY_TO_TRADINGVIEW:-1}"

while true; do
  set +e
  "$PYTHON" -m uvicorn algopine_platform.api:create_app --factory --host 127.0.0.1 --port "$PORT"
  status=$?
  set -e
  echo "$(date -u '+%Y-%m-%dT%H:%M:%SZ') backend exited with status $status; restarting in 2s" >&2
  sleep 2
done
