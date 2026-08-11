#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

if [[ ! -f .env ]]; then
  echo "Missing $ROOT_DIR/.env" >&2
  exit 1
fi

export PATH="$HOME/.local/bin:$PATH"

npm --prefix frontend install
npm --prefix frontend run build
uv sync --frozen --extra dev

sudo systemctl restart stackpilot.service

port="$(sed -n 's/^STACKPILOT_HTTP_PORT=//p' .env | tail -n 1)"
if [[ ! "$port" =~ ^[0-9]+$ ]]; then
  echo "Invalid STACKPILOT_HTTP_PORT in $ROOT_DIR/.env" >&2
  exit 1
fi

for _ in {1..10}; do
  if curl -fsS "http://127.0.0.1:$port/api/health"; then
    echo
    systemctl --no-pager --full status stackpilot.service | sed -n '1,12p'
    exit 0
  fi
  sleep 2
done

sudo journalctl -u stackpilot.service -n 30 --no-pager >&2
exit 1
