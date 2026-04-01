#!/bin/zsh
set -euo pipefail

ROOT="/Users/sajal/Documents/AlgoPine"
CONFIG="$ROOT/india_momentum/local.toml"
MODE="${1:-}"

if [[ -z "$MODE" ]]; then
  echo "usage: $0 <scan|paper>" >&2
  exit 64
fi

cd "$ROOT"
mkdir -p "$ROOT/logs/india_momentum"

weekday="$(date +%u)"
if [[ "$weekday" -ge 6 ]]; then
  echo "Skipping $MODE on weekend"
  exit 0
fi

case "$MODE" in
  scan)
    /usr/bin/env python3 -m india_momentum.cli --config "$CONFIG" backfill-daily --from today --to today
    /usr/bin/env python3 -m india_momentum.cli --config "$CONFIG" scan --date today
    ;;
  paper)
    /usr/bin/env python3 -m india_momentum.cli --config "$CONFIG" paper --date today
    ;;
  *)
    echo "unknown mode: $MODE" >&2
    exit 64
    ;;
esac
