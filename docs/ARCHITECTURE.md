# `agenv` Architecture & Engineering Guide

`agenv` is a lightweight (`pydantic` + `typer`, zero daemon, zero custom LLM loop) **Conda-style isolated environment manager and native 4-harness subagent runtime** for AI coding agents. It compiles declarative workflow recipes (`agenv.toml`) into isolated environments and native subagents across **Claude Code (`claude`)**, **OpenAI Codex CLI (`codex`)**, **DeepSeek Harness (`dsh`)**, and **Antigravity CLI (`agy`)**, while keeping main-session context flat at **O(1)**, your source repository untouched until `agenv apply`, and host dotfiles completely unmodified.

---

## 1. Repository & Package Layout

```text
agenv/
├── src/agenv/                   # Core Python 3.11+ package (PEP 561 typed via py.typed)
│   ├── cli.py                   # Typer CLI entrypoint (all core commands support --json)
│   ├── schema.py                # Pydantic v2 Schema v1.0/v1.1 (extra="forbid", 40-char SHA rules)
│   ├── paths.py                 # $AGENV_HOME layout, run_id validation, guard_not_home_target()
│   ├── store.py                 # Immutable 40-char Git SHA upstream store ($AGENV_HOME/store/)
│   ├── env_manager.py           # Conda-style isolated .venv, CLI shims, env-scoped [[mcp]]
│   ├── workspace.py             # Ephemeral git-worktree, ro-snapshot, hidden_paths git-history seal
│   ├── fidelity.py              # Host-side SHA-256 freeze manifests & tamper verification
│   ├── runner.py                # 5-stage run lifecycle (prepare -> freeze -> exec -> verify -> apply/finish)
│   ├── orchestrator.py          # One-command `agenv run` DAG scheduler, --engine native, --auto-bridge
│   ├── bootloader.py            # Thin <200-word SKILL.md, agenv-runner[-ro], slim BOOT-<role>.md
│   ├── exec_env.py              # Strict minimal allowlisted child-process environment builder
│   ├── redaction.py             # Secret scrubbing (`redact_secrets`, `SecretRedactingFilter`)
│   ├── lineage.py               # 4-level coordinates, playbook loader, derive/lineage/sync-check/rebase
│   ├── project.py               # Declarative `agenv.project.toml` & deterministic `agenv.lock.json`
│   ├── profiles.py              # Non-secret model routing profiles (`$AGENV_HOME/profiles.json`)
│   ├── recipe_store.py          # Community recipe channel (`agenv recipe add/list/rm`)
│   ├── recipe_authoring.py      # Declarative scaffolding & validation (`agenv recipe new/validate`)
│   ├── quickstart.py            # 4-harness detection & 1-prompt project-local onboarding
│   ├── wrap.py                  # Draft recipe generator from upstream Git repositories
│   ├── adapters/                # 4 native harness compilers (`claude.py`, `codex.py`, `dsh.py`, `agy.py`)
│   ├── bridges/                 # Optional stdlib loopback translators (`responses_proxy.py`, `gemini_proxy.py`)
│   ├── flow/                    # 3-pillar FLOW.md engine (`schema`, `parser`, `compiler`, `runtime`, `html_compiler`)
│   └── integrations/            # Native engine adapters for bundled benchmarks (closed to new per-repo glue)
├── recipes/                     # 11 curated verified_live workflows (`agenv.toml`, `upstream.lock`, `install.sh`, `workflow.md`, `prompts/`)
│   └── derivatives/             # Lineage-tracked domain specializations (e.g., `researchboost--asm-opt`)
├── tools/                       # Reusable env-scoped MCP capability packs (e.g., `tools/serena/`)
├── flows/                       # Example composable 3-pillar `.flow.md` pipelines
├── docs/                        # Architecture, Roadmap, Adapter Guide, Dev Guide, and 159-run Benchmarks
├── site/                        # Interactive 3-column docs portal & dual-layer animated workflow studio
└── tests/                       # Strictly isolated test suites (`unit/`, `integration/`, `e2e/`, `helpers/`, `fixtures/`)
```

### Runtime State Layout (`$AGENV_HOME`)

All mutable runtime state lives strictly under `$AGENV_HOME` (defaulting to `~/.agenv`, always overridden to `tmp_path` in tests):

