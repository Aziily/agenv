# agenv — Thin, Flexible Workflow Agent Overlay & Isolated Multi-Harness Runtime

`agenv` is a minimal (`pydantic` + `typer` only — `pydantic` is used strictly for `agenv.toml` schema & run-state validation, NOT `pydantic-ai` or any LLM agent framework) declarative environment and sandbox overlay for multi-step AI **Workflow Agents**. Instead of locking you into a rigid hardcoded state machine, `agenv` handles isolated dependency environments, `git-worktree` / `ro-snapshot` / `dedicated-dir` workspaces, fail-closed `bwrap` / `docker` sandboxing, and deterministic SHA-256 Frozen Judge verification — while handing the **main agent** each workflow's original playbook (`agenv playbook <ref>`) and thin `SKILL.md` / `BOOT*.md` bootloaders so it can flexibly orchestrate 100% native `<pkg>::<role>` subagents across **Claude Code (`claude`)**, **DeepSeek Harness (`dsh`)**, **OpenAI Codex CLI (`codex`)**, and **Antigravity (`agy`)** with **zero global dotfile pollution**.

---

## Start in 1 Prompt / 一句话即用

New users do not need manual dotfiles or harness reconfiguration. Copy this **single prompt** into Claude Code, DeepSeek Harness, Codex CLI, or Antigravity inside your repository (see [QUICKSTART.md](QUICKSTART.md) for per-harness snippets):

```text
Configure and run an `agenv` workflow in this project (strictly project-local, zero global pollution — never modify ~/.claude, ~/.gemini, ~/.codex, ~/.dsh, or ~/.bashrc):
1. Verify `agenv` is installed (`agenv --help`); if missing, install via `uv tool install /path/to/agenv` (or `bash scripts/install.sh --editable <path-to-agenv> --init-target . --harness auto`).
2. Initialize project-local bootloaders: `agenv quickstart --target . --harness <claude|dsh|codex|agy> --json`.
3. Discover curated workflows with `agenv registry --tier verified_live --json` (or `agenv registry --json` for all 11 workflows) and read the chosen workflow's playbook via `agenv playbook <ref>` (e.g. `agenv playbook deep-code-review`).
4. Prepare an isolated run via `<pkg>::<role>` (e.g. `deep-code-review::reviewer`, `agentless::localizer`) or 4-level coordinate (`optimize::local::researchboost::asm-opt@optimizer`):
   `agenv prepare <ref> --target . --json`
5. Flexibly orchestrate fresh native `agenv-runner-ro` (for `readonly: true` roles) and `agenv-runner` (for writable roles) subagents per the playbook passing ONLY `boot_doc_path` (on Claude Code's very first session after creating `.claude/agents/agenv-runner*.md`, fall back to `general-purpose` with the same `boot_doc_path`; native `agenv-runner` / `agenv-runner-ro` load automatically from session 2+), call `agenv freeze <run_id> --json` at judge boundaries, certify with `agenv verify <run_id> --json`, and clean up with `agenv finish <run_id> --cleanup --json`.
```

> **中文快速入口：** 直接复制上方提示词（或 [QUICKSTART.md](QUICKSTART.md) 中的中文一句话指令）给主 Agent，即可在 1 轮对话内完成零污染初始化、`agenv registry` 工作流发现、`agenv playbook <ref>` 剧本读取以及原生多子 Agent 灵活编排。

### Installation (Wheel / `uv tool` or Editable Script)

`agenv` wheels bundle all 11 built-in workflow recipes (including every `agenv.toml`, `workflow.md` playbook, and local role prompt) inside `agenv/_bundled_recipes` so standalone installs work from any directory outside a source checkout; user-derived recipes automatically write to `$AGENV_HOME/recipes/derivatives/` when no writable repo-local `recipes/` directory is present.

```bash
# Recommended: standalone wheel / tool install (works from any directory)
uv tool install /path/to/agenv
# (or from a built wheel: uv tool install dist/agenv-0.1.0-py3-none-any.whl)

# Or local checkout script install + bootloader initialization
bash scripts/install.sh --editable /path/to/agenv --init-target /path/to/your-repo --harness auto
```

Use `bash scripts/install.sh --check` to inspect prerequisites (`uv`, `git`, `python3`, `bwrap`) or `--dry-run` to preview every step without touching disk or network.

---

## Philosophy: Thin Playbook Overlay, Not a Rigid State Machine

