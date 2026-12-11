# agenv Quickstart — Start in 1 Prompt / 一句话快速上手

> **Zero Global Pollution Guarantee:** `agenv` never edits `~/.claude`, `~/.gemini`, `~/.codex`, `~/.dsh`, or `~/.bashrc`. Core dependencies stay minimal (`pydantic` + `typer` only), every environment lives under `$AGENV_HOME`, and every workflow runs inside an isolated git worktree / snapshot + fail-closed `bwrap` (Linux) or `docker` (cross-platform) sandbox.

---

## Start in 1 Prompt (Copy & Paste) / 复制这一句即可完成配置与调度

Paste this **single prompt** into **Claude Code (`claude`)**, **DeepSeek Harness (`dsh`)**, **OpenAI Codex CLI (`codex`)**, or **Antigravity (`agy`)** inside your project directory:

```text
Configure and run an `agenv` workflow in this project (strictly project-local, zero global pollution — never modify ~/.claude, ~/.gemini, ~/.codex, ~/.dsh, or ~/.bashrc):
1. Verify `agenv` is installed (`agenv --help`); if missing, install via `uv tool install <path-to-agenv>` (or `bash scripts/install.sh --editable <path-to-agenv> --init-target . --harness auto`).
2. Initialize project-local bootloaders: `agenv quickstart --target . --harness <claude|dsh|codex|agy> --json`.
3. Discover workflows with `agenv registry --tier verified_live --json` (or `agenv registry --json` for all 11 curated workflows) and read the workflow's original playbook via `agenv playbook <ref>` (e.g. `agenv playbook deep-code-review` or `agenv playbook agentless`).
4. Prepare an isolated run via `<pkg>::<role>` (e.g. `deep-code-review::reviewer`, `trailofbits-skills::auditor`) or 4-level derivative coordinate (`optimize::local::researchboost::asm-opt@optimizer`):
   `agenv prepare <ref> --target . --json`
5. Flexibly orchestrate fresh native `agenv-runner-ro` (for `readonly: true` roles) and `agenv-runner` (for writable roles) subagents per the playbook passing ONLY the returned `boot_doc_path` (on Claude Code's very first session after creating `.claude/agents/agenv-runner*.md`, fall back to `general-purpose` with the same `boot_doc_path`; native `agenv-runner` / `agenv-runner-ro` load automatically from session 2+), run `agenv freeze <run_id> --json` at judge boundaries, certify with `agenv verify <run_id> --json`, and clean up with `agenv finish <run_id> --cleanup --json`.
```

> **中文极简版（一句话直接贴给主 Agent）：**
> 请在当前项目目录中以零全局污染方式配置并使用 `agenv`（禁止修改 `~/.claude`、`~/.gemini`、`~/.codex`、`~/.dsh`、`~/.bashrc`）：先执行 `agenv quickstart --target . --harness <claude|dsh|codex|agy> --json` 初始化项目级 bootloader；用 `agenv registry --tier verified_live --json` 查看已实测工作流目录，并用 `agenv playbook <ref>` 读取原工作流剧本；按剧本灵活编排多个隔离的原生子 Agent（只读角色用 `agenv-runner-ro`，可写角色用 `agenv-runner`，通过 `agenv prepare <coord-or-pkg::role> --target . --json` 并仅传递 `boot_doc_path`；Claude Code 首轮新建 `.claude/agents/agenv-runner*.md` 时先回退到 `general-purpose`，第 2 个会话起原生加载）；阶段间执行 `agenv freeze <run_id> --json`，最后执行 `agenv verify <run_id> --json` 与 `agenv finish <run_id> --cleanup --json`。

---

## Install Options (Wheel / `uv tool` or Local Checkout Script)

`agenv` packages all 11 curated workflow recipes (including `workflow.md` playbooks and local role prompts) inside the wheel (`agenv/_bundled_recipes`), so wheel installs work from any directory outside the repository. Reusable MCP capability servers (`serena`, `browser-use`) live separately under `tools/`. When deriving custom workflows outside a repo checkout, `agenv derive` writes automatically to `$AGENV_HOME/recipes/derivatives/`.