```text
$AGENV_HOME/
├── store/<repo-slug>/<40-char-sha>/   # Immutable pinned upstream checkouts
├── envs/<pkg-slug>/                   # Isolated .venv, bin/ shims, env-scoped [[mcp]] metadata
├── runs/<run_id>/                     # Ephemeral workspace/, harness-home/, state.json, freeze_manifest.json,
│                                      # audit.jsonl, report.json, diff.patch, BOOT-<role>.md
├── recipes/{installed,derivatives}/   # Community-installed recipes and local derivative branches
└── profiles.json                      # Non-secret model routing profiles (env var NAMES only)
```

---

## 2. The Four Core Engineering Arguments

`agenv` is an environment and native subagent runtime — not a new LLM algorithm. Every architectural decision serves four empirically verified engineering arguments (see [docs/benchmarks/BENCHMARKS.md](benchmarks/BENCHMARKS.md) and [`benchmark_results_20261216.json`](benchmarks/benchmark_results_20261216.json) for the full 159-run + 3-smoke dataset):

1. **`O(1)` Context Isolation Across 10 Real OSS Repos (`1.8k → 128.5k` Tokens)**: Offloading full-repo exploration and test loops to native subagents keeps main-session context flat at **`13.0k–25.5k` tokens** (median **`13.8k` vs `60.8k`**, **`-77.3%`**, up to **`-91.6%`** on `tqdm/tqdm` `184.6k → 15.5k`) across 8/8 pure-Python NVlabs Table 1 repos, passing **`10/10`** (vs Direct `9/10`, which breaks `pypa/packaging`), achieving **`-52.0%` median compression** (wins `8/10`), and leaving **`0` vs `105` dirty files**.
2. **Composable `FLOW.md` Pipelines (`1 + 1 > 2` & `3.15×` Faster at Multi-Module Scale)**: Single specialists fail coupled goals (`0/6`), whereas chaining specialists on **one shared ephemeral worktree** meets `6/6` compact coupled goals (`112.7×` + `-58.6%`, `0` vs `42` dirty) and on 4 realistic `~24k`-token 20-file 3-constraint services (`Security → Speed → Shrink`) beats `Direct Combined` by **`3.15×` in median speedup (`170.2×` vs `54.1×`, wins `3/4`)**, **`-83.6%` vs `-82.7%` compression**, **`-42.3%` peak context (`18.7k` vs `32.5k`)**, and **`0` vs `67` dirty files** (wall-clock trade-off `104.1s` vs `35.6s`).
3. **Upstream Ecosystem Fidelity (Conda for Agents)**: Unmodified upstream protocols run natively in isolated environments — `ResearchBoost-Agent` (`6` distinct tasks, `24` runs, real `verify_rba_accept_gate`, stripped `formulation/`) **wins `6/6` (`328.5×` vs `193.3×`, `+69.9%`, `0` vs `20` dirty)**; `NVlabs/nanolize` scopes `51` MCP tools; `codelion/openevolve` runs live native MAP-Elites (`O(n)→O(1)`, score **`8.05 → 100.0`**, `0` source dirty); and `oraios/serena` exposes `21` LSP MCP tools with `0` global dotfile writes.
4. **4-Harness Native Portability, OS Security Gates & Low Overhead**: One declarative `agenv.toml` compiles across `claude`, `codex`, `dsh`, and `agy` (`4/4` live-verified `PASS`, unlocking Claude-only `trailofbits/skills` to `F1 = 1.00` on Codex and DSH), backed by **macOS Seatbelt `6/6` denies**, **Docker Cleanroom `0` leaks**, **SHA-256 Gate `5/5` adversarial probes blocked**, and four runtime optimizations cutting Suite 1 latency **`-44.3%`** (`156.2s → 87.0s`) and large-repo tokens up to **`-82.6%`**.

---

## 3. Five-Stage Run Lifecycle

Every workflow execution — whether driven by a Main Agent via thin skills or orchestrated by `agenv run` — flows through the same deterministic five-stage control plane (`src/agenv/runner.py`):

```mermaid
flowchart LR
    S1["1. Prepare<br/>agenv prepare [--freeze]"] --> S2["2. Freeze & Hide<br/>agenv freeze"]
    S2 --> S3["3. Native Subagent Exec<br/>agenv-runner-ro / agenv-runner"]
    S3 --> S4["4. Host SHA-256 Verify<br/>agenv verify"]
    S4 --> S5["5. Fail-Closed Apply & Cleanup<br/>agenv apply + finish --cleanup"]
```

