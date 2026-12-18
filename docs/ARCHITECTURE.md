# Architecture & Engineering Guide

`agenv` is a Python 3.11+ environment manager and subagent runtime (`pydantic` + `typer`, no daemon, no custom LLM loop). It installs specialist open-source agent repos into isolated environments under `$AGENV_HOME/envs/`, compiles a single declarative `agenv.toml` into native subagents for Claude Code (`claude`), Codex CLI (`codex`), DeepSeek Harness (`dsh`), and Antigravity (`agy`), runs them inside ephemeral worktrees, and verifies protected files on the host via SHA-256 before anything touches your repository.

---

## 1. Repository & Runtime Layout

```text
agenv/
├── src/agenv/                   # Python 3.11+ package (PEP 561 typed via py.typed)
│   ├── cli.py                   # Typer CLI entrypoint (all core commands support --json)
│   ├── schema.py                # Pydantic v2 Schema v1.0/v1.1 (extra="forbid", 40-char SHA rules)
│   ├── paths.py                 # $AGENV_HOME layout, run_id validation, guard_not_home_target()
│   ├── store.py                 # Immutable 40-char Git SHA upstream store ($AGENV_HOME/store/)
│   ├── env_manager.py           # Isolated .venv, CLI shims, env-scoped [[mcp]]
│   ├── workspace.py             # Ephemeral git-worktree, ro-snapshot, hidden_paths git-history seal
│   ├── fidelity.py              # Host-side SHA-256 freeze manifests & tamper verification
│   ├── runner.py                # 5-stage run lifecycle (prepare -> freeze -> exec -> verify -> apply/finish)
│   ├── orchestrator.py          # `agenv run` DAG scheduler, --engine native, --auto-bridge
│   ├── bootloader.py            # Thin <200-word SKILL.md, agenv-runner[-ro], slim BOOT-<role>.md
│   ├── exec_env.py              # Minimal allowlisted child-process environment builder
│   ├── redaction.py             # Secret scrubbing (`redact_secrets`, `SecretRedactingFilter`)
│   ├── lineage.py               # 4-level coordinates, playbook loader, derive/lineage/sync-check/rebase
│   ├── project.py               # `agenv.project.toml` & deterministic `agenv.lock.json`
│   ├── profiles.py              # Non-secret model routing profiles (`$AGENV_HOME/profiles.json`)
│   ├── recipe_store.py          # Community recipe channel (`agenv recipe add/list/rm`)
│   ├── recipe_authoring.py      # Declarative scaffolding & validation (`agenv recipe new/validate`)
│   ├── quickstart.py            # Harness detection & project-local onboarding
│   ├── wrap.py                  # Draft recipe generator from upstream Git repositories
│   ├── adapters/                # Harness compilers (`claude.py`, `codex.py`, `dsh.py`, `agy.py`)
│   ├── bridges/                 # Stdlib loopback translators (`responses_proxy.py`, `gemini_proxy.py`)
│   ├── flow/                    # 3-pillar FLOW.md engine (`schema`, `parser`, `compiler`, `runtime`, `html_compiler`)
│   └── integrations/            # Native engine adapters for bundled benchmarks (closed to new per-repo glue)
├── recipes/                     # 11 built-in recipes (`agenv.toml`, `upstream.lock`, `install.sh`, `workflow.md`, `prompts/`)
│   └── derivatives/             # Lineage-tracked specializations (e.g., `researchboost--asm-opt`)
├── tools/                       # Env-scoped MCP tool packs (e.g., `tools/serena/`)
├── flows/                       # Example 3-pillar `.flow.md` pipelines
├── docs/                        # Architecture, Roadmap, Adapter Guide, Dev Guide, 257-run Benchmarks
├── site/                        # Static docs portal & workflow studio
└── tests/                       # Isolated test suites (`unit/`, `integration/`, `e2e/`, `helpers/`, `fixtures/`)
```

### Runtime State (`$AGENV_HOME`)

All mutable runtime state lives under `$AGENV_HOME` (default `~/.agenv`, overridden to `tmp_path` in tests):

```text
$AGENV_HOME/
├── store/<repo-slug>/<40-char-sha>/   # Immutable pinned upstream checkouts
├── envs/<pkg-slug>/                   # Private .venv, bin/ shims, env-scoped [[mcp]] metadata
├── runs/<run_id>/                     # Ephemeral workspace/, harness-home/, state.json, freeze_manifest.json,
│                                      # audit.jsonl, report.json, diff.patch, BOOT-<role>.md
├── recipes/{installed,derivatives}/   # Installed community recipes and derived branches
└── profiles.json                      # Model routing profiles (env var names only, never raw keys)
```

