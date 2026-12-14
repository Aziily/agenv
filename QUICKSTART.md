# agenv Quickstart — Start in 1 Prompt / 一句话快速上手

> **Zero Global Pollution Guarantee:** `agenv` never edits `~/.claude`, `~/.gemini`, `~/.codex`, `~/.dsh`, or `~/.bashrc`. Core dependencies stay minimal (`pydantic` + `typer` only), every environment lives under `$AGENV_HOME`, and every workflow runs inside an isolated git worktree / snapshot + fail-closed `bwrap` (Linux), `seatbelt` (macOS), or `docker` (cross-platform) sandbox.
> **Interactive Docs:** [https://aziily.github.io/agenv/](https://aziily.github.io/agenv/) (or `python3 -m http.server 8000 --directory site`).

---

## Start in 1 Prompt (Copy & Paste) / 复制这一句即可完成配置与调度

Paste this **single prompt** into **Claude Code (`claude`)**, **DeepSeek Harness (`dsh`)**, **OpenAI Codex CLI (`codex`)**, or **Antigravity (`agy`)** inside your project directory:

```text
Configure and run an `agenv` workflow in this project (strictly project-local, zero global pollution — never modify ~/.claude, ~/.gemini, ~/.codex, ~/.dsh, or ~/.bashrc):
1. Verify `agenv` is installed (`agenv --help`); if missing, install via `uv tool install <path-to-agenv>` (or `bash scripts/install.sh --editable <path-to-agenv> --init-target . --harness auto`).
2. Initialize project-local bootloaders: `agenv quickstart --target . --harness <claude|dsh|codex|agy> --json`.
3. Discover workflows with `agenv registry --tier verified_live --json` (or install a community recipe via `agenv recipe add <source>`) and read the workflow's original playbook via `agenv playbook <ref>` (e.g. `agenv playbook deep-code-review` or `agenv playbook agentless`).
4. Prepare an isolated run via `<pkg>::<role>` (e.g. `deep-code-review::reviewer`, `trailofbits-skills::auditor`) or 4-level derivative coordinate (`optimize::local::researchboost::asm-opt@optimizer`):
   `agenv prepare <ref> --target . --json`
5. Flexibly orchestrate fresh native `agenv-runner-ro` (for `readonly: true` roles) and `agenv-runner` (for writable roles) subagents per the playbook passing ONLY the returned `boot_doc_path` (on Claude Code's very first session after creating `.claude/agents/agenv-runner*.md`, fall back to `general-purpose` with the same `boot_doc_path`; native `agenv-runner` / `agenv-runner-ro` load automatically from session 2+), run `agenv freeze <run_id> --json` at judge boundaries, inspect with `agenv inspect-run <run_id> --json`, certify with `agenv verify <run_id> --json`, and clean up with `agenv finish <run_id> --cleanup --json`.
```

> **中文极简版（一句话直接贴给主 Agent）：**
> 请在当前项目目录中以零全局污染方式配置并使用 `agenv`（禁止修改 `~/.claude`、`~/.gemini`、`~/.codex`、`~/.dsh`、`~/.bashrc`）：先执行 `agenv quickstart --target . --harness <claude|dsh|codex|agy> --json` 初始化项目级 bootloader；用 `agenv registry --tier verified_live --json` 查看已实测工作流目录（或用 `agenv recipe add <source>` 安装社区配方），并用 `agenv playbook <ref>` 读取原工作流剧本；按剧本灵活编排多个隔离的原生子 Agent（只读角色用 `agenv-runner-ro`，可写角色用 `agenv-runner`，通过 `agenv prepare <coord-or-pkg::role> --target . --json` 并仅传递 `boot_doc_path`；Claude Code 首轮新建 `.claude/agents/agenv-runner*.md` 时先回退到 `general-purpose`，第 2 个会话起原生加载）；阶段间执行 `agenv freeze <run_id> --json`，用 `agenv inspect-run <run_id> --json` 查看运行摘要，最后执行 `agenv verify <run_id> --json` 与 `agenv finish <run_id> --cleanup --json`。

---

## Install on Linux & macOS (`uv tool install` or `scripts/install.sh`)

`agenv` wheels bundle all 15 curated recipes (across 5 domains: `plan`, `build`, `optimize`, `verify`, `research`, including `workflow.md` playbooks and local role prompts) plus 2 MCP tools (`serena`, `browser-use`) inside `agenv/_bundled_recipes` and `agenv/_bundled_tools`, so standalone installs work from any directory outside a source checkout.

### Linux Prerequisites & Install

```bash
# Install bubblewrap (Linux native sandbox) if not already installed
sudo apt-get install -y bubblewrap    # Debian/Ubuntu
# (or: sudo dnf install bubblewrap / sudo pacman -S bubblewrap)

# Install agenv globally as an isolated uv tool (works from any directory)
uv tool install /path/to/agenv

# Or use the zero-pollution local checkout script
bash scripts/install.sh --check
bash scripts/install.sh --editable /path/to/agenv --init-target /path/to/your-repo --harness auto

# Confirm Linux bwrap + optional Docker sandbox readiness
agenv doctor --json
```

### macOS (`darwin`) Prerequisites & Install

macOS includes Apple Seatbelt (`/usr/bin/sandbox-exec`) out of the box — **no Linux `bubblewrap` is needed**. Linux recipes declaring `sandbox = "bwrap"` or `sandbox = "auto"` automatically map to macOS `seatbelt` (or `docker` if Docker Desktop / Colima / OrbStack is running).

```bash
# Install uv if needed (https://docs.astral.sh/uv/)
brew install uv

# Install agenv as an isolated uv tool
uv tool install /path/to/agenv

# Or verify prerequisites (checks /usr/bin/sandbox-exec Seatbelt + Docker) & install via script
bash scripts/install.sh --check
bash scripts/install.sh --editable /path/to/agenv --init-target /path/to/your-repo --harness auto

# Confirm macOS Seatbelt kernel probe (`seatbelt_sandbox.ok: true`) / Docker readiness
agenv doctor --json
```

Preview any install script action without touching disk or network using `--dry-run`:

```bash
bash scripts/install.sh --dry-run --init-target /path/to/your-repo --harness auto
```

---

## Conda-Style Project Manifests, Profiles & One-Command Runs

For repeatable team setups (like `conda` / `uv` for AI agent workflows):

```bash
# 1. Add & activate a non-secret model routing profile (refuses raw API keys / URL credentials)
agenv profile add team-router --provider openai-compatible \
  --base-url https://router.internal/v1 --api-key-env TEAM_ROUTER_KEY \
  --fast qwen3-8b --balanced qwen3-32b --strong qwen3-235b
agenv profile use team-router && agenv profile check

# 2. Declare workflows + reusable MCP tools in agenv.project.toml and lock them deterministically
agenv project init --target . --harness claude,codex \
  -w deep-code-review -w trailofbits-skills -t tools/serena
agenv sync --target . --json
agenv sync --target . --frozen --json    # Fails closed if manifest, prompts, or skills drift
agenv status --target .

# 3. Preview or execute a full isolated run (Playbook DAG, native engine, or composable FLOW.md)
agenv run deep-code-review::reviewer --target . --task "Audit auth flow" --dry-run --json
agenv run deep-code-review --target . --task "Audit auth flow"
agenv run openevolve --engine native --iterations 5 --target .
agenv flow render flows/dev-ship-loop.flow.md -o dev-ship-loop.html
agenv flow run flows/dev-ship-loop.flow.md --target . --task "Implement and verify change"

# 3b. Preview and land a verified run's patch onto your repo (or a fresh branch)
agenv apply <run_id> --check
agenv apply <run_id> --branch feat/verified-change --json

# 4. Scaffold, validate & install a brand-new isolated agent (local or external GitHub repo)
agenv recipe new sql-auditor --kind verify --readonly --install --json
agenv recipe new my-upstream --kind optimize --from-repo github:org/repo --install --json
agenv recipe validate ./recipes/my-upstream --json

# 5. Zero-pollution subshell activation & export (POSIX bash/zsh & Fish)
eval "$(agenv env activate researchboost)"
eval "$(agenv env deactivate)"
agenv env export > agenv.project.toml
```

---

## Community Recipes (`agenv recipe add`), Sandbox Overrides & Run Inspection

### 1. Install, List, and Remove Community / Local Recipes

Install recipes from GitHub (`github:owner/repo[//subpath]`), any Git URL (`https://...`, `file://...`), or a local directory into `$AGENV_HOME/recipes/installed/`. Installed recipes immediately resolve in `agenv registry`, `agenv playbook`, `agenv prepare`, `agenv mount`, and `agenv env create`:

```bash
# Install from a GitHub repo or monorepo subpath (optionally pinned to a SHA/tag)
agenv recipe add github:org/my-recipes//workflows/sec-review --ref v1.0.0 --json

# Install a local draft recipe under a custom alias
agenv recipe add ./my-custom-recipe --name my-flow --json

# Overwrite an existing installed recipe atomically
agenv recipe add ./my-custom-recipe --name my-flow --force --json

# List & remove installed recipes
agenv recipe list --json
agenv recipe rm my-flow --json
```

### 2. Override Sandbox Backend Per Exec or Verify (`--sandbox`)

Override a recipe's default sandbox backend on any `agenv exec` or `agenv verify` call (or globally via `export AGENV_SANDBOX=docker`):

```bash
# Auto-select the best host sandbox (Linux: bwrap -> docker; macOS: seatbelt -> docker)
agenv exec <run_id> --role fixer --sandbox auto -- pytest -q

# Explicitly force macOS Seatbelt, Linux bwrap, or cross-platform Docker
agenv exec <run_id> --role fixer --sandbox seatbelt -- pytest -q
agenv exec <run_id> --role fixer --sandbox docker -- pytest -q

# Explicit container-outer override when verifying inside a non-privileged Docker cleanroom
agenv verify <run_id> --sandbox none --json
```

> **Fail-closed guarantee:** Requesting `bwrap`, `seatbelt`, `docker`, or `auto` raises `SandboxError` if no compatible backend is available — `agenv` never silently degrades to `none`.

### 3. Inspect Run State, Audit Logs & Verdict (`agenv inspect-run`)

Summarize `state.json`, `audit.jsonl`, `freeze_manifest.json`, and `report.json` with automatic secret redaction:

```bash
# Concise human-readable summary
agenv inspect-run <run_id>

# Structured JSON (total_calls, succeeded, failed, by_role, sandboxes_used, verification)
agenv inspect-run <run_id> --json
```

---

## Per-Harness 1-Prompt Snippets (4/4 Live-Verified)

| Harness | ID | Status & Native Multi-Subagent Proof |
|---|---|---|
| **Claude Code** | `claude` (`2.1.337`) | **Verified Live (Native Multi-Subagent + `bwrap` / Seatbelt)** — all 15 curated recipes including `deep-code-review`, `agentless` (5/5 SWE parity), `pr-agent`, `storm` (`--engine native`), `ai-scientist-v2`, `nanolize`, `researchboost`, `researchboost::asm-opt`, `openevolve` (`--engine native`), `brainstorm`/`coder`/`debugger`/`verifier`, `smoke-refactor`, plus `agenv flow run` & `recipe new` |
| **DeepSeek Harness** | `dsh` (`0.2.2-rc.5`) | **Verified Live (Native Multi-Subagent + `bwrap`)** — real-catalog `deep-code-review` (`101.80s`, `2` catalog presets, `2` child `session.v4.jsonl.zstd` sessions, `0` coordinator edits, child `bwrap` `pytest -q` `rc=0`, `verify: PASS`), `trailofbits-skills` (`3/3` vulns, `41.01s`), `smoke-refactor` (`15.01s`) |
| **OpenAI Codex CLI** | `codex` (`0.175.0`) | **Verified Live (Native Multi-Subagent + `bwrap`)** — via `agenv bridge responses` -> DeepSeek: real-catalog `deep-code-review` (`71.06s`, `6` `collab_tool_call` events, `2` child threads, child `bwrap` `pytest -q` `rc=0`, `verify: PASS`), `smoke-refactor` (`11.24s`) |
| **Google Antigravity CLI** | `agy` (`1.5.29`) | **Verified Live (Native Multi-Subagent + `bwrap`, zero Google OAuth)** — via `agenv bridge gemini` -> DeepSeek: real-catalog `deep-code-review` (`116.68s`, `subagent_done=2`, `2` distinct child conversations, `coordinator_agenv_exec=0`, `fixer_bwrap_ok=2`, `verify: PASS`), `smoke-refactor` (`12.57s`) |

### Claude Code (`claude`)
```text
Initialize agenv in this repo without touching ~/.claude: run `agenv quickstart --target . --harness claude --json`, list `agenv registry --tier verified_live --json`, read `agenv playbook deep-code-review`, prepare & dispatch isolated `agenv-runner-ro` for `deep-code-review::reviewer` and `agenv-runner` for `deep-code-review::fixer` with ONLY `boot_doc_path` (if `.claude/agents/agenv-runner*.md` were just created in this session, fall back to `general-purpose` for turn 1), then run `agenv verify <run_id> --json` and `agenv finish <run_id> --cleanup --json`.
```

### DeepSeek Harness (`dsh`)
```text
Initialize agenv in this repo without touching ~/.dsh: run `agenv quickstart --target . --harness dsh --json` (creates `.dsh/agenv-runner.yml` with `agenv-runner-ro` and `agenv-runner` presets), inspect `agenv registry --tier verified_live --json`, read `agenv playbook deep-code-review`, prepare roles with `agenv prepare deep-code-review::reviewer --target . --harness dsh --json` and `agenv prepare deep-code-review::fixer --target . --harness dsh --run-id <run_id> --json`, spawn `agenv-runner-ro` / `agenv-runner` via `dsh`'s `subagent` tool (`--patch .dsh/agenv-runner.yml`, passing ONLY `boot_doc_path`; or use `agenv mount deep-code-review --target . --harness dsh --json` with `--patch <run_dir>/dsh-overlay.yml` for per-role presets), then verify and clean up with `agenv verify <run_id> --json` and `agenv finish <run_id> --cleanup --json`.
```

### OpenAI Codex CLI (`codex`) + Built-in Responses Bridge
If your provider exposes OpenAI Chat Completions (e.g. DeepSeek) rather than the OpenAI Responses API, start the built-in stdlib loopback bridge first (binds `127.0.0.1` only; preserves `multi_agent_v1` tool `"namespace"` for native Codex subagents):

```bash
export DEEPSEEK_API_KEY="<your-key>"
agenv bridge responses --upstream-base-url https://api.deepseek.com --host 127.0.0.1 --port 0 --model deepseek-flash
```

Then paste into Codex CLI (for `agenv-runner-ro` where `shell_tool = false`, Codex has no standalone `read_file`, so the coordinator inlines `BOOT-<role>.md` and target file excerpts into `spawn_agent`):
```text
Initialize agenv in this repo without touching ~/.codex: run `agenv quickstart --target . --harness codex --json`, inspect `agenv registry --tier verified_live --json`, read `agenv playbook deep-code-review`, prepare a run with `agenv prepare deep-code-review --target . --harness codex --json`, natively delegate writable roles to `agenv-runner` (passing `boot_doc_path`) and `readonly: true` roles to `agenv-runner-ro` (`shell_tool = false` — read `BOOT-<role>.md` and target file excerpts yourself and inline them into `spawn_agent`), then run `agenv verify <run_id> --json` and `agenv finish <run_id> --cleanup --json`.
```

### Google Antigravity CLI (`agy`) — Zero Google OAuth Needed
Antigravity supports two official non-OAuth modes:

1. **Direct Gemini API key**: export `GEMINI_API_KEY="<your-key>"` and invoke `agy --settings '{"modelProvider":"gemini"}' ...` (no bridge needed).
2. **DeepSeek / OpenAI-compatible backend via `agenv bridge gemini`** (binds `127.0.0.1` only):

```bash
export DEEPSEEK_API_KEY="<your-key>"
agenv bridge gemini --upstream-base-url https://api.deepseek.com/v1 --host 127.0.0.1 --port 8765 --model deepseek-flash

# Run agy against the loopback bridge (real key stays inside the bridge):
GEMINI_API_KEY="agenv-loopback-dummy" \
GOOGLE_GEMINI_BASE_URL="http://127.0.0.1:8765" \
agy --settings '{"modelProvider":"gemini"}' ...
```

Then paste into Antigravity CLI:
```text
Initialize agenv in this repo without touching ~/.gemini: run `agenv quickstart --target . --harness agy --json`, list `agenv registry --tier verified_live --json`, read `agenv playbook deep-code-review`, run `agenv prepare deep-code-review::reviewer --target . --json`, invoke `agenv-runner-ro` (or `agenv-runner` for writable roles) via `invoke_subagent` with ONLY `boot_doc_path`, then run `agenv verify <run_id> --json` and `agenv finish <run_id> --cleanup --json`.
```

---

## 3-Minute Derivative Workflow (Python -> Assembly Example)

Address every workflow with a canonical 4-level coordinate (`<kind>::<source>::<agent_name>::<branch>[@<role>]`). For example, `recipes/derivatives/researchboost--asm-opt/` adapts ResearchBoost's Python/PyTorch optimizer into an **x86-64/ARM64 C + inline assembly (`gcc`/`objdump`/SIMD)** optimizer (verified live at **34.91x** AVX2+FMA speedup) while preserving 100% of ResearchBoost's Frozen Judge anti-tamper invariants:

```bash
# 1. Inspect workflows by maturity tier & read playbooks
agenv registry --tier verified_live --json
agenv playbook optimize::local::researchboost::asm-opt

# 2. Derive your own branch without duplicating upstream source
#    (writes to $AGENV_HOME/recipes/derivatives/ automatically in wheel installs)
agenv derive optimize::dagroup-pku::researchboost::main \
  --branch avx512-asm \
  --overlay-notes "Target x86-64 AVX-512 FMA kernels with gcc/objdump inspection" \
  --json

# 3. Inspect parent -> child lineage, detect SHA drift, and rebase atomically
agenv lineage --json
agenv sync-check --strict --json
agenv rebase optimize::local::researchboost::asm-opt --json

# 4. Dispatch a derivative role directly by 4-level coordinate
agenv prepare optimize::local::researchboost::asm-opt@optimizer --target /path/to/repo --json
```

---

## Honest Boundaries & API Key Hygiene

- **Sandbox boundary:** `agenv exec` wraps shell commands in `bwrap`, macOS `seatbelt`, or `docker`, and `agenv verify` deterministically catches protected-file tampering via SHA-256 (`FAIL_TAMPERED`). A harness's own built-in file-read tools run in the harness process unless the harness itself is launched inside a sandbox. See [SECURITY.md](SECURITY.md) for the full threat model.
- **API keys:** Provide credentials via environment variables (`DEEPSEEK_API_KEY`, `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY`) or an untracked `.env.local`. Never commit secrets into recipes or prompts; `agenv` forwards only `[runtime].env_passthrough` variables and automatically redacts credentials across logs, diffs, and persisted state.
- **Further reading:** [CONTRIBUTING.md](CONTRIBUTING.md), [docs/ADAPTER_GUIDE.md](docs/ADAPTER_GUIDE.md), [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md), [docs/benchmarks/AB_BENCHMARK_REPORT.md](docs/benchmarks/AB_BENCHMARK_REPORT.md).
