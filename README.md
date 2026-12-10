# agenv — Declarative Agent Environment & Isolated Multi-Harness Runtime

`agenv` packages specialized external AI coding and research agents into declarative, SHA-pinned recipes (`agenv.toml`) and dispatches them as isolated native subagents across **Claude Code (`claude`)**, **DeepSeek Harness (`dsh`)**, **OpenAI Codex CLI (`codex`)**, and **Antigravity (`agy`)** — with git-worktree isolation, fail-closed `bwrap` / `docker` read-only and hidden firewalls, SHA-256 anti-tamper verification, and **zero global pollution**.

---

## Start in 1 Prompt / 一句话即用

New users do not need manual dotfiles or harness reconfiguration. Copy this **single prompt** into Claude Code, DeepSeek Harness, Codex CLI, or Antigravity inside your repository (see [QUICKSTART.md](QUICKSTART.md) for per-harness snippets):

```text
Configure and start using `agenv` in this project (strictly project-local, zero global pollution — never modify ~/.claude, ~/.gemini, ~/.codex, ~/.dsh, or ~/.bashrc):
1. Verify `agenv` is installed (`agenv --help`); if missing, install via `uv tool install /path/to/agenv` (or `bash scripts/install.sh --editable <path-to-agenv> --init-target . --harness auto`).
2. Run `agenv quickstart --target . --json` (or `agenv init --target . --harness claude,agy,codex,dsh --bootloader --json`) to generate project-local bootloader entrypoints.
3. Run `agenv registry --tier verified_live --json` (or `agenv registry --json` for all 14 agents) and `agenv roles <pkg> --json` for role hierarchy.
4. Prepare an isolated run via `<pkg>::<role>` (e.g. `trailofbits-skills::auditor`) or 4-level derivative coordinate (`optimize::local::researchboost::asm-opt@optimizer`):
   `agenv prepare <ref> --target . --json`
5. Dispatch a fresh `agenv-runner` subagent with ONLY `boot_doc_path` (on Claude Code's very first session after creating `.claude/agents/agenv-runner.md`, fall back to `general-purpose` with the same `boot_doc_path`; native `agenv-runner` loads automatically from session 2+), run `agenv freeze <run_id> --json` between multi-phase roles, then certify with `agenv verify <run_id> --json` and clean up with `agenv finish <run_id> --cleanup --json`.
```

> **中文快速入口：** 直接复制上方提示词（或 [QUICKSTART.md](QUICKSTART.md) 中的中文一句话指令）给主 Agent，即可在 1 轮对话内完成零污染安装、项目级 bootloader 初始化、多专家目录发现以及隔离沙箱子 Agent 调度。

### Installation (Wheel / `uv tool` or Editable Script)

`agenv` wheels bundle all 14 built-in recipes inside `agenv/_bundled_recipes` so standalone installs work from any directory outside a source checkout; user-derived recipes automatically write to `$AGENV_HOME/recipes/derivatives/` when no writable repo-local `recipes/` directory is present.

```bash
# Recommended: standalone wheel / tool install (works from any directory)
uv tool install /path/to/agenv
# (or from a built wheel: uv tool install dist/agenv-0.1.0-py3-none-any.whl)

# Or local checkout script install + bootloader initialization
bash scripts/install.sh --editable /path/to/agenv --init-target /path/to/your-repo --harness auto
```

Use `bash scripts/install.sh --check` to inspect prerequisites (`uv`, `git`, `python3`, `bwrap`) or `--dry-run` to preview every step without touching disk or network.

---

## Supported Harnesses (4 Native Adapters)