- **Minimal core dependencies (zero LLM frameworks)**: runtime depends strictly on `pydantic` (used solely for `agenv.toml` recipe schema and persisted run-state validation — **not** `pydantic-ai` or any LLM SDK/agent framework) and `typer` (CLI). All agent reasoning and subagent execution happens 100% natively inside the host harness.
- **Playbook-driven flexible orchestration**: every workflow declares a `[workflow]` block (`guide = "local://workflow.md"`, `recommended_flow`, `notes`) in `agenv.toml`. Running `agenv playbook <ref> [--recipes-dir ...] [--json]` prints the workflow's original role topology, firewalls, handoff artifacts, and adaptive retry/loop guidance so the host's main agent decides when to loop (e.g. `triage -> reviewer -> fixer -> re-review`), branch, or stop.
- **Role-contextualized `BOOT*.md`**: each mounted subagent receives a concise `## Workflow Context` header alongside its isolated workspace and materialized upstream skills, keeping subagent prompts lean and focused.

---

## Supported Harnesses (4/4 Native Multi-Subagent + `bwrap` Live-Verified)

| Harness | ID | Verification Status & Live Native Multi-Subagent Proof | Project-Local Entrypoints | Subagent, Bridge & Isolation Mechanism | Host Dotfiles Touched |
|---|---|---|---|---|---|
| **Claude Code** | `claude` (`2.1.337`) | **Verified Live (Native Multi-Subagent + `bwrap`)** — normal session (no `--agent` flag) dispatching native `agenv-runner-ro` (readonly) + `agenv-runner` (writable) subagents across all 11 curated workflows including real-catalog `deep-code-review` (`74.17s`, `agenv-runner-ro: 1` running `bwrap` `git status` + `agenv-runner: 1` running `bwrap` `pytest -q`, `verify: PASS`), `agentless` (`2/2`), `pr-agent` (`2/2`), `storm` (`2/2`), `ai-scientist-v2` (`4/4`), `nanolize`, `researchboost`, `researchboost::asm-opt`, `openevolve`, `smoke-refactor`, and 1-prompt quickstart (`tests/e2e/workflows/test_multi_subagent_workflows.py`) | `.claude/skills/agenv/SKILL.md`, `.claude/agents/agenv-runner.md`, `.claude/agents/agenv-runner-ro.md`, `.mcp.json` | Native `Agent` subagent YAML frontmatter (`tools`, `model`, `maxTurns`; `agenv-runner-ro` omits `Edit`/`Write`). *Note:* Claude Code snapshots `.claude/agents/*.md` at startup, so brand-new `agenv-runner*.md` created mid-session uses `general-purpose` fallback on turn 1 and loads natively from session 2+. | **None** (`~/.claude` untouched) |
| **DeepSeek Harness** | `dsh` (`0.2.2-rc.5`) | **Verified Live (Native Multi-Subagent + `bwrap`)** — `tests/e2e/harnesses/test_dsh_live.py`: real catalog `deep-code-review` (`101.80s`, `2` catalog presets `agenv-deep-code-review-reviewer` + `agenv-deep-code-review-fixer`, `2` durable `session.v4.jsonl.zstd` child sessions `origin="subagent"` / `delegationDepth=1`, `0` coordinator direct edits, child-subagent `bwrap` `pytest -q` `rc=0`, `verify: PASS`), synthetic multi-role (`62.45s`), `trailofbits-skills` (`3/3` vulns, `41.01s`), and `smoke-refactor` (`15.01s`) | `.dsh/skills/agenv/SKILL.md`, `.dsh/agenv-runner.yml` (`agenv-runner` + `agenv-runner-ro`), `$AGENV_HOME/runs/<id>/dsh-overlay.yml`, `AGENTS.md` | Cordis `--patch` YAML overlays registering `@deepseek-ai/dsh-agent-preset-registry` (with readonly `agenv-runner-ro` disabling `write`/`edit` and omitting bash), injecting `agentPresets` into `@deepseek-ai/dsh-tool-subagent`, and wiring `dsh-mcp-client` | **None** (`~/.dsh` untouched) |
| **OpenAI Codex CLI** | `codex` (`0.175.0`) | **Verified Live (Native Multi-Subagent + `bwrap`)** — `tests/e2e/harnesses/test_codex_live.py` via `agenv bridge responses` -> DeepSeek: real catalog `deep-code-review` (`71.06s`, `6` host `collab_tool_call` events: `spawn_agent=2`, `wait=2`, `close_agent=2`, `2` completed child threads for readonly `reviewer` + writable `fixer`, child-subagent `bwrap` `pytest -q` `rc=0`, `verify: PASS`), synthetic multi-role (`42.46s`), and `smoke-refactor` (`11.24s`) | `.codex/skills/agenv/SKILL.md`, `.codex/agents/agenv-runner.toml`, `.codex/agents/agenv-runner-ro.toml`, `.codex/config.toml`, `AGENTS.md` | Standalone `.codex/agents/*.toml` role configs (`agenv-runner-ro` sets `[features] shell_tool = false`, so the coordinator inlines `BOOT-<role>.md` + target file excerpts into `spawn_agent`) + `render_codex_multi_agent_config()` + non-destructive TOML MCP merge + loopback `agenv bridge responses` preserving `multi_agent_v1` tool `"namespace"` | **None** (`~/.codex` untouched) |
| **Google Antigravity CLI** | `agy` (`1.5.29`) | **Verified Live (Native Multi-Subagent + `bwrap`, zero Google OAuth needed)** — `tests/e2e/harnesses/test_agy_live.py` via `agenv bridge gemini` -> DeepSeek (`--settings '{"modelProvider":"gemini"}'` + `GEMINI_API_KEY` + `GOOGLE_GEMINI_BASE_URL`): real catalog `deep-code-review` (`116.68s`, `subagent_done=2`, `types=['agenv-deep-code-review-reviewer', 'agenv-deep-code-review-fixer']`, `distinct_subagent_convs=2`, `coordinator_agenv_exec=0`, `fixer_bwrap_ok=2`, `verify: PASS`) and `smoke-refactor` (`12.57s`, `verify: PASS`) | `.agents/skills/agenv/SKILL.md`, `.agents/agents/agenv-runner/agent.md`, `.agents/agents/agenv-runner-ro/agent.md`, `.agents/mcp_config.json` | Strict legal `agy` tool/model schema (`agenv-runner-ro` omits `edit_file`/`write_file` and omits `run_command` unless `shell_exec` is granted; `mainAgent: false`, `commandExecutionPolicy: sandbox`) + native `invoke_subagent` + verbatim MCP restore + loopback `agenv bridge gemini` | **None** (`~/.gemini` untouched) |