| Stage | Primary Command(s) | Responsibility & Artifacts |
|---|---|---|
| **1. Prepare** | `agenv prepare <ref> --target . [--freeze]` | Validates recipe & target repo, creates ephemeral workspace (`git-worktree`, `ro-snapshot`, or `dedicated-dir`), isolates `harness-home/`, writes minimal `BOOT-<role>.md` (with recipe `max_turns` and lazy skill index), merges run-scoped `[[mcp]]` configs with atomic `0600` backups, and optionally runs Stage 2 inline (`--freeze`). |
| **2. Freeze & Hide** | `agenv freeze <run_id> [--protect ...] [--hide ...]` | Computes host-side SHA-256 digests of all `hash_protected_globs` and `readonly_paths` into `freeze_manifest.json` (recording safe relative symlinks while rejecting escaping/absolute symlinks and ignoring `__pycache__`/`*.pyc`). Physically removes `hidden_paths` from the ephemeral workspace and runs `seal_workspace_for_hidden_paths()` so git history cannot leak removed files. |
| **3. Native Subagent Dispatch** | Harness native tool (`Agent`, `spawn_agent`, `invoke_subagent`, Cordis preset) or `agenv exec` | Dispatches `agenv-runner-ro` for `readonly = true` roles (`localizer`, `reviewer`, `triage`, `auditor`, `verifier`) and `agenv-runner` for writable roles (`repairer`, `coder`, `optimizer`). Appends secret-redacted execution records to `audit.jsonl`. |
| **4. Host Verify** | `agenv verify <run_id> --json` | Re-hashes every frozen file & symlink target on the host **before** running `fidelity.verify_command` in a minimal zero-API-key allowlisted environment. Any 1-byte tamper, deletion, injection, or symlink retarget raises `TamperDetectedError` (`FAIL_TAMPERED`, exit code `5`). Writes `report.json` and `diff.patch`. |
| **5. Apply & Cleanup** | `agenv apply <run_id> [--check\|--branch]` & `agenv finish <run_id> --cleanup` | Fail-closed landing: refuses to apply unless `report.json` exists inside `run_dir` with `status == "PASS"` and `tampered == []`, validates target repo cleanliness, runs `git apply --check --binary` before landing. `finish --cleanup` restores backed-up project MCP files and removes ephemeral worktrees cleanly. |

---

## 4. Four-Harness Native Subagent Compilation

`agenv` never replaces your coding agent's reasoning loop. Instead, `src/agenv/bootloader.py` and `src/agenv/adapters/{claude,codex,dsh,agy}.py` compile a single declarative `agenv.toml` into project-local entrypoints and strictly scoped native subagents:

| Harness | Adapter Module | Native Subagent Mechanism | Read-Only (`agenv-runner-ro`) Enforcement | Run-Local Isolation & Bridge | Project-Local Files Generated |
|---|---|---|---|---|---|
| **Claude Code** | `adapters/claude.py` | Native Agent Tool (`agenv-runner` / `agenv-runner-ro`) | Omits `Edit`/`Write`/`NotebookEdit` (and `Bash` when disallowed) | Isolated `HOME` & `CLAUDE_CONFIG_DIR` inside `run_dir` | `.claude/skills/agenv/SKILL.md`, `.claude/agents/agenv-runner*.md`, optional `.mcp.json` |
| **OpenAI Codex CLI** | `adapters/codex.py` | Native `spawn_agent` (`multi_agent_v1` namespace) | `--sandbox read-only` + `[features] shell_tool = false` + inline `BOOT-<role>.md` | Isolated `CODEX_HOME` + optional loopback `ResponsesToChatBridge` (`agenv bridge responses`) | `.codex/skills/agenv/SKILL.md`, `.codex/agents/agenv-runner*.toml`, `.codex/config.toml`, `AGENTS.md` |
| **DeepSeek Harness** | `adapters/dsh.py` | Cordis Agent Preset Registry (`agenv-*`) | `--permission-mode read-only` + `preset-agenv-runner-ro` (`write: false`, `edit: false`) | Isolated `DSH_HOME` & `DSH_AGENTS_HOME` inside `run_dir` | `.dsh/skills/agenv/SKILL.md`, `.dsh/agenv-runner.yml`, `AGENTS.md` |
| **Antigravity CLI** | `adapters/agy.py` | Native `invoke_subagent` | `--mode plan` + tool allowlist omits `edit_file`/`write_file` (and `run_command` without `shell_exec`) | Isolated `HOME` & `GEMINI_CLI_HOME` + optional loopback `GeminiToChatBridge` (`agenv bridge gemini`) | `.agents/skills/agenv/SKILL.md`, `.agents/agents/agenv-runner*/agent.md`, optional `.agents/mcp_config.json` |