| Harness | ID | Verification Status | Project-Local Entrypoints | Subagent, Bridge & Isolation Mechanism | Host Dotfiles Touched |
|---|---|---|---|---|---|
| **Claude Code** | `claude` | **Verified Live** (multi-subagent loop, `nanolize`, `researchboost`, `asm-opt`, `openevolve`, `mini-swe-agent`, 1-prompt onboarding) | `.claude/skills/agenv/SKILL.md`, `.claude/agents/agenv-runner.md`, `.mcp.json` | Native `Agent` subagent YAML frontmatter (`tools`, `model`, `maxTurns`). *Note:* Claude Code snapshots `.claude/agents/*.md` at session startup, so a brand-new `agenv-runner.md` created mid-session uses `general-purpose` fallback on turn 1 and loads native `agenv-runner` from session 2+. | **None** (`~/.claude` untouched) |
| **DeepSeek Harness** | `dsh` | **Verified Live** (`smoke-refactor` 15.01s + `trailofbits-skills` readonly 3/3 vulns 41.01s) | `.dsh/skills/agenv/SKILL.md`, `.dsh/agenv-runner.yml`, `$AGENV_HOME/runs/<id>/dsh-overlay.yml`, `AGENTS.md` | Cordis `--patch` YAML overlays (`dsh-agent-preset`, minimal tool plugins, `dsh-mcp-client`) | **None** (`~/.dsh` untouched) |
| **OpenAI Codex CLI** | `codex` | **Verified Live** (via built-in `agenv bridge responses`, `smoke-refactor` 11.24s) | `.codex/skills/agenv/SKILL.md`, `.codex/agents/agenv-runner.toml`, `.codex/config.toml`, `AGENTS.md` | Standalone `.codex/agents/*.toml` role configs + non-destructive TOML MCP merge + loopback `agenv bridge responses` proxy for Chat Completions providers | **None** (`~/.codex` untouched) |
| **Antigravity** | `agy` | **Schema & CLI Verified** (legal tool/model validation, MCP restore; live Gemini inference requires Google OAuth) | `.agents/skills/agenv/SKILL.md`, `.agents/agents/agenv-runner/agent.md`, `.agents/mcp_config.json` | Strict legal `agy` tool/model schema + `invoke_subagent` + verbatim MCP config restore | **None** (`~/.gemini` untouched) |

### Built-in Loopback Bridge for OpenAI Codex CLI (`agenv bridge responses`)

OpenAI Codex CLI speaks the OpenAI Responses API (`/v1/responses`), whereas providers such as DeepSeek expose OpenAI Chat Completions (`/chat/completions`). `agenv` ships a zero-dependency stdlib loopback bridge (`127.0.0.1` only) that translates streaming SSE and non-streaming Responses requests, tool calls, and `reasoning_content` cleanly without logging credentials:

```bash
export DEEPSEEK_API_KEY="<your-key>"
agenv bridge responses \
  --upstream-base-url https://api.deepseek.com \
  --host 127.0.0.1 \
  --port 0 \
  --model deepseek-flash
```

---

## 14-Recipe Specialized Agent Catalog

Every remote recipe pins an exact **40-character Git commit SHA** (enforced on `https://`, `http://`, `git@`, `ssh://`, and `git://`), never copies upstream source into `agenv`, and declares an honest maturity `tier` under `[lineage]` (`verified_live`: 7, `install_tested`: 1, `experimental`: 6). Filter by tier with `agenv registry --tier verified_live`.

