# Changelog

All notable changes to `agenv` are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- **SGLang-Style Interactive Animated Documentation Site (`site/`, `.github/workflows/docs.yml`)**:
  - Added a 3-column interactive documentation portal (`site/index.html`, `site/assets/{styles.css,app.js}`, `site/data/workflows.js`, `site/llms.txt`) with dark/light theme, `⌘K` instant search, animated control-plane architecture visualizer, `Why OS Sandbox vs Harness Default` comparison, benchmark dashboard, and an interactive **Dual-Layer Workflow Studio** showing both upstream official logic and `agenv` integration overlays for all **11 curated workflows + 2 MCP tools**.
  - Added GitHub Pages deployment workflow (`.github/workflows/docs.yml`) published to `https://aziily.github.io/agenv/`.
- **Real macOS Seatbelt Red-Team Hardening & Sandboxed `agenv verify` (`src/agenv/sandbox.py`, `src/agenv/runner.py`, `src/agenv/cli.py`, `src/agenv/env_manager.py`, `src/agenv/integrations/researchboost.py`, `scripts/install.sh`)**:
  - Removed blanket `/tmp` and `/private/tmp` write allowances from macOS Seatbelt SBPL profiles; added per-invocation `0700` scratch directory (`TMPDIR`/`TEMP`/`TMP`/`XDG_CACHE_HOME`) with force-cleanup (`_rmtree_force`) and expanded `_FORBIDDEN_EXPOSE_PATHS` (`/private/tmp`, `/var/tmp`, `/private/var/tmp`, `/var/folders`, `/private/var/folders`, `/Users`, `/home`).
  - Hardened Seatbelt profiles against hardlink bypass (`(deny file-link)`), nested readonly/hidden ancestor directory rename (`(deny file-write-unlink ...)`), cross-process signaling (`(deny signal)` + `(allow signal (target same-sandbox))`), high-risk Mach IPC (Keychain, clipboard, LaunchServices), mirrored `<target_repo>/<hidden_path>` leaks, unconditional sibling `0600` secrets, and macOS credential files (`~/Library/Keychains`, `~/.netrc`, `~/.git-credentials`, `~/.npmrc`, `~/.pypirc`, `~/.docker`), while allowing `/dev/{stdout,stderr,fd}` and hidden-dir mountpoint `file-read-metadata` for directory walkers (`pytest`).
  - Sandboxed `verify_run()` (`agenv verify`) with minimal zero-API-key env, explicit `--sandbox` override, scoped `exposed_env_dir` + preserved `state.extra_expose_paths`, and fail-closed verification in Docker cleanroom E2E.
  - Added live `sandbox-exec` kernel probe (`seatbelt_sandbox`) to `agenv doctor`, platform-aware `check_system_bins()` `"bwrap"` resolution on macOS, Bash 3.2 empty-array guard in generated shims, macOS `ps` zombie PID fallback, resolved macOS temp roots in `integrations/researchboost.py`, platform-aware PyTorch install step in `recipes/researchboost/agenv.toml`, Apple Silicon hints in `researchboost--asm-opt`, and dynamic effective sandbox display in `BOOT*.md`.
  - Real macOS Apple Silicon acceptance verified: `ResearchBoost-Agent` CPU 3-layer MLP **27.74x** A-B-A speedup (`N1` 3σ, 0 tampering, 13 audited Seatbelt execs), `researchboost--asm-opt` **11.67x** ARM64 `fmla`, 331/331 offline + Seatbelt kernel tests, and live macOS Docker Sandbox + Cleanroom E2E.
- **Cross-Platform macOS Seatbelt (`sandbox-exec`) & Docker Sandbox Parity (`src/agenv/sandbox.py`, `src/agenv/schema.py`, `src/agenv/runner.py`, `src/agenv/cli.py`)**:
  - Extended `SandboxMode` (`IsolationSpec.sandbox` & `RunState.sandbox`) to `bwrap | seatbelt | docker | auto | none`.
  - Added audited macOS Seatbelt SBPL profile generator (`build_seatbelt_profile`, `build_seatbelt_command`) with atomic `0600` temp profile cleanup, default-deny writes outside workspace/tmp, explicit read-only denials on `.git`/protected paths, and explicit read+write denials on hidden paths, sibling secret backups, and host dotdirs.
  - Added fail-closed `resolve_effective_sandbox()` (mapping Linux `bwrap` / `auto` recipes cleanly to `seatbelt` or `docker` on macOS, never silently degrading to `none`) and `probe_sandbox_backends()`.
  - Added `--sandbox <auto|bwrap|seatbelt|docker|none>` flag to `agenv exec` (and `AGENV_SANDBOX` env override) and upgraded `agenv doctor [--json]` with `platform` and `sandbox_backends` (preserving `bwrap_sandbox` for backwards compatibility and passing on macOS when `seatbelt` or `docker` is ready).
  - Added live Docker sandbox E2E verification (`tests/e2e/harnesses/test_docker_sandbox_e2e.py`) and a **`macos-latest`** test job in `.github/workflows/ci.yml` + `"Operating System :: MacOS"` classifier in `pyproject.toml`.
