# agpkg Quickstart — Start in 1 Prompt / 一句话快速上手

> **Zero Global Pollution Guarantee:** `agpkg` never edits `~/.claude`, `~/.gemini`, `~/.codex`, `~/.dsh`, or `~/.bashrc`. Core dependencies stay minimal (`pydantic` + `typer` only), every environment lives under `$AGPKG_HOME`, and every workflow runs inside an ephemeral `git-worktree` / `ro-snapshot` using your Harness's native subagent & sandbox runtime plus host-side SHA-256 `freeze` / `verify`.
> **Interactive Docs:** [https://aziily.github.io/agpkg/](https://aziily.github.io/agpkg/) (or `python3 -m http.server 8000 --directory site`).

---

## Start in 1 Prompt (Copy & Paste) / 复制这一句即可完成配置与调度

Paste this **single prompt** into **Claude Code (`claude`)**, **DeepSeek Harness (`dsh`)**, **OpenAI Codex CLI (`codex`)**, or **Antigravity (`agy`)** inside your project directory:

```text
Configure and run an `agpkg` workflow in this project (strictly project-local, zero global pollution — never modify ~/.claude, ~/.gemini, ~/.codex, ~/.dsh, or ~/.bashrc):
1. Verify `agpkg` is installed (`agpkg --help`); if missing, install via `uv tool install <path-to-agpkg>` (or `bash scripts/install.sh --editable <path-to-agpkg> --init-target . --harness auto`).
2. Initialize project-local bootloaders: `agpkg quickstart --target . --harness <claude|dsh|codex|agy> --json`.
3. Discover workflows with `agpkg registry --tier verified_live --json` (or install a community recipe via `agpkg recipe add <source>`) and read the workflow's original playbook via `agpkg playbook <ref>` (e.g. `agpkg playbook deep-code-review` or `agpkg playbook agentless`).
4. Prepare an isolated run via `<pkg>::<role>` (e.g. `deep-code-review::reviewer`, `trailofbits-skills::auditor`) or 4-level derivative coordinate (`optimize::local::researchboost::asm-opt@optimizer`):
   `agpkg prepare <ref> --target . --json`
5. Flexibly orchestrate fresh native `agpkg-runner-ro` (for `readonly: true` roles) and `agpkg-runner` (for writable roles) subagents per the playbook passing ONLY the returned `boot_doc_path` (on Claude Code's very first session after creating `.claude/agents/agpkg-runner*.md`, fall back to `general-purpose` with the same `boot_doc_path`; native `agpkg-runner` / `agpkg-runner-ro` load automatically from session 2+), run `agpkg freeze <run_id> --json` at judge boundaries, inspect with `agpkg inspect-run <run_id> --json`, certify with `agpkg verify <run_id> --json`, and clean up with `agpkg finish <run_id> --cleanup --json`.
```

> **中文极简版（一句话直接贴给主 Agent）：**
> 请在当前项目目录中以零全局污染方式配置并使用 `agpkg`（禁止修改 `~/.claude`、`~/.gemini`、`~/.codex`、`~/.dsh`、`~/.bashrc`）：先执行 `agpkg quickstart --target . --harness <claude|dsh|codex|agy> --json` 初始化项目级 bootloader；用 `agpkg registry --tier verified_live --json` 查看已实测工作流目录（或用 `agpkg recipe add <source>` 安装社区配方），并用 `agpkg playbook <ref>` 读取原工作流剧本；按剧本灵活编排多个隔离的原生子 Agent（只读角色用 `agpkg-runner-ro`，可写角色用 `agpkg-runner`，通过 `agpkg prepare <coord-or-pkg::role> --target . --json` 并仅传递 `boot_doc_path`；Claude Code 首轮新建 `.claude/agents/agpkg-runner*.md` 时先回退到 `general-purpose`，第 2 个会话起原生加载）；阶段间执行 `agpkg freeze <run_id> --json`，用 `agpkg inspect-run <run_id> --json` 查看运行摘要，最后执行 `agpkg verify <run_id> --json` 与 `agpkg finish <run_id> --cleanup --json`。

---

## Install on Linux & macOS (`uv tool install` or `scripts/install.sh`)

`agpkg` wheels bundle all **11 curated recipes** (across 4 domains: `plan`, `build`, `optimize`, `verify`, including `workflow.md` playbooks, per-role `max_turns`, and local role prompts) plus the **`serena` Env Tool Pack** (`tools/serena`) inside `agpkg/_bundled_recipes` and `agpkg/_bundled_tools`, so standalone installs work from any directory outside a source checkout.

### Linux & macOS Prerequisites & Install

No external OS sandbox wrapper (`bubblewrap` / custom kernel sandbox) is required — `agpkg` delegates process sandboxing directly to each Harness's native sandbox (`codex --sandbox`, `dsh --permission-mode`, `claude` tool allowlists, `agy --mode plan`) and layers ephemeral `git-worktree` isolation + physical `hidden_paths` stripping + host-side SHA-256 verification on top. *(Only the optional unmodified `NVlabs/nanolize` 4-role CLI runner requires Linux `bubblewrap` internally.)*

```bash
# 1. Install uv if needed (https://docs.astral.sh/uv/)
#    macOS: brew install uv  |  Linux: curl -LsSf https://astral.sh/uv/install.sh | sh

# 2. Install agpkg as an isolated uv tool (works from any directory)
uv tool install agpkg                         # once published on PyPI
# or from Git / local clone:
uv tool install git+https://github.com/Aziily/agpkg.git

# 3. Verify prerequisites (git, uv, python3, detected harnesses — zero global dotfile edits)
agpkg doctor --json
```

If working from a local git clone, you can also preview or run the zero-pollution checkout script:

```bash
bash scripts/install.sh --check
bash scripts/install.sh --dry-run --init-target /path/to/your-repo --harness auto
bash scripts/install.sh --editable /path/to/agpkg --init-target /path/to/your-repo --harness auto
```

---

## Conda-Style Project Manifests, Profiles & One-Command Runs

For repeatable team setups (like `conda` / `uv` for AI agent workflows):

```bash
# 1. Add & activate a non-secret model routing profile (refuses raw API keys / URL credentials)
agpkg profile add team-router --provider openai-compatible \
  --base-url https://router.internal/v1 --api-key-env TEAM_ROUTER_KEY \
  --fast qwen3-8b --balanced qwen3-32b --strong qwen3-235b
agpkg profile use team-router && agpkg profile check

# 2. Declare workflows + reusable MCP tools in agpkg.project.toml and lock them deterministically
agpkg project init --target . --harness claude,codex \
  -w deep-code-review -w trailofbits-skills -t tools/serena
agpkg sync --target . --json
agpkg sync --target . --frozen --json    # Fails closed if manifest, prompts, or skills drift
agpkg status --target .

# 3. Preview or execute a full isolated run (Playbook DAG, native engine, or composable FLOW.md)
agpkg run deep-code-review::reviewer --target . --task "Audit auth flow" --dry-run --json
agpkg run deep-code-review --target . --task "Audit auth flow"
agpkg run openevolve --engine native --iterations 5 --target .
agpkg flow render flows/dev-ship-loop.flow.md -o dev-ship-loop.html
agpkg flow run flows/dev-ship-loop.flow.md --target . --task "Implement and verify change"

# 3b. Preview and land a verified run's patch onto your repo (or a fresh branch)
agpkg apply <run_id> --check
agpkg apply <run_id> --branch feat/verified-change --json

# 4. Scaffold, validate & install a brand-new isolated agent (local or external GitHub repo)
agpkg recipe new sql-auditor --kind verify --readonly --install --json
agpkg recipe new my-upstream --kind optimize --from-repo github:org/repo --install --json
agpkg recipe validate ./recipes/my-upstream --json

# 5. Zero-pollution subshell activation & export (POSIX bash/zsh & Fish)
eval "$(agpkg env activate researchboost)"
eval "$(agpkg env deactivate)"
agpkg env export > agpkg.project.toml
```

---

## Community Recipes (`agpkg recipe add`), Sandbox Overrides & Run Inspection

### 1. Install, List, and Remove Community / Local Recipes

Install recipes from GitHub (`github:owner/repo[//subpath]`), any Git URL (`https://...`, `file://...`), or a local directory into `$AGPKG_HOME/recipes/installed/`. Installed recipes immediately resolve in `agpkg registry`, `agpkg playbook`, `agpkg prepare`, `agpkg mount`, and `agpkg env create`:

```bash
# Install from a GitHub repo or monorepo subpath (optionally pinned to a SHA/tag)
agpkg recipe add github:org/my-recipes//workflows/sec-review --ref v1.0.0 --json

# Install a local draft recipe under a custom alias
agpkg recipe add ./my-custom-recipe --name my-flow --json

# Overwrite an existing installed recipe atomically
agpkg recipe add ./my-custom-recipe --name my-flow --force --json

# List & remove installed recipes
agpkg recipe list --json
agpkg recipe rm my-flow --json
```

### 2. One-Shot Prepare + Freeze & Audited Execution (`--freeze`, `--sandbox`)

Prepare an isolated worktree, SHA-256 freeze protected paths, and physically strip hidden paths in **1 single CLI call** (valid `--sandbox` values are `native` and `none`):

```bash
# One-shot prepare + freeze + hidden_paths sealing (surfaces recipe max_turns in JSON & BOOT*.md)
agpkg prepare agentless::localizer --target . --freeze --protect tests --json

# Run an audited command inside the isolated worktree with recipe shims on PATH
agpkg exec <run_id> --role repairer --sandbox native -- pytest -q

# Host-side deterministic SHA-256 tamper & test verification
agpkg verify <run_id> --json
```

### 3. Inspect Run State, Audit Logs & Verdict (`agpkg inspect-run`)

Summarize `state.json`, `audit.jsonl`, `freeze_manifest.json`, and `report.json` with automatic secret redaction:

```bash
# Concise human-readable summary
agpkg inspect-run <run_id>

# Structured JSON (total_calls, succeeded, failed, by_role, sandboxes_used, verification)
agpkg inspect-run <run_id> --json
```

---

## Per-Harness 1-Prompt Snippets (4/4 Live-Verified)

| Harness | ID | Status & Native Multi-Subagent Proof |
|---|---|---|
| **Claude Code** | `claude` (`2.1.337`) | **Verified Live (Native Multi-Subagent + Worktree + SHA-256 Gate)** — all 11 curated recipes (`deep-code-review`, `agentless` 10/10 real OSS bugs, `nanolize` 6/6 real OSS repos, `researchboost` 9/9 repeats, `researchboost::asm-opt`, `openevolve` `--engine native`, `trailofbits-skills` `F1=1.00`, `brainstorm`/`coder`/`debugger`/`verifier`), `tools/serena`, plus `agpkg flow run` & `recipe new` |
| **DeepSeek Harness** | `dsh` (`0.2.3-alpha.4`) | **Verified Live (Native Multi-Subagent + Native Permission Modes)** — `deep-code-review`, `agentless`, and `trailofbits-skills` (`F1 = 1.00`, 8 multi-file CWE modules, `0` host `~/.dsh` writes) |
| **OpenAI Codex CLI** | `codex` (`0.177.4`) | **Verified Live (Native Multi-Subagent + Native `--sandbox`)** — via `agpkg bridge responses`: `deep-code-review`, `agentless`, and `trailofbits-skills` (`F1 = 1.00`, 8 multi-file CWE modules, `0` host `~/.codex` writes) |
| **Google Antigravity CLI** | `agy` (`1.5.29`) | **Verified Live (Native Multi-Subagent + `--mode plan`, zero Google OAuth)** — via `agpkg bridge gemini`: `deep-code-review` & `agentless` (`83.90s`, `verify: PASS`, `0` host `~/.gemini` writes) |

### Claude Code (`claude`)
```text
Initialize agpkg in this repo without touching ~/.claude: run `agpkg quickstart --target . --harness claude --json`, list `agpkg registry --tier verified_live --json`, read `agpkg playbook deep-code-review`, prepare & dispatch isolated `agpkg-runner-ro` for `deep-code-review::reviewer` and `agpkg-runner` for `deep-code-review::fixer` with ONLY `boot_doc_path` (if `.claude/agents/agpkg-runner*.md` were just created in this session, fall back to `general-purpose` for turn 1), then run `agpkg verify <run_id> --json` and `agpkg finish <run_id> --cleanup --json`.
```

### DeepSeek Harness (`dsh`)
```text
Initialize agpkg in this repo without touching ~/.dsh: run `agpkg quickstart --target . --harness dsh --json` (creates `.dsh/agpkg-runner.yml` with `agpkg-runner-ro` and `agpkg-runner` presets), inspect `agpkg registry --tier verified_live --json`, read `agpkg playbook deep-code-review`, prepare roles with `agpkg prepare deep-code-review::reviewer --target . --harness dsh --json` and `agpkg prepare deep-code-review::fixer --target . --harness dsh --run-id <run_id> --json`, spawn `agpkg-runner-ro` / `agpkg-runner` via `dsh`'s `subagent` tool (`--patch .dsh/agpkg-runner.yml`, passing ONLY `boot_doc_path`; or use `agpkg mount deep-code-review --target . --harness dsh --json` with `--patch <run_dir>/dsh-overlay.yml` for per-role presets), then verify and clean up with `agpkg verify <run_id> --json` and `agpkg finish <run_id> --cleanup --json`.
```

### OpenAI Codex CLI (`codex`) + Built-in Responses Bridge
If your provider exposes OpenAI Chat Completions (e.g. DeepSeek) rather than the OpenAI Responses API, start the built-in stdlib loopback bridge first (binds `127.0.0.1` only; preserves `multi_agent_v1` tool `"namespace"` for native Codex subagents):

```bash
export DEEPSEEK_API_KEY="<your-key>"
agpkg bridge responses --upstream-base-url https://api.deepseek.com --host 127.0.0.1 --port 0 --model deepseek-flash
```

Then paste into Codex CLI (for `agpkg-runner-ro` where `shell_tool = false`, Codex has no standalone `read_file`, so the coordinator inlines `BOOT-<role>.md` and target file excerpts into `spawn_agent`):
```text
Initialize agpkg in this repo without touching ~/.codex: run `agpkg quickstart --target . --harness codex --json`, inspect `agpkg registry --tier verified_live --json`, read `agpkg playbook deep-code-review`, prepare a run with `agpkg prepare deep-code-review --target . --harness codex --json`, natively delegate writable roles to `agpkg-runner` (passing `boot_doc_path`) and `readonly: true` roles to `agpkg-runner-ro` (`shell_tool = false` — read `BOOT-<role>.md` and target file excerpts yourself and inline them into `spawn_agent`), then run `agpkg verify <run_id> --json` and `agpkg finish <run_id> --cleanup --json`.
```

### Google Antigravity CLI (`agy`) — Zero Google OAuth Needed
Antigravity supports two official non-OAuth modes:

1. **Direct Gemini API key**: export `GEMINI_API_KEY="<your-key>"` and invoke `agy --settings '{"modelProvider":"gemini"}' ...` (no bridge needed).
2. **DeepSeek / OpenAI-compatible backend via `agpkg bridge gemini`** (binds `127.0.0.1` only):

```bash
export DEEPSEEK_API_KEY="<your-key>"
agpkg bridge gemini --upstream-base-url https://api.deepseek.com/v1 --host 127.0.0.1 --port 8765 --model deepseek-flash

# Run agy against the loopback bridge (real key stays inside the bridge):
GEMINI_API_KEY="agpkg-loopback-dummy" \
GOOGLE_GEMINI_BASE_URL="http://127.0.0.1:8765" \
agy --settings '{"modelProvider":"gemini"}' ...
```

Then paste into Antigravity CLI:
```text
Initialize agpkg in this repo without touching ~/.gemini: run `agpkg quickstart --target . --harness agy --json`, list `agpkg registry --tier verified_live --json`, read `agpkg playbook deep-code-review`, run `agpkg prepare deep-code-review::reviewer --target . --json`, invoke `agpkg-runner-ro` (or `agpkg-runner` for writable roles) via `invoke_subagent` with ONLY `boot_doc_path`, then run `agpkg verify <run_id> --json` and `agpkg finish <run_id> --cleanup --json`.
```

---

## 3-Minute Derivative Workflow (Python -> Assembly Example)

Address every workflow with a canonical 4-level coordinate (`<kind>::<source>::<agent_name>::<branch>[@<role>]`). For example, `recipes/derivatives/researchboost--asm-opt/` adapts ResearchBoost's Python/PyTorch optimizer into an **x86-64/ARM64 C + inline assembly (`gcc`/`objdump`/SIMD)** optimizer (verified live at **34.91x** AVX2+FMA speedup) while preserving 100% of ResearchBoost's Frozen Judge anti-tamper invariants:

```bash
# 1. Inspect workflows by maturity tier & read playbooks
agpkg registry --tier verified_live --json
agpkg playbook optimize::local::researchboost::asm-opt

# 2. Derive your own branch without duplicating upstream source
#    (writes to $AGPKG_HOME/recipes/derivatives/ automatically in wheel installs)
agpkg derive optimize::dagroup-pku::researchboost::main \
  --branch avx512-asm \
  --overlay-notes "Target x86-64 AVX-512 FMA kernels with gcc/objdump inspection" \
  --json

# 3. Inspect parent -> child lineage, detect SHA drift, and rebase atomically
agpkg lineage --json
agpkg sync-check --strict --json
agpkg rebase optimize::local::researchboost::asm-opt --json

# 4. Dispatch a derivative role directly by 4-level coordinate
agpkg prepare optimize::local::researchboost::asm-opt@optimizer --target /path/to/repo --json
```

---

## Honest Boundaries & API Key Hygiene

- **Isolation & verification boundary:** `agpkg` delegates process sandboxing to each Harness's native sandbox (`codex --sandbox`, `dsh --permission-mode`, `claude` tool allowlists, `agy --mode plan`), enforces physical `git-worktree` / `hidden_paths` stripping (including git-history sealing), and deterministically catches any 1-byte protected-file tampering via host-side SHA-256 `agpkg verify` (`FAIL_TAMPERED`). See [SECURITY.md](SECURITY.md) for the full threat model.
- **API keys:** Provide credentials via environment variables (`DEEPSEEK_API_KEY`, `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY`) or an untracked `.env.local`. Never commit secrets into recipes or prompts; `agpkg` forwards only `[runtime].env_passthrough` variables and automatically redacts credentials across logs, diffs, and persisted state.
- **Further reading:** [CONTRIBUTING.md](CONTRIBUTING.md), [docs/ADAPTER_GUIDE.md](docs/ADAPTER_GUIDE.md), [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md), [docs/benchmarks/BENCHMARKS.md](docs/benchmarks/BENCHMARKS.md).
