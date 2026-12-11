#!/usr/bin/env bash
# Inicio no Render: primeiro plano, porta $PORT. Sem dados sinteticos.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT/backend"
export PYTHONPATH=.
export TITAN_CONNECT="${TITAN_CONNECT:-1}"
mkdir -p data
exec python3 -m uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8080}" --proxy-headers --forwarded-allow-ips='*'
