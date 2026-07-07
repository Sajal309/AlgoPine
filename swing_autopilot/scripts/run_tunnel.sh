#!/bin/zsh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
if [[ ! -f "$ROOT/.env" ]]; then
  echo "Missing .env" >&2
  exit 1
fi

TOKEN="$(grep '^CLOUDFLARE_TUNNEL_TOKEN=' "$ROOT/.env" | sed 's/^CLOUDFLARE_TUNNEL_TOKEN=//')"
if [[ -z "$TOKEN" ]]; then
  echo "Missing CLOUDFLARE_TUNNEL_TOKEN in .env" >&2
  exit 1
fi

cloudflared tunnel run --token "$TOKEN"

