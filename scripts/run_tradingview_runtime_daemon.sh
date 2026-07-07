#!/bin/bash
set -euo pipefail

ROOT="/Users/sajal/Documents/AlgoPine"
PYTHON="/Library/Frameworks/Python.framework/Versions/3.14/bin/python3"

cd "$ROOT"
export PYTHONPATH="$ROOT${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONUNBUFFERED=1
export PYDANTIC_DISABLE_PLUGINS=1
export ALGOPINE_TRADINGVIEW_RUNTIME_AUTOSTART="${ALGOPINE_TRADINGVIEW_RUNTIME_AUTOSTART:-1}"

while true; do
  set +e
  "$PYTHON" "$ROOT/scripts/tradingview_runtime_daemon.py"
  status=$?
  set -e
  echo "$(date -u '+%Y-%m-%dT%H:%M:%SZ') TradingView runtime exited with status $status; restarting in 2s" >&2
  sleep 2
done
