#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
ENGINE_PATH="${1:-$ROOT_DIR/build/icon_chess}"

if [[ ! -x "$ENGINE_PATH" ]]; then
  "$ROOT_DIR/scripts/build_engine.sh"
  ENGINE_PATH="$ROOT_DIR/build/icon_chess"
fi

python3 "$ROOT_DIR/scripts/run_matches.py" \
  --engine-path "$ENGINE_PATH" \
  --engine-name IconKnight \
  --opponent-elo 1320 1450 1600 \
  --games 40 \
  --tc 10+0.1 \
  --repeat \
  --output-dir "$ROOT_DIR/results"