- **Decoupled Community Recipe Channel (`agenv recipe add / list / rm`) (`src/agenv/recipe_store.py`, `src/agenv/paths.py`, `src/agenv/schema.py`, `src/agenv/lineage.py`, `src/agenv/cli.py`)**:
  - Added `install_recipe()`, `list_installed_recipes()`, and `remove_installed_recipe()` supporting local paths, `github:owner/repo[//subpath]`, and Git URLs (`https://`, `http://`, `file://`, `ssh://`, `git://`, `git@...`) with optional `--ref <sha_or_tag>`, `--name <alias>`, and `--force` atomic swaps into `$AGENV_HOME/recipes/installed/`.
  - Wired `$AGENV_HOME/recipes/installed` into `schema.get_recipe_search_roots()` and `lineage` discovery so installed recipes resolve automatically across `agenv registry`, `agenv playbook`, `agenv prepare`, `agenv mount`, `agenv env create`, and `agenv derive`.
- **Run Observability (`agenv inspect-run <run_id> [--json]`) (`src/agenv/runner.py`, `src/agenv/cli.py`)**:
  - Added `inspect_run()` and CLI `agenv inspect-run` aggregating `state.json`, `audit.jsonl`, `freeze_manifest.json`, and `report.json` into a secret-redacted summary (`exec_summary` by role & sandboxes used, `protected_files_count`, `verification`, `generated_files_count`, `mcp_configs_count`).
- **Open-Source Community Governance, PyPI Release Automation & Guides**:
  - Added `CONTRIBUTING.md`, `SECURITY.md`, `CODE_OF_CONDUCT.md`, `.github/ISSUE_TEMPLATE/{bug_report,recipe_request}.yml`, `.github/PULL_REQUEST_TEMPLATE.md`, `.github/workflows/release.yml` (OIDC PyPI Trusted Publishing + GitHub Release), `docs/ADAPTER_GUIDE.md`, `docs/DEVELOPMENT.md`, and PEP 561 `src/agenv/py.typed`.
  - Upgraded `scripts/install.sh` with first-class macOS (`Darwin`) Seatbelt/Docker detection and sanitized developer docs (`CLAUDE.md`, `.agents/rules/agenv-dev.md`) to remove machine-specific paths.
- **Thin Workflow Playbook Engine (`agenv playbook`)**:
  - Added optional `WorkflowSpec` (`[workflow]` with `guide`, `recommended_flow`, `notes`) on `Recipe` (`src/agenv/schema.py`), preserved through `render_recipe_toml` and `derive_recipe` (including copying `local://` guide assets).
  - Added `load_workflow_playbook(...)` (`src/agenv/lineage.py`) and CLI command `agenv playbook <ref> [--recipes-dir ...] [--json]` (`src/agenv/cli.py`) so the main agent reads each workflow's original guide, role topology, firewalls, and checkpoints to orchestrate subagents flexibly without rigid hardcoded state machines.
  - Updated thin control-plane `SKILL.md`, `BOOT*.md` (`## Workflow Context`), and 1-prompt quickstart templates around `agenv registry` -> `agenv playbook <ref>` -> native `<pkg>::<role>` subagent orchestration.
- **First-Class Multi-Pass `deep-code-review` Workflow (`review::local::deep-code-review::main`)**:
  - Zero-dependency 3-phase workflow (`triage` ro -> `reviewer` ro -> `fixer` with `tests/` read-only in `bwrap` and SHA-256 protected) with `workflow.md` playbook; promoted to `verified_live` after passing live multi-subagent E2E on `claude` (`2/2` `agenv-runner` subagents, `verify: PASS`).
