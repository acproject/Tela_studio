#!/usr/bin/env bash
# Tela Studio v0.5.7 Linux Bootstrap & Launcher
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$ROOT_DIR"

export PYTHONUTF8=1
export PYTHONIOENCODING=utf-8
export TELA_ROOT_DIR="$ROOT_DIR"

# Auto-create top-level convenience launcher on Linux release-zip installs
# (kept outside the zip root so pre-v0.5.4 self-updaters never reject the archive).
if [[ ! -f "$ROOT_DIR/启动Tela创作中台.sh" ]]; then
  cat >"$ROOT_DIR/启动Tela创作中台.sh" <<'EOF' || true
#!/usr/bin/env bash
set -euo pipefail
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec bash "$ROOT_DIR/studio/bootstrap.sh" "$@"
EOF
  chmod +x "$ROOT_DIR/启动Tela创作中台.sh" 2>/dev/null || true
fi

echo "============================================================"
echo "  Tela Studio v0.5.7 (Linux Beta)"
echo "============================================================"

is_working_python() {
  local exe="$1"
  [[ -n "$exe" && -x "$exe" ]] || return 1
  "$exe" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)" >/dev/null 2>&1
}

find_python() {
  local cand
  for cand in \
    "$ROOT_DIR/.venv/bin/python" \
    "$ROOT_DIR/venv/bin/python" \
    "$(command -v python3.13 2>/dev/null || true)" \
    "$(command -v python3.12 2>/dev/null || true)" \
    "$(command -v python3.11 2>/dev/null || true)" \
    "$(command -v python3.10 2>/dev/null || true)" \
    "$(command -v python3.9 2>/dev/null || true)" \
    "$(command -v python3 2>/dev/null || true)" \
    "$(command -v python 2>/dev/null || true)"; do
    if is_working_python "$cand"; then
      echo "$cand"
      return 0
    fi
  done
  return 1
}

find_tela_bin() {
  local cand
  for cand in \
    "$ROOT_DIR/bin/tela" \
    "$ROOT_DIR/bin/tela-linux-x86_64-cu134/tela" \
    "$ROOT_DIR/bin/tela-linux-x86_64-cu128/tela" \
    "$ROOT_DIR/bin/tela-linux-x86_64/tela" \
    "$ROOT_DIR/bin/tela/tela" \
    "$ROOT_DIR/tela-linux-x86_64-cu134/tela" \
    "$ROOT_DIR/tela-linux-x86_64-cu128/tela" \
    "$ROOT_DIR/tela-linux-x86_64/tela" \
    "$ROOT_DIR/tela/tela"; do
    if [[ -f "$cand" ]]; then
      echo "$cand"
      return 0
    fi
  done
  if command -v tela >/dev/null 2>&1; then
    command -v tela
    return 0
  fi
  return 1
}

PY_EXE="$(find_python || true)"
if [[ -z "$PY_EXE" ]]; then
  echo "[Error] Python 3.9+ (including python3.13) was not found in PATH." >&2
  exit 1
fi
echo "[Python] $PY_EXE"

if [[ -d "$ROOT_DIR/.deps" ]]; then
  export PYTHONPATH="$ROOT_DIR/.deps:$ROOT_DIR${PYTHONPATH:+:$PYTHONPATH}"
else
  export PYTHONPATH="$ROOT_DIR${PYTHONPATH:+:$PYTHONPATH}"
fi

deps_ok() {
  "$PY_EXE" -c "import fastapi, uvicorn, multipart, requests, PIL" >/dev/null 2>&1
}

if ! deps_ok; then
  echo "[Deps] Installing Tela Studio Python dependencies (fastapi, uvicorn, python-multipart, requests, pillow)..."
  mkdir -p "$ROOT_DIR/.deps"
  if "$PY_EXE" -m pip --version >/dev/null 2>&1; then
    if ! "$PY_EXE" -m pip install --upgrade --target "$ROOT_DIR/.deps" \
      fastapi uvicorn python-multipart requests "pillow>=10.0.0" -i https://pypi.tuna.tsinghua.edu.cn/simple --no-warn-script-location; then
      "$PY_EXE" -m pip install --upgrade --target "$ROOT_DIR/.deps" \
        fastapi uvicorn python-multipart requests "pillow>=10.0.0" --no-warn-script-location
    fi
    export PYTHONPATH="$ROOT_DIR/.deps:$ROOT_DIR${PYTHONPATH:+:$PYTHONPATH}"
  fi
fi

if ! deps_ok; then
  if [[ ! -d "$ROOT_DIR/.venv" ]]; then
    "$PY_EXE" -m venv "$ROOT_DIR/.venv"
  fi
  PY_EXE="$ROOT_DIR/.venv/bin/python"
  "$PY_EXE" -m pip install --upgrade fastapi uvicorn python-multipart requests "pillow>=10.0.0"
fi

if ! deps_ok; then
  echo "[Error] Required Python packages (fastapi, uvicorn, python-multipart, requests, PIL) failed to load." >&2
  exit 1
fi

TELA_BIN="$(find_tela_bin || true)"
if [[ -n "$TELA_BIN" ]]; then
  chmod +x "$TELA_BIN" 2>/dev/null || true
  TELA_DIR="$(dirname "$TELA_BIN")"
  for lib_cand in "$TELA_DIR" "$TELA_DIR/lib" "$TELA_DIR/lib64"; do
    if [[ -d "$lib_cand" ]]; then
      export LD_LIBRARY_PATH="$lib_cand${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
    fi
  done
  echo "[Tela] $TELA_BIN"
else
  echo "[Warn] tela Linux binary not found yet (searched bin/tela, tela-linux-x86_64-cu134, tela-linux-x86_64-cu128, tela-linux-x86_64, tela)."
fi

exec "$PY_EXE" "$ROOT_DIR/run_tela.py" "$@"
