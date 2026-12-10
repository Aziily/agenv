# agenv — Declarative Agent Environment & Isolated Multi-Harness Runtime

`agenv` packages specialized external AI coding/research agents into declarative, SHA-pinned recipes (`agenv.toml`) and dispatches them as isolated native subagents across **Claude Code (`claude`)**, **Antigravity (`agy`)**, **OpenAI Codex CLI (`codex`)**, and **DeepSeek Harness (`dsh`)** — with git-worktree isolation, `bwrap` read-only/hidden firewalls, SHA-256 anti-tamper verification, and **zero global pollution**.

---

## Start in 1 Prompt / 一句话即用

New users do not need manual dotfiles or harness reconfiguration. Copy this **single prompt** into Claude Code, Antigravity, Codex CLI, or DeepSeek Harness inside your repository (see [QUICKSTART.md](QUICKSTART.md) for per-harness snippets):

```text
Configure and start using `agenv` in this project (strictly project-local, zero global pollution — never modify ~/.claude, ~/.gemini, ~/.codex, ~/.dsh, or ~/.bashrc):
1. Verify `agenv` is installed (`agenv --help`); if missing, install via `bash scripts/install.sh --editable <path-to-agenv> --init-target . --harness auto`.
2. Run `agenv quickstart --target . --json` (or `agenv init --target . --harness claude,agy,codex,dsh --bootloader --json`) to generate project-local bootloader entrypoints.
3. Run `agenv registry --json` to browse all 14 specialized agents (and `agenv roles <pkg> --json` for role hierarchy).
4. Prepare an isolated run via `<pkg>::<role>` (e.g. `trailofbits-skills::auditor`) or 4-level derivative coordinate (`optimize::local::researchboost::asm-opt@optimizer`):
   `agenv prepare <ref> --target . --json`
5. Dispatch a fresh `agenv-runner` subagent with ONLY `boot_doc_path`, run `agenv freeze <run_id> --json` between multi-phase roles, then certify with `agenv verify <run_id> --json` and clean up with `agenv finish <run_id> --cleanup --json`.
```

> **中文快速入口：** 直接复制上方提示词（或 [QUICKSTART.md](QUICKSTART.md) 中的中文一句话指令）给主 Agent，即可在 1 轮对话内完成零污染安装、项目级 bootloader 初始化、多专家目录发现以及隔离沙箱子 Agent 调度。

### One-Line Shell Install (Optional)

```bash
bash scripts/install.sh --editable /path/to/agenv --init-target /path/to/your-repo --harness auto
```

Use `--check` to inspect prerequisites (`uv`, `git`, `python3`, `bwrap`) or `--dry-run` to preview every step without touching disk or network.

---

## Supported Harnesses (4 Native Adapters)

| Harness | ID | Project-Local Entrypoints | Subagent & Tool Isolation Mechanism | Host Dotfiles Touched |
|---|---|---|---|---|
| **Claude Code** | `claude` | `.claude/skills/agenv/SKILL.md`, `.claude/agents/agenv-runner.md`, `.mcp.json` | Native `Agent` subagent YAML frontmatter (`tools`, `model`, `maxTurns`) | **None** (`~/.claude` untouched) |
| **Antigravity** | `agy` | `.agents/skills/agenv/SKILL.md`, `.agents/agents/agenv-runner/agent.md`, `.agents/mcp_config.json` | Strict legal `agy` tool/model schema + `invoke_subagent` | **None** (`~/.gemini` untouched) |
| **OpenAI Codex CLI** | `codex` | `.codex/skills/agenv/SKILL.md`, `.codex/agents/agenv-runner.toml`, `.codex/config.toml`, `AGENTS.md` | Standalone `.codex/agents/*.toml` role configs + non-destructive TOML MCP merge | **None** (`~/.codex` untouched) |
| **DeepSeek Harness** | `dsh` | `.dsh/skills/agenv/SKILL.md`, `.dsh/agenv-runner.yml`, `$AGENV_HOME/runs/<id>/dsh-overlay.yml`, `AGENTS.md` | Cordis `--patch` YAML overlays (`dsh-agent-preset`, minimal tool plugins, `dsh-mcp-client`) | **None** (`~/.dsh` untouched) |

---

## 14-Recipe Specialized Agent Catalog

Every remote recipe pins an exact **40-character Git commit SHA** (enforced on `https://`, `http://`, `git@`, `ssh://`, and `git://`), never copies upstream source into `agenv`, and preserves upstream multi-role/MCP/sandbox invariants:

| # | Canonical 4-Level Coordinate | Mode | Roles / Phases | Domain & Key Invariant |
|---|---|---|---|---|
| 1 | `smoke::local::smoke-refactor::main` | `native_subagent` | `worker` | Tier-0 offline smoke fixture (`bwrap` ro-bind + hash guard) |
| 2 | `simplify::nvlabs::nanolize::main` | `mcp_orchestrated` | `orchestrator`, `discover`, `run`, `verify` (ro) | NVlabs codebase simplification (4-role firewall + scoped MCP) |
| 3 | `optimize::dagroup-pku::researchboost::main` | `multi_phase_subagent` | `formulator` -> `optimizer` | AI training optimization (Frozen Judge `bwrap` ro/hidden + Accept Gate) |
| 4 | `swe::swe-agent::mini-swe-agent::main` | `hybrid` | `solver` | Minimal bash SWE issue solver (`MSWEA_GLOBAL_CONFIG_DIR` isolated) |
| 5 | `evolve::codelion::openevolve::main` | `hybrid` | `evolver`, `evaluator_auditor` (ro) | AlphaEvolve-style evolutionary coding (`evaluator.py` hash-locked) |
| 6 | `security::trailofbits::trailofbits-skills::main` | `native_subagent` | `auditor` (ro), `triage` (ro) | Zero-dep security auditing (`ro-snapshot` + 9 upstream `SKILL.md` cards) |
| 7 | `code-nav::oraios::serena::main` | `mcp_orchestrated` | `navigator` (ro) -> `editor` | LSP semantic code navigation (`SERENA_HOME` isolated MCP server) |
| 8 | `repair::openautocoder::agentless::main` | `multi_phase_subagent` | `localizer` (ro) -> `repairer` -> `validator` (ro) | 3-phase fault localization, patching (`tests` ro), and validation |
| 9 | `refactor::aider-ai::aider::main` | `hybrid` | `architect` (ro) -> `editor` | Git-aware architect/editor refactoring (isolated history, no auto-commit) |
| 10 | `review::codium-ai::pr-agent::main` | `hybrid` | `reviewer` (ro) -> `improver` | Automated PR review (`--stdin`/`--diff-file`) and targeted fixes |
| 11 | `research::stanford-oval::storm::main` | `multi_phase_subagent` | `researcher` -> `writer` | Multi-perspective deep research & grounded synthesis (`outline` ro) |
| 12 | `web::browser-use::browser-use::main` | `mcp_orchestrated` | `navigator`, `qa_verifier` (ro) | CDP browser automation & web QA (`browser-use --cli-mcp`, telemetry off) |
| 13 | `science::sakanaai::ai-scientist-v2::main` | `multi_phase_subagent` | `ideator` -> `experimenter` -> `writer` -> `reviewer` (ro) | 4-phase BFTS scientific discovery (`data`/`logs` ro, `ideation_scratch` hidden) |
| 14 | `optimize::local::researchboost::asm-opt` *(derivative)* | `multi_phase_subagent` | `formulator` -> `optimizer` | x86-64/ARM64 C + inline assembly (`gcc`/`objdump`/SIMD) derivative of ResearchBoost |

---

## 4-Level Coordinates & Derivative Maintenance

`agenv` supports three backwards-compatible reference forms everywhere (`prepare`, `roles`, `resolve_recipe_path`, `lineage`):

- **1-part:** `<pkg>` (e.g. `researchboost` or derivative slug `researchboost--asm-opt`)
- **2-part:** `<pkg>::<role>` (e.g. `researchboost::optimizer`, `nanolize::verify`)
- **4-part:** `<kind>::<source>::<agent_name>::<branch>[@<role>]` (e.g. `optimize::local::researchboost::asm-opt@optimizer`)

### Managing Derivatives Without Duplicating Upstream Source

```bash
# List all base recipes and derivatives with canonical 4-level coordinates
agenv registry --json

# Create a domain derivative under recipes/derivatives/<agent>--<branch>/
# Inherits parent upstream_repo, pinned SHA, bwrap/fidelity guards, MCP, and roles,
# and writes prompts/overlay.md without copying upstream source code.
agenv derive optimize::dagroup-pku::researchboost::main \
  --branch arm64-neon \
  --overlay-notes "Adapt ResearchBoost Frozen Judge workflow to ARM64 NEON kernels" \
  --json

# Inspect parent -> child ancestry graph and sync status (root / in_sync / drifted / orphaned)
agenv lineage --json

# Flag any derivative whose parent's upstream_ref SHA has advanced since derivation
agenv sync-check --json
```

---

## Core Lifecycle & Isolation Architecture

Every run follows the deterministic 5-stage state machine under `$AGENV_HOME/runs/<run_id>/`:

1. **`agenv env create <ref>`** — Clones upstream into content-addressed `$AGENV_HOME/store/` (exact 40-char SHA), creates isolated `.venv` + shims in `$AGENV_HOME/envs/<name>/`.
2. **`agenv prepare <ref> --target <repo>`** — Creates an isolated `git-worktree` (or `ro-snapshot` / `dedicated-dir`), captures initial SHA-256 freeze manifest, renders run-scoped `BOOT*.md` and materialized skill cards.
3. **`agenv exec <run_id> [--role <role>] -- <cmd>`** — Executes inside `bwrap` (`--unshare-pid`, `--die-with-parent`, read-only protected paths, `--tmpfs` hidden paths, strict `env_passthrough` filtering, audit log).
4. **`agenv freeze <run_id>` & `agenv verify <run_id>`** — Locks Phase 1 artifacts before Phase 2, detects any modified/deleted/added/symlinked protected file (`FAIL_TAMPERED`), and runs deterministic `verify_command` / Accept Gate.
5. **`agenv finish <run_id> --cleanup`** — Reaps process groups, restores pre-existing MCP configs verbatim, runs `cleanup_command` with isolated caches, and removes temporary worktrees.

---

## Development & Verification

```bash
# Lint
uv run ruff check src/ tests/

# Run offline test suite
uv run pytest -m "not live_llm" -q
```