### Built-in Loopback Bridges (`agenv bridge responses` & `agenv bridge gemini`)

`agenv` ships two zero-dependency stdlib loopback bridges (strictly `127.0.0.1` / `localhost` / `::1`, with automatic credential redaction across logs and errors) so both Codex CLI and Antigravity CLI can run against OpenAI Chat Completions providers such as DeepSeek:

- **Codex CLI (`agenv bridge responses`)**: translates OpenAI Responses API (`/v1/responses`) <-> Chat Completions (`/chat/completions`), preserving `multi_agent_v1` tool `"namespace"` on returned `function_call` items and `reasoning_content`:
  ```bash
  export DEEPSEEK_API_KEY="<your-key>"
  agenv bridge responses \
    --upstream-base-url https://api.deepseek.com \
    --host 127.0.0.1 --port 0 --model deepseek-flash
  ```
- **Antigravity CLI (`agenv bridge gemini`) — zero Google OAuth login required**: supports both official non-OAuth Antigravity modes:
  1. **Direct Gemini API key**: set `GEMINI_API_KEY` and pass `--settings '{"modelProvider":"gemini"}'` (no bridge needed).
  2. **DeepSeek / OpenAI-compatible backend via `agenv bridge gemini`**: start the loopback Gemini REST -> Chat Completions proxy (`POST /v1beta/models/...:streamGenerateContent`, `:generateContent`, `GET /v1beta/models`, `GET /v1/models`) and point `agy` at it using either `GOOGLE_GEMINI_BASE_URL` + `--settings '{"modelProvider":"gemini"}'` (zero `/models` probe roundtrips) or `AGY_LLM_GATEWAY_URL` + `AGY_LLM_GATEWAY_API_KEY`:
  ```bash
  export DEEPSEEK_API_KEY="<your-key>"
  agenv bridge gemini \
    --upstream-base-url https://api.deepseek.com/v1 \
    --host 127.0.0.1 --port 8765 --model deepseek-flash

  # Point agy at the loopback bridge (real API key stays inside the bridge):
  GEMINI_API_KEY="agenv-loopback-dummy" \
  GOOGLE_GEMINI_BASE_URL="http://127.0.0.1:8765" \
  agy --settings '{"modelProvider":"gemini"}' ...
  ```

---

## Curated Pure Workflow Catalog (11/11 Workflows `verified_live` — 0 `experimental`)

