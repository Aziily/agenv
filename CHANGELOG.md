# Changelog

All notable changes to `agenv` are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.1.0] - 2026-12-10

### Added

- **Declarative Recipe Schema v1.0 / v1.1 (`agenv.toml`)**:
  - Strict Pydantic v2 validation (`extra="forbid"`) enforcing exact 40-character Git commit SHA pinning for remote `https://`, `http://`, `git@`, `ssh://`, and `git://` upstream repositories.
  - 4-level canonical coordinates (`<kind>::<source>::<agent_name>::<branch>[@<role>]`) alongside 1-part (`<pkg>`) and 2-part (`<pkg>::<role>`) references.
  - `LineageSpec.tier` (`verified_live`, `install_tested`, `experimental`) stamped honestly across all 14 catalog recipes (`7 verified_live`, `1 install_tested`, `6 experimental`) and filterable via `agenv registry --tier <tier>`.
- **4 Native Harness Adapters (Zero Global Dotfile Pollution)**:
  - **Claude Code (`claude`) — Verified Live**: project-local `.claude/skills/`, `.claude/agents/`, and `.mcp.json`; live verified across multi-subagent dispatch (`nanolize`, `researchboost`, `researchboost--asm-opt`, `openevolve`, `mini-swe-agent`) and 1-prompt onboarding (with documented turn-1 `general-purpose` fallback when `.claude/agents/agenv-runner.md` is freshly created mid-session and native `agenv-runner` discovery from session 2+).
  - **DeepSeek Harness (`dsh`) — Verified Live**: project-local `.dsh/skills/`, `.dsh/agenv-runner.yml`, and run-scoped Cordis `--patch` YAML overlays; live verified on `smoke-refactor` (15.01s) and `trailofbits-skills` read-only security audit (3/3 vulnerabilities in 41.01s).
  - **OpenAI Codex CLI (`codex`) — Verified Live**: project-local `.codex/skills/`, `.codex/agents/*.toml`, `.codex/config.toml`, and `AGENTS.md`, paired with the built-in zero-dependency loopback bridge (`agenv bridge responses`) translating OpenAI Responses API (`/v1/responses`) <-> Chat Completions (`/chat/completions`); live verified on `smoke-refactor` (11.24s).
  - **Antigravity (`agy`) — Schema & CLI Verified**: project-local `.agents/skills/`, `.agents/agents/`, and `.agents/mcp_config.json` with strict legal tool/model validation and verbatim MCP restore (live Gemini inference requires Google OAuth).
- **Fail-Closed Runtime Isolation & Anti-Tamper Fidelity**:
  - Isolated `git-worktree`, `ro-snapshot`, and `dedicated-dir` workspaces under `$AGENV_HOME/runs/<run_id>/`.
  - Fail-closed `sandbox = "bwrap"` (Linux default) and `sandbox = "docker"` (cross-platform fallback) backends with `--read-only`, `:ro` protected overlays, `--tmpfs` / `/dev/null` hidden path masking, optional GPU passthrough, and strict forbidden-path guards (never silently degrades to `none`).
  - Deterministic SHA-256 Frozen Judge tamper verification (`agenv freeze` / `agenv verify`) and automatic secret redaction across logs, diffs, and persisted JSON state.
- **14-Recipe Specialized Agent Catalog Bundled in Wheel**:
  - Bundled inside `agenv/_bundled_recipes` for standalone `uv tool install` / `pip install` wheels, resolving across `--recipes-dir` -> `$AGENV_HOME/recipes/` -> repo `recipes/` -> `./recipes/` -> `agenv/_bundled_recipes/`.
  - Live-verified highlights (`verified_live`): `nanolize` on real `hukkin/tomli` (-50.42% tokens), `researchboost` CPU 3-layer MLP (21.94x A-B-A speedup), `researchboost--asm-opt` derivative (34.91x AVX2+FMA SGEMM speedup), `openevolve` (448.48x speedup with frozen `evaluator.py`), `trailofbits-skills` (3/3 vulns on `dsh` in `ro-snapshot`), `mini-swe-agent` (2/2 bugs fixed inside `bwrap` with isolated `MSWEA_GLOBAL_CONFIG_DIR`), and `smoke-refactor` across `claude`/`dsh`/`codex`.
  - Install-tested (`install_tested`): `serena` real install + stdio MCP probe exposing 21 LSP code-navigation tools (`--agent-interface=tools`, isolated `SERENA_HOME`).
  - Experimental (`experimental`): `agentless`, `aider`, `pr-agent`, `storm`, `browser-use`, and `ai-scientist-v2` (schema & 4-adapter verified).
  - Full derivative lifecycle (`agenv registry --tier`, `agenv derive`, `agenv lineage`, `agenv sync-check`, and atomic `agenv rebase`) with automatic `$AGENV_HOME/recipes/derivatives/` fallback when running outside a repo checkout.
- **Zero-Friction Onboarding & Benchmark Reports**:
  - `agenv quickstart`, `agenv doctor`, `agenv wrap`, `agenv bridge responses`, and `scripts/install.sh` (`--check` and `--dry-run`).
  - Archived benchmark and engineering verification reports under `docs/benchmarks/OVERNIGHT_REPORT.md` and `docs/benchmarks/AB_BENCHMARK_REPORT.md`.
