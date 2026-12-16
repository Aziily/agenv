# agenv

**Conda for AI coding agents — isolate, compose, and verify specialist open-source agents as native subagents across Claude Code, Codex CLI, DeepSeek Harness, and Antigravity without context bloat, dirty repos, or global dotfile pollution.**

[English](README.md) | [简体中文](README_CN.md)

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](pyproject.toml)
[![Platforms: Linux | macOS](https://img.shields.io/badge/platforms-Linux%20%7C%20macOS-brightgreen.svg)](SECURITY.md)
[![Interactive Docs](https://img.shields.io/badge/docs-Interactive%20Site-6366f1.svg)](https://aziily.github.io/agenv/)
[![Benchmarks: 159 Live Runs](https://img.shields.io/badge/benchmarks-159%20Live%20Runs-059669.svg)](docs/benchmarks/BENCHMARKS.md)
[![Roadmap](https://img.shields.io/badge/roadmap-v0.2.x-10b981.svg)](docs/ROADMAP.md)

---

## Hero Visual & 38s Launch Demo

<p align="center">
  <img src="docs/assets/agenv-hero-flow.svg" alt="agenv architecture flow: 4 harnesses into isolated agent environments, ephemeral worktree, Seatbelt/bwrap and SHA-256 gate, upstream ecosystem, and clean diff back" width="100%" />
</p>

<p align="center">
  <a href="https://aziily.github.io/agenv/#launch-demo">
    <img src="site/assets/agenv-launch-poster.png" alt="Watch the 38-second agenv 1080p launch walkthrough on Interactive Docs" width="88%" />
  </a>
</p>

<p align="center">
  <a href="https://aziily.github.io/agenv/#launch-demo"><strong>▶ Watch 38s Launch Walkthrough (1080p)</strong></a>
  &nbsp;·&nbsp;
  <a href="https://aziily.github.io/agenv/"><strong>Interactive Docs &amp; Workflow Studio</strong></a>
  &nbsp;·&nbsp;
  <a href="docs/benchmarks/BENCHMARKS.md"><strong>159-Run Benchmarks</strong></a>
  &nbsp;·&nbsp;
  <a href="docs/ARCHITECTURE.md"><strong>Architecture Guide</strong></a>
</p>

> Preview the full interactive site and local 1080p demo video (`site/assets/agenv-launch-demo.mp4`) offline with `python3 -m http.server 8000 --directory site`.

---

## News & Milestones

- **[2026-12-16]** Expanded statistical benchmarks to **159 live runs + 3 upstream native macOS smokes** ([`benchmark_results_20261216.json`](docs/benchmarks/benchmark_results_20261216.json)): **10/10 OSS repos PASS** (8/8 pure-Python NVlabs Table 1, peak context **`-77.3%` med / up to `-91.6%`** on `tqdm`), **3-stage `FLOW.md` beats Direct `3.15×` (`170.2×` vs `54.1×`)** on 24k-token 3-constraint services, **ResearchBoost wins `6/6` (`328.5×` vs `193.3×`)**, and **live native `OpenEvolve` (`8.05 → 100.0`)** — plus published [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md), [`docs/ROADMAP.md`](docs/ROADMAP.md), and the 38s launch demo.
- **[2026-12-15]** Shipped 4 runtime overhead optimizations (`agenv prepare --freeze`, slim `1,500`-char `BOOT.md`, structured RO→RW handoff, recipe-declared per-role `max_turns`) cutting Suite 1 latency **`-44.3%`** (`156.2s → 87.0s`) and large-repo combined tokens up to **`-82.6%`**, plus `bug`/`fix`/`feat`/`export` governance.
- **[2026-12-14]** Shipped **3-Pillar `FLOW.md` composition** (`[agent]` · `[workflow]` · `[tool]` with `loop`, `hook`, `gate::*`) and lossless round-trip offline Draw.io HTML Studio (`agenv flow render` ↔ `decompile`).
- **[2026-12-10]** Released **`agenv v0.1.0`** with Conda-style isolated environments (`agenv install`), 4 live-verified native harness adapters (`claude`, `codex`, `dsh`, `agy`), 11 curated `verified_live` recipes + `serena` LSP Env Tool Pack, and `agenv.project.toml` + `agenv.lock.json` team lockfiles.

**Upcoming Integrations & Roadmap** *(see full checklist in [docs/ROADMAP.md](docs/ROADMAP.md))*:
- [x] `OpenAutoCoder/Agentless`, `DAGroup-PKU/ResearchBoost-Agent`, `NVlabs/nanolize`, `codelion/openevolve`, `trailofbits/skills`, and `oraios/serena` (all `verified_live`, pinned to 40-char Git SHAs)
- [ ] **New Agent Exports**: `SWE-agent`, `Aider`, `OpenHands` declarative recipes (`recipes/<name>/`)
- [ ] **New Harness Adapters**: `Cursor`, `Windsurf`, `OpenCode`, and `Gemini CLI`
- [ ] **MCP Registry & PyPI `0.2.x`**: Curated env-scoped MCP tool registry, parallel `FLOW.md` branches, and signed OIDC PyPI releases

---

## Overview & 4 Core Arguments

### Why Isolated Native Subagents?

Pointing a main coding agent directly at heavyweight open-source agent repos (`NVlabs/nanolize`, `OpenAutoCoder/Agentless`, `ResearchBoost-Agent`, `OpenEvolve`, `trailofbits/skills`) breaks down in three predictable ways:

1. **Main-session context explodes**: Full-repo exploration and test loops balloon main context up to **`184.6k` tokens** (`tqdm/tqdm`) and **`121.9k` tokens** (`pypa/packaging`) until the agent loses focus and breaks tests.
2. **Working trees and global dotfiles get polluted**: Failed experiments mutate dozens of files in-place (**`251` dirty files** across our Direct benchmark arms; `105` across 10 OSS repos alone), while global plugins permanently inject `50+` MCP tool schemas into `~/.claude` or `~/.codex`.
3. **High-leverage OSS agents stay trapped in single-harness silos**: Most ship as standalone scripts or single-tool plugins with no cross-harness compilation, no cryptographic test lock, and no way to chain specialists together.

`agenv` solves this with a minimal Python core (`pydantic` + `typer`, zero daemon, zero custom LLM loop) that compiles one declarative `agenv.toml` into **Conda-style isolated environments** (`$AGENV_HOME/envs/`), **native subagents across all 4 harnesses** (`agenv-runner-ro` / `agenv-runner`), **ephemeral worktrees with physical `hidden_paths` stripping**, and a **host-side SHA-256 verification gate**.

> **Relation to official single-tool plugins:** Official plugins (such as `NVlabs/nanolize`'s Claude/Codex plugin) work well when you only need one tool on its native harness. `agenv` complements them when you want zero-dotfile isolation, cross-harness portability, deterministic SHA-256 verification, team lockfiles (`agenv.project.toml` + `agenv.lock.json`), or chained multi-agent `FLOW.md` pipelines.

### Curated Package Catalog (`11/11 verified_live` Recipes + `1` Env Tool Pack)

Every upstream repository is pinned to an immutable 40-character Git SHA and compiled natively across `claude`, `codex`, `dsh`, and `agy`:

| Domain | # | Canonical 4-Level Coordinate | Upstream Source & Materialized Assets | What `agenv` Adds Beyond Upstream |
|---|---|---|---|---|
| **`plan`** | 1 | `plan::local::brainstorm::main` | Local atomic `[agent]` (`brainstorm`, RO) | Read-only architectural planning in isolated worktree across all 4 harnesses. |
| **`build`** | 2 | `build::local::coder::main` | Local atomic `[agent]` (`coder`, RW) | Minimal verified implementation with `tests/**` SHA-256 frozen & verified. |
| | 3 | `build::local::debugger::main` | Local atomic `[agent]` (`debugger`, RW) | Root-cause surgical bug repair with frozen tests & deterministic verify. |
| | 4 | `build::openautocoder::agentless::main` | `OpenAutoCoder/Agentless` (`5ce5888b...`, 4 modules) | 3-phase firewall (`localizer[RO] -> repairer[RW] -> validator[RO]`, recipe `max_turns` 16/25/16) across 4 harnesses (**10/10** real OSS bugs, `0` source edits). |
| **`optimize`** | 5 | `optimize::dagroup-pku::researchboost::main` | `DAGroup-PKU/ResearchBoost-Agent` (`f55512ba...`, 6 `SKILL.md` cards + `numerics/` + 4-Gate judge) | Physical `formulation/`/`prep/` stripping + git-history seal, dual SHA-256 `verify_rba_accept_gate`, 4-harness subagents (**wins `6/6` tasks**, **`328.5×`** vs `193.3×` med, `+69.9%`). |
| | 6 | `optimize::local::researchboost::asm-opt` | Derived branch (`lineage.parent = researchboost`, `envs/researchboost--asm-opt`) | Specializes optimization for x86-64 AVX2+FMA (`34.9×`) & Apple Silicon NEON `fmla` (`12.6×`) while inheriting Frozen Judge & lineage drift checks. |
| | 7 | `optimize::nvlabs::nanolize::main` | `NVlabs/nanolize` (`7924214e...`, CLI shim + 51-tool MCP + `0600` credential shim) | Zero-global `XDG_CACHE_HOME`/`CODEX_HOME`, `0600` secret isolation, 4-harness compilation (**10/10** real OSS repos `-52.0%` med, `51`-tool MCP scoped, **`0` dirty**). |
| | 8 | `optimize::codelion::openevolve::main` | `codelion/openevolve` (`a183518d...`, `openevolve-run` shim + native engine + 3 prompts) | Fail-closed SHA-256 lock on `evaluator.py`/`bench/**`, isolated worktree around `--engine native` MAP-Elites (**live `O(n)→O(1)` score `8.05 → 100.0`**, `verify=PASS`, `0` dirty). |
| **`verify`** | 9 | `verify::local::verifier::main` | Local atomic `[agent]` (`verifier`, RO) | Independent read-only diff/test certification & built-in `FLOW.md` NL judge. |
| | 10 | `verify::local::deep-code-review::main` | Local 3-role `[workflow]` (`triage`, `reviewer`, `fixer`) | `triage(RO) -> reviewer(RO) -> fixer -> reviewer(RO)` with frozen tests (**4/4** harnesses live-verified). |
| | 11 | `verify::trailofbits::trailofbits-skills::main` | `trailofbits/skills` (`c8b88217...`, 9 security `SKILL.md` cards) | Upstream is Claude-plugin-only; `agenv` compiles all 9 cards to **all 4 harnesses** on `ro-snapshot` with RO `auditor -> triage` split (**`F1 = 1.00`** on Claude, Codex & DSH). |

Reusable env-scoped MCP capability server under [`tools/`](tools/README.md):
- **`serena`** (`tools/serena`, `oraios/serena` @ `09b14b9b...`): LSP semantic navigation & surgical symbol-editing MCP server (`21` tools probed cleanly on macOS & Linux) with isolated `SERENA_HOME` and 4-harness verbatim MCP config restore.

---

### The 4 Empirically Verified Core Arguments (159 Live Runs + 3 Native Smokes)

Across **159 live isolated runs** (`99` `agenv`, `60` Direct) + **3 upstream native macOS smokes** (`0` `agenv` vs `251` Direct pre-apply dirty files; `0` host dotfile writes), we benchmark **Direct Reference** vs **`agenv` Native Subagent** (full tables & sanitized raw JSON in [docs/benchmarks/BENCHMARKS.md](docs/benchmarks/BENCHMARKS.md) and [`benchmark_results_20261216.json`](docs/benchmarks/benchmark_results_20261216.json)):

#### Argument 1 · `O(1)` Context Isolation Across 10 Real OSS Repos (`1.8k → 128.5k` Tokens)

![Argument 1: O(1) Context Isolation Across 10 Real OSS Repos](docs/benchmarks/figures/01_context_scaling.svg)

- **Flat `13.8k` median main context across a `70.7×` repo-size gradient (`8/8` pure-Python NVlabs Table 1 repos)**: Direct spikes to **`184.6k`** (`tqdm`) and **`121.9k`** (`packaging`, **breaking tests**) while mutating **`105` files** (`9/10` pass); `agenv` stays flat at **`13.0k–25.5k`** (**`-77.3%` median, up to `-91.6%` on `tqdm`**), passes **`10/10` (`100%`)**, achieves **`-52.0%` median compression** (vs Direct `-45.7%` passing; wins **`8/10`**), and leaves **`0` dirty files**.

#### Argument 2 · Composable `FLOW.md` (`1 + 1 > 2` & `3.15×` Faster at Multi-Module Scale)

![Argument 2: Composable FLOW.md at Multi-Module Scale](docs/benchmarks/figures/02_flow_composition.svg)

- **Single specialists fail coupled goals (`0/6`), while 3-stage `FLOW.md` outperforms Direct on realistic `~24k`-token services**:
  - *6 compact `~5k`-token packages (`24` runs)*: `Speed Only` (`0/6`) and `Shrink Only` (`0/6`) fail coupled goals, whereas `agenv` 2-stage `FLOW.md` hits **`6/6` (`112.7×` + `-58.6%`, `0` vs `42` dirty)** *(at `~5k` tokens, Direct still fits in 1 window at `153.0×` / `-65.7%` with `42` dirty files)*.
  - *4 realistic `~24k`-token, 20-file, 3-constraint services (`Security → Speed → Shrink`, `8` runs)*: **`agenv` 3-stage `FLOW.md` beats `Direct Combined`** on median speedup (**`170.2×` vs `54.1×`, `3.15×` faster, wins `3/4`, up to `7.2×` on `geo_hotspot_svc`**), compression (**`-83.6%` vs `-82.7%`**), main peak context (**`18.7k` vs `32.5k`, `-42.3%`**), and hygiene (**`0` vs `67` dirty**; wall-clock trade-off `104.1s` vs `35.6s`).

#### Argument 3 · Upstream Ecosystem Fidelity (Conda for Agents)

![Argument 3: Upstream Ecosystem Fidelity](docs/benchmarks/figures/03_upstream_alignment.svg)

- **Unmodified upstream protocols run natively with zero pollution**:
  - **`ResearchBoost-Agent` (`6` distinct tasks, `24` runs, real `verify_rba_accept_gate`, stripped `formulation/`)**: **`agenv` wins `6/6` tasks**, median **`328.5×` vs `193.3×` (`+69.9%`)**, peak context `-27.3%`, **`0` vs `20` dirty**.
  - **Upstream Native Engines**: `NVlabs/nanolize` (`-52.0%` med vs `-46.5%` paper 8-repo mean, `51` MCP tools; 4-role `bwrap` Linux/Docker-only), `codelion/openevolve` (live 2-iter MAP-Elites **`O(n)→O(1)` score `8.05 → 100.0`**, `verify=PASS`, `0` dirty), and `oraios/serena` (`21` LSP MCP tools, `0` global dotfile writes).

#### Argument 4 · 4 Native Harnesses, OS Security Gates & `-44.3%` Latency Optimization

![Argument 4: Harness Portability and OS Security Gates](docs/benchmarks/figures/04_harness_portability.svg)

- **`4/4` native harnesses live-verified `PASS` & `0` dirty**: `Claude Code` (`Agent`), `Codex CLI` (`spawn_agent`), `DeepSeek Harness` (`subagent`), and `Antigravity` (`invoke_subagent`) — unlocking Claude-only `trailofbits/skills` to **`F1 = 1.00`** across Claude, Codex, and DSH — backed by **macOS Seatbelt `6/6` denies**, **Docker Cleanroom `0` leaks**, **SHA-256 Gate `5/5` attacks blocked**, and **`-44.3%` latency reduction** (`156.2s → 87.0s` on `Agentless` `10/10`).

> **Upstream Alignment Note:** `agenv` validates **zero-side-effect parity** rather than a new leaderboard SOTA. See the full per-paper alignment table in [docs/benchmarks/BENCHMARKS.md](docs/benchmarks/BENCHMARKS.md#05--alignment-against-official-upstream-published-results).

---

## Architecture & Composable `FLOW.md` Pipeline

> Deep dive: read the complete engineering architecture, security boundaries, and code standards in **[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)**.

```mermaid
flowchart TB
    User["User / Main Agent<br/>(Claude Code · Codex CLI · DeepSeek Harness · Antigravity)"]

    subgraph L2["Layer 2 — 3-Pillar FLOW.md Algebra & Offline Visual Studio"]
        FlowMD["FLOW.md<br/>([agent] · [workflow] · [tool]: loop / hook / gate)"]
        Studio["Offline Draw.io HTML Canvas<br/>(agenv flow render ↔ decompile)"]
        TrackA["Track A: Main-Agent Compiler<br/>(agenv flow compile --harness all)"]
        TrackB["Track B: Shared-Worktree Runner<br/>(agenv flow run)"]
        FlowMD <--> Studio
        FlowMD --> TrackA
        FlowMD --> TrackB
    end

    subgraph L1["Layer 1 — Curated 4-Domain Catalog & 4-Harness Orchestrator"]
        Catalog["11 Curated Recipes + 1 Env Tool Pack (serena)<br/>plan · build · optimize · verify"]
        Author["Self-Authoring & Lineage<br/>recipe new/validate/add · derive · rebase"]
        Orch["agenv run Orchestrator<br/>Playbook DAG · --engine native · --auto-bridge"]
        Catalog --> Orch
        Author --> Catalog
    end

    subgraph L0["Layer 0 — Lightweight Native Isolation & Host SHA-256 Gate"]
        Env["Isolated Envs & Shims<br/>($AGENV_HOME/envs & /store)"]
        WT["Ephemeral Git Worktree<br/>(Physical hidden_paths Strip + Git-History Seal)"]
        NSB["Native Harness Subagent & Sandbox<br/>(run-local HOME · RO/RW Roles · Scoped MCP)"]
        Gate["Deterministic Host SHA-256 Gate<br/>prepare → freeze → exec → verify → apply"]
        Env --> WT --> NSB --> Gate
    end

    User --> TrackA
    User --> TrackB
    User --> Orch
    TrackA -.->|"Zero-pollution subagent calls"| Orch
    TrackB --> Orch
    Orch --> L0
    Gate -->|"Verified diff.patch + PASS/FAIL"| User
```

### 5-Stage Run Lifecycle

1. **Prepare (`agenv prepare [--freeze]`)**: Creates an ephemeral `git-worktree` / `ro-snapshot`, isolated `harness-home`, slim `BOOT-<role>.md` (with recipe `max_turns`), and `0600`-backed scoped `[[mcp]]` configs.
2. **Freeze & Hide (`agenv freeze`)**: SHA-256 hashes `hash_protected_globs` & `readonly_paths`, physically strips `hidden_paths`, and seals git history (`seal_workspace_for_hidden_paths`) so neither filesystem reads nor `git show` can leak hidden files.
3. **Native Subagent Exec (`agenv-runner-ro` / `agenv-runner`)**: Dispatches read-only or writable native subagents inside the harness's own sandbox while keeping main-session context flat at O(1).
4. **Host SHA-256 Verify (`agenv verify`)**: Re-verifies every frozen file/symlink on the host (`FAIL_TAMPERED` exit code `5` on any 1-byte change) before running `verify_command` in a zero-API-key allowlisted environment.
5. **Fail-Closed Apply & Cleanup (`agenv apply` + `agenv finish --cleanup`)**: Lands verified `PASS` patches via `git apply --check --binary` onto your repo or a new branch, restores project MCP configs verbatim, and cleans up ephemeral worktrees.

### Unified 3-Pillar `FLOW.md` Algebra

| Pillar | Canonical Syntax | Compact / Sub-Kinds | Role in Pipeline |
|---|---|---|---|
| **`[agent]`** | `[agent] plan::local::brainstorm::main` | `[agent] plan::brainstorm` · `@role` | Single isolated role/subagent carrying its own `.venv`, shims, and private `[[mcp]]` servers. |
| **`[workflow]`** | `[workflow] optimize::dagroup-pku::researchboost::main` | `[workflow] optimize::researchboost` · `[workflow] ./sub.flow.md` | Multi-stage recipe or recursive nested `.flow.md` sharing one isolated worktree. |
| **`[tool]`** | `[tool] loop` / `[tool] while` | `` `[tool] loop` (max=5, until: `pytest passes AND main_agent: ...`): `` | Bounded iteration (`1..50`) with deterministic + read-only LLM `main_agent:` exit predicates. |
| | `[tool] hook` | `` - **id** `[tool] hook` (on: `after_loop_iter`, when: `diff_lines >= 120`): run ... `` | Event-triggered (`after_step`, `after_loop_iter`, `before_promote`, `on_diff_changed`) isolated chain driven by real `git diff --numstat`. |
| | `[tool] gate::<op>` | `gate::freeze(tests/**)` · `gate::verify` · `gate::checkpoint` · `gate::rollback` | **Zero-LLM deterministic host guardrails**: SHA-256 lock, tamper + test gate (`FAIL_TAMPERED`), checkpoint & rollback. |

### 4-Harness Native Subagent Compilation (4/4 Live-Verified)

| Harness | ID | Native Subagent & Sandbox Mechanism | Project-Local Entrypoints | Live Multi-Stage Proof (`agenv run agentless`) | Host Dotfiles Touched |
|---|---|---|---|---|---|
| **Antigravity CLI** | `agy` | `invoke_subagent` + `--mode plan` (RO) + auto `GeminiToChatBridge` | `.agents/skills/agenv/SKILL.md`, `.agents/agents/agenv-runner*/agent.md` | **PASS** (`83.90s`, `tampered=[]`) | **None** (`~/.gemini` untouched) |
| **DeepSeek Harness** | `dsh` | Cordis presets + native `--permission-mode read-only\|workspace-write` | `.dsh/skills/agenv/SKILL.md`, `.dsh/agenv-runner.yml`, `AGENTS.md` | **PASS** (`146.78s`, `tampered=[]`) | **None** (`~/.dsh` untouched) |
| **Claude Code** | `claude` | Native Agent Tool (`agenv-runner` / `agenv-runner-ro`) + isolated `HOME` | `.claude/skills/agenv/SKILL.md`, `.claude/agents/agenv-runner*.md` | **PASS** (`159.16s`, `tampered=[]`) | **None** (`~/.claude` untouched) |
| **OpenAI Codex CLI** | `codex` | `spawn_agent` + native `--sandbox read-only\|workspace-write` + auto `ResponsesToChatBridge` | `.codex/skills/agenv/SKILL.md`, `.codex/agents/agenv-runner*.toml` | **PASS** (`286.38s`, `tampered=[]`) | **None** (`~/.codex` untouched) |

---

## Installation & Quickstart — Start in 1 Prompt

### Install & Verify Readiness

```bash
# Install via pip or uv (zero global dotfile edits)
pip install agenv                                  # or: uv tool install agenv
# From source:
# uv tool install git+https://github.com/Aziily/agenv.git

# Verify host readiness & install an isolated Conda-style agent or MCP tool pack
agenv doctor --json
agenv install nanolize --dry-run
agenv install serena --dry-run
```

### Run & Land Verified Patches in 3 Commands

```bash
# 1. Initialize project-local bootloaders for all 4 harnesses (zero ~/.claude, ~/.codex, ~/.dsh, ~/.gemini writes)
agenv quickstart --target . --harness claude,agy,codex,dsh --json

# 2. Run a multi-stage workflow or composable FLOW.md pipeline in an isolated worktree
agenv run deep-code-review --target . --task "Audit auth module"
agenv flow run flows/dev-ship-loop.flow.md --target . --task "Implement & verify feature"

# 3. Preview and land the verified patch onto your repo (or a fresh branch)
agenv apply <run_id> --check
agenv apply <run_id> --branch feat/verified-change
```

### Start in 1 Prompt (Paste Into Claude Code, Codex, Antigravity, or DeepSeek Harness)

```text
Initialize agenv locally without editing ~/.claude, ~/.codex, ~/.dsh, or ~/.gemini: run `agenv quickstart --target . --harness auto --json`, inspect `agenv playbook agentless`, prepare `agentless::localizer` with `agenv prepare agentless::localizer --target . --freeze --json`, dispatch isolated `agenv-runner-ro` -> `agenv-runner`, then run `agenv verify <run_id> --json` and `agenv finish <run_id> --cleanup --json`.
```

<details>
<summary>More workflows: model profiles, native upstream engines, HTML Studio &amp; scaffolding new agents</summary>

```bash
# Configure a non-secret model routing profile (stores env var NAME only, never raw keys)
agenv profile add live-flash --provider openai-compatible \
  --base-url https://api.deepseek.com --api-key-env DEEPSEEK_API_KEY \
  --fast deepseek-flash --balanced deepseek-flash --strong deepseek-flash
agenv profile use live-flash

# Run native upstream engine or round-trip compile FLOW.md <-> offline Draw.io HTML Studio
agenv run openevolve --engine native --iterations 5 --target . --model-profile live-flash
agenv flow render flows/dev-ship-loop.flow.md -o dev-ship-loop.html

# Scaffold, SHA-pin & install a brand-new declarative agent, or derive & verify lineage
agenv recipe new my-upstream --kind optimize --from-repo github:org/repo --install --json
agenv derive optimize::dagroup-pku::researchboost::main --branch my-domain --overlay-notes "Custom optimization"
agenv lineage --json && agenv sync-check --strict --json
```

</details>

### Core CLI Reference (All Commands Support `--json`)

| Group | Commands | Purpose |
|---|---|---|
| **Core Workflow** | `agenv install <pkg>` · `agenv uninstall <pkg>` · `agenv quickstart` · `agenv env` · `agenv run <ref>` · `agenv flow` · `agenv apply <run_id>` | Conda-style isolated installs, zero-pollution 4-harness onboarding, DAG/native execution, composable flows, and fail-closed verified patch landing. |
| **Catalog & Lineage** | `agenv registry` · `agenv playbook <ref>` · `agenv roles <ref>` · `agenv recipe new/validate/add/list/rm` · `agenv derive` · `agenv lineage` · `agenv sync-check` · `agenv rebase` | Browse curated packages, scaffold & SHA-pin declarative recipes, derive & rebase domain branches (`optimize::local::researchboost::asm-opt`). |
| **Project & Profiles** | `agenv project init` · `agenv sync [--frozen]` · `agenv profile add/list/use/check/rm` · `agenv init` · `agenv doctor` · `agenv status` | Team-reproducible `agenv.project.toml` + `agenv.lock.json`, non-secret model routing profiles, and host diagnostics. |
| **Low-Level Primitives** | `agenv prepare` · `agenv mount` · `agenv freeze` · `agenv exec` · `agenv verify` · `agenv inspect-run` · `agenv finish --cleanup` | Fine-grained primitives invoked by Main Agents or custom orchestrators (`prepare -> freeze -> exec -> verify -> finish`). |
| **Optional Bridges** | `agenv bridge responses` · `agenv bridge gemini` · `agenv wrap` | Stdlib loopback translators (auto-managed via `agenv run --auto-bridge`) and draft recipe wrapper. |

---

## Project Structure, Code Standards & Community

### Repository Layout

```text
agenv/
├── src/agenv/          # Minimal Python 3.11+ core (adapters/, bridges/, flow/, runner, workspace, fidelity)
├── recipes/<name>/     # Standardized declarative packages (agenv.toml, upstream.lock, install.sh, workflow.md, prompts/)
├── tools/<name>/       # Reusable env-scoped MCP capability packs (tools/serena/)
├── flows/              # Composable 3-pillar .flow.md pipelines
├── docs/               # ARCHITECTURE.md, ROADMAP.md, ADAPTER_GUIDE.md, DEVELOPMENT.md, benchmarks/
├── site/               # Interactive 3-column docs portal & dual-layer workflow studio
└── tests/              # Offline unit/integration + isolated harness/workflow E2E suites
```

### Engineering & Governance Standards

All community issues and PRs follow four clear tracks (see [CONTRIBUTING.md](CONTRIBUTING.md), [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), and [`.github/PULL_REQUEST_TEMPLATE.md`](.github/PULL_REQUEST_TEMPLATE.md)):

| Track | Issue Form | PR / Commit Prefix | Mandatory Gate |
|---|---|---|---|
| **Bug Report (`bug`)** | [Bug Report](.github/ISSUE_TEMPLATE/bug_report.yml) | — | Redacted `agenv doctor --json`, OS/Harness info, repro steps, zero secrets. |
| **Bug Fix (`fix`)** | Link `[Bug]` issue | `fix(<scope>): ...` | Regression test + `ruff check .` + offline `pytest` 100% green. |
| **Feature (`feat`)** | [Feature Request](.github/ISSUE_TEMPLATE/feature_request.yml) | `feat(<scope>): ...` | Zero global dotfile pollution, native subagent-first, unit tests + docs. |
| **Agent Export (`export`)** | [Agent Export](.github/ISSUE_TEMPLATE/agent_export.yml) | `export(<agent>): ...` | Purely declarative package (`agenv.toml`, `upstream.lock`, `install.sh`, `workflow.md`, `prompts/`), 40-char SHA pin, per-role `max_turns`, `agenv recipe validate` + `agenv sync-check --strict` (no per-repo glue in `src/agenv/integrations/`). |

```bash
# Offline developer verification (0 LLM API cost — ruff clean + full offline test suite)
uv sync --dev
uv run ruff check .
uv run pytest -m "not live_llm and not docker_cleanroom" -q
```

### Documentation & Links

- **Architecture & Engineering Guide**: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- **Community Roadmap (`v0.2.x`)**: [docs/ROADMAP.md](docs/ROADMAP.md)
- **Benchmarks & Sanitized Dataset**: [docs/benchmarks/BENCHMARKS.md](docs/benchmarks/BENCHMARKS.md) · [`benchmark_results_20261216.json`](docs/benchmarks/benchmark_results_20261216.json)
- **Contributing & PyPI OIDC Releases**: [CONTRIBUTING.md](CONTRIBUTING.md) · [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) · [CHANGELOG.md](CHANGELOG.md)
- **Quickstart & Per-Harness Onboarding**: [QUICKSTART.md](QUICKSTART.md)
- **Add a New Harness Adapter**: [docs/ADAPTER_GUIDE.md](docs/ADAPTER_GUIDE.md) · [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)
- **Security Model & Responsible Disclosure**: [SECURITY.md](SECURITY.md)
- **Interactive Site Docs & Video**: [https://aziily.github.io/agenv/](https://aziily.github.io/agenv/)
- **License**: Released under the [MIT License](LICENSE).
