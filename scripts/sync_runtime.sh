#!/usr/bin/env zsh
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
RUNTIME_DIR="${AUTOBOTS_HOME:-$HOME/.autobots}/runtime"

mkdir -p "$RUNTIME_DIR/frontend"

cp "$ROOT_DIR/pyproject.toml" "$RUNTIME_DIR/pyproject.toml"
if [ -f "$ROOT_DIR/README.md" ]; then
  cp "$ROOT_DIR/README.md" "$RUNTIME_DIR/README.md"
fi

rm -rf "$RUNTIME_DIR/backend"
cp -R "$ROOT_DIR/backend" "$RUNTIME_DIR/backend"

if [ -d "$ROOT_DIR/docs" ]; then
  rm -rf "$RUNTIME_DIR/docs"
  cp -R "$ROOT_DIR/docs" "$RUNTIME_DIR/docs"
fi

if [ -d "$ROOT_DIR/frontend/dist" ]; then
  rm -rf "$RUNTIME_DIR/frontend/dist"
  cp -R "$ROOT_DIR/frontend/dist" "$RUNTIME_DIR/frontend/dist"
fi

find "$RUNTIME_DIR" -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true

echo "Synced Autobots runtime to $RUNTIME_DIR (without modifying /Applications/Autobots.app)."
