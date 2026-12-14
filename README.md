# agenv

**Run any multi-step AI Workflow Agent natively inside Claude Code, Codex CLI, DeepSeek Harness, or Antigravity — with OS-level sandboxing, SHA-256 anti-tamper verification, and zero global dotfile pollution.**

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](pyproject.toml)
[![Platforms: Linux | macOS](https://img.shields.io/badge/platforms-Linux%20%7C%20macOS-brightgreen.svg)](SECURITY.md)
[![Interactive Docs](https://img.shields.io/badge/docs-Interactive%20Site-6366f1.svg)](https://aziily.github.io/agenv/)

> **Interactive Architecture & Workflow Docs (SGLang-style):** Explore animated dual-layer diagrams of how all **11 curated agents + 2 MCP tools** work upstream and how `agenv` integrates them at **[https://aziily.github.io/agenv/](https://aziily.github.io/agenv/)** (or locally via `python3 -m http.server 8000 --directory site`).

---

## Why `agenv`? (30-Second Pitch)

Great open-source AI workflows (`NVlabs/nanolize`, `ResearchBoost-Agent`, `OpenEvolve`, `Agentless`, `STORM`, `PR-Agent`, `AI-Scientist-v2`, `trailofbits-skills`) ship rich multi-role methodologies — but installing them usually pollutes your host environment, hardcodes a single LLM framework, or lets an agent silently edit its own test suite.

`agenv` solves this as a **minimal, declarative overlay** (`pydantic` + `typer` only — zero LLM agent frameworks):

1. **Isolated dependencies & workspaces** — pins upstream repos to exact 40-char Git SHAs under `$AGENV_HOME/store/` and executes inside ephemeral `git-worktree` / `ro-snapshot` / `dedicated-dir` workspaces.
2. **Cross-platform fail-closed sandboxing** — enforces read-only judges, hidden secrets, and masked host dotfiles via Linux `bwrap`, macOS Seatbelt (`sandbox-exec`), or cross-platform `docker` (never silently degrades to `none`).
3. **Playbook-driven native subagents** — hands your host harness's main agent the workflow's original playbook (`agenv playbook <ref>`) and thin read-only/writable bootloaders (`agenv-runner-ro` / `agenv-runner`), so reasoning stays 100% native in **Claude Code (`claude`)**, **DeepSeek Harness (`dsh`)**, **OpenAI Codex CLI (`codex`)**, and **Antigravity (`agy`)**.
4. **Deterministic SHA-256 Frozen Judge** — locks tests/benchmarks between phases (`agenv freeze`) and catches any modification, deletion, or symlink injection (`agenv verify` -> `FAIL_TAMPERED`).
5. **Decoupled community recipe channel** — install third-party workflows from any GitHub repo or local directory with `agenv recipe add`, inspect run telemetry with `agenv inspect-run`, and derive/rebase your own variants with `agenv derive` & `agenv rebase`.

### Mental Model: `conda` for AI Agent Workflows (and Why OS Sandboxing Still Matters)

| Concern | Python (`conda` / `uv`) | AI Agent Workflows (`agenv`) |
|---|---|---|
| Declarative Project Manifest & Lockfile | `environment.yml` / `pyproject.toml` + `uv.lock` | `agenv.project.toml` (`agenv project init`) + deterministic `agenv.lock.json` (`agenv sync` / `agenv sync --frozen` with full recipe-tree SHA-256 & collision checks) |
| Environment Activation & Export | `conda activate` / `conda deactivate` / `conda env export` | `eval "$(agenv env activate <name>)"` / `eval "$(agenv env deactivate)"` (POSIX & Fish, zero `~/.zshrc` mutation) + `agenv env export` |
| Safe Model / Provider Profiles | `.condarc` channels | `agenv profile add / use / check / list / rm` (`$AGENV_HOME/profiles.json` — stores env var *names* only, rejects raw API keys & URL credentials) |
| One-Command Execution & Status | `conda run` / `conda info` | `agenv run <ref> --target . --task "..."` (`--dry-run`, `--auto-env`, `--strict-platform`) + `agenv status` |
| Reasoning & Subagent Loop | N/A | **100% inherited from your host harness** (`claude`, `codex`, `dsh`, `agy`) — zero Python agent loop |
| Per-Path Enforcement Inside a Workspace | N/A | **Why `agenv exec` exists:** Host harness defaults cannot lock `bench/`/`tests/` read-only while `candidate/` stays writable, nor hide `formulation/`/`prep/` across phases. `agenv exec` enforces those path-level contracts at the OS kernel level (and explicitly skips double-wrapping workflows like `NVlabs/nanolize` that run their own internal sandbox). |
| Deterministic Acceptance | Unit tests | `agenv freeze` (SHA-256) + sandboxed, zero-API-key `agenv verify` (`FAIL_TAMPERED` on 1-byte mutation) |

---

## Conda-Style Project Environment Workflow (`project init` -> `sync --frozen` -> `profile` -> `run`)

Manage all workflows, reusable MCP tools, model profiles, and lockfiles for a repository declaratively — with strict composition conflict checks (shim/MCP/duplicate-coord collisions) and zero global dotfile pollution:

```bash
# 1. Configure a safe non-secret model routing profile (stores env var NAME, never key value)
agenv profile add local-sglang --provider openai-compatible \
  --base-url http://127.0.0.1:30000/v1 --api-key-env SGLANG_API_KEY \
  --fast qwen3-8b --balanced qwen3-32b --strong qwen3-235b
agenv profile use local-sglang
agenv profile check

# 2. Declare a reproducible project stack (workflows + reusable MCP tools)
agenv project init --target . --harness claude,codex \
  -w deep-code-review -w trailofbits-skills -w researchboost -t tools/serena

# 3. Sync bootloaders & generate deterministic agenv.lock.json (full recipe-tree SHA-256)
agenv sync --target . --json
agenv sync --target . --frozen --json   # CI / teammate drift gate (fails closed on 1-byte prompt/manifest drift)
agenv status --target .                 # Single-glance manifest, lock, env, sandbox & recent runs dashboard

# 4. One-command isolated orchestration — single role, multi-stage Playbook DAG, OR native upstream engine
#    (auto-manages loopback Responses/Gemini bridges for codex & agy on Chat Completions profiles)
agenv run deep-code-review --target . --task "Audit and fix auth module" --dry-run --json
agenv run deep-code-review --target . --task "Audit and fix auth module"
agenv run deep-code-review::reviewer --target . --task "Read-only security audit"
agenv run openevolve --engine native --iterations 5 --target . --model-profile deepseek-test
agenv run storm --engine native --task "QuasarKV Architecture" --target . --model-profile deepseek-test

# 5. Subshell env activation & reproducible export (never edits ~/.zshrc or ~/.bashrc)
eval "$(agenv env activate researchboost)"
eval "$(agenv env deactivate)"
agenv env export > agenv.project.toml
```

---

## Cross-Platform Sandbox Matrix (Linux & macOS)

Recipes can request `sandbox = "auto"`, `"bwrap"`, `"seatbelt"`, `"docker"`, or `"none"`. Override per command via `agenv exec <run_id> --sandbox <backend> -- <cmd>` or `AGENV_SANDBOX=<backend>`.

| Platform | Default (`auto` / `bwrap` recipe) | Native Backend | Container Fallback | Doctor Check |
|---|---|---|---|---|
| **Linux** | `bwrap` (Bubblewrap) | `bwrap` (`--unshare-pid`, `--die-with-parent`, `--ro-bind`, `--tmpfs`, pinned worktree `.git`, real passwd home dotdir hiding) | `docker` (`--read-only`, host `uid:gid`, `:ro` / `--tmpfs`, deduplicated mounts, optional `--gpus all`) | `agenv doctor --json` verifies `bwrap` + `sandbox_backends` |
| **macOS (`darwin`)** | `seatbelt` (maps Linux `bwrap` recipes automatically) | `/usr/bin/sandbox-exec` (hardened SBPL: `0600` atomic profile, `0700` per-invocation scratch dir — no blanket `/tmp` writes, `deny file-link`, ancestor `file-write-unlink` rename guard, `same-sandbox` signal isolation, Keychain/clipboard Mach deny, mirrored `<target_repo>` hidden paths & `0600` secret denial) | `docker` (Docker Desktop / Colima / OrbStack with full mount parity) | `agenv doctor --json` kernel-probes `seatbelt_sandbox.ok` + `sandbox_backends` |

> **Fail-closed guarantee:** If no compatible sandbox backend is available on the host, `agenv` raises `SandboxError` and **never** silently falls back to `sandbox = "none"`. `agenv verify` also executes `verify_command` inside the active OS sandbox with zero ambient LLM API keys (supports explicit `--sandbox` / `AGENV_SANDBOX` override when already inside an outer container).

---

## Start in 1 Prompt / 一句话即用

No manual dotfiles or harness reconfiguration required. Paste this **single prompt** into **Claude Code (`claude`)**, **DeepSeek Harness (`dsh`)**, **OpenAI Codex CLI (`codex`)**, or **Antigravity (`agy`)** inside your project (see [QUICKSTART.md](QUICKSTART.md) for per-harness snippets):

```text
Configure and run an `agenv` workflow in this project (strictly project-local, zero global pollution — never modify ~/.claude, ~/.gemini, ~/.codex, ~/.dsh, or ~/.bashrc):
1. Verify `agenv` is installed (`agenv --help`); if missing, install via `uv tool install agenv` (or `bash scripts/install.sh --editable <path-to-agenv> --init-target . --harness auto`).
2. Initialize project-local bootloaders: `agenv quickstart --target . --harness <claude|dsh|codex|agy> --json`.
3. Discover curated workflows with `agenv registry --tier verified_live --json` (or install a community recipe via `agenv recipe add <source>`) and read the chosen workflow's playbook via `agenv playbook <ref>` (e.g. `agenv playbook deep-code-review`).
4. Prepare an isolated run via `<pkg>::<role>` (e.g. `deep-code-review::reviewer`, `agentless::localizer`) or 4-level coordinate (`optimize::local::researchboost::asm-opt@optimizer`):
   `agenv prepare <ref> --target . --json`
5. Flexibly orchestrate fresh native `agenv-runner-ro` (for `readonly: true` roles) and `agenv-runner` (for writable roles) subagents per the playbook passing ONLY `boot_doc_path` (on Claude Code's very first session after creating `.claude/agents/agenv-runner*.md`, fall back to `general-purpose` with the same `boot_doc_path`; native `agenv-runner` / `agenv-runner-ro` load automatically from session 2+), call `agenv freeze <run_id> --json` at judge boundaries, inspect with `agenv inspect-run <run_id> --json`, certify with `agenv verify <run_id> --json`, and clean up with `agenv finish <run_id> --cleanup --json`.
```

> **中文快速入口：** 直接复制上方提示词（或 [QUICKSTART.md](QUICKSTART.md) 中的中文一句话指令）给主 Agent，即可在 1 轮对话内完成零污染初始化、`agenv registry` 工作流发现、`agenv playbook <ref>` 剧本读取与原生多子 Agent 编排。

### Quick Install (Linux & macOS)

```bash
# Option A: Standalone wheel / uv tool install (all 11 curated workflows bundled inside wheel)
uv tool install /path/to/agenv

# Option B: Check OS prerequisites (Linux bwrap / macOS Seatbelt / Docker, uv, git)
bash scripts/install.sh --check

# Option C: Zero-pollution isolated venv + project-local bootloader setup
bash scripts/install.sh --editable /path/to/agenv --init-target /path/to/your-repo --harness auto

# Verify host readiness & cross-platform sandbox backends
agenv doctor --json
```

---

## Supported Harnesses (4/4 Native Multi-Subagent Live-Verified)

| Harness | ID | Live Multi-Subagent Proof (`deep-code-review` + `bwrap` + `verify: PASS`) | Project-Local Entrypoints | Host Dotfiles Touched |
|---|---|---|---|---|
| **Claude Code** | `claude` | **Verified Live** — normal session dispatching native `agenv-runner-ro` + `agenv-runner` across all 11 curated workflows (`deep-code-review` `74.17s`, `agentless`, `pr-agent`, `storm`, `ai-scientist-v2`, `nanolize`, `researchboost`, `researchboost::asm-opt`, `openevolve`, `smoke-refactor`, 1-prompt onboarding) | `.claude/skills/agenv/SKILL.md`, `.claude/agents/agenv-runner*.md`, `.mcp.json` | **None** (`~/.claude` untouched) |
| **DeepSeek Harness** | `dsh` | **Verified Live** — real-catalog `deep-code-review` (`101.80s`, `2` catalog presets, `2` child `session.v4.jsonl.zstd` sessions, `0` coordinator edits, child `bwrap` `pytest -q` `rc=0`), `trailofbits-skills` (`3/3` vulns, `41.01s`), `smoke-refactor` (`15.01s`) | `.dsh/skills/agenv/SKILL.md`, `.dsh/agenv-runner.yml`, `<run_dir>/dsh-overlay.yml`, `AGENTS.md` | **None** (`~/.dsh` untouched) |
| **OpenAI Codex CLI** | `codex` | **Verified Live** (via built-in loopback `agenv bridge responses`) — real-catalog `deep-code-review` (`71.06s`, `6` `collab_tool_call` events: `spawn_agent=2`, `wait=2`, `close_agent=2`, `2` child threads, child `bwrap` `pytest -q` `rc=0`), `smoke-refactor` (`11.24s`) | `.codex/skills/agenv/SKILL.md`, `.codex/agents/agenv-runner*.toml`, `.codex/config.toml`, `AGENTS.md` | **None** (`~/.codex` untouched) |
| **Google Antigravity CLI** | `agy` | **Verified Live** (zero Google OAuth via built-in loopback `agenv bridge gemini`) — real-catalog `deep-code-review` (`116.68s`, `subagent_done=2`, `2` distinct subagent conversations, `coordinator_agenv_exec=0`, `fixer_bwrap_ok=2`), `smoke-refactor` (`12.57s`) | `.agents/skills/agenv/SKILL.md`, `.agents/agents/agenv-runner*/agent.md`, `.agents/mcp_config.json` | **None** (`~/.gemini` untouched) |

Want to add Cursor, Windsurf, OpenCode, or Gemini CLI? See [docs/ADAPTER_GUIDE.md](docs/ADAPTER_GUIDE.md).

---

## Community Recipe Channel (`agenv recipe add`) & Observability (`agenv inspect-run`)

Recipes are decoupled from the core repository — anyone can publish, share, and install validated Schema v1.1 workflow recipes without opening a PR into `agenv`:

```bash
# Install a community recipe from GitHub (root or monorepo //subpath) or local dir
agenv recipe add github:org/my-recipes//workflows/sec-review --ref <40-char-sha-or-tag>
agenv recipe add ./my-local-recipe --name my-flow

# List & manage installed recipes under $AGENV_HOME/recipes/installed/
agenv recipe list --json
agenv registry --json
agenv recipe rm my-flow

# Override sandbox backend per exec call (auto | bwrap | seatbelt | docker | none)
agenv exec <run_id> --role fixer --sandbox auto -- pytest -q

# Inspect run state, per-role exec stats, sandboxes used, frozen file count & verdict
agenv inspect-run <run_id>
agenv inspect-run <run_id> --json
```

Recipe resolution priority: `--recipes-dir` -> `$AGENV_HOME/recipes/` -> `$AGENV_HOME/recipes/installed/` -> repo `recipes/` -> `./recipes/` -> wheel-bundled `agenv/_bundled_recipes/`.

### 4-Level Coordinates & Derivative Lineage

Address any recipe by `<pkg>`, `<pkg>::<role>`, or canonical 4-level coordinate `<kind>::<source>::<agent_name>::<branch>[@<role>]`:

```bash
agenv registry --tier verified_live --json
agenv playbook optimize::local::researchboost::asm-opt
agenv derive optimize::dagroup-pku::researchboost::main --branch arm64-neon --overlay-notes "ARM64 NEON"
agenv lineage --json
agenv sync-check --strict --json
agenv rebase optimize::local::researchboost::asm-opt --json
```

---

## Curated Pure Workflow Catalog (11/11 `verified_live`)

Every bundled workflow ships a `workflow.md` playbook (`[workflow]`), pins exact 40-char Git SHAs for remote upstreams, never copies upstream source into `agenv`, and is live E2E verified (`verified_live`):

| # | Canonical 4-Level Coordinate | Mode | Roles / Phases | Verified Live Evidence |
|---|---|---|---|---|
| 1 | `simplify::nvlabs::nanolize::main` | `mcp_orchestrated` | `orchestrator`, `discover`, `run`, `verify` (ro) | Real `hukkin/tomli` (**-50.42%** tokens) & `capability_project` (**-58.56%** tokens, 4-role firewall + `bwrap`) |
| 2 | `optimize::dagroup-pku::researchboost::main` | `multi_phase_subagent` | `formulator` -> `optimizer` | CPU 3-layer MLP **19.73x–22.65x** (Linux `bwrap`) & **27.74x** (Apple Silicon macOS Seatbelt, `N1`, 26–30 frozen files, 0 tampering) |
| 3 | `optimize::local::researchboost::asm-opt` *(derivative)* | `multi_phase_subagent` | `formulator` -> `optimizer` | x86-64 AVX2+FMA (**34.91x**, Linux) & Apple Silicon ARM64 `fmla` (**11.67x**, macOS Seatbelt) |
| 4 | `evolve::codelion::openevolve::main` | `hybrid` | `evolver`, `evaluator_auditor` (ro) | Evolutionary coding with hash-locked `evaluator.py` (**448.48x** speedup) |
| 5 | `repair::openautocoder::agentless::main` | `multi_phase_subagent` | `localizer` (ro) -> `repairer` -> `validator` (ro) | Multi-file SWE localization & patching (`tests/` ro + SHA-256 frozen, `verify: PASS`) |
| 6 | `review::local::deep-code-review::main` | `multi_phase_subagent` | `triage` (ro) -> `reviewer` (ro) -> `fixer` | Zero-dep 3-phase review; live native multi-subagent + `bwrap` across **all 4/4 harnesses** (`claude`, `dsh`, `codex`, `agy`) |
| 7 | `security::trailofbits::trailofbits-skills::main` | `native_subagent` | `auditor` (ro), `triage` (ro) | Read-only security audit on `ro-snapshot` + 9 upstream `SKILL.md` cards (**3/3 vulns** on `dsh`, 0 mutations) |
| 8 | `smoke::local::smoke-refactor::main` | `native_subagent` | `worker` | Tier-0 offline smoke workflow verified live across **all 4/4 harnesses** |
| 9 | `research::stanford-oval::storm::main` | `multi_phase_subagent` | `researcher` -> `writer` | Citation-grounded synthesis (`ro-snapshot`, frozen logs/outline, **2/2** subagents, `verify: PASS`) |
| 10 | `review::codium-ai::pr-agent::main` | `hybrid` | `reviewer` (ro) -> `improver` | Automated PR review & fixes (caught SQLi + guard bug, **2/2** subagents, `verify: PASS`) |
| 11 | `science::sakanaai::ai-scientist-v2::main` | `multi_phase_subagent` | `ideator` -> `experimenter` -> `writer` -> `reviewer` (ro) | 4-phase BFTS scientific discovery (`data/**/*` & `logs/` frozen, **4/4** subagents, `verify: PASS`) |

Reusable MCP capability servers live separately under [`tools/`](tools/README.md): [`tools/serena`](tools/serena/agenv.toml) (`install_tested`, 21 LSP MCP tools verified) and [`tools/browser-use`](tools/browser-use/agenv.toml) (`experimental`, TOML-only). Generic single-agent coding CLIs (`aider`, `mini-swe-agent`) were intentionally removed from `recipes/` to keep the catalog focused on structured multi-step workflows.

---

## Head-to-Head A/B Benchmark Highlights

Full methodology, logs, and per-run artifacts live in [docs/benchmarks/AB_BENCHMARK_REPORT.md](docs/benchmarks/AB_BENCHMARK_REPORT.md), [docs/benchmarks/MACOS_LIVE_AB_REPORT.md](docs/benchmarks/MACOS_LIVE_AB_REPORT.md) (macOS ARM64 Seatbelt + Docker Linux `bwrap` full 4-harness & 11-workflow live DeepSeek run), and [docs/benchmarks/OVERNIGHT_REPORT.md](docs/benchmarks/OVERNIGHT_REPORT.md).

| Workflow Benchmark | Arm A (Direct Upstream / Single-Shot) | Arm B (`agenv` Playbook + Native Subagents) | Takeaway |
|---|---|---|---|
| **`NVlabs/nanolize`** (`capability_project`) | `PASS` (3/3 checks), `-52.36%` tokens, `108.01s` | `PASS` (3/3 checks), **`-58.56%` tokens**, `237.95s` (`2` `agenv-runner` subagents) | Full 4-role firewall parity + stronger token reduction (+6.20 pp) |
| **`ResearchBoost-Agent`** (CPU 3-layer MLP, 4-Gate A-B-A) | `PASS`, `22.65x`, `N1`, `305.23s` (`$1.37`) | `PASS`, **`19.73x`**, `N1`, **`284.24s`** (**`$0.69`**, `agenv-runner-ro` + `agenv-runner`, `0` tampering) | Equivalent `N1` 4-Gate speedup, **6.9% faster** & ~50% lower est. cost |
| **`Agentless`** (multi-file `order_ledger` bug) | `PASS`, no sandbox, mutates repo in place, `17.76s` | `PASS`, `bwrap` x6 + SHA-256 frozen `tests/`, `0` repo mutations, `71.97s` | Same fix accuracy plus read-only localization & tamper-proof tests |

---

## Honest Boundaries & Security Model

We document exact threat boundaries transparently in [SECURITY.md](SECURITY.md):

- **Kernel vs. host-process boundary:** `agenv exec` isolates shell commands inside Linux `bwrap`, macOS Seatbelt (`sandbox-exec`), or `docker`, and `agenv verify` deterministically catches protected-path tampering via SHA-256 (`FAIL_TAMPERED`). However, a host harness's own built-in file-read/edit tools run inside the host harness process unless the harness itself is launched inside a sandbox. Always pair `agenv-runner-ro` (read-only roles) and role-scoped `agenv exec` with `agenv freeze` + `agenv verify`.
- **Remaining verification scope & platform notes:** `NVlabs/nanolize` CLI (`count-tokens`) and its 51-tool stdio MCP server run on both Linux and macOS, while its internal 4-role unattended execution jobs require Linux `bwrap` (run on Linux or inside a Linux Docker container); `tools/browser-use` is TOML-only (`experimental`, not yet live-executed); `codex` live E2E was verified via `agenv bridge responses` -> DeepSeek rather than `api.openai.com`; `agy` live E2E was verified via `agenv bridge gemini` -> DeepSeek rather than Google OAuth.

---

## Documentation & Community

- **[Interactive Docs Site](https://aziily.github.io/agenv/)** ([`site/`](site/index.html)) — SGLang-style 3-column portal with animated architecture diagrams, `Why OS Sandbox` comparator, and interactive dual-layer workflow visualizers for all 11 curated agents + 2 MCP tools (preview locally: `python3 -m http.server 8000 --directory site`; AI-readable index: [`site/llms.txt`](site/llms.txt))

- [QUICKSTART.md](QUICKSTART.md) — Linux & macOS install, 1-prompt onboarding, per-harness snippets, `agenv recipe add`, `agenv inspect-run`, and loopback bridges (`agenv bridge responses` / `agenv bridge gemini`)
- [CONTRIBUTING.md](CONTRIBUTING.md) — Local dev setup, authoring new recipes (`agenv wrap`), and maintaining derivatives (`agenv derive` / `agenv rebase`)
- [docs/ADAPTER_GUIDE.md](docs/ADAPTER_GUIDE.md) — How to implement a new `HarnessAdapter` (Cursor, Windsurf, OpenCode, Gemini CLI, etc.)
- [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) — Portable Linux & macOS developer workflow, isolated harness testing, and test tiers
- [SECURITY.md](SECURITY.md) — Threat model, sandbox internals, secret handling, and vulnerability disclosure
- [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) — Contributor Covenant v2.1
- [CHANGELOG.md](CHANGELOG.md) — Release history and unreleased changes

```bash
# Developer quick check (zero LLM API cost)
uv sync --dev
uv run ruff check .
uv run pytest -m "not live_llm and not docker_cleanroom" -q
```
