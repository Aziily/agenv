# agenv Quickstart — Start in 1 Prompt / 一句话快速上手

> **Zero Global Pollution Guarantee:** `agenv` never edits `~/.claude`, `~/.gemini`, `~/.codex`, `~/.dsh`, or `~/.bashrc`. Every environment lives under `$AGENV_HOME` and every subagent runs in an isolated git worktree + fail-closed `bwrap` (Linux) or `docker` (cross-platform) sandbox.

---

## Start in 1 Prompt (Copy & Paste) / 复制这一句即可完成配置与调度

Paste this **single prompt** into **Claude Code (`claude`)**, **DeepSeek Harness (`dsh`)**, **OpenAI Codex CLI (`codex`)**, or **Antigravity (`agy`)** inside your project directory:

```text
Configure and start using `agenv` in this project (strictly project-local, zero global pollution — never modify ~/.claude, ~/.gemini, ~/.codex, ~/.dsh, or ~/.bashrc):
1. Verify `agenv` is installed (`agenv --help`); if missing, install via `uv tool install <path-to-agenv>` (or `bash scripts/install.sh --editable <path-to-agenv> --init-target . --harness auto`).
2. Initialize project-local bootloader entrypoints: `agenv quickstart --target . --json` (or `agenv init --target . --harness claude,agy,codex,dsh --bootloader --json`).
3. List live-verified agents with `agenv registry --tier verified_live --json` (or `agenv registry --json` for all 14 recipes) and inspect roles with `agenv roles <pkg> --json`.
4. Prepare an isolated run using either a 2-part role ref (`trailofbits-skills::auditor`) or a 4-level derivative coordinate (`optimize::local::researchboost::asm-opt@optimizer`):
   `agenv prepare <ref> --target . --json`
5. Dispatch a fresh `agenv-runner` subagent passing ONLY the returned `boot_doc_path` (on Claude Code's very first session after creating `.claude/agents/agenv-runner.md`, fall back to `general-purpose` with the same `boot_doc_path`; native `agenv-runner` is discovered automatically from session 2+), run `agenv freeze <run_id> --json` between multi-phase roles, then certify with `agenv verify <run_id> --json` and clean up with `agenv finish <run_id> --cleanup --json`.
```

> **中文极简版（一句话直接贴给主 Agent）：**
> 请在当前项目目录中以零全局污染方式配置并使用 `agenv`（禁止修改 `~/.claude`、`~/.gemini`、`~/.codex`、`~/.dsh`、`~/.bashrc`）：先执行 `agenv quickstart --target . --json`（或 `agenv init --target . --harness claude,agy,codex,dsh --bootloader --json`）初始化项目级 bootloader；用 `agenv registry --tier verified_live --json` 查看已实测专家 Agent 目录；用 `agenv prepare <coord-or-pkg::role> --target . --json` 创建隔离运行合约，并仅将 `boot_doc_path` 交给全新的 `agenv-runner` 子 Agent（Claude Code 首轮新建 `.claude/agents/agenv-runner.md` 时先回退到 `general-purpose`，第 2 个会话起原生加载 `agenv-runner`）；多阶段任务阶段间执行 `agenv freeze <run_id> --json`，最后执行 `agenv verify <run_id> --json` 与 `agenv finish <run_id> --cleanup --json`。

---

## Install Options (Wheel / `uv tool` or Local Checkout Script)

`agenv` packages all 14 recipes inside the wheel (`agenv/_bundled_recipes`), so wheel installs work from any directory outside the repository. When deriving custom recipes outside a repo checkout, `agenv derive` writes automatically to `$AGENV_HOME/recipes/derivatives/`.

```bash
# Option A: Standalone wheel / uv tool install (bundled recipes included)
uv tool install /path/to/agenv

# Option B: Check prerequisites (uv, git, python3, bwrap) & detected harnesses
bash scripts/install.sh --check

# Preview without changing any files
bash scripts/install.sh --dry-run --init-target /path/to/your-repo --harness auto

# Install isolated CLI venv under $AGENV_HOME and initialize project-local bootloader
bash scripts/install.sh --editable /path/to/agenv --init-target /path/to/your-repo --harness auto
```

### Cross-Platform Sandbox Fallback (`sandbox = "docker"`)

On Linux hosts with unprivileged user namespaces, recipes default to `sandbox = "bwrap"`. On macOS, Windows, or locked-down containers without `bwrap`, set `sandbox = "docker"` in `[runtime]` (fail-closed `docker run --rm --init --read-only --tmpfs /tmp` with `:ro` / `--tmpfs` overlays; raises `SandboxError` rather than silently degrading to `none` if Docker or the image is unavailable).

---

## Per-Harness 1-Prompt Snippets & Verification Status

| Harness | ID | Status |
|---|---|---|
| **Claude Code** | `claude` | **Verified Live** (multi-subagent loop, `nanolize`, `researchboost`, `asm-opt`, `openevolve`, `mini-swe-agent`, 1-prompt onboarding) |
| **DeepSeek Harness** | `dsh` | **Verified Live** (`smoke-refactor` 15.01s + `trailofbits-skills` readonly 3/3 vulns 41.01s) |
| **OpenAI Codex CLI** | `codex` | **Verified Live** (via built-in `agenv bridge responses`, `smoke-refactor` 11.24s) |
| **Antigravity** | `agy` | **Schema & CLI Verified** (legal tool/model validation, MCP restore; live Gemini inference requires Google OAuth) |