| # | Canonical 4-Level Coordinate | Tier | Mode | Roles / Phases | Domain, Key Invariant & Verified Evidence |
|---|---|---|---|---|---|
| 1 | `smoke::local::smoke-refactor::main` | `verified_live` | `native_subagent` | `worker` | Tier-0 smoke fixture (`bwrap` ro-bind + hash guard); verified live on `claude`, `dsh` (15.01s), and `codex` (11.24s) |
| 2 | `simplify::nvlabs::nanolize::main` | `verified_live` | `mcp_orchestrated` | `orchestrator`, `discover`, `run`, `verify` (ro) | NVlabs codebase simplification (4-role firewall + scoped MCP); verified live on real `hukkin/tomli` (**-50.42%** tokens) & `capability_project` (-68.11%) |
| 3 | `optimize::dagroup-pku::researchboost::main` | `verified_live` | `multi_phase_subagent` | `formulator` -> `optimizer` | AI training optimization (Frozen Judge `bwrap` ro/hidden + 4-Gate Accept Gate); verified live CPU 3-layer MLP **21.94x** A-B-A speedup (`N1`) |
| 4 | `optimize::local::researchboost::asm-opt` *(derivative)* | `verified_live` | `multi_phase_subagent` | `formulator` -> `optimizer` | x86-64/ARM64 C + inline assembly (`gcc`/`objdump`/SIMD) derivative of ResearchBoost; verified live AVX2+FMA SGEMM **34.91x** A-B-A speedup |
| 5 | `security::trailofbits::trailofbits-skills::main` | `verified_live` | `native_subagent` | `auditor` (ro), `triage` (ro) | Zero-dep security auditing (`ro-snapshot` + 9 upstream `SKILL.md` cards); verified live on `dsh` (**3/3 vulns** detected, 41.01s, 0 mutations) |
| 6 | `evolve::codelion::openevolve::main` | `verified_live` | `hybrid` | `evolver`, `evaluator_auditor` (ro) | AlphaEvolve-style evolutionary coding (`evaluator.py` hash-locked + `bwrap` ro); verified live **448.48x** speedup ($O(N^2) \to O(N)$) |
| 7 | `swe::swe-agent::mini-swe-agent::main` | `verified_live` | `hybrid` | `solver` | Minimal bash SWE issue solver (`MSWEA_GLOBAL_CONFIG_DIR` isolated); verified live fixing **2/2 bugs** inside `bwrap` |
| 8 | `code-nav::oraios::serena::main` | `install_tested` | `mcp_orchestrated` | `navigator` (ro) -> `editor` | LSP semantic code navigation (`SERENA_HOME` isolated); real install + live stdio MCP probe returned **21 LSP MCP tools** (`--agent-interface=tools`) |
| 9 | `repair::openautocoder::agentless::main` | `experimental` | `multi_phase_subagent` | `localizer` (ro) -> `repairer` -> `validator` (ro) | 3-phase fault localization, patching (`tests` ro), and validation (schema + 4-adapter verified) |
| 10 | `refactor::aider-ai::aider::main` | `experimental` | `hybrid` | `architect` (ro) -> `editor` | Git-aware architect/editor refactoring (isolated history, no auto-commit; schema + 4-adapter verified) |
| 11 | `review::codium-ai::pr-agent::main` | `experimental` | `hybrid` | `reviewer` (ro) -> `improver` | Automated PR review (`--stdin`/`--diff-file`) and targeted fixes (schema + 4-adapter verified) |
| 12 | `research::stanford-oval::storm::main` | `experimental` | `multi_phase_subagent` | `researcher` -> `writer` | Multi-perspective deep research & grounded synthesis (`outline` ro; schema + 4-adapter verified) |
| 13 | `web::browser-use::browser-use::main` | `experimental` | `mcp_orchestrated` | `navigator`, `qa_verifier` (ro) | CDP browser automation & web QA (`browser-use --cli-mcp`, telemetry off; schema + 4-adapter verified) |
| 14 | `science::sakanaai::ai-scientist-v2::main` | `experimental` | `multi_phase_subagent` | `ideator` -> `experimenter` -> `writer` -> `reviewer` (ro) | 4-phase BFTS scientific discovery (`data`/`logs` ro, `ideation_scratch` hidden; schema + 4-adapter verified) |

---

## 4-Level Coordinates & Derivative Maintenance

`agenv` supports three backwards-compatible reference forms everywhere (`prepare`, `roles`, `resolve_recipe_path`, `lineage`, `rebase`):

- **1-part:** `<pkg>` (e.g. `researchboost` or derivative slug `researchboost--asm-opt`)
- **2-part:** `<pkg>::<role>` (e.g. `researchboost::optimizer`, `nanolize::verify`)
- **4-part:** `<kind>::<source>::<agent_name>::<branch>[@<role>]` (e.g. `optimize::local::researchboost::asm-opt@optimizer`)