---

## 2. Four-Part Design & Empirical Summary

Full tables, per-task 100-rep idle-CPU timings, methodology, and raw sanitized runs are in [docs/benchmarks/BENCHMARKS.md](benchmarks/BENCHMARKS.md) and [`benchmark_results_20261218.json`](benchmarks/benchmark_results_20261218.json) (`257` live runs + `3` native smokes on `deepseek-flash`, including a `93`-run fair 6-upstream 3-way matrix):

1. **Context Isolation & Honest Token Accounting** (`01_context_isolation.svg`): Offloading heavy exploration and test loops keeps main-session peak context flat at `13.8k` median (`13.0k–25.5k`) across 10 Python OSS repos (`1.8k–128.5k` tokens), cutting peak context `-77.3%` vs Direct (`60.8k` med, `184.6k` max on `tqdm`, broke `packaging` leaving `14` failed edits) and `-89.0%` vs the Official `nanolize` 51-tool plugin (`133.4k` med, `239.1k` max). Combined total tokens drop `-48.0%` vs Official `nanolize` (`1.43M` vs `2.75M`) and `-37.3%` vs Official `trailofbits/skills` (`197.5k` vs `314.9k`), while bare no-plugin Direct uses fewer combined tokens on simpler tasks (`0.56M` vs `1.24M` across 10 repos; `55.5k` vs `123.7k` on ResearchBoost; `100.0k` vs `298.3k` on Agentless) at the cost of mutating host repos before verification.
2. **Upstream Consistency Across All 6 Integrated Upstreams** (`02_upstream_3way.svg`, `93` fair 3-way runs = `31`/arm): `NVlabs/nanolize` (`-52.0%` `agenv` vs `-45.5%` Off vs `-45.7%` Dir [`7/8`]), `ResearchBoost-Agent` (`473.4x` med / `394.7x` geo `agenv` vs `372.2x` Off vs `532.0x` Dir under 100-rep idle-CPU timing with matched `formulation/` hiding), `codelion/openevolve` (`70.91` [`18.73x`] `agenv` vs `70.59` [`18.40x`] Off vs `36.11` [`2.00x`] Dir at 8 iters / `max_tokens=32768`; repo default raised `4096 -> 16384` via `AGENV_OPENEVOLVE_MAX_TOKENS`), `OpenAutoCoder/Agentless` (`5/6` with `1` TO, `0/6` host mut vs `6/6` Off/Dir with `6/6` host mut), `trailofbits/skills` (`0.92` completed / `0.57` all with `2` TO, `-37%` total tok, 4 harnesses vs `0.93` Off [`3` TO, Claude-only]), and `oraios/serena` (`3/4` with `118` LSP calls, `1` TO, `-46.2%` peak vs `4/4` Off with `20` `.serena/` debris & `21` main MCP). Across all 6 upstreams: **`0` Debris & Failed Edits** (vs `30` Off / `17` Dir), **`0` Main MCP/Plugin Bloat** (vs `83` Off), and **`0/31` Host Mutated Before Verify** (vs `27/31` Off & Dir).
3. **Composable `FLOW.md` Pipelines** (`03_flow_composition.svg`): Chaining focused subagents via git checkpoints on one shared worktree solves coupled objectives that single specialists fail (`0/6` -> `6/6` on 6 compact packages). On 4 realistic `~24k`-token, 20-file, 3-constraint services (`Security -> Speed -> Shrink`), 3-stage `FLOW.md` beats one-shot `Direct Combined` on speedup (`170.2x` vs `54.1x`, `3.15x` faster), compression (`-83.6%` vs `-82.7%`), peak context (`18.7k` vs `32.5k`), and hygiene (`0/4` vs `4/4` pre-verify host mutations / `67` host file edits), with a transparent cost in combined tokens (`402k` vs `200k`) and wall-clock time (`104.1s` vs `35.6s`).
4. **Isolation & Subagent Orchestration** (`04_isolation_and_orchestration.svg`): Decouples env storage, ephemeral workspaces, OS sandboxes, host SHA-256 verification, and fail-closed patch landing across Claude Code, Codex CLI, DeepSeek Harness, and Antigravity without modifying host dotfiles (`592` offline tests).

---

## 3. Isolation & Subagent Orchestration Pipeline

![Isolation and Subagent Orchestration](benchmarks/figures/04_isolation_and_orchestration.svg)