- **Read-Only Bootloader Subagent (`agenv-runner-ro`) Across All 4 Harnesses**:
  - Added dedicated `agenv-runner-ro` bootloader subagents alongside `agenv-runner` for `readonly: true` roles (`reviewer`, `triage`, `localizer`, `auditor`) in `claude` (`.claude/agents/agenv-runner-ro.md`, omits `Edit`/`Write`), `agy` (`.agents/agents/agenv-runner-ro/agent.md`, omits `edit_file`/`write_file`), `codex` (`.codex/agents/agenv-runner-ro.toml`, `[features] shell_tool = false`), and `dsh` (`preset-agenv-runner-ro` in `.dsh/agenv-runner.yml` with `write: false`, `edit: false`, no bash plugin), with `agenv prepare` and `BOOT*.md` automatically recommending `agenv-runner-ro` for read-only roles.
- **Built-in Loopback Gemini Bridge (`agenv bridge gemini`)**:
  - Added stdlib-only `GeminiToChatBridge` (`src/agenv/bridges/gemini_proxy.py`) and CLI `agenv bridge gemini` (`src/agenv/cli.py`), strictly loopback-bound (`127.0.0.1` / `localhost` / `::1`) with automatic credential redaction (`Authorization`, `X-Goog-Api-Key`, `?key=`, bridge `api_key`).
  - Supports both official non-OAuth Antigravity modes: `--settings '{"modelProvider":"gemini"}'` + `GEMINI_API_KEY` + `GOOGLE_GEMINI_BASE_URL` (zero `/models` probe roundtrips) and `AGY_LLM_GATEWAY_URL` + `AGY_LLM_GATEWAY_API_KEY` (`/v1beta/models`, `/v1/models`, `:generateContent`, `:streamGenerateContent` SSE & JSON-array, UPPERCASE/nullable schema normalization, `functionResponse` under `user`/`model`, and DeepSeek `reasoning_content` replay).
- **Live Native Multi-Subagent + `bwrap` Proofs Across All 4/4 Harnesses (`claude`, `dsh`, `codex`, `agy`) & 11/11 Workflows `verified_live`**:
  - **Claude Code (`claude` 2.1.337)**: `tests/e2e/workflows/test_multi_subagent_workflows.py` proved normal-session (no `--agent` flag) native multi-subagent orchestration across real-catalog `deep-code-review` (`74.17s`, `agenv-runner-ro: 1` running `bwrap` `git status`/`git log` `rc=0` + `agenv-runner: 1` running `bwrap` `pytest -q` `rc=0`, `verify: PASS`), `agentless` (`2/2` `agenv-runner` subagents, `100.69s`, `verify: PASS`), `pr-agent` (`2/2` `agenv-runner` subagents, `90.89s` LLM, caught SQL injection + guard bug, `verify: PASS`), `storm` (`2/2` `agenv-runner` subagents, `151.67s` LLM, CPU-PyTorch env + frozen `conversation_log.json`/`storm_gen_outline.txt`, `verify: PASS`), and `ai-scientist-v2` (`4/4` `agenv-runner` subagents, `95.74s` LLM, `ro-snapshot` + frozen `data/**/*` & `logs/`, measurable MSE drop, `verify: PASS`), promoting all **11/11 (100%)** curated workflows to `verified_live` (`0 experimental`).
  - **DeepSeek Harness (`dsh` 0.2.2-rc.5)**: `tests/e2e/harnesses/test_dsh_live.py` proved real-catalog `deep-code-review` (`review::local::deep-code-review::main`, `101.80s`) natively dispatches `2` catalog presets (`agenv-deep-code-review-reviewer` + `agenv-deep-code-review-fixer`, `0` coordinator direct edits) with `2` durable `session.v4.jsonl.zstd` child sessions (`origin="subagent"`, `delegationDepth=1`) AND executes `agenv exec <run_id> --role fixer -- pytest -q` inside `bwrap` (`rc=0`, `verify: PASS`) from inside the child subagent (alongside synthetic multi-role `62.45s`).
  - **OpenAI Codex CLI (`codex` 0.175.0)**: `tests/e2e/harnesses/test_codex_live.py` proved real-catalog `deep-code-review` (`review::local::deep-code-review::main`, `71.06s`) via `agenv bridge responses` -> DeepSeek natively emits `6` host `collab_tool_call` events (`spawn_agent=2`, `wait=2`, `close_agent=2`, `2` completed child threads for readonly `reviewer` + writable `fixer`) AND executes `agenv exec <run_id> --role fixer -- pytest -q` inside `bwrap` (`rc=0`, `verify: PASS`) from inside the child subagent (alongside synthetic multi-role `42.46s`).
  - **Google Antigravity CLI (`agy` 1.5.29)**: `tests/e2e/harnesses/test_agy_live.py` proved live execution with **zero Google OAuth login needed** via `agenv bridge gemini` -> DeepSeek (`--settings '{"modelProvider":"gemini"}'` + `GEMINI_API_KEY` + `GOOGLE_GEMINI_BASE_URL`): `smoke-refactor` (`12.57s`, `verify: PASS`) AND real-catalog `deep-code-review` (`116.68s`, `subagent_done=2`, `types=['agenv-deep-code-review-reviewer', 'agenv-deep-code-review-fixer']`, `distinct_subagent_convs=2`, `coordinator_agenv_exec=0`, `fixer_bwrap_ok=2`, `verify: PASS`, zero `~/.gemini` pollution).

