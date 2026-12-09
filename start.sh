#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$PROJECT_ROOT"

PORT=8000
FRONTEND_PORT=5190
HOST_ADDR="127.0.0.1"
DEV_MODE=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --port) PORT="$2"; shift 2 ;;
    --frontend-port) FRONTEND_PORT="$2"; shift 2 ;;
    --host) HOST_ADDR="$2"; shift 2 ;;
    --dev) DEV_MODE=1; shift ;;
    -h|--help)
      echo "Usage: bash start.sh [--host 127.0.0.1] [--port 8000] [--dev] [--frontend-port 5190]"
      exit 0
      ;;
    *) echo "Unknown option: $1"; exit 1 ;;
  esac
done

PYTHON_EXE=""
if [[ -f ".runtime/install_meta.json" ]]; then
  if command -v python3 >/dev/null 2>&1; then
    PYTHON_EXE="$(python3 -c "import json; print(json.load(open('.runtime/install_meta.json', encoding='utf-8-sig')).get('python_exe',''))" 2>/dev/null || true)"
  else
    PYTHON_EXE="$(sed -n 's/.*"python_exe"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' .runtime/install_meta.json | head -n 1 || true)"
  fi
fi

if [[ -z "$PYTHON_EXE" || ! -x "$PYTHON_EXE" ]]; then
  for cand in \
    "$PROJECT_ROOT/.venv/bin/python" \
    "$HOME/miniconda3/envs/docverify-gpu/bin/python" \
    "$HOME/anaconda3/envs/docverify-gpu/bin/python" \
    "$HOME/miniforge3/envs/docverify-gpu/bin/python" \
    "/opt/conda/envs/docverify-gpu/bin/python"; do
    if [[ -x "$cand" ]]; then
      PYTHON_EXE="$cand"
      break
    fi
  done
fi

if [[ -z "$PYTHON_EXE" || ! -x "$PYTHON_EXE" ]]; then
  PYTHON_EXE="$(command -v python3 || command -v python || true)"
fi

[[ -n "$PYTHON_EXE" && -x "$PYTHON_EXE" ]] || { echo "[ERROR] Python environment not found. Run 'bash install.sh' first."; exit 1; }

export PATH="$(dirname "$PYTHON_EXE"):$PATH"
export PYTHONUTF8=1
export PYTHONPATH="$PROJECT_ROOT"

echo "[INFO] Using Python: $PYTHON_EXE"
if [[ ! -f .env ]]; then
  "$PYTHON_EXE" scripts/init_env.py
fi

if [[ "$DEV_MODE" -eq 0 && ! -f "frontend/dist/index.html" ]]; then
  echo "[WARN] frontend/dist/index.html missing; falling back to --dev mode."
  DEV_MODE=1
fi

if [[ "$DEV_MODE" -eq 0 ]]; then
  export DOC_VERIFICATION_SERVE_FRONTEND=1
  echo "[INFO] Starting single-port app at http://${HOST_ADDR}:${PORT}/overview"
  exec "$PYTHON_EXE" -m uvicorn api.app:APP --host "$HOST_ADDR" --port "$PORT"
else
  command -v npm >/dev/null 2>&1 || { echo "[ERROR] frontend/dist/index.html missing and npm not found."; exit 1; }
  export DOC_VERIFICATION_SERVE_FRONTEND=0
  "$PYTHON_EXE" -m uvicorn api.app:APP --host "$HOST_ADDR" --port "$PORT" &
  API_PID=$!
  trap 'kill "$API_PID" 2>/dev/null || true' EXIT
  echo "[INFO] Backend PID=$API_PID on http://${HOST_ADDR}:${PORT}"
  echo "[INFO] Starting Vite dev server on http://${HOST_ADDR}:${FRONTEND_PORT}/overview"
  cd frontend && npm run dev -- --host "$HOST_ADDR" --port "$FRONTEND_PORT"
fi
