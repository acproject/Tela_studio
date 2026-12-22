#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

if [[ -f "$ROOT_DIR/studio/bootstrap.sh" ]]; then
  chmod +x "$ROOT_DIR/studio/bootstrap.sh" 2>/dev/null || true
  exec bash "$ROOT_DIR/studio/bootstrap.sh" "$@"
fi

echo "[Tela Studio v0.5.6] Missing studio/bootstrap.sh" >&2
exit 1
