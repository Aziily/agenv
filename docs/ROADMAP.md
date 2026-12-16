# `agenv` Community Roadmap

This roadmap tracks planned milestones for `agenv` across **curated agent integrations**, **new coding harness adapters**, **MCP & package ecosystem tooling**, and **0.2.x runtime releases**.

> **How to influence or claim an item:** Open or comment on a [Feature Request](../.github/ISSUE_TEMPLATE/feature_request.yml) (`feat`) or [Agent Export](../.github/ISSUE_TEMPLATE/agent_export.yml) (`export`) issue, and check [CONTRIBUTING.md](../CONTRIBUTING.md) before opening a PR.

---

## Shipped in `v0.1.0` (Current Stable Baseline)

- [x] **Declarative Schema v1.0 / v1.1 (`agenv.toml`)**: 40-char Git SHA pinning, 4-level canonical coordinates (`<kind>::<source>::<agent>::<branch>`), `lineage.tier` (`verified_live` / `install_tested` / `experimental`), and per-role `readonly` + `max_turns` budgets.
- [x] **4 Live-Verified Native Harness Adapters**: Claude Code (`claude`), OpenAI Codex CLI (`codex`), DeepSeek Harness (`dsh`), and Antigravity CLI (`agy`) with zero host dotfile writes and built-in loopback protocol bridges (`responses`, `gemini`).
- [x] **11 Curated `verified_live` Recipes + `serena` Env Tool Pack**: `brainstorm`, `coder`, `debugger`, `verifier`, `deep-code-review`, `agentless`, `researchboost`, `researchboost--asm-opt`, `nanolize`, `openevolve`, `trailofbits-skills`, and `tools/serena`.
- [x] **Lightweight Native Isolation & Host SHA-256 Gate**: Ephemeral `git-worktree` / `ro-snapshot`, physical `hidden_paths` stripping + git-history sealing, host SHA-256 `freeze`/`verify` (`FAIL_TAMPERED`), fail-closed `agenv apply`, and automatic secret redaction.
- [x] **3-Pillar `FLOW.md` Engine & Offline Draw.io Studio**: `[agent]`, `[workflow]`, and `[tool]` (`loop`, `hook`, `gate::*`) on one shared worktree with lossless HTML canvas round-trip compilation.
- [x] **Conda-Style Team Reproducibility**: `agenv install`, `agenv project init`, `agenv sync --frozen` (`agenv.project.toml` + `agenv.lock.json`), non-secret `agenv profile`, and **159-run + 3-native-smoke** statistical benchmark verification ([`benchmark_results_20261216.json`](benchmarks/benchmark_results_20261216.json)).

---

## `v0.2.x` — Ecosystem Expansion & Next-Wave Integrations

### 1. Community Agent Exports (`recipes/` — `export(<agent>):` Track)

Declarative, SHA-pinned recipes under `recipes/<name>/` (zero per-repo Python glue in `src/agenv/integrations/`):

- [ ] **SWE-agent (`SWE-agent/SWE-agent`)**: Multi-stage issue localization and patch generation inside an ephemeral `git-worktree` with host-frozen test suites (`tests/**`) and cross-harness subagent dispatch.
- [ ] **Aider (`Aider-AI/aider`)**: Repo-map + surgical diff editing packaged as an isolated Conda-style env (`agenv install aider`) with zero global git/dotfile edits and SHA-256 test verification.
- [ ] **OpenHands (`All-Hands-AI/OpenHands`)**: Isolated multi-role research/coding delegation bridged cleanly into `agenv`'s ephemeral worktree and `agenv verify` / `agenv apply` landing gate.
- [ ] **Cline / Roo Code Workflow Packs**: Declarative multi-phase planning + review playbooks compiled across all supported harnesses.
- [ ] **More Domain Derivative Branches (`agenv derive`)**: Community-maintained derivatives for CUDA/Triton kernel optimization, Rust unsafe auditing, and frontend accessibility verification.

### 2. New Coding Harness Adapters (`src/agenv/adapters/` — `feat(adapters):` Track)

Following [`docs/ADAPTER_GUIDE.md`](ADAPTER_GUIDE.md) with zero global dotfile pollution:

- [ ] **Cursor Adapter (`cursor`)**: Project-local `.cursor/rules/` and subagent/MCP integration with verbatim config backup & restore.
- [ ] **Windsurf Adapter (`windsurf`)**: Project-local `.windsurf/` workflow rules and scoped MCP mounting.
- [ ] **OpenCode & Gemini CLI Adapters (`opencode`, `gemini-cli`)**: Native read-only/writable role compilation and isolated `HOME`/config scoping.

### 3. MCP Registry & Tool Pack Ecosystem (`tools/` — `feat(mcp):` Track)

- [ ] **Curated MCP Tool Pack Registry**: Expand `tools/` beyond `serena` (LSP semantic editing) with isolated, SHA-pinned tool packs for AST code search, container/DB inspection, and documentation indexing — always mounted strictly per run and cleaned up on `agenv finish`.
- [ ] **Declarative MCP Capability Discovery (`agenv tools list/inspect`)**: Surface tool schemas, required binaries, platform tags (`linux`, `darwin`), and run-scoped resource budgets before installation.
- [ ] **Remote Community Registry Index**: Opt-in read-only JSON index for discovering verified community `recipes/` and `tools/` packs via `agenv search` and `agenv install github:<owner>/<repo>` with SHA-256 manifest verification.

### 4. PyPI `0.2.x` Runtime & Flow Enhancements

- [ ] **PyPI `0.2.0` Release & Automated OIDC Publishing**: Stable `pip install agenv` / `uv tool install agenv` wheel & sdist releases with signed `SHA256SUMS.txt` provenance.
- [ ] **Parallel Fan-Out Branches in `FLOW.md`**: Declarative parallel read-only stages (e.g., concurrent security audit + performance profiling on shared `ro-snapshot`) with deterministic merge checkpoints.
- [ ] **Run Telemetry & Cost Ledger (`agenv inspect-run --metrics`)**: Standardized per-stage wall-clock, token, and turn-budget reporting across all harnesses for reproducible benchmarking.
- [ ] **Container / MicroVM Isolation Profile (`--isolation container`)**: Optional opt-in container wrapper around `agenv run` for teams executing untrusted third-party repositories that require strict kernel syscall and network egress confinement.

---

## Non-Goals (Keeping `agenv` Lean)

To protect our minimal core (`pydantic` + `typer`, zero daemon), `agenv` intentionally avoids:

- Building another monolithic LLM agent framework or replacing your coding harness's native reasoning loop.
- Running a background daemon or mutating global user dotfiles (`~/.claude`, `~/.codex`, `~/.dsh`, `~/.gemini`, `~/.config`).
- Accepting per-repository Python integration glue inside `src/agenv/integrations/` when declarative `agenv.toml` suffices.

---

## Contributing to the Roadmap

- Want to add a new agent like **SWE-agent**, **Aider**, or **OpenHands**? Start with `agenv recipe new <name> --kind <domain> --from-repo github:<owner>/<repo> --install --json` and open an [`[Export]`](../.github/ISSUE_TEMPLATE/agent_export.yml) issue.
- Want to build the **Cursor** or **Windsurf** harness adapter? Read [`docs/ADAPTER_GUIDE.md`](ADAPTER_GUIDE.md) and [`docs/ARCHITECTURE.md`](ARCHITECTURE.md), then open a [`[Feat]`](../.github/ISSUE_TEMPLATE/feature_request.yml) issue.