Every execution — whether triggered by a Main Agent via project-local skills or orchestrated by `agenv run` / `agenv flow run` — goes through the same five-stage control plane (`src/agenv/runner.py`):

| Stage | Command | What Happens Mechanically |
|---|---|---|
| **1. Env & Prepare** | `agenv install <pkg>` · `agenv prepare <ref> --target . [--freeze]` | Materializes pinned 40-char SHA checkout in `$AGENV_HOME/store/`, private `.venv` + shims in `$AGENV_HOME/envs/<pkg>/`, ephemeral `git-worktree` or `ro-snapshot` in `$AGENV_HOME/runs/<run_id>/workspace`, isolated `harness-home/`, slim `BOOT-<role>.md` (with per-role `max_turns`), and `0600`-backed run-scoped `[[mcp]]` configs. |
| **2. Freeze & Hide** | `agenv freeze <run_id> [--protect ...] [--hide ...]` | Hashes `hash_protected_globs` and `readonly_paths` with SHA-256 (`os.O_NOFOLLOW`) into `freeze_manifest.json` (rejecting escaping/absolute symlinks, ignoring `__pycache__`/`*.pyc`). Physically deletes `hidden_paths` from the ephemeral workspace and runs `seal_workspace_for_hidden_paths()` so `git show` cannot recover them. |
| **3. Subagent Exec** | Harness native subagent (`Agent`, `spawn_agent`, `subagent`, `invoke_subagent`) or `agenv exec` | Spawns `agenv-runner-ro` for `readonly = true` roles and `agenv-runner` for writable roles inside the harness's native OS sandbox (`Seatbelt`/`bwrap`/tool allowlists). Appends secret-redacted logs to `audit.jsonl`. |
| **4. Host Verify** | `agenv verify <run_id> --json` | Re-hashes every frozen file and relative symlink target on the host **before** running `fidelity.verify_command` in a minimal zero-API-key allowlisted environment. Any 1-byte change, deletion, injection, or symlink retarget raises `TamperDetectedError` (`FAIL_TAMPERED`, exit code `5`). Writes `report.json` and `diff.patch`. |
| **5. Apply & Cleanup** | `agenv apply <run_id> [--check\|--branch]` · `agenv finish <run_id> --cleanup` | Fail-closed landing: refuses to apply unless `report.json` inside `run_dir` has `status == "PASS"` and `tampered == []`, verifies target repo cleanliness, and runs `git apply --check --binary` first. `finish --cleanup` restores backed-up project MCP files verbatim and deletes the ephemeral worktree. |

---

## 4. Harness Compilation & Loopback Bridges

`src/agenv/bootloader.py` and `src/agenv/adapters/{claude,codex,dsh,agy}.py` compile one `agenv.toml` into project-local entrypoints for Claude Code (`Agent`), Codex CLI (`spawn_agent`), DeepSeek Harness (`subagent` Cordis presets), and Antigravity (`invoke_subagent`) without touching `~/.claude`, `~/.codex`, `~/.dsh`, or `~/.gemini`.

- **Read-only enforcement**: `claude` omits `Edit`/`Write`/`NotebookEdit` (and `Bash` unless declared); `codex` runs `--sandbox read-only` with `shell_tool = false`; `dsh` runs `--permission-mode read-only` with `preset-agenv-runner-ro`; `agy` runs `--mode plan` with write tools omitted.
- **Run-local config**: Each invocation points `HOME`, `CLAUDE_CONFIG_DIR`, `CODEX_HOME`, `DSH_HOME`, or `GEMINI_CLI_HOME` inside `runs/<run_id>/harness-home/`.
- **Loopback bridges (`src/agenv/bridges/`)**: `ResponsesToChatBridge` (`responses_proxy.py`) and `GeminiToChatBridge` (`gemini_proxy.py`) use Python stdlib only, bind strictly to loopback (`127.0.0.1`, `localhost`, `::1`), require a per-run random bearer token, and keep real API keys in bridge process memory. `agenv run --auto-bridge` starts and stops the bridge in a `try`/`finally` block when an OpenAI-compatible profile is active.

---

## 5. Isolation & Security Boundaries

Detailed threat model in [SECURITY.md](../SECURITY.md):

