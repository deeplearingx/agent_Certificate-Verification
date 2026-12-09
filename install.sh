#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$PROJECT_ROOT"

ENV_TYPE="auto"
ENV_NAME="docverify-gpu"
MODE="auto"
PIP_INDEX=""
SKIP_FRONTEND=0
REBUILD_FRONTEND=0
SKIP_ENV_CHECK=0
CHECK_ONLY=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --env-type) ENV_TYPE="$2"; shift 2 ;;
    --env-name) ENV_NAME="$2"; shift 2 ;;
    --mode) MODE="$2"; shift 2 ;;
    --pip-index) PIP_INDEX="$2"; shift 2 ;;
    --skip-frontend) SKIP_FRONTEND=1; shift ;;
    --rebuild-frontend) REBUILD_FRONTEND=1; shift ;;
    --skip-env-check) SKIP_ENV_CHECK=1; shift ;;
    --check-only) CHECK_ONLY=1; shift ;;
    -h|--help)
      echo "Usage: bash install.sh [--env-type auto|conda|venv] [--env-name NAME] [--mode auto|gpu|cpu] [--pip-index URL] [--skip-frontend] [--rebuild-frontend] [--check-only]"
      exit 0
      ;;
    *) echo "Unknown option: $1"; exit 1 ;;
  esac
done

find_conda() {
  if [[ -n "${CONDA_EXE:-}" && -x "${CONDA_EXE}" ]]; then
    echo "$CONDA_EXE"
    return
  fi
  if command -v conda >/dev/null 2>&1; then
    command -v conda
    return
  fi
  for p in \
    "$HOME/miniconda3/bin/conda" \
    "$HOME/anaconda3/bin/conda" \
    "$HOME/miniforge3/bin/conda" \
    "/opt/conda/bin/conda"; do
    if [[ -x "$p" ]]; then
      echo "$p"
      return
    fi
  done
}

find_python311() {
  for cand in python3.11 python3 python; do
    local bin
    bin="$(command -v "$cand" 2>/dev/null || true)"
    if [[ -n "$bin" && -x "$bin" ]]; then
      local ver
      ver="$("$bin" -c 'import sys; print(f"{sys.version_info[0]}.{sys.version_info[1]}")' 2>/dev/null || true)"
      if [[ "$ver" == "3.11" || "$ver" == "3.10" ]]; then
        echo "$bin"
        return
      fi
    fi
  done
}

CONDA_BIN="$(find_conda || true)"
PY_BIN="$(find_python311 || true)"
NODE_BIN="$(command -v node || true)"
NPM_BIN="$(command -v npm || true)"

if [[ "$MODE" == "auto" ]]; then
  if command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi -L >/dev/null 2>&1; then
    MODE="gpu"
  else
    MODE="cpu"
  fi
fi

if [[ "$ENV_TYPE" == "auto" ]]; then
  if [[ -n "$CONDA_BIN" ]]; then
    ENV_TYPE="conda"
  elif [[ -n "$PY_BIN" ]]; then
    ENV_TYPE="venv"
  else
    ENV_TYPE="missing"
  fi
fi

echo "[INFO] EnvType=$ENV_TYPE ($ENV_NAME), Mode=$MODE"
if [[ "$CHECK_ONLY" -eq 1 ]]; then
  echo "[INFO] Conda=${CONDA_BIN:-none}, Python(3.10/3.11)=${PY_BIN:-none}, Node=${NODE_BIN:-none}"
  echo "[INFO] models/config.json exists: $(test -f models/config.json && echo yes || echo no)"
  echo "[INFO] frontend/dist/index.html exists: $(test -f frontend/dist/index.html && echo yes || echo no)"
  echo "[INFO] vector_db/cnas_calibration exists: $(test -f vector_db/cnas_calibration/chroma.sqlite3 && echo yes || echo no)"
  [[ "$ENV_TYPE" != "missing" ]] || { echo "[FAIL] Need Conda or Python 3.11"; exit 1; }
  echo "[OK] Preflight passed."
  exit 0