```bash
# Option A: Standalone wheel / uv tool install (bundled workflows + playbooks included)
uv tool install /path/to/agenv

# Option B: Check prerequisites (uv, git, python3, bwrap) & detected harnesses
bash scripts/install.sh --check

# Preview without changing any files
bash scripts/install.sh --dry-run --init-target /path/to/your-repo --harness auto

# Install isolated CLI venv under $AGENV_HOME and initialize project-local bootloader
bash scripts/install.sh --editable /path/to/agenv --init-target /path/to/your-repo --harness auto
```

### Cross-Platform Sandbox Fallback & Honest Boundaries

On Linux hosts with unprivileged user namespaces, workflows default to `sandbox = "bwrap"` (with worktree `.git` ro-binds strictly pinned to `target_repo/.git`, `<ws>/.git` pointer overlaid read-only against pointer hijacking, and real OS passwd home `pwd.getpwuid` dotdirs protected even when `$HOME` is overridden). On macOS, Windows, or locked-down containers without `bwrap`, set `sandbox = "docker"` in `[isolation]` (fail-closed `docker run --rm --init --read-only --tmpfs /tmp` with Docker worktree `.git` ro-bind parity, `<ws>/.git` read-only overlay, and `:ro` / `--tmpfs` overlays; raises `SandboxError` rather than silently degrading to `none` if Docker or the image is unavailable).

> **Honest Boundaries:**
> - **Sandbox boundary:** `agenv exec` wraps shell commands in `bwrap` (`--ro-bind` / `--tmpfs`) or `docker`, and `agenv verify` deterministically catches any protected-file tampering via SHA-256 (`FAIL_TAMPERED`). A harness's own built-in file-read tools run in the harness process unless the harness itself is launched inside `bwrap` (as `NVlabs/nanolize` does). Use `agenv-runner-ro` for `readonly: true` roles alongside `agenv freeze` + `agenv verify`.
> - **Verification scope:** `tools/browser-use` is TOML-only (`experimental`, not yet live-executed); `codex` live E2E was verified via `agenv bridge responses` -> DeepSeek rather than `api.openai.com`; `agy` live E2E was verified via `agenv bridge gemini` -> DeepSeek rather than Google OAuth.

---

## Per-Harness 1-Prompt Snippets & Native Multi-Subagent Verification (4/4 Live-Verified)

| Harness | ID | Status & Native Multi-Subagent Proof |
|---|---|---|
| **Claude Code** | `claude` (`2.1.337`) | **Verified Live (Native Multi-Subagent + `bwrap`)** — normal session (no `--agent` flag): all 11 curated workflows including real-catalog `deep-code-review` (`74.17s`, `agenv-runner-ro: 1` `bwrap` `git status` + `agenv-runner: 1` `bwrap` `pytest -q`, `verify: PASS`), `agentless` (`2/2`), `pr-agent` (`2/2`), `storm` (`2/2`), `ai-scientist-v2` (`4/4`), `nanolize`, `researchboost`, `researchboost::asm-opt`, `openevolve`, `smoke-refactor`, 1-prompt onboarding |
| **DeepSeek Harness** | `dsh` (`0.2.2-rc.5`) | **Verified Live (Native Multi-Subagent + `bwrap`)** — `tests/e2e/harnesses/test_dsh_live.py`: real-catalog `deep-code-review` (`101.80s`, `2` catalog presets `reviewer` + `fixer`, `2` child `session.v4.jsonl.zstd` sessions, `0` direct edits, child-subagent `bwrap` `pytest -q` `rc=0`, `verify: PASS`), synthetic multi-role (`62.45s`), `trailofbits-skills` (`3/3` vulns, `41.01s`), `smoke-refactor` (`15.01s`) |
| **OpenAI Codex CLI** | `codex` (`0.175.0`) | **Verified Live (Native Multi-Subagent + `bwrap`)** — `tests/e2e/harnesses/test_codex_live.py` via `agenv bridge responses` -> DeepSeek: real-catalog `deep-code-review` (`71.06s`, `6` `collab_tool_call` events: `spawn_agent=2`, `wait=2`, `close_agent=2`, `2` completed child threads, child-subagent `bwrap` `pytest -q` `rc=0`, `verify: PASS`), synthetic multi-role (`42.46s`), `smoke-refactor` (`11.24s`) |
| **Google Antigravity CLI** | `agy` (`1.5.29`) | **Verified Live (Native Multi-Subagent + `bwrap`, zero Google OAuth needed)** — `tests/e2e/harnesses/test_agy_live.py` via `agenv bridge gemini` -> DeepSeek (`--settings '{"modelProvider":"gemini"}'` + `GEMINI_API_KEY` + `GOOGLE_GEMINI_BASE_URL`): real-catalog `deep-code-review` (`116.68s`, `subagent_done=2`, `types=['agenv-deep-code-review-reviewer', 'agenv-deep-code-review-fixer']`, `distinct_subagent_convs=2`, `coordinator_agenv_exec=0`, `fixer_bwrap_ok=2`, `verify: PASS`), `smoke-refactor` (`12.57s`, `verify: PASS`) |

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