### Claude Code (`claude`)
```text
Initialize agenv in this repo without touching ~/.claude: run `agenv init --target . --harness claude --bootloader --json`, list `agenv registry --tier verified_live --json`, run `agenv prepare trailofbits-skills::auditor --target . --json`, spawn the native `Agent` subagent `agenv-runner` with ONLY `boot_doc_path` (if this is the first session that just wrote `.claude/agents/agenv-runner.md`, use `general-purpose` with the same `boot_doc_path`), then run `agenv verify <run_id> --json` and `agenv finish <run_id> --cleanup --json`.
```

> **First-Session Note (Claude Code):** Claude Code snapshots `.claude/agents/*.md` at session startup. When 1-prompt onboarding creates `.claude/agents/agenv-runner.md` mid-session, turn 1 falls back to `Agent(subagent_type="general-purpose")` using the exact same `BOOT-*.md` contract; starting from session 2+, Claude Code discovers `agenv-runner` natively from disk.

### DeepSeek Harness (`dsh`)
```text
Initialize agenv in this repo without touching ~/.dsh: run `agenv init --target . --harness dsh --bootloader --json`, inspect `agenv registry --tier verified_live --json`, run `agenv prepare trailofbits-skills::auditor --target . --json`, run `dsh headless --patch .dsh/agenv-runner.yml --permission-mode read-only --approval-policy never --add-dir "$(pwd)" --json "Read <boot_doc_path> and execute the contract."`, then verify and clean up with `agenv verify` and `agenv finish --cleanup`.
```

### OpenAI Codex CLI (`codex`) + Built-in Responses Bridge
If your provider exposes OpenAI Chat Completions (e.g. DeepSeek) rather than the OpenAI Responses API, start the built-in stdlib loopback bridge first (binds `127.0.0.1` only):

```bash
export DEEPSEEK_API_KEY="<your-key>"
agenv bridge responses --upstream-base-url https://api.deepseek.com --host 127.0.0.1 --port 0 --model deepseek-flash
```

Then paste into Codex CLI:
```text
Initialize agenv in this repo without touching ~/.codex: run `agenv init --target . --harness codex --bootloader --json`, inspect `agenv registry --tier verified_live --json`, run `agenv prepare trailofbits-skills::auditor --target . --json`, delegate to `.codex/agents/agenv-runner.toml` with ONLY `boot_doc_path`, then run `agenv verify <run_id> --json` and `agenv finish <run_id> --cleanup --json`.
```

### Antigravity (`agy`)
```text
Initialize agenv in this repo without touching ~/.gemini: run `agenv init --target . --harness agy --bootloader --json`, list `agenv registry --tier verified_live --json`, run `agenv prepare trailofbits-skills::auditor --target . --json`, invoke `agenv-runner` via `invoke_subagent` with ONLY `boot_doc_path`, then run `agenv verify <run_id> --json` and `agenv finish <run_id> --cleanup --json`.
```
*(Schema, legal tool/model names, and verbatim `.agents/mcp_config.json` restore are verified offline; live Gemini inference requires Google OAuth.)*

---

## 3-Minute Derivative Workflow (Python -> Assembly Example)

`agenv` addresses every agent with a canonical 4-level coordinate:

```text
<kind>::<source>::<agent_name>::<branch>[@<role>]
```

For example, `recipes/derivatives/researchboost--asm-opt/` adapts ResearchBoost's Python/PyTorch optimizer into an **x86-64/ARM64 C + inline assembly (`gcc`/`objdump`/SIMD)** optimizer (live verified at **34.91x** AVX2+FMA speedup) while preserving 100% of ResearchBoost's Frozen Judge `bwrap` anti-tamper invariants:

```bash
# 1. Inspect recipes by maturity tier (verified_live: 7, install_tested: 1, experimental: 6)
agenv registry --tier verified_live --json
agenv registry --json

# 2. Derive your own branch without duplicating upstream source
#    (writes to recipes/derivatives/ inside a repo, or $AGENV_HOME/recipes/derivatives/ in a wheel install)
agenv derive optimize::dagroup-pku::researchboost::main \
  --branch avx512-asm \
  --overlay-notes "Target x86-64 AVX-512 FMA kernels with gcc/objdump inspection" \
  --json

# 3. Inspect parent -> child lineage & drift status
agenv lineage --json

# 4. Detect derivatives needing rebase when a parent recipe updates its pinned SHA
agenv sync-check --json

# 5. Atomically rebase a drifted derivative onto its parent's current upstream_ref SHA
agenv rebase optimize::local::researchboost::asm-opt --json

# 6. Dispatch a derivative role directly by 4-level coordinate
agenv prepare optimize::local::researchboost::asm-opt@optimizer --target /path/to/repo --json
```

---

## Benchmark Reports & API Key Hygiene

- Full engineering & milestone logs: [docs/benchmarks/OVERNIGHT_REPORT.md](docs/benchmarks/OVERNIGHT_REPORT.md)
- Main-conversation multi-subagent A/B benchmark report: [docs/benchmarks/AB_BENCHMARK_REPORT.md](docs/benchmarks/AB_BENCHMARK_REPORT.md)

Provide LLM credentials via environment variables (e.g., `export DEEPSEEK_API_KEY=...`, `export ANTHROPIC_API_KEY=...`, `export OPENAI_API_KEY=...`) or an untracked `.env.local`. Never commit secrets into recipes, `agenv.toml`, or prompts; `agenv` only forwards variables explicitly listed in `[runtime].env_passthrough` into sandboxed subprocesses and automatically redacts credentials across logs, diffs, and persisted state.