### Loopback Protocol Bridges (`src/agenv/bridges/`)

- Both `ResponsesToChatBridge` (`responses_proxy.py`) and `GeminiToChatBridge` (`gemini_proxy.py`) use Python stdlib only, enforce `LOOPBACK_HOSTS` (`127.0.0.1`, `localhost`, `::1`), require a per-run cryptographic bearer token, and keep real upstream API keys strictly in bridge memory.
- `agenv run --auto-bridge` automatically starts and tears down the required loopback bridge in a `try`/`finally` block whenever a non-native OpenAI-compatible provider profile is active.

---

## 5. Isolation & SHA-256 Security Boundaries

`agenv` follows an **honest, layered isolation model** (detailed in [SECURITY.md](../SECURITY.md)):

1. **Workspace Isolation (`src/agenv/workspace.py`)**:
   - `git-worktree`: Creates an ephemeral detached worktree under `$AGENV_HOME/runs/<run_id>/workspace`, keeping the target repo's working tree and `HEAD` completely clean.
   - `ro-snapshot`: Exports a clean, read-only copy for security audits (`trailofbits-skills`) or read-only analysis.
   - `dedicated-dir`: Isolates scratch directories for non-git targets.
2. **Physical `hidden_paths` Stripping & Git-History Sealing**:
   - Paths declared in `isolation.hidden_paths` (or passed via `--hide`) are physically deleted from the ephemeral workspace **and** sealed from git history via `seal_workspace_for_hidden_paths()`, which replaces the worktree `.git` pointer with a standalone single-commit baseline containing only non-hidden files. Both filesystem tools (`Read`/`Glob`) and `git show HEAD:<hidden>` fail closed.
3. **Deterministic Host SHA-256 Verification (`src/agenv/fidelity.py`)**:
   - Computes digests using `os.O_NOFOLLOW` so symlinks can never trick the verifier into hashing out-of-tree targets.
   - Records safe relative in-workspace symlink targets and rejects absolute, dangling, or escaping symlinks.
   - Ignores ephemeral `__pycache__/` and `*.pyc` / `*.pyo` artifacts so running Python tests does not cause false positives, while any 1-byte modification, deletion, or injection triggers `FAIL_TAMPERED` (exit code `5`).
4. **Zero Host Dotfile Pollution & Atomic `0600` Backups**:
   - `guard_not_home_target()` refuses initialization directly inside `$HOME`.
   - Pre-existing project MCP configs and `runner-env.json` are written atomically with mode `0600` (`O_NOFOLLOW`) and restored verbatim on `agenv finish --cleanup`.
5. **Honest Process-Sandbox Boundary**:
   - OS-level process confinement is delegated to each Harness's native sandbox (`codex --sandbox`, `dsh --permission-mode`, `claude` tool restrictions, `agy --mode plan`). For untrusted adversarial code requiring strict kernel syscall or network egress isolation, run `agenv` inside a container or VM.

---

## 6. Three-Pillar `FLOW.md` Composition Engine

The `src/agenv/flow/` subsystem implements a unified 3-pillar workflow algebra over a single shared ephemeral worktree:

