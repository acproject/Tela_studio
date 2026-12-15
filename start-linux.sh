#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

GPU_ID="${TELA_GPU:-0}"
PORT_EXPLICIT=0
ARGS=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --gpu)
      GPU_ID="${2:?--gpu requires a number}"
      shift 2
      ;;
    --port)
      export TELA_PORT="${2:?--port requires a number}"
      PORT_EXPLICIT=1
      shift 2
      ;;
    *)
      ARGS+=("$1")
      shift
      ;;
  esac
done
if ! [[ "$GPU_ID" =~ ^[0-9]+$ ]]; then
  echo "--gpu must be a non-negative CUDA device index" >&2
  exit 2
fi
export TELA_GPU="$GPU_ID"
if [[ "$GPU_ID" != "0" || -n "${TELA_STUDIO_STATE_DIR:-}" ]]; then
  export TELA_STUDIO_STATE_DIR="${TELA_STUDIO_STATE_DIR:-$ROOT_DIR/.gpu-instances/gpu$GPU_ID}"
  if [[ "$PORT_EXPLICIT" == "0" && -z "${TELA_PORT:-}" ]]; then
    export TELA_PORT="$((17860 + GPU_ID))"
  fi
fi
mkdir -p "${TELA_STUDIO_STATE_DIR:-$ROOT_DIR}"

if [[ -z "${PYTHON_BIN:-}" ]]; then
  for cand in python3.12 python3.13 python3.11 python3.10 python3.9 python3; do
    if command -v "$cand" >/dev/null 2>&1; then
      PYTHON_BIN="$cand"
      break
    fi
  done
fi
if [[ -z "${PYTHON_BIN:-}" ]]; then
  echo "Python 3.9+ is required. Install python3 and python3-venv first." >&2
  exit 1
fi
if ! "$PYTHON_BIN" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)'; then
  echo "Python 3.9+ is required (found: $PYTHON_BIN)." >&2
  exit 1
fi

if [[ ! -x .venv/bin/python ]]; then
  "$PYTHON_BIN" -m venv .venv
fi
PY=.venv/bin/python

if ! "$PY" -c 'import fastapi, uvicorn, multipart, requests, PIL, modelscope, huggingface_hub' >/dev/null 2>&1; then
  "$PY" -m pip install --upgrade pip
  "$PY" -m pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple \
    || "$PY" -m pip install -r requirements.txt
fi

export PYTHONUTF8=1
export PYTHONIOENCODING=utf-8
export PYTHONPATH="$ROOT_DIR${PYTHONPATH:+:$PYTHONPATH}"
exec "$PY" "$ROOT_DIR/run_tela.py" "${ARGS[@]}"