fi

[[ "$ENV_TYPE" != "missing" ]] || { echo "[FAIL] Conda or Python 3.11 not found. Please install Miniconda3 or Python 3.11 first."; exit 1; }

if [[ "$ENV_TYPE" == "conda" ]]; then
  ENV_PREFIX="$("$CONDA_BIN" env list | awk -v name="$ENV_NAME" '$1==name {print $NF; exit}')"
  if [[ -z "$ENV_PREFIX" ]]; then
    echo "[INFO] Creating conda env $ENV_NAME (python=3.11)..."
    "$CONDA_BIN" create -n "$ENV_NAME" python=3.11 -y
    ENV_PREFIX="$("$CONDA_BIN" env list | awk -v name="$ENV_NAME" '$1==name {print $NF; exit}')"
  fi
  TARGET_PYTHON="$ENV_PREFIX/bin/python"
else
  VENV_DIR="$PROJECT_ROOT/.venv"
  if [[ ! -x "$VENV_DIR/bin/python" ]]; then
    echo "[INFO] Creating venv at $VENV_DIR..."
    "$PY_BIN" -m venv "$VENV_DIR"
  fi
  TARGET_PYTHON="$VENV_DIR/bin/python"
fi

export PATH="$(dirname "$TARGET_PYTHON"):$PATH"
export PYTHONUTF8=1
export PYTHONPATH="$PROJECT_ROOT"

PIP_INDEX_ARGS=()
if [[ -n "$PIP_INDEX" ]]; then
  PIP_INDEX_ARGS=(-i "$PIP_INDEX")
fi

"$TARGET_PYTHON" -m pip install --upgrade pip wheel "${PIP_INDEX_ARGS[@]}" || true

if [[ "$MODE" == "cpu" ]]; then
  TMP_REQ="$(mktemp)"
  trap 'rm -f "$TMP_REQ"' EXIT
  grep -Ev '^\s*(--extra-index-url\s+https://download\.pytorch\.org|lmdeploy==|triton-windows==)' requirements.txt \
    | sed -e 's/torch==2\.8\.0+cu126/torch==2.8.0/' \
          -e 's/torchvision==0\.23\.0+cu126/torchvision==0.23.0/' > "$TMP_REQ"
  "$TARGET_PYTHON" -m pip install -r "$TMP_REQ" "${PIP_INDEX_ARGS[@]}"
else
  "$TARGET_PYTHON" -m pip install -r requirements.txt "${PIP_INDEX_ARGS[@]}"
fi

mkdir -p .runtime
"$TARGET_PYTHON" scripts/init_env.py --extract-models

if [[ "$SKIP_FRONTEND" -eq 1 ]]; then
  echo "[INFO] Skipped frontend build (--skip-frontend)."
elif [[ -f "frontend/dist/index.html" && "$REBUILD_FRONTEND" -eq 0 ]]; then
  echo "[OK] Reusing prebuilt frontend/dist/index.html (pass --rebuild-frontend to rebuild)."
elif [[ -n "$NODE_BIN" && -n "$NPM_BIN" ]]; then
  (cd frontend && (npm ci || npm install) && npm run build)
else
  echo "[WARN] Node.js / npm not found and frontend/dist/index.html is missing."
fi

"$TARGET_PYTHON" - "$ENV_TYPE" "$ENV_NAME" "$MODE" "$TARGET_PYTHON" <<'PY'
import datetime, json, sys
from pathlib import Path
Path(".runtime/install_meta.json").write_text(json.dumps({
    "installed_at": datetime.datetime.now().isoformat(),
    "env_type": sys.argv[1],
    "env_name": sys.argv[2],
    "mode": sys.argv[3],
    "python_exe": sys.argv[4],
}, ensure_ascii=False, indent=2), encoding="utf-8")
PY

if [[ "$SKIP_ENV_CHECK" -eq 0 ]]; then
  "$TARGET_PYTHON" scripts/check_env.py || echo "[WARN] Environment diagnostics reported missing optional/config items (see above)."
fi
