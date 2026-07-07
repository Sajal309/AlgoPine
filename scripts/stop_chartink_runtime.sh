#!/bin/bash
set -euo pipefail

ROOT="/Users/sajal/Documents/AlgoPine"
LOG_DIR="$ROOT/data/chartink_watchlists"
RUNTIME_PID_FILE="$LOG_DIR/tradingview-runtime.pid"
LEGACY_WORKER_PID_FILE="$LOG_DIR/watchlist-worker.pid"
WORKER_PID_FILE="$LOG_DIR/chartink-tv-orchestrator.pid"

stop_pid_file() {
  local pid_file="$1"
  if [ ! -f "$pid_file" ]; then
    return 0
  fi
  local pid
  pid="$(cat "$pid_file" 2>/dev/null || true)"
  if [ -n "${pid:-}" ] && kill -0 "$pid" >/dev/null 2>&1; then
    kill "$pid" >/dev/null 2>&1 || true
  fi
  rm -f "$pid_file"
}

stop_pid_file "$WORKER_PID_FILE"
stop_pid_file "$LEGACY_WORKER_PID_FILE"
stop_pid_file "$RUNTIME_PID_FILE"