Then paste into Codex CLI (note: for `agenv-runner-ro` where `shell_tool = false`, Codex has no standalone `read_file`, so the coordinator inlines `BOOT-<role>.md` and target file excerpts into `spawn_agent`):
```text
Initialize agenv in this repo without touching ~/.codex: run `agenv quickstart --target . --harness codex --json`, inspect `agenv registry --tier verified_live --json`, read `agenv playbook deep-code-review`, prepare a run with `agenv prepare deep-code-review --target . --harness codex --json`, natively delegate writable roles to `agenv-runner` (passing `boot_doc_path`) and `readonly: true` roles to `agenv-runner-ro` (`shell_tool = false` — read `BOOT-<role>.md` and target file excerpts yourself and inline them into `spawn_agent`), then run `agenv verify <run_id> --json` and `agenv finish <run_id> --cleanup --json`.
```

### Google Antigravity CLI (`agy`) — Zero Google OAuth Needed
Antigravity supports two official non-OAuth modes:

1. **Direct Gemini API key**: export `GEMINI_API_KEY="<your-key>"` and invoke `agy --settings '{"modelProvider":"gemini"}' ...` (no bridge needed).
2. **DeepSeek / OpenAI-compatible backend via `agenv bridge gemini`** (binds `127.0.0.1` only; supports both `GOOGLE_GEMINI_BASE_URL` + `--settings '{"modelProvider":"gemini"}'` and `AGY_LLM_GATEWAY_URL`):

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

`agenv` addresses every workflow with a canonical 4-level coordinate:

```text
<kind>::<source>::<agent_name>::<branch>[@<role>]
```

For example, `recipes/derivatives/researchboost--asm-opt/` adapts ResearchBoost's Python/PyTorch optimizer into an **x86-64/ARM64 C + inline assembly (`gcc`/`objdump`/SIMD)** optimizer (live verified at **34.91x** AVX2+FMA speedup) while preserving 100% of ResearchBoost's Frozen Judge `bwrap` anti-tamper invariants:

```bash
# 1. Inspect workflows by maturity tier (11/11 verified_live, 0 experimental) & read playbooks
agenv registry --tier verified_live --json
agenv playbook optimize::local::researchboost::asm-opt

# 2. Derive your own branch without duplicating upstream source
#    (preserves [workflow] & copies local:// playbooks; writes to $AGENV_HOME/recipes/derivatives/ in wheel installs)
agenv derive optimize::dagroup-pku::researchboost::main \
  --branch avx512-asm \
  --overlay-notes "Target x86-64 AVX-512 FMA kernels with gcc/objdump inspection" \
  --json

# 3. Inspect parent -> child lineage, check SHA drift, and rebase atomically
agenv lineage --json
agenv sync-check --json
agenv rebase optimize::local::researchboost::asm-opt --json

# 4. Dispatch a derivative role directly by 4-level coordinate
agenv prepare optimize::local::researchboost::asm-opt@optimizer --target /path/to/repo --json
```

---

## Benchmark Reports & API Key Hygiene

- Full engineering & milestone logs: [docs/benchmarks/OVERNIGHT_REPORT.md](docs/benchmarks/OVERNIGHT_REPORT.md)
- Main-conversation multi-subagent A/B benchmark report: [docs/benchmarks/AB_BENCHMARK_REPORT.md](docs/benchmarks/AB_BENCHMARK_REPORT.md)

Provide LLM credentials via environment variables (e.g., `export DEEPSEEK_API_KEY=...`, `export ANTHROPIC_API_KEY=...`, `export OPENAI_API_KEY=...`, `export GEMINI_API_KEY=...`) or an untracked `.env.local`. Never commit secrets into recipes, `agenv.toml`, or prompts; `agenv` only forwards variables explicitly listed in `[runtime].env_passthrough` into sandboxed subprocesses and automatically redacts credentials across logs, diffs, and persisted state.
