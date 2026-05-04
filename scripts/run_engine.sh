#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
BIN="$ROOT_DIR/build/icon_chess"

if [[ ! -x "$BIN" ]]; then
  "$ROOT_DIR/scripts/build_engine.sh"
fi

exec "$BIN" "$@"