`recipes/` contains **only** genuine, structured multi-step **Workflow Agents** — every recipe ships a `workflow.md` playbook (`[workflow]`), pins exact **40-character Git commit SHAs** for remote upstreams (enforced on `https://`, `http://`, `git@`, `ssh://`, and `git://`), never copies upstream source into `agenv`, and declares an honest maturity `tier` under `[lineage]`. All **11/11** curated workflows are now live end-to-end verified (`verified_live`). Filter with `agenv registry --tier verified_live` or inspect any playbook with `agenv playbook <ref>`.

| # | Canonical 4-Level Coordinate | Tier | Mode | Roles / Phases | Domain, Playbook Invariant & Verified Evidence |
|---|---|---|---|---|---|
| 1 | `simplify::nvlabs::nanolize::main` | `verified_live` | `mcp_orchestrated` | `orchestrator`, `discover`, `run`, `verify` (ro) | NVlabs codebase simplification (4-role Author/Test Designer/Controller/Verifier firewall + scoped MCP); verified live on real `hukkin/tomli` (**-50.42%** tokens) & `capability_project` (-68.11%) |
| 2 | `optimize::dagroup-pku::researchboost::main` | `verified_live` | `multi_phase_subagent` | `formulator` -> `optimizer` | AI training optimization (Frozen Judge `bwrap` ro/hidden + 4-Gate Accept Gate); verified live CPU 3-layer MLP **21.94x** A-B-A speedup (`N1`) |
| 3 | `optimize::local::researchboost::asm-opt` *(derivative)* | `verified_live` | `multi_phase_subagent` | `formulator` -> `optimizer` | x86-64/ARM64 C + inline assembly (`gcc`/`objdump`/SIMD) derivative of ResearchBoost; verified live AVX2+FMA SGEMM **34.91x** A-B-A speedup |
| 4 | `evolve::codelion::openevolve::main` | `verified_live` | `hybrid` | `evolver`, `evaluator_auditor` (ro) | AlphaEvolve-style evolutionary coding (`evaluator.py` hash-locked + `bwrap` ro); verified live **448.48x** speedup ($O(N^2) \to O(N)$) |
| 5 | `repair::openautocoder::agentless::main` | `verified_live` | `multi_phase_subagent` | `localizer` (ro) -> `repairer` -> `validator` (ro) | 3-phase SWE fault localization, minimal patching (`tests` ro), and validation; verified live multi-subagent E2E on `claude` (**2/2** `agenv-runner` subagents, `verify: PASS`, 100.69s) |
| 6 | `review::local::deep-code-review::main` | `verified_live` | `multi_phase_subagent` | `triage` (ro) -> `reviewer` (ro) -> `fixer` | Zero-dependency 3-phase multi-pass code review (`review_triage.json` -> `review_findings.md` -> optional `fixer` with `tests/` ro); verified live native multi-subagent + `bwrap` across **all 4/4 harnesses**: `claude` (`agenv-runner-ro` + `agenv-runner`, `74.17s`), `dsh` (`101.80s`), `codex` (`71.06s`), and `agy` (`116.68s`), all `verify: PASS` |
| 7 | `security::trailofbits::trailofbits-skills::main` | `verified_live` | `native_subagent` | `auditor` (ro), `triage` (ro) | 3-stage read-only security audit workflow (Recon -> Multi-Skill Audit -> Triage & FP-Check on `ro-snapshot` + 9 upstream `SKILL.md` cards); verified live on `dsh` (**3/3 vulns**, 41.01s, 0 mutations) |
| 8 | `smoke::local::smoke-refactor::main` | `verified_live` | `native_subagent` | `worker` | Tier-0 offline smoke workflow (`bwrap` ro-bind + hash guard); verified live across all 4 harnesses: `claude`, `dsh` (`15.01s`), `codex` (`11.24s`), and `agy` (`12.57s`) |
| 9 | `research::stanford-oval::storm::main` | `verified_live` | `multi_phase_subagent` | `researcher` -> `writer` | Multi-perspective deep research & citation-grounded synthesis (`ro-snapshot` + frozen `conversation_log.json` & `storm_gen_outline.txt` + CPU PyTorch env); verified live multi-subagent E2E on `claude` (**2/2** `agenv-runner` subagents, `verify: PASS`, 151.67s LLM) |
| 10 | `review::codium-ai::pr-agent::main` | `verified_live` | `hybrid` | `reviewer` (ro) -> `improver` | Automated PR review (`PR_REVIEW.md`) & scoped improvements (`git-worktree` + `git diff --check`, real `Codium-ai/pr-agent` env); verified live multi-subagent E2E on `claude` (**2/2** `agenv-runner` subagents, caught SQL injection + guard bug, `verify: PASS`, 90.89s LLM) |
| 11 | `science::sakanaai::ai-scientist-v2::main` | `verified_live` | `multi_phase_subagent` | `ideator` -> `experimenter` -> `writer` -> `reviewer` (ro) | 4-phase BFTS scientific discovery (`ro-snapshot`, `data/**/*` & `logs/` SHA-256 frozen + `bwrap` ro, `ideation_scratch` hidden for blind review); verified live multi-subagent E2E on `claude` (**4/4** `agenv-runner` subagents, measurable MSE drop, `verify: PASS`, 95.74s LLM) |

