#!/bin/zsh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"

python3 -m venv "$ROOT/.venv"
"$ROOT/.venv/bin/pip" install --upgrade pip
"$ROOT/.venv/bin/pip" install -e "$ROOT[dev]"
"$ROOT/.venv/bin/playwright" install chromium

if [[ ! -f "$ROOT/.env" ]]; then
  cp "$ROOT/.env.example" "$ROOT/.env"
fi

if [[ ! -f "$ROOT/runtime/connector_config.json" ]]; then
  cp "$ROOT/runtime/connector_config.example.json" "$ROOT/runtime/connector_config.json"
fi

echo "Bootstrap complete."

