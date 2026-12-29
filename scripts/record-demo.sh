#!/usr/bin/env bash
# Re-record assets/proxydrift-demo.gif from the real CLI and report.html.
#
#   scripts/record-demo.sh [output.gif]
#
# The script runs `uv run --frozen proxydrift --version` and
# `uv run --frozen proxydrift demo` (with model keys unset so the recorded run
# is key-free and deterministic), then renders the terminal transcript and the
# generated report.html into an animated GIF.
#
# Requirements:
#   - uv (the repo's locked Python environment supplies Pillow and proxydrift)
#   - node + Playwright for Node.js (`npm install -g playwright` and
#     `npx playwright install chromium`); the script looks for `playwright`
#     on NODE_PATH, `npm root -g`, and the Homebrew global module directory.
set -euo pipefail

REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
OUT="${1:-$REPO_DIR/assets/proxydrift-demo.gif}"
case "$OUT" in
  /*) ;;
  *) OUT="$REPO_DIR/$OUT" ;;
esac

unset ZHIPU_API_KEY DEEPSEEK_API_KEY PROXYDRIFT_LLM_PROVIDER

cd "$REPO_DIR"
uv run --frozen python scripts/record_demo.py "$OUT"