### Fixed

- **Docker Duplicate Mount Point Fix for Read-Only Roles & Overlapping Hidden Paths (`src/agenv/sandbox.py`)**:
  - Fixed `build_docker_command()` exit 125 (`Duplicate mount point`) whenever a read-only role (`role.readonly=True` -> `readonly_paths=["."]`) or overlapping `readonly_paths`/`hidden_paths` targeted the same container path by mounting `workspace_dir` directly `:ro` when covered and deduplicating all mount targets with strict `hidden > readonly > rw` precedence.
- **Antigravity (`agy`) Read-Only `run_command` Leak (`src/agenv/adapters/agy.py`)**:
  - Updated `map_agy_tools()` so `readonly=True` roles without `"shell_exec"` never emit `"run_command"` from `"search"` (emitting only `"read_file"` while stripping `"file_write"`).
- **Sandbox & Worktree `.git` Audit Hardening (`src/agenv/sandbox.py`, `src/agenv/runner.py`)**:
  - Pinned validated git-worktree `.git` ro-binds strictly to `target_repo/.git` (`allowed_git_root`), overlaid `<ws>/.git` pointer file read-only inside both `bwrap` and Docker so sandboxed processes cannot rewrite it to hijack subsequent `agenv exec` mounts, protected real OS passwd home (`pwd.getpwuid`) dotdirs even when `$HOME` is overridden, and added Docker worktree `.git` ro-bind parity.
- **Codex `agenv-runner-ro` Inline-Context Contract & Clean Read-Only `BOOT-<role>.md` (`src/agenv/adapters/codex.py`, `src/agenv/bootloader.py`, `src/agenv/quickstart.py`)**:
  - Documented and enforced the Codex `agenv-runner-ro` inline-context contract (`[features] shell_tool = false` -> coordinator reads and inlines `BOOT-<role>.md` + target file excerpts into `spawn_agent`) across `.codex/agents/agenv-runner-ro.toml`, `AGENTS.md`, and quickstart templates, and refined `render_boot_md()` workspace/command contract wording cleanly for `readonly: true` roles.

### Changed

- **Curated Pure Workflow Catalog (`recipes/`, 11/11 `verified_live`) vs Reusable MCP Tools (`tools/`)**:
  - Added `workflow.md` playbooks and `[workflow]` sections to all 11 workflow recipes — all **11/11** now `verified_live`: `nanolize`, `researchboost`, `researchboost--asm-opt`, `openevolve`, `agentless`, `deep-code-review`, `trailofbits-skills`, `smoke-refactor`, `storm` (CPU-only PyTorch pin + `ro-snapshot`), `pr-agent`, and `ai-scientist-v2` (`ro-snapshot`).
  - Moved reusable MCP capability servers (`serena`, `browser-use`) out of `recipes/` into `tools/` with `tools/README.md`.
  - Removed generic single-agent coding CLIs (`aider`, `mini-swe-agent`) from `recipes/` to keep the workflow catalog focused on multi-step Workflow Agents.
- **Test Architecture Reorganization & Helper Deduplication**:
  - Reorganized `tests/` into `tests/{helpers,fixtures,unit,integration,e2e/{harnesses,workflows,benchmarks}}/` with `pythonpath = ["."]` and `--import-mode=importlib` in `pyproject.toml`.
  - Extracted shared helpers (`tests/helpers/{env,cli,git,guards,adapters}.py` and `tests/fixtures/multi_role_fixture.py`), renamed `test_catalog_10_recipes.py` -> `tests/unit/test_catalog.py`, merged `test_bootstrap.py` & `test_hierarchical_roles.py` into `tests/unit/test_cli.py`, and consolidated multi-subagent harness/workflow E2E suites.
- **Native Multi-Subagent Adapter & Bridge Fixes**:
  - `src/agenv/adapters/dsh.py`: registered `@deepseek-ai/dsh-agent-preset-registry`, wired `inject: ["agentPresets"]` on `@deepseek-ai/dsh-tool-subagent`, and documented upstream `PresetDefinition` model-routing constraint.
  - `src/agenv/bridges/responses_proxy.py`: extracted and re-attached `multi_agent_v1` tool `"namespace"` on emitted `function_call` items across streaming and non-streaming responses for Codex 0.175.0 native multi-agent delegation.
  - `src/agenv/adapters/codex.py`: added `render_codex_multi_agent_config()` and `build_codex_exec_command()`.

