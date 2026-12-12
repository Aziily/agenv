#!/usr/bin/env bash
# agenv zero-pollution installer & project-local quickstart helper.
# Never modifies ~/.bashrc, ~/.profile, ~/.claude, ~/.gemini, ~/.codex, or ~/.dsh.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEFAULT_REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

EDITABLE_PATH=""
AGENV_HOME_DIR="${AGENV_HOME:-${HOME}/.agenv}"
INIT_TARGET=""
HARNESS_SPEC="auto"
DRY_RUN=0
CHECK_ONLY=0
INSTALL_MODE="venv"

usage() {
  cat <<'EOF'
Usage: bash scripts/install.sh [OPTIONS]

Zero-pollution installer for agenv (never edits ~/.bashrc or ~/.claude/~/.gemini/~/.codex/~/.dsh).

Options:
  --editable PATH      Install agenv in editable mode from a local checkout (default: current repo)
  --agenv-home DIR     Set AGENV_HOME directory (default: $AGENV_HOME or ~/.agenv)
  --init-target DIR    Initialize project-local bootloader files inside DIR (refuses $HOME)
  --harness SPEC       Harness selection: auto | all | comma list (claude,agy,codex,dsh)
  --mode MODE          Install mode: venv (isolated under AGENV_HOME) | tool (uv tool install)
  --dry-run            Print planned commands without modifying the filesystem or using network
  --check              Verify prerequisites (uv, git, python3, OS sandbox) and detected harnesses only
  -h, --help           Show this help message
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --editable)
      [[ $# -ge 2 ]] || { echo "Error: --editable requires a PATH argument" >&2; exit 2; }
      EDITABLE_PATH="$2"
      shift 2
      ;;
    --agenv-home)
      [[ $# -ge 2 ]] || { echo "Error: --agenv-home requires a DIR argument" >&2; exit 2; }
      AGENV_HOME_DIR="$2"
      shift 2
      ;;
    --init-target)
      [[ $# -ge 2 ]] || { echo "Error: --init-target requires a DIR argument" >&2; exit 2; }
      INIT_TARGET="$2"
      shift 2
      ;;
    --harness)
      [[ $# -ge 2 ]] || { echo "Error: --harness requires a value (auto|all|claude,agy,codex,dsh)" >&2; exit 2; }
      HARNESS_SPEC="$2"
      shift 2
      ;;
    --mode)
      [[ $# -ge 2 ]] || { echo "Error: --mode requires venv or tool" >&2; exit 2; }
      INSTALL_MODE="$2"
      shift 2
      ;;
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    --check)
      CHECK_ONLY=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Error: Unknown option: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

if [[ -z "${EDITABLE_PATH}" ]]; then
  if [[ -f "${DEFAULT_REPO_ROOT}/pyproject.toml" ]]; then
    EDITABLE_PATH="${DEFAULT_REPO_ROOT}"
  fi
fi

if [[ "${INSTALL_MODE}" != "venv" && "${INSTALL_MODE}" != "tool" ]]; then
  echo "Error: --mode must be 'venv' or 'tool' (got '${INSTALL_MODE}')" >&2
  exit 2
fi

validate_harness_spec() {
  local spec="$1"
  if [[ -z "${spec}" ]]; then
    echo "Error: --harness value cannot be empty (expected auto, all, or claude,agy,codex,dsh)" >&2
    exit 2
  fi
  if [[ "${spec}" == "auto" || "${spec}" == "all" ]]; then
    return 0
  fi
  if [[ "${spec}" == ,* || "${spec}" == *, || "${spec}" == *,,* ]]; then
    echo "Error: --harness contains an empty item in '${spec}'" >&2
    exit 2
  fi
  local -a items=()
  IFS=',' read -r -a items <<< "${spec}"
  if [[ ${#items[@]} -eq 0 ]]; then
    echo "Error: --harness value cannot be empty" >&2
    exit 2
  fi
  local item
  for item in "${items[@]}"; do
    case "${item}" in
      claude|agy|codex|dsh) ;;
      *)
        echo "Error: Unsupported harness '${item}' (expected claude, agy, codex, or dsh)" >&2
        exit 2
        ;;
    esac
  done
}

validate_harness_spec "${HARNESS_SPEC}"

resolve_abs() {
  local target="$1"
  if command -v python3 >/dev/null 2>&1; then
    python3 -c 'import os, sys; print(os.path.realpath(os.path.expanduser(sys.argv[1])))' "${target}"
  elif command -v realpath >/dev/null 2>&1 && realpath -m -- "${target}" >/dev/null 2>&1; then
    realpath -m -- "${target}"
  elif [[ -d "${target}" ]]; then
    (cd "${target}" && pwd -P)
  else
    printf '%s\n' "${target}"
  fi
}

detect_harnesses() {
  local found=()
  local pair name bin
  for pair in \
    "claude:claude" "claude:claude-local" \
    "agy:agy" "agy:agy-local" \
    "codex:codex" "codex:codex-local" \
    "dsh:dsh" "dsh:dsh-local"; do
    name="${pair%%:*}"
    bin="${pair##*:}"
    if command -v "${bin}" >/dev/null 2>&1 || [[ -x "${HOME}/bin/${bin}" ]]; then
      if [[ " ${found[*]-} " != *" ${name} "* ]]; then
        found+=("${name}")
      fi
    fi
  done
  if [[ ${#found[@]} -eq 0 ]]; then
    echo "claude"
  else
    local IFS=','
    echo "${found[*]}"
  fi
}

check_prereqs() {
  local host_os
  host_os="$(uname -s 2>/dev/null || echo unknown)"

  local missing=()
  local tool
  for tool in uv git python3; do
    if ! command -v "${tool}" >/dev/null 2>&1; then
      missing+=("${tool}")
    fi
  done

  echo "agenv prerequisite check:"
  echo "  [info]    platform: ${host_os}"
  for tool in uv git python3; do
    if command -v "${tool}" >/dev/null 2>&1; then
      echo "  [ok]      ${tool}: $(command -v "${tool}")"
    else
      echo "  [missing] ${tool}"
    fi
  done

  case "${host_os}" in
    Darwin)
      local has_seatbelt=0
      local has_docker=0
      if [[ -x "/usr/bin/sandbox-exec" ]]; then
        has_seatbelt=1
        echo "  [ok]      seatbelt: /usr/bin/sandbox-exec"
      else
        echo "  [missing] seatbelt (/usr/bin/sandbox-exec)"
      fi
      if command -v docker >/dev/null 2>&1; then
        has_docker=1
        echo "  [ok]      docker: $(command -v docker)"
      else
        echo "  [optional] docker (not found; Seatbelt handles default sandboxing on macOS)"
      fi
      if [[ "${has_seatbelt}" -eq 0 && "${has_docker}" -eq 0 ]]; then
        echo "  [error]   No macOS sandbox backend found. Ensure /usr/bin/sandbox-exec is available or install Docker (Docker Desktop / Colima)."
        missing+=("sandbox(seatbelt|docker)")
      fi
      ;;
    Linux)
      local has_bwrap=0
      if command -v bwrap >/dev/null 2>&1; then
        has_bwrap=1
        echo "  [ok]      bwrap: $(command -v bwrap)"
      else
        echo "  [missing] bwrap"
      fi
      if command -v docker >/dev/null 2>&1; then
        echo "  [ok]      docker: $(command -v docker)"
      else
        echo "  [optional] docker (not found; bwrap handles default sandboxing on Linux)"
      fi
      if [[ "${has_bwrap}" -eq 0 ]]; then
        echo "  [hint]    Install bubblewrap on Linux (e.g. 'sudo apt-get install -y bubblewrap', 'sudo dnf install -y bubblewrap', or 'sudo pacman -S bubblewrap'), or use '--sandbox docker'."
        if ! command -v docker >/dev/null 2>&1; then
          missing+=("sandbox(bwrap|docker)")
        fi
      fi
      ;;
    *)
      for tool in bwrap docker; do
        if command -v "${tool}" >/dev/null 2>&1; then
          echo "  [ok]      ${tool}: $(command -v "${tool}")"
        else
          echo "  [optional] ${tool}"
        fi
      done
      ;;
  esac

  local detected
  detected="$(detect_harnesses)"
  echo "  [info]    detected harnesses: ${detected}"
  echo "  [info]    AGENV_HOME: ${AGENV_HOME_DIR}"

  if [[ ${#missing[@]} -gt 0 ]]; then
    echo "Error: Missing required tools: ${missing[*]}" >&2
    return 1
  fi
  return 0
}

if [[ "${CHECK_ONLY}" -eq 1 ]]; then
  check_prereqs
  exit 0
fi

check_prereqs

if [[ -n "${INIT_TARGET}" ]]; then
  HOME_REAL="$(resolve_abs "${HOME}")"
  TARGET_REAL="$(resolve_abs "${INIT_TARGET}")"
  if [[ "${TARGET_REAL}" == "${HOME_REAL}" ]]; then
    echo "Error: Refusing to initialize agenv directly inside \$HOME (${HOME_REAL}); pass a project directory." >&2
    exit 2
  fi
fi

RESOLVED_HARNESSES="${HARNESS_SPEC}"
if [[ "${HARNESS_SPEC}" == "auto" ]]; then
  RESOLVED_HARNESSES="$(detect_harnesses)"
elif [[ "${HARNESS_SPEC}" == "all" ]]; then
  RESOLVED_HARNESSES="claude,agy,codex,dsh"
fi

run_or_echo() {
  if [[ "${DRY_RUN}" -eq 1 ]]; then
    printf '[dry-run]'
    printf ' %q' "$@"
    printf '\n'
  else
    "$@"
  fi
}

VENV_DIR="${AGENV_HOME_DIR}/cli-venv"
AGENV_BIN="${VENV_DIR}/bin/agenv"

if [[ "${INSTALL_MODE}" == "tool" ]]; then
  if [[ -n "${EDITABLE_PATH}" ]]; then
    run_or_echo uv tool install --editable "${EDITABLE_PATH}"
  else
    echo "Error: --editable PATH is required when installing from a local checkout" >&2
    exit 2
  fi
  AGENV_BIN="agenv"
else
  run_or_echo mkdir -p "${AGENV_HOME_DIR}"
  run_or_echo uv venv "${VENV_DIR}" --python ">=3.11"
  if [[ -n "${EDITABLE_PATH}" ]]; then
    run_or_echo uv pip install --python "${VENV_DIR}/bin/python" --editable "${EDITABLE_PATH}"
  else
    echo "Error: --editable PATH is required when installing from a local checkout" >&2
    exit 2
  fi
fi

if [[ -n "${INIT_TARGET}" ]]; then
  run_or_echo env "AGENV_HOME=${AGENV_HOME_DIR}" "${AGENV_BIN}" init \
    --target "${INIT_TARGET}" \
    --harness "${RESOLVED_HARNESSES}" \
    --bootloader \
    --json
fi

echo ""
echo "agenv setup complete (zero host dotfiles modified)."
echo "  AGENV_HOME : ${AGENV_HOME_DIR}"
echo "  CLI binary : ${AGENV_BIN}"
echo "  Harnesses  : ${RESOLVED_HARNESSES}"
if [[ -n "${INIT_TARGET}" ]]; then
  echo "  Project dir: ${INIT_TARGET}"
fi
echo ""
echo "Next (optional, current shell only — never edits ~/.bashrc):"
if [[ "${INSTALL_MODE}" == "venv" ]]; then
  echo "  export PATH=\"${VENV_DIR}/bin:\$PATH\""
fi
echo "  export AGENV_HOME=\"${AGENV_HOME_DIR}\""
echo "  agenv --help"
