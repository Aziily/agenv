# Roadmap

`agenv` is an environment manager and subagent runtime for specialist coding workflows (speedup, code shrinking, evolutionary search, security audit). We do not plan to wrap generic coding agents; the focus is on harness adapters, env-scoped MCP tooling, and runtime stability for `v0.2.x`.

Open a [Feature Request](../.github/ISSUE_TEMPLATE/feature_request.yml) (`feat`) or [Agent Export](../.github/ISSUE_TEMPLATE/agent_export.yml) (`export`) issue if you want to pick up an item, and read [CONTRIBUTING.md](../CONTRIBUTING.md) before opening a PR.

---

## Shipped (`v0.1.0`)

- [x] **Declarative Recipe Schema (`v1.0` / `v1.1`)**: `agenv.toml` with 40-char Git SHA pinning (`upstream.lock`), 4-level coordinates (`<kind>::<source>::<agent>::<branch>`), `lineage.tier`, and per-role `readonly` / `max_turns` budgets.
- [x] **4 Native Harness Adapters**: Claude Code (`claude`), Codex CLI (`codex`), DeepSeek Harness (`dsh`), and Antigravity (`agy`), plus loopback protocol bridges (`responses`, `gemini`) and zero writes to global dotfiles.
- [x] **11 Built-in Recipes + `serena` Env Tool Pack**: `brainstorm`, `coder`, `debugger`, `verifier`, `deep-code-review`, `agentless`, `researchboost`, `researchboost--asm-opt`, `nanolize`, `openevolve`, `trailofbits-skills`, and `tools/serena`.
- [x] **Isolation & Verification Plane**: Ephemeral `git-worktree` / `ro-snapshot`, physical `hidden_paths` stripping with git-history sealing, host-side SHA-256 `freeze`/`verify` (`FAIL_TAMPERED`), fail-closed `agenv apply`, and secret redaction.
- [x] **`FLOW.md` Composition & Offline Canvas**: `[agent]`, `[workflow]`, and `[tool]` (`loop`, `hook`, `gate::*`) on one shared worktree, with round-trip Draw.io HTML rendering (`agenv flow render` / `decompile`).
- [x] **Project Lockfiles & Benchmarks**: `agenv install`, `agenv project init`, `agenv sync --frozen` (`agenv.project.toml` + `agenv.lock.json`), non-secret `agenv profile`, and 257 live benchmark runs (including 93 fair 6-upstream 3-way runs) + 3 native smokes ([`benchmark_results_20261218.json`](benchmarks/benchmark_results_20261218.json)).

---

## Planned (`v0.2.x`)

### 1. New Harness Adapters (`src/agenv/adapters/`)

Following [docs/ADAPTER_GUIDE.md](ADAPTER_GUIDE.md) with project-local bootloaders and zero global dotfile edits:

- [ ] **Cursor (`cursor`)**: Project-local `.cursor/rules/` and subagent/MCP wiring with verbatim `0600` config backup and restore on cleanup.
- [ ] **OpenCode (`opencode`)**: Native read-only/writable role compilation and run-scoped config isolation.

### 2. Registry & PyPI `0.2.x`

- [ ] **Env-Scoped MCP Registry (`tools/`)**: Expand `tools/` beyond `serena` with isolated, SHA-pinned MCP tool packs (AST search, DB/container inspection, doc indexing) mounted strictly per run and restored on `agenv finish`, plus `agenv tools list/inspect` capability metadata.
- [ ] **Parallel `FLOW.md` Branches**: Run independent read-only stages concurrently (e.g., security audit + performance profiling on a shared `ro-snapshot`) with deterministic merge checkpoints.
- [ ] **Signed OIDC PyPI Releases (`0.2.x`)**: Stable `pip install agenv` / `uv tool install agenv` wheels and sdists published via GitHub Actions OIDC with `SHA256SUMS.txt`.
- [ ] **Per-Stage Telemetry (`agenv inspect-run --metrics`)**: Standardized wall-clock, peak context, combined token, and turn-budget summaries across harnesses.
- [ ] **Opt-In Container Profile (`--isolation container`)**: Optional container wrapper around `agenv run` for untrusted repos that require strict syscall and network egress confinement.

---

## Non-Goals

To keep the core small (`pydantic` + `typer`, no daemon):

- **Wrapping generic coding agents**: `agenv` targets specialist capability workflows (such as speedup, shrinking, evolutionary search, and auditing), not wrapping general-purpose coding agents. No new agent exports are planned right now.
- **Building another LLM loop**: Reasoning loops and tool execution stay inside your existing harness.
- **Global state or background daemons**: `agenv` does not run a daemon and never edits `~/.claude`, `~/.codex`, `~/.dsh`, `~/.gemini`, or `~/.config`.
- **Per-repo Python glue**: Community recipes under `recipes/` must stay declarative (`agenv.toml` + `upstream.lock` + `install.sh` + `prompts/`), not custom Python modules in `src/agenv/integrations/`.
