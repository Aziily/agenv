#!/usr/bin/env bash
# Zero-pollution Conda-style one-command installer for this agpkg package.
# Installs strictly into $AGPKG_HOME/envs/<name>/ without touching ~/.claude,
# ~/.codex, ~/.dsh, ~/.gemini, or global Python.
# Usage: bash install.sh [--dry-run] [--force] [--json]
set -euo pipefail

PKG_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if command -v agpkg >/dev/null 2>&1; then
  exec agpkg install "${PKG_DIR}" "$@"
elif command -v uv >/dev/null 2>&1; then
  exec uv run agpkg install "${PKG_DIR}" "$@"
else
  echo "[ERROR] Neither 'agpkg' nor 'uv' found on PATH. Install uv or agpkg first." >&2
  exit 127
fi
