#!/bin/bash
set -euo pipefail

ROOT="/Users/sajal/Documents/AlgoPine"
PYTHON="/Library/Frameworks/Python.framework/Versions/3.14/bin/python3"
LOG_DIR="$ROOT/data/chartink_watchlists"
WORKER_PID_FILE="$LOG_DIR/chartink-tv-orchestrator.pid"

mkdir -p "$LOG_DIR"
cd "$ROOT"
export PYTHONPATH="$ROOT${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONUNBUFFERED=1
export PYDANTIC_DISABLE_PLUGINS=1

start_if_needed() {
  local pid_file="$1"
  local log_file="$2"
  shift 2
  if [ -f "$pid_file" ]; then
    local existing_pid
    existing_pid="$(cat "$pid_file" 2>/dev/null || true)"
    if [ -n "${existing_pid:-}" ] && kill -0 "$existing_pid" >/dev/null 2>&1; then
      return 0
    fi
  fi
  nohup "$@" >>"$log_file" 2>&1 &
  echo $! >"$pid_file"
}

start_if_needed "$WORKER_PID_FILE" "$LOG_DIR/chartink-tv-orchestrator.manual.log" \
  "$PYTHON" "$ROOT/scripts/chartink_tv_orchestrator_worker.py"

echo "worker_pid=$(cat "$WORKER_PID_FILE")"
