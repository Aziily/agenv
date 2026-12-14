#!/usr/bin/env bash
# Zero-pollution Conda-style one-command installer for this agenv package.
# Installs strictly into $AGENV_HOME/envs/<name>/ without touching ~/.claude,
# ~/.codex, ~/.dsh, ~/.gemini, or global Python.
# Usage: bash install.sh [--dry-run] [--force] [--json]
set -euo pipefail

PKG_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if command -v agenv >/dev/null 2>&1; then
  exec agenv install "${PKG_DIR}" "$@"
elif command -v uv >/dev/null 2>&1; then
  exec uv run agenv install "${PKG_DIR}" "$@"
else
  echo "[ERROR] Neither 'agenv' nor 'uv' found on PATH. Install uv or agenv first." >&2
  exit 127
fi