1. **Workspace isolation (`workspace.py`)**: `git-worktree` (detached ephemeral checkout), `ro-snapshot` (read-only export for audits), or `dedicated-dir` (non-git targets). Your working tree stays untouched until `agenv apply`.
2. **Physical `hidden_paths` strip + git-history seal**: Deleted from the worktree and sealed into a single-commit baseline without hidden files, blocking both filesystem reads and `git show HEAD:<hidden>`.
3. **Host SHA-256 verification (`fidelity.py`)**: Uses `os.O_NOFOLLOW`, validates symlink targets stay in-tree, ignores `__pycache__`/`*.pyc`, and fails closed with exit code `5` (`FAIL_TAMPERED`) on any modification.
4. **Zero global dotfile writes & `0600` backups**: `guard_not_home_target()` blocks initializing inside `$HOME`. Pre-existing project MCP files and `runner-env.json` use atomic `0600` (`O_NOFOLLOW`) writes and restore verbatim on cleanup.
5. **OS sandbox boundary**: Process confinement relies on each harness's native sandbox (macOS Seatbelt / Linux `bwrap` / permission modes). On macOS without Linux `bwrap`, Linux-only upstream namespace runners (such as `nanolize`'s unattended 4-role `bwrap` runner) require Linux or Docker. For untrusted adversarial code needing strict kernel syscall and network egress confinement, run `agenv` inside a container or VM.

---

## 6. Three-Pillar `FLOW.md` Engine

`src/agenv/flow/` composes specialists over one shared ephemeral worktree:

| Module | Responsibility |
|---|---|
| `flow/schema.py` | Pydantic v2 AST models for `FlowDocument`, `AgentStep`, `WorkflowStep`, `LoopStep`, `HookRule`, `GateStep`, and predicates (`pytest passes`, `diff_lines >= N`, `main_agent: ...`). |
| `flow/parser.py` | Parser and serializer for `.flow.md` (`[agent]`, `[workflow]`, `[tool]`). |
| `flow/compiler.py` | Compiles a `.flow.md` into project-local skills across harnesses (`agenv flow compile --harness all`). |
| `flow/runtime.py` | Executes `[agent]`, `[workflow]` (including nested `.flow.md`), `[tool] loop` (`max=1..50`), `[tool] hook` (`after_step`, `after_loop_iter`, `before_promote`, `on_diff_changed` using `git diff --numstat`), and zero-LLM `[tool] gate::freeze\|verify\|checkpoint\|rollback` on one shared worktree. `main_agent:` clauses run on the read-only `verifier` agent. |
| `flow/html_compiler.py` | Round-trip compiler between `.flow.md` and an offline Draw.io-style HTML canvas (`agenv flow render` / `decompile`). |

---

## 7. Engineering Standards

Enforced by CI in `.github/workflows/ci.yml`:

1. **Zero global dotfile writes**: Code and tests must never write to `~/.claude`, `~/.codex`, `~/.dsh`, `~/.gemini`, `~/.config`, `~/.bashrc`, or `~/.profile`. Tests isolate `AGENV_HOME` and harness config dirs under `tmp_path`.
2. **Secret redaction**: Never store raw API keys or bearer tokens in `profiles.json`, `state.json`, `audit.jsonl`, `report.json`, `BOOT*.md`, or fixtures. Pass persisted output through `agenv.redaction.redact_secrets()`.
3. **Declarative recipes**: Packages in `recipes/` and `tools/` use `agenv.toml` + `upstream.lock` (40-char SHA) + `install.sh` + `workflow.md` + `prompts/` with explicit `readonly` / `max_turns`. Do not add per-repo Python glue to `src/agenv/integrations/`.
4. **Core dependencies & typing**: Keep runtime deps to `pydantic>=2.10,<3.0` and `typer>=0.15,<1.0`. Python 3.11+ with `from __future__ import annotations`, `src/agenv/py.typed`, and Pydantic v2 `extra="forbid"`.
5. **Checks & wheel bundling**: `uv run ruff check .` (0 errors, `line-length = 100`), `uv run pytest -m "not live_llm and not docker_cleanroom" -q` (100% green, 0 API cost), and wheel smoke-testing outside the repo (`recipes/` -> `agenv/_bundled_recipes`, `tools/` -> `agenv/_bundled_tools`).

---

## Related Docs

- [CONTRIBUTING.md](../CONTRIBUTING.md) · [SECURITY.md](../SECURITY.md)
- [docs/ADAPTER_GUIDE.md](ADAPTER_GUIDE.md) · [docs/DEVELOPMENT.md](DEVELOPMENT.md)
- [docs/ROADMAP.md](ROADMAP.md) · [docs/benchmarks/BENCHMARKS.md](benchmarks/BENCHMARKS.md)
