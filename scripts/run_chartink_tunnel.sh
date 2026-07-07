#!/bin/bash
set -euo pipefail

ROOT="/Users/sajal/Documents/AlgoPine"
NGROK="/opt/homebrew/bin/ngrok"
LOCAL_URL="${ALGOPINE_CHARTINK_LOCAL_URL:-http://127.0.0.1:8000}"
PUBLIC_URL="${ALGOPINE_CHARTINK_PUBLIC_URL:-https://objectively-unerect-veda.ngrok-free.dev}"

if [ ! -x "$NGROK" ]; then
  NGROK="/usr/local/bin/ngrok"
fi

if [ ! -x "$NGROK" ]; then
  echo "ngrok is not installed" >&2
  exit 1
fi

mkdir -p "$ROOT/data/chartink_watchlists"
exec "$NGROK" http "$LOCAL_URL" --url "$PUBLIC_URL" --log=stdout