| Module | Responsibility |
|---|---|
| `flow/schema.py` | Pydantic v2 AST models for `FlowDocument`, `AgentStep`, `WorkflowStep`, `LoopStep`, `HookRule`, `GateStep`, and predicate expressions (`pytest passes`, `diff_lines >= N`, `main_agent: ...`). |
| `flow/parser.py` | Lossless parser and serializer for `.flow.md` Markdown specs (`[agent]`, `[workflow]`, `[tool]`). |
| `flow/compiler.py` | **Track A (Main-Agent Compiler)**: compiles a `.flow.md` into project-local thin skills for all 4 harnesses (`agenv flow compile --harness all`). |
| `flow/runtime.py` | **Track B (Deterministic Runner)**: executes `[agent]`, `[workflow]` (including recursive nested `.flow.md`), `[tool] loop` (`max=1..50`), `[tool] hook` (`after_step`, `after_loop_iter`, `before_promote`, `on_diff_changed` with real `git diff --numstat`), and zero-LLM `[tool] gate::freeze|verify|checkpoint|rollback` on **one shared isolated `git-worktree`**. Natural-language `main_agent:` clauses are evaluated by the read-only built-in `verify::local::verifier::main` judge. |
| `flow/html_compiler.py` | **Visual Studio Round-Trip Compiler**: compiles any `.flow.md` into a standalone offline full-screen Draw.io-style HTML canvas (`agenv flow render`) and decompiles edited HTML back to `.flow.md` (`agenv flow decompile`) with byte-exact preservation of flow semantics. |

---

## 7. Engineering & Code Standards

All pull requests and community recipes must uphold these non-negotiable standards (enforced by CI in `.github/workflows/ci.yml`):

1. **Zero Global Dotfile Pollution**:
   - Code and tests must never write to `~/.claude`, `~/.codex`, `~/.dsh`, `~/.gemini`, `~/.config`, `~/.bashrc`, or `~/.profile`.
   - Every test must isolate `AGENV_HOME` and harness config dirs (`CLAUDE_CONFIG_DIR`, `CODEX_HOME`, `DSH_HOME`) under `tmp_path`.
2. **Secret Redaction & Zero Credential Storage**:
   - Never persist raw API keys, bearer tokens, or `.env.local` values in `profiles.json`, `state.json`, `audit.jsonl`, `report.json`, `BOOT*.md`, or test fixtures.
   - Route all persisted logs, diagnostic outputs, and error messages through `agenv.redaction.redact_secrets()` / `SecretRedactingFilter`.
3. **Declarative-First Package Boundary**:
   - New upstream agents (`recipes/<name>/`) and env tool packs (`tools/<name>/`) must be **purely declarative** (`agenv.toml` + `upstream.lock` + `install.sh` + `workflow.md` + `prompts/`) with exact 40-char Git SHA pinning and explicit per-role `readonly` / `max_turns`.
   - Do **not** add per-repository Python glue to `src/agenv/integrations/`.
4. **Minimal Core Dependencies & Typing**:
   - Core runtime dependencies stay strictly minimal (`pydantic>=2.10,<3.0` and `typer>=0.15,<1.0`).
   - Python 3.11+ with `from __future__ import annotations`, full type hints (`src/agenv/py.typed`), and Pydantic v2 `extra="forbid"` schemas.
5. **Linting, Testing & Wheel Packaging**:
   - **Ruff**: `uv run ruff check .` (`target-version = "py311"`, `line-length = 100`, rules `E, F, I, UP, B, SIM`) must report 0 errors.
   - **Offline Tests**: `uv run pytest -m "not live_llm and not docker_cleanroom" -q` must pass 100% with zero network or LLM API cost.
   - **Wheel Bundling**: `pyproject.toml` force-includes `recipes/` as `agenv/_bundled_recipes` and `tools/` as `agenv/_bundled_tools`; standalone wheels are smoke-tested outside the repo in CI and release workflows.
   - **Portable Paths**: Never commit machine-specific home paths in source code, tests, scripts, or docs.

---

## Related Documentation

- [CONTRIBUTING.md](../CONTRIBUTING.md) — Contribution tracks (`bug` · `fix` · `feat` · `export`), recipe authoring, and PyPI OIDC releases
- [SECURITY.md](../SECURITY.md) — Threat model, isolation boundaries, and private vulnerability disclosure
- [docs/ADAPTER_GUIDE.md](ADAPTER_GUIDE.md) — Step-by-step guide to adding a new coding harness adapter
- [docs/DEVELOPMENT.md](DEVELOPMENT.md) — Local setup, isolated harness launchers, and test commands
- [docs/ROADMAP.md](ROADMAP.md) — Community roadmap for upcoming integrations, adapters, and 0.2.x milestones
- [docs/benchmarks/BENCHMARKS.md](benchmarks/BENCHMARKS.md) — Full 159-run statistical benchmark methodology, [sanitized JSON](benchmarks/benchmark_results_20261216.json), and upstream alignment