### Separated Reusable MCP Capability Servers (`tools/`)

Raw MCP capability servers are intentionally separated from `recipes/` under [`tools/`](tools/README.md) so workflow discovery stays clean while any Workflow Agent or host harness can attach isolated tools on demand:

- [`tools/serena/agenv.toml`](tools/serena/agenv.toml) (`code-nav::oraios::serena::main`, `install_tested`) — LSP semantic code navigation & surgical symbol editing (`SERENA_HOME` isolated; real install + stdio MCP probe verified **21 LSP MCP tools**).
- [`tools/browser-use/agenv.toml`](tools/browser-use/agenv.toml) (`web::browser-use::browser-use::main`, `experimental`, TOML-only) — CDP-native browser automation & web QA (`browser-use --cli-mcp`, telemetry off, `browser-use close` cleanup; schema/TOML validated only, not yet live-executed).

Generic single-agent coding CLIs that overlap directly with the host harness (`aider`, `mini-swe-agent`) were removed from `recipes/` to keep the catalog focused on multi-step Workflow Agents.

---

## 4-Level Coordinates, Playbooks & Derivative Maintenance

`agenv` supports three backwards-compatible reference forms everywhere (`playbook`, `prepare`, `roles`, `resolve_recipe_path`, `lineage`, `rebase`):

- **1-part:** `<pkg>` (e.g. `deep-code-review`, `researchboost`, or derivative slug `researchboost--asm-opt`)
- **2-part:** `<pkg>::<role>` (e.g. `researchboost::optimizer`, `agentless::localizer`, `nanolize::verify`)
- **4-part:** `<kind>::<source>::<agent_name>::<branch>[@<role>]` (e.g. `optimize::local::researchboost::asm-opt@optimizer`)

Recipe resolution follows a 5-level priority order so user overrides and derivatives never require mutating read-only wheel installs:
`--recipes-dir` -> `$AGENV_HOME/recipes/` -> repo `recipes/` -> `./recipes/` -> wheel-bundled `agenv/_bundled_recipes/`.

```bash
# List curated workflows filtered by maturity tier (verified_live | install_tested | experimental)
agenv registry --tier verified_live --json

# Read any workflow's playbook (Markdown by default, or structured JSON)
agenv playbook deep-code-review
agenv playbook optimize::local::researchboost::asm-opt --json

# Create a domain derivative under recipes/derivatives/<agent>--<branch>/
# (or $AGENV_HOME/recipes/derivatives/<agent>--<branch>/ when installed from a wheel)
agenv derive optimize::dagroup-pku::researchboost::main \
  --branch arm64-neon \
  --overlay-notes "Adapt ResearchBoost Frozen Judge workflow to ARM64 NEON kernels" \
  --json

# Inspect parent -> child ancestry graph, detect SHA drift, and rebase atomically
agenv lineage --json
agenv sync-check --json
agenv rebase optimize::local::researchboost::asm-opt --json
```

---

## Core Lifecycle, Isolation & Honest Sandbox Boundary

Every run lives under `$AGENV_HOME/runs/<run_id>/`:

