#!/bin/bash
set -euo pipefail

FORCE_RESTART=0
PORT="9222"
for arg in "$@"; do
  case "$arg" in
    --force)
      FORCE_RESTART=1
      ;;
    *)
      PORT="$arg"
      ;;
  esac
done
APP=""
LOG_FILE="/tmp/algopine-tradingview-debug.log"

LOCATIONS=(
  "/Applications/TradingView.app/Contents/MacOS/TradingView"
  "$HOME/Applications/TradingView.app/Contents/MacOS/TradingView"
)

for loc in "${LOCATIONS[@]}"; do
  if [ -f "$loc" ]; then
    APP="$loc"
    break
  fi
done

if [ -z "$APP" ]; then
  APP=$(find /Applications "$HOME/Applications" -name "TradingView.app" -maxdepth 2 2>/dev/null | head -1 || true)
  if [ -n "$APP" ]; then
    APP="$APP/Contents/MacOS/TradingView"
  fi
fi

if [ -z "$APP" ] || [ ! -f "$APP" ]; then
  echo "TradingView binary not found" >&2
  exit 1
fi

if [ -f "/Users/sajal/Documents/AlgoPine/scripts/repair_tradingview_profile.py" ]; then
  /Library/Frameworks/Python.framework/Versions/3.14/bin/python3 "/Users/sajal/Documents/AlgoPine/scripts/repair_tradingview_profile.py" >/dev/null 2>&1 || true
fi

if [ "$FORCE_RESTART" -eq 0 ] && curl -sf "http://127.0.0.1:${PORT}/json/version" >/dev/null 2>&1; then
  echo "CDP already ready on ${PORT}"
  exit 0
fi

USER_DATA_DIR="/Users/sajal/Library/Application Support/TradingView_port_${PORT}"
if [ ! -d "$USER_DATA_DIR" ]; then
  echo "Syncing profile for port ${PORT}..."
  mkdir -p "$USER_DATA_DIR"
  cp -R "/Users/sajal/Library/Application Support/TradingView/" "$USER_DATA_DIR/" >/dev/null 2>&1 || true
fi

PID_PORT=$(lsof -t -i :${PORT} 2>/dev/null || true)
if [ -n "$PID_PORT" ]; then
  kill -9 $PID_PORT >/dev/null 2>&1 || true
fi
PID_TO_KILL=$(ps aux | grep -v grep | grep "TradingView" | grep "\--remote-debugging-port=${PORT}" | awk '{print $2}' || true)
if [ -n "$PID_TO_KILL" ]; then
  kill -9 $PID_TO_KILL >/dev/null 2>&1 || true
fi
sleep 2

export ELECTRON_EXTRA_LAUNCH_ARGS="--remote-debugging-port=${PORT} --user-data-dir=${USER_DATA_DIR}"
nohup "$APP" "--remote-debugging-port=${PORT}" "--user-data-dir=${USER_DATA_DIR}" >"$LOG_FILE" 2>&1 &
TV_PID=$!
NODE_BIN="/opt/homebrew/bin/node"
if [ ! -x "$NODE_BIN" ]; then
  NODE_BIN="/usr/local/bin/node"
fi
if [ ! -x "$NODE_BIN" ]; then
  NODE_BIN="node"
fi

for _ in $(seq 1 25); do
  if curl -sf "http://127.0.0.1:${PORT}/json/list" | grep -q "tradingview.com/chart" 2>/dev/null; then
    osascript >/dev/null 2>&1 <<'OSA' || true
tell application "System Events"
  tell process "TradingView"
    set frontmost to true
    try
      set position of window 1 to {40, 40}
      set size of window 1 to {1600, 1000}
    end try
  end tell
end tell
OSA
    echo "CDP ready on ${PORT} (pid ${TV_PID})"
    exit 0
  fi
  if curl -sf "http://127.0.0.1:${PORT}/json/list" >/dev/null 2>&1; then
    "$NODE_BIN" "/Users/sajal/Documents/AlgoPine/scripts/open_tradingview_chart_tab.mjs" "${PORT}" >/dev/null 2>&1 || true
  fi
  if ! kill -0 "$TV_PID" >/dev/null 2>&1; then
    echo "TradingView exited before CDP became ready. Log: $LOG_FILE" >&2
    exit 1
  fi
  sleep 1
done

echo "TradingView launched but CDP did not stay available. Log: $LOG_FILE" >&2
exit 1
