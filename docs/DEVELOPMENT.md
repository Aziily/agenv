# `agenv` Developer Guide

This guide covers portable local development, cross-platform sandboxing (Linux and macOS), isolated coding harness setup, protocol bridges, and test execution with **zero host dotfile pollution**.

---

## 1. Prerequisites & Toolchain

Required on all platforms:
- **Python 3.11+** and [`uv`](https://docs.astral.sh/uv/)
- **`git`**
- **Optional**: `rg` (`ripgrep`) for faster codebase search; **Node.js 20+** (only needed for Node-based harnesses or MCP tools)

### Sandbox Backends by OS

#### Linux
- **Primary**: `bubblewrap` (`bwrap`) with unprivileged user namespaces enabled.
  - Debian / Ubuntu: `sudo apt-get install -y bubblewrap`
  - Fedora / RHEL: `sudo dnf install -y bubblewrap`
  - Arch Linux: `sudo pacman -S bubblewrap`
  - Ubuntu 24.04+ AppArmor note: if `bwrap` reports `Operation not permitted`, allow unprivileged user namespaces or configure an AppArmor profile for `bwrap`.
- **Optional**: Docker (`docker`) for `--sandbox docker` and `@pytest.mark.docker_cleanroom` tests.

#### macOS (`Darwin`)
- **Primary**: Apple Seatbelt (`/usr/bin/sandbox-exec`), preinstalled on macOS. Recipes specifying `sandbox = "bwrap"` or `"auto"` automatically resolve to `seatbelt` on macOS (or `docker` if Seatbelt is unavailable) and fail closed rather than downgrading to `none`.
- **Optional**: Docker Desktop, OrbStack, or Colima (`docker`) for `--sandbox docker`.

You can explicitly select a sandbox backend per run via `AGENV_SANDBOX` (`bwrap`, `seatbelt`, `docker`, or `auto`):

```bash
AGENV_SANDBOX=docker uv run agenv exec <run_id> -- pytest -q
```

### Bootstrap Repository

```bash
git clone https://github.com/Aziily/agenv.git
cd agenv
uv sync --dev
bash scripts/install.sh --check
uv run agenv doctor --json
```

---

## 2. Isolated Harness Launchers (Zero Host Dotfile Pollution)

During development and live E2E verification, **never** let test runs read or mutate your personal `~/.claude`, `~/.gemini`, `~/.codex`, `~/.dsh`, or `~/.config` directories.

Keep isolated harness state under a configurable root (`$AGENV_HARNESS_DIR`, defaulting to `${HOME}/.agenv-harnesses`) and expose thin local wrapper scripts in `~/bin/`:

```bash
mkdir -p ~/bin "${AGENV_HARNESS_DIR:-${HOME}/.agenv-harnesses}"
export PATH="${HOME}/bin:${PATH}"
```

### Example Isolated Launchers (`~/bin/*-local`)

Create executable wrappers (`chmod +x ~/bin/*-local`) tailored to the harnesses installed on your machine:

#### `~/bin/claude-local` (Claude Code)
```bash
#!/usr/bin/env bash
set -euo pipefail
HARNESS_ROOT="${AGENV_HARNESS_DIR:-${HOME}/.agenv-harnesses}"
mkdir -p "${HARNESS_ROOT}/claude"
export CLAUDE_CONFIG_DIR="${HARNESS_ROOT}/claude"
exec claude "$@"
```

#### `~/bin/codex-local` (OpenAI Codex CLI)
```bash
#!/usr/bin/env bash
set -euo pipefail
HARNESS_ROOT="${AGENV_HARNESS_DIR:-${HOME}/.agenv-harnesses}"
mkdir -p "${HARNESS_ROOT}/codex"
export CODEX_HOME="${HARNESS_ROOT}/codex"
exec codex "$@"
```

#### `~/bin/dsh-local` (DeepSeek Harness)
```bash
#!/usr/bin/env bash
set -euo pipefail
HARNESS_ROOT="${AGENV_HARNESS_DIR:-${HOME}/.agenv-harnesses}"
mkdir -p "${HARNESS_ROOT}/dsh"
export DSH_HOME="${HARNESS_ROOT}/dsh"
exec dsh "$@"
```

#### `~/bin/agy-local` (Antigravity CLI)
```bash
#!/usr/bin/env bash
set -euo pipefail
HARNESS_ROOT="${AGENV_HARNESS_DIR:-${HOME}/.agenv-harnesses}"
mkdir -p "${HARNESS_ROOT}/agy-home"
export HOME="${HARNESS_ROOT}/agy-home"
exec agy "$@"
```

Both `scripts/install.sh` and `agenv doctor` automatically detect standard harness binaries on `PATH` as well as `~/bin/*-local` launchers.

---

## 3. Local Credentials & Protocol Bridges

Store development API keys strictly in a gitignored `.env.local` file with `0600` permissions:

```bash
touch .env.local
chmod 600 .env.local
```

Never commit `.env.local`, print secrets to stdout/stderr, or paste raw tokens into fixtures or bug reports.

### Verifying Dual-Protocol DeepSeek Connectivity (Optional)

```bash
uv run python scripts/check_deepseek.py
```

### Local Loopback Protocol Bridges

`agenv` includes stdlib-only loopback bridges (strictly bound to `127.0.0.1`, `localhost`, or `::1`) for harnesses that speak the OpenAI Responses API (`codex`) or Gemini API (`agy`):

```bash
# OpenAI Responses API bridge (for codex)
uv run agenv bridge responses --host 127.0.0.1 --port 0

# Gemini API / LLM Gateway bridge (for agy)
uv run agenv bridge gemini --host 127.0.0.1 --port 0
```

---

## 4. Test Suite Layout & Commands

Tests live under `tests/` with strict cost and isolation boundaries:

- `tests/helpers/` & `tests/fixtures/`: shared environment isolation, git repo builders, host dotfile guards, and adapter fixtures.
- `tests/unit/`: fast, offline unit & contract tests (no network, no LLM API calls, no Docker).
- `tests/integration/`: offline integration tests (`nanolize`, `researchboost`, lineage, sandboxing).
- `tests/e2e/harnesses/`: harness onboarding and Docker clean-room / Docker sandbox tests.
- `tests/e2e/workflows/` & `tests/e2e/benchmarks/`: live multi-agent workflow and A/B parity suites (`@pytest.mark.live_llm`).

### Common Verification Commands

```bash
# 1. Lint (must be 0 errors)
uv run ruff check .

# 2. Fast offline unit + integration tests (CI default — zero API cost)
uv run pytest -m "not live_llm and not docker_cleanroom" -q

# 3. Docker clean-room & Docker sandbox E2E tests (requires local Docker daemon)
uv run pytest -m "docker_cleanroom" -v

# 4. Live LLM E2E tests (requires configured API key in .env.local; incurs API cost)
uv run pytest -m "live_llm" -v
```

### Test Authoring Invariants

1. **Always isolate state**: Point `AGENV_HOME` and harness config dirs (`CLAUDE_CONFIG_DIR`, `CODEX_HOME`, `DSH_HOME`) to `tmp_path`.
2. **Never modify host dotfiles**: Add host dotfile assertions when testing CLI, mount, init, or installer flows.
3. **Never weaken sandbox or fidelity guards**: Surface missing tools or sandbox failures explicitly; never silently fall back to `sandbox = "none"`.
4. **Mark live/Docker tests accurately**: Decorate API-calling tests with `@pytest.mark.live_llm` (using budget-friendly default models, explicit `--max-turns`, and strict timeouts) and Docker container tests with `@pytest.mark.docker_cleanroom` (cleaning up containers and pulled images in `finally`).