## [0.1.0] - 2026-12-10

### Added

- **Declarative Recipe Schema v1.0 / v1.1 (`agenv.toml`)**:
  - Strict Pydantic v2 validation (`extra="forbid"`) enforcing exact 40-character Git commit SHA pinning for remote `https://`, `http://`, `git@`, `ssh://`, and `git://` upstream repositories.
  - 4-level canonical coordinates (`<kind>::<source>::<agent_name>::<branch>[@<role>]`) alongside 1-part (`<pkg>`) and 2-part (`<pkg>::<role>`) references.
  - `LineageSpec.tier` (`verified_live`, `install_tested`, `experimental`) filterable via `agenv registry --tier <tier>`.
- **4 Native Harness Adapters (Zero Global Dotfile Pollution)**:
  - **Claude Code (`claude`)**: project-local `.claude/skills/`, `.claude/agents/`, and `.mcp.json` (with documented turn-1 `general-purpose` fallback when `.claude/agents/agenv-runner.md` is freshly created mid-session and native `agenv-runner` discovery from session 2+).
  - **DeepSeek Harness (`dsh`)**: project-local `.dsh/skills/`, `.dsh/agenv-runner.yml`, and run-scoped Cordis `--patch` YAML overlays; live verified on `smoke-refactor` (15.01s) and `trailofbits-skills` read-only security audit (3/3 vulnerabilities in 41.01s).
  - **OpenAI Codex CLI (`codex`)**: project-local `.codex/skills/`, `.codex/agents/*.toml`, `.codex/config.toml`, and `AGENTS.md`, paired with the built-in zero-dependency loopback bridge (`agenv bridge responses`) translating OpenAI Responses API (`/v1/responses`) <-> Chat Completions (`/chat/completions`); live verified on `smoke-refactor` (11.24s).
  - **Antigravity (`agy`)**: project-local `.agents/skills/`, `.agents/agents/`, and `.agents/mcp_config.json` with strict legal tool/model validation and verbatim MCP restore (live execution requires interactive Google OAuth).
- **Fail-Closed Runtime Isolation & Anti-Tamper Fidelity**:
  - Isolated `git-worktree`, `ro-snapshot`, and `dedicated-dir` workspaces under `$AGENV_HOME/runs/<run_id>/`.
  - Fail-closed `sandbox = "bwrap"` (Linux default) and `sandbox = "docker"` (cross-platform fallback) backends with `--read-only`, `:ro` protected overlays, `--tmpfs` / `/dev/null` hidden path masking, optional GPU passthrough, and strict forbidden-path guards (never silently degrades to `none`).
  - Deterministic SHA-256 Frozen Judge tamper verification (`agenv freeze` / `agenv verify`) and automatic secret redaction across logs, diffs, and persisted JSON state.
- **Wheel-Bundled Catalog & Derivative Lifecycle**:
  - Bundled inside `agenv/_bundled_recipes` for standalone `uv tool install` / `pip install` wheels, resolving across `--recipes-dir` -> `$AGENV_HOME/recipes/` -> repo `recipes/` -> `./recipes/` -> `agenv/_bundled_recipes/`.
  - Initial live-verified highlights: `nanolize` on real `hukkin/tomli` (-50.42% tokens), `researchboost` CPU 3-layer MLP (21.94x A-B-A speedup), `researchboost--asm-opt` derivative (34.91x AVX2+FMA SGEMM speedup), `openevolve` (448.48x speedup with frozen `evaluator.py`), `trailofbits-skills` (3/3 vulns on `dsh` in `ro-snapshot`), and `serena` install + 21-tool LSP MCP probe.
  - Full derivative lifecycle (`agenv registry --tier`, `agenv derive`, `agenv lineage`, `agenv sync-check`, and atomic `agenv rebase`) with automatic `$AGENV_HOME/recipes/derivatives/` fallback when running outside a repo checkout.
- **Zero-Friction Onboarding & Benchmark Reports**:
  - `agenv quickstart`, `agenv doctor`, `agenv wrap`, `agenv bridge responses`, and `scripts/install.sh` (`--check` and `--dry-run`).
  - Archived benchmark and engineering verification reports under `docs/benchmarks/OVERNIGHT_REPORT.md` and `docs/benchmarks/AB_BENCHMARK_REPORT.md`.