1. **`agenv env create <ref>`** — Clones upstream into content-addressed `$AGENV_HOME/store/` (exact 40-char SHA), creates isolated `.venv` + shims in `$AGENV_HOME/envs/<name>/`.
2. **`agenv playbook <ref>`** — Renders the workflow's original playbook, role topology, firewalls, and checkpoints for the main agent.
3. **`agenv prepare <ref> --target <repo>`** — Creates an isolated `git-worktree` (or `ro-snapshot` / `dedicated-dir`), captures initial SHA-256 freeze manifest, renders run-scoped `BOOT*.md` (with `## Workflow Context`, read-only vs. writable workspace contract wording, and `agenv-runner-ro` vs `agenv-runner` guidance) and materialized skill cards.
4. **`agenv exec <run_id> [--role <role>] -- <cmd>`** — Executes shell commands inside a fail-closed sandbox:
   - **`sandbox = "bwrap"` (Linux default):** `--unshare-pid`, `--die-with-parent`, `--ro-bind` protected paths, worktree `.git` ro-binds strictly pinned to `target_repo/.git` with `<ws>/.git` pointer overlaid read-only (enabling `git status`/`git diff`/`git log` without allowing pointer hijacking or writes to `target_repo/.git`), real OS passwd home (`pwd.getpwuid`) dotdirs hidden even when `$HOME` is overridden, `--tmpfs`/`/dev/null` hidden paths, strict `env_passthrough` filtering, audit log.
   - **`sandbox = "docker"` (cross-platform fallback):** `docker run --rm --init --read-only --tmpfs /tmp` with workspace bind, Docker worktree `.git` ro-bind parity + `<ws>/.git` read-only overlay, `:ro` protected overlays, `--tmpfs`/`/dev/null` hidden overlays, optional `--gpus all`, and strict fail-closed errors if Docker or the target image is unavailable (never silently degrades to `none`).
5. **`agenv freeze <run_id>` & `agenv verify <run_id>`** — Locks Phase 1 artifacts before Phase 2, deterministically catches any modified/deleted/added/symlinked protected file via SHA-256 (`FAIL_TAMPERED`), and runs `verify_command` / Accept Gate.
6. **`agenv finish <run_id> --cleanup`** — Reaps process groups, restores pre-existing MCP configs verbatim, runs `cleanup_command` with isolated caches, and removes temporary worktrees.

> **Honest Sandbox & Verification Boundaries:**
> - **Sandbox boundary:** `agenv exec` wraps shell commands in `bwrap` (`--ro-bind` / `--tmpfs`) or `docker`, and `agenv verify` deterministically detects any protected-path tampering via SHA-256 (`FAIL_TAMPERED`). However, a host harness's own built-in file-read/file-edit tools execute inside the host harness process itself unless the entire harness process is launched inside `bwrap` (as `NVlabs/nanolize` does for its isolated runner processes). Always pair `agenv-runner-ro` (for read-only roles) and role-scoped `agenv exec` with `agenv freeze` + `agenv verify` to enforce tamper-evident acceptance.
> - **Remaining scope boundaries:** `tools/browser-use` is TOML-only (`experimental`, not yet live-executed); `codex` live E2E was verified via `agenv bridge responses` -> DeepSeek rather than `api.openai.com`; `agy` live E2E was verified via `agenv bridge gemini` -> DeepSeek rather than Google OAuth.

---

## Benchmarks & Reports

- [docs/benchmarks/OVERNIGHT_REPORT.md](docs/benchmarks/OVERNIGHT_REPORT.md) — Core milestone verification, security gates, and live E2E engineering logs (`smoke-refactor`, `nanolize`, `researchboost`).
- [docs/benchmarks/AB_BENCHMARK_REPORT.md](docs/benchmarks/AB_BENCHMARK_REPORT.md) — Head-to-head A/B comparison of upstream direct runs vs. `agenv` main-conversation multi-subagent dispatch (`nanolize` & `researchboost`).

---

## Development & Test Architecture

Tests are organized cleanly under `tests/` with shared helpers and fixtures:

```text
tests/
├── helpers/         # Shared isolated env, CLI, git, secret/host guard, and adapter helpers
├── fixtures/        # Deterministic repo & multi-role fixture builders
├── unit/            # Fast offline unit & contract tests (schema, catalog, adapters, bridges, CLI, isolation, security, packaging)
├── integration/     # Offline integration tests for heavy upstream wrappers (nanolize, researchboost)
└── e2e/
    ├── harnesses/   # Live multi-subagent harness suites (codex, dsh, agy, 1-prompt onboarding)
    ├── workflows/   # Live workflow E2E suites (all 11 curated workflows)
    └── benchmarks/  # Head-to-head A/B dispatch & real upstream repository benchmarks (tomli)
```

```bash
# Lint
uv run ruff check .

# Run full offline test suite (zero LLM API cost)
uv run pytest -m "not live_llm" -q

# Run live LLM E2E tests (requires DEEPSEEK_API_KEY)
uv run pytest -m "live_llm" -v
```
