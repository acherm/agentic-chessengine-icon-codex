#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
SRC="$ROOT_DIR/src/icon_chess.icn"
OUT_DIR="$ROOT_DIR/build"
OUT_BIN="$OUT_DIR/icon_chess"

mkdir -p "$OUT_DIR"

if command -v icont >/dev/null 2>&1; then
  echo "[build] using icont"
  icont -s -o "$OUT_BIN" "$SRC"
elif command -v unicon >/dev/null 2>&1; then
  echo "[build] using unicon"
  unicon -s -o "$OUT_BIN" "$SRC"
else
  echo "Error: no Icon compiler found (need 'icont' or 'unicon')." >&2
  echo "Install Icon/Unicon, then re-run this script." >&2
  exit 1
fi

echo "[build] output: $OUT_BIN"
