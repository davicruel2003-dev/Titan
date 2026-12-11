#!/usr/bin/env bash
# Sobe o TITAN VISION AI atrás de um proxy HTTPS.
# Uso: bash scripts/run.sh
# Porta: PORT=8080 (padrão). Host: 0.0.0.0.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT/backend"
export PYTHONPATH=.
export PORT="${PORT:-8080}"
export HOST="${HOST:-0.0.0.0}"
export TITAN_CONNECT="${TITAN_CONNECT:-1}"
mkdir -p data artifacts
if [[ ! -f data/m1.npz ]]; then
  echo "baixando candles públicos da XGlobal"
  python3 -m research.download
fi
if [[ ! -f artifacts/probabilidades-v1.json ]]; then
  echo "calculando probabilidades; o estudo anterior não é regravado"
  python3 -m research.run_probabilities
fi
if [[ -f data/titan.pid ]] && kill -0 "$(cat data/titan.pid)" 2>/dev/null; then
  echo "já em execução, pid $(cat data/titan.pid), porta ${PORT}"
  exit 0
fi
nohup python3 -m uvicorn app.main:app \
  --host "$HOST" \
  --port "$PORT" \
  --proxy-headers \
  --forwarded-allow-ips='*' \
  >> data/titan.log 2>&1 &
echo $! > data/titan.pid
echo "TITAN VISION AI escutando em ${HOST}:${PORT}, pid $(cat data/titan.pid)"
echo "Atrás de HTTPS, abra https://SEU-TUNEL/ no Chrome do Android."