Recipe resolution follows a 5-level priority order so user overrides and derivatives never require mutating read-only wheel installs:
`--recipes-dir` -> `$AGENV_HOME/recipes/` -> repo `recipes/` -> `./recipes/` -> wheel-bundled `agenv/_bundled_recipes/`.

### Managing Derivatives Without Duplicating Upstream Source

```bash
# List recipes filtered by maturity tier (verified_live | install_tested | experimental)
agenv registry --tier verified_live --json

# Create a domain derivative under recipes/derivatives/<agent>--<branch>/
# (or $AGENV_HOME/recipes/derivatives/<agent>--<branch>/ when installed from a wheel)
agenv derive optimize::dagroup-pku::researchboost::main \
  --branch arm64-neon \
  --overlay-notes "Adapt ResearchBoost Frozen Judge workflow to ARM64 NEON kernels" \
  --json

# Inspect parent -> child ancestry graph and sync status (root / in_sync / drifted / orphaned)
agenv lineage --json

# Flag any derivative whose parent's upstream_ref SHA has advanced since derivation
agenv sync-check --json

# Atomically rebase a drifted derivative onto its parent's current upstream_ref SHA
# while preserving overlay notes, tier, and role prompts
agenv rebase optimize::local::researchboost::asm-opt --json
```

---

## Core Lifecycle & Isolation Architecture

Every run follows the deterministic 5-stage state machine under `$AGENV_HOME/runs/<run_id>/`:

1. **`agenv env create <ref>`** — Clones upstream into content-addressed `$AGENV_HOME/store/` (exact 40-char SHA), creates isolated `.venv` + shims in `$AGENV_HOME/envs/<name>/`.
2. **`agenv prepare <ref> --target <repo>`** — Creates an isolated `git-worktree` (or `ro-snapshot` / `dedicated-dir`), captures initial SHA-256 freeze manifest, renders run-scoped `BOOT*.md` and materialized skill cards.
3. **`agenv exec <run_id> [--role <role>] -- <cmd>`** — Executes inside a fail-closed sandbox:
   - **`sandbox = "bwrap"` (Linux default):** `--unshare-pid`, `--die-with-parent`, `--ro-bind` protected paths, `--tmpfs`/`/dev/null` hidden paths, strict `env_passthrough` filtering, audit log.
   - **`sandbox = "docker"` (cross-platform fallback for macOS / Windows / Linux without unprivileged userns):** `docker run --rm --init --read-only --tmpfs /tmp` with workspace bind, `:ro` overlays, `--tmpfs`/`/dev/null` hidden overlays, optional `--gpus all`, and strict fail-closed errors if Docker or the target image is unavailable (never silently degrades to `none`).
4. **`agenv freeze <run_id>` & `agenv verify <run_id>`** — Locks Phase 1 artifacts before Phase 2, detects any modified/deleted/added/symlinked protected file (`FAIL_TAMPERED`), and runs deterministic `verify_command` / Accept Gate.
5. **`agenv finish <run_id> --cleanup`** — Reaps process groups, restores pre-existing MCP configs verbatim, runs `cleanup_command` with isolated caches, and removes temporary worktrees.

---

## Benchmarks & Reports

- [docs/benchmarks/OVERNIGHT_REPORT.md](docs/benchmarks/OVERNIGHT_REPORT.md) — Core milestone verification, security gates, and live E2E engineering logs (`smoke-refactor`, `nanolize`, `researchboost`).
- [docs/benchmarks/AB_BENCHMARK_REPORT.md](docs/benchmarks/AB_BENCHMARK_REPORT.md) — Head-to-head A/B comparison of upstream direct runs vs. `agenv` main-conversation multi-subagent dispatch (`nanolize` & `researchboost`).

---

## Development & Verification

```bash
# Lint
uv run ruff check src/ tests/

# Run offline test suite
uv run pytest -m "not live_llm" -q
```
