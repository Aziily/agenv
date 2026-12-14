# agenv

**Conda-Grade Isolation + Unified 3-Pillar Flow Algebra (`[agent]` · `[workflow]` · `[tool]`) + Bidirectional `FLOW.md` ↔ Interactive HTML Studio — built natively for Main Agents across Claude Code, Codex CLI, DeepSeek Harness, and Antigravity.**

[English](README.md) | [简体中文](README_CN.md)

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](pyproject.toml)
[![Platforms: Linux | macOS](https://img.shields.io/badge/platforms-Linux%20%7C%20macOS-brightgreen.svg)](SECURITY.md)
[![Interactive Docs](https://img.shields.io/badge/docs-Interactive%20Site-6366f1.svg)](https://aziily.github.io/agenv/)

> **Interactive Architecture Docs:** Explore animated dual-layer diagrams at **[https://aziily.github.io/agenv/](https://aziily.github.io/agenv/)** (or locally via `python3 -m http.server 8000 --directory site`).

---

## 1. Why `agenv`? (Architecture Positioning)

Today's agent ecosystem forces a false choice across three silos:

| Ecosystem | Representative Tools | Strength | What's Missing (Where `agenv` Differs) |
|---|---|---|---|
| **App Orchestration SDKs** | LangGraph, CrewAI Flows, OpenAI Agents SDK | Programmable graphs & handoffs for backend apps | Requires building a separate Python/TS app — **not a plug-in tool for your daily Main Coding Agent**, and provides no OS-level sandboxing or upstream repo isolation. |
| **Markdown / Prompt DSLs** | OpenProse (`.prose.md`), GitHub `gh-aw`, BMAD, Superpowers | Human-readable prose & prompt methodologies | Relies on soft prompt compliance (or cloud CI runners) — **no Conda-grade isolated runtimes, no per-role OS kernel sandboxing, no SHA-256 anti-tamper gates, no native upstream engine drivers, and no bidirectional visual HTML compiler**. |
| **Heavy Multi-Agent Factories** | Gastown / Gas City | Spins up 20–30 concurrent daemon workers | Replaces your entire dev workflow with a heavy factory — instead of letting your existing Main Agent stay in charge and call isolated sub-workflows on demand. |

**`agenv` combines all three layers into one lightweight (`pydantic` + `typer`), zero-daemon CLI & Main-Agent plugin:**
1. **Hard Isolation Kernel (Layer 0)**: Pinned 40-char Git SHAs, isolated venvs under `$AGENV_HOME/envs/`, ephemeral `git-worktree` workspaces, Linux `bwrap` / macOS Seatbelt / Docker fail-closed sandboxes, and SHA-256 tamper-proof `freeze` / `verify` — **zero host dotfile pollution** (`~/.claude`, `~/.codex`, `~/.dsh`, `~/.gemini`, `~/.agenv` untouched) and **zero Main-Agent context pollution**.
2. **5-Domain Standard Library + Self-Authoring (Layer 1)**: **15/15 `verified_live`** built-in recipes across 5 clean domains (`plan`, `build`, `optimize`, `verify`, `research`), plus **`agenv recipe new` / `validate` / `add` / `derive`** so a Main Agent can scaffold, SHA-pin, validate, and install brand-new custom agents or upstream repos on its own.
3. **Unified 3-Pillar Flow Algebra + Bidirectional `FLOW.md` ↔ HTML Studio (Layer 2)**: Compose peer `[agent]`, recursive nested `[workflow]` (e.g., `ResearchBoost -> nanolize` or `./sub-repair.flow.md`), and unified `[tool]` control/guardrail primitives (`[tool] loop`/`while`, `[tool] hook`, `[tool] gate::freeze|verify|checkpoint|rollback`, `[tool] mcp::<name>`) in ultra-token-cheap Markdown (`FLOW.md`), with **lossless bidirectional compilation** to a full-screen draw.io-style offline interactive HTML canvas.

---

## 2. System Architecture & Runtime Execution Logic

```mermaid
flowchart TB
    User["User / Main Agent<br/>(Claude Code · Antigravity · Codex · DSH)"]

    subgraph L2["Layer 2 — 3-Pillar Flow Algebra & Visual Studio"]
        FlowMD["FLOW.md<br/>([agent] · [workflow] · [tool]: loop / hook / gate / mcp)"]
        Studio["Offline Draw.io HTML Canvas<br/>(agenv flow render ↔ decompile)"]
        TrackA["Track A: Main-Agent Compiler<br/>(agenv flow compile --harness all)"]
        TrackB["Track B: Deterministic Runner<br/>(agenv flow run — Shared Worktree Chain)"]
        FlowMD <--> Studio
        FlowMD --> TrackA
        FlowMD --> TrackB
    end

    subgraph L1["Layer 1 — 5-Domain Catalog & Orchestrator"]
        Catalog["15 Built-in Verified Recipes<br/>plan · build · optimize · verify · research"]
        Author["Main-Agent Self-Authoring<br/>recipe new · validate · add · derive"]
        Orch["agenv run Orchestrator<br/>Playbook DAG · --engine native · --auto-bridge"]
        Catalog --> Orch
        Author --> Catalog
    end

    subgraph L0["Layer 0 — Hard Isolation & Anti-Tamper Kernel"]
        Env["Isolated Envs & Shims<br/>($AGENV_HOME/envs & /store)"]
        WT["Ephemeral Git Worktree<br/>(Auto Checkpoints & Rollback)"]
        SB["OS Kernel Sandbox (Fail-Closed)<br/>Linux bwrap · macOS Seatbelt · Docker"]
        Gate["Deterministic SHA-256 Gate<br/>agenv freeze → agenv verify"]
        Env --> WT --> SB --> Gate
    end

    User --> TrackA
    User --> TrackB
    User --> Orch
    TrackA -.->|"Zero-pollution subagent calls"| Orch
    TrackB --> Orch
    Orch --> L0
    Gate -->|"Clean diff.patch + PASS/FAIL"| User
```

### How Execution Works End-to-End

1. **Four-Mode Execution Paths** (choose the right level of control for your task):
   - **Mode 1 — Main-Agent Plug-in Mode (`agenv init` / `quickstart` / `flow compile`)**: Your Main Agent reads a thin skill (`<200` words) and dispatches isolated native subagents (`agenv-runner-ro` for read-only roles, `agenv-runner` for writable roles) via `agenv prepare` → `agenv freeze` → `agenv exec` → `agenv verify` → `agenv finish --cleanup`. Main context stays completely clean.
   - **Mode 2 — One-Command Multi-Stage Playbook DAG (`agenv run <workflow>`)**: Automatically sequences every role in `workflow.recommended_flow` (e.g., `agentless`: `freeze -> localizer(ro) -> repairer(rw) -> validator(ro) -> verify`), passes sanitized `<prior_stage_handoff untrusted_data="true">` summaries between stages, and auto-manages ephemeral loopback protocol bridges (`ResponsesToChatBridge` for `codex`, `GeminiToChatBridge` for `agy`) with real API keys strictly in bridge memory.
   - **Mode 3 — True Upstream Native Engine (`agenv run <workflow> --engine native`)**: Directly drives upstream algorithm engines (`codelion/openevolve` `openevolve-run` MAP-Elites and `stanford-oval/storm` two-phase `STORMWikiRunner`) inside `agenv`'s OS sandbox with mandatory SHA-256 frozen `evaluator.py` / Phase-1 evidence and zero host `$HOME` pollution.
   - **Mode 4 — Composable Multi-Workflow Flow Runtime (`agenv flow run <file.flow.md>`)**: Executes arbitrary nested combinations of `[agent]`, `[workflow]` (including recursive `.flow.md` files), and `[tool]` (`loop`, `hook`, `gate::*`) inside a **single shared isolated `git-worktree`** with:
     - Automatic local git checkpoints after every successful step/workflow;
     - Deterministic rollback on failure, failed `[tool] gate::verify`, or explicit `[tool] gate::rollback`;
     - Real `git diff --numstat` metric computation (`diff_lines`, `files_changed`) + `every_n_iters` + `tests_failed` + built-in read-only LLM judge (`verify::local::verifier::main`) for `main_agent:` natural-language clauses;
     - Clean `diff.patch` artifact + full worktree teardown (`0` edits to source repo).

---

## 3. Unified 3-Pillar Primitives (`[agent]` · `[workflow]` · `[tool]`) & Two-Axis Grammar

`agenv` cleanly separates **HOW a block executes (3 top-level peer pillars in `[...]`)** from **WHERE it comes from & WHAT domain it belongs to (4-level Provenance Coordinate with `::`)** — zero colon-soup ambiguity:

| Pillar | Canonical Syntax | Sub-Kinds / Compact Form | Role in Flow |
|---|---|---|---|
| **`[agent]`** | `[agent] plan::local::brainstorm::main` | `[agent] plan::brainstorm` · `@role` | Single isolated role/subagent (also supports targeting one role in a multi-role recipe, e.g., `[agent] verify::local::deep-code-review::main@reviewer`). |
| **`[workflow]`** | `[workflow] optimize::dagroup-pku::researchboost::main` | `[workflow] optimize::researchboost` · `[workflow] ./sub.flow.md` | Composable multi-stage recipe OR recursive nested `.flow.md` file — enables 2nd-level shared-worktree chaining like `sub-repair -> deep-code-review` or `researchboost -> nanolize`. |
| **`[tool]`** | `[tool] loop` / `[tool] while` | `` `[tool] loop` (max=5, until: `pytest passes AND main_agent: ...`): `` | Bounded control-flow iteration (`1..50`) with deterministic + real read-only LLM `main_agent:` exit predicates. |
| | `[tool] hook` | `` - **id** `[tool] hook` (on: `after_loop_iter`, when: `diff_lines >= 120 OR main_agent: ...`): run ... `` | Event-triggered (`after_step`, `after_loop_iter`, `before_promote`, `on_diff_changed`) isolated chain driven by real git diff metrics & optional Main-Agent judgment. |
| | `[tool] gate::<op>` | `[tool] gate::freeze(tests/**)` · `gate::verify` · `gate::checkpoint` · `gate::rollback` | **Zero-LLM deterministic host-side guardrails**: SHA-256 file lock, sandboxed tamper + test certification (`FAIL_TAMPERED` on 1-byte mutation), worktree snapshot & rollback. |
| | `[tool] mcp::<name>` | `[tool] mcp::serena` · `[tool] mcp::browser-use` | Reusable MCP server tools mounted cleanly from [`tools/`](tools/README.md). |

*(Legacy `[gate]`, bare `loop`/`while`, and bare `## Hooks` syntax remain 100% backward compatible in the parser and auto-normalize on `agenv flow format`.)*

### Example `FLOW.md` (`flows/dev-ship-loop.flow.md` — ~180 Tokens for Main Agents)

```markdown
---
agenv_flow: 1
name: dev-ship-loop
provenance: flow::local::dev-ship-loop::main
harnesses: [claude, agy, codex, dsh]
---

# dev-ship-loop

> Plan with brainstorm, freeze tests, iterate coder + conditional debugger until green, polish large diffs via optimization/simplification/review hook, and independently verify before shipping.

## Flow
1. `[agent] plan::local::brainstorm::main`
2. `[tool] gate::freeze(tests/**)`
3. `[tool] loop` (max=5, until: `pytest passes`):
   - `[agent] build::local::coder::main`
   - `[agent] build::local::debugger::main` (when: `tests_failed`)
4. `[agent] verify::local::verifier::main`
5. `[tool] gate::verify`

## Hooks
- **polish_large_diff** `[tool] hook` (on: `after_loop_iter`, when: `diff_lines >= 120 OR main_agent: diff feels complex or shows performance regressions`): run `[workflow] optimize::dagroup-pku::researchboost::main` -> `[workflow] optimize::nvlabs::nanolize::main` -> `[workflow] verify::local::deep-code-review::main`
```

### Bidirectional `FLOW.md` ↔ Full-Screen Draw.io HTML Studio

```bash
# Compile Markdown -> self-contained, zero-CDN, full-screen interactive draw.io canvas
agenv flow render flows/dev-ship-loop.flow.md -o dev-ship-loop.html

# Decompile visually edited HTML -> exact canonical Markdown (byte-for-byte lossless round-trip)
agenv flow decompile dev-ship-loop.html -o flows/dev-ship-loop.flow.md --canonical
```

- **Pure Full-Screen Viewing by Default (`100vw × 100vh`)**: Clean light-first dot-grid canvas (with Dark mode toggle), cursor-centered zoom, drag pan, multi-viewport auto-fit, unmistakable visual separation between the 3 pillars (`AGENT` / `WORKFLOW` / `TOOL · GATE` / `TOOL · LOOP` / `TOOL · HOOK` / `TOOL · MCP`) and 5-domain Provenance pills (`plan` / `build` / `optimize` / `verify` / `research`).
- **On-Demand Select-First `Edit` Drawer (Hidden by Default)**: Click `Edit` in the top-right floating pill to slide open a catalog-driven editor (backed by embedded read-only `#agenv-flow-catalog`) — pick `Agent | Workflow | Tool`, Domain, Recipe, `@Role`, Gate/MCP/Loop/Hook presets, and Condition presets with **almost zero manual typing** (only custom IDs / optional natural-language text). Includes an opt-in Trigger Simulator tab and live `FLOW.md` Copy / Download / Export Updated `.html`.

---

## 4. Complete Main-Agent & CLI Tooling Reference

Every capability below is available both directly in the terminal and as structured `--json` tools for Main Agents (`claude`, `agy`, `codex`, `dsh`):

| Category | Commands | Purpose |
|---|---|---|
| **Bootstrap & Readiness** | `agenv quickstart` · `agenv init` · `agenv doctor` · `agenv status` | Zero-pollution project-local bootloader install for 4 harnesses, OS sandbox kernel probe, single-glance dashboard. |
| **Environment & Project** | `agenv env create/list/inspect/rm/activate/deactivate/export` · `agenv project init` · `agenv sync [--frozen]` | Conda-style isolated runtimes under `$AGENV_HOME/envs/`, deterministic `agenv.lock.json` drift gates. |
| **Model Profiles & Bridges** | `agenv profile add/list/use/check/rm` · `agenv bridge responses` · `agenv bridge gemini` | Safe non-secret routing profiles (stores env var *names* only) + loopback protocol translators (auto-managed by `agenv run --auto-bridge`). |
| **Discovery & Lineage** | `agenv registry` · `agenv playbook <ref>` · `agenv roles <ref>` · `agenv derive` · `agenv lineage` · `agenv sync-check` · `agenv rebase` | Browse 5-domain catalog, read original playbooks, derive & rebase domain variants without copying upstream repos. |
| **Main-Agent Self-Authoring** | `agenv recipe new <name> [--from-repo <url>] [--readonly] [--install]` · `agenv recipe validate <dir>` · `agenv recipe add/list/rm` | **Let Main Agents build new isolated agents themselves**: auto-pins 40-char SHA via `git ls-remote`, validates Schema v1.1 + `local://` assets, installs directly into the live registry & HTML catalog. |
| **Composable Flow Engine** | `agenv flow validate/format/render/decompile/compile/run` | Validate/normalize `FLOW.md`, compile/decompile interactive HTML Studio, compile 4-harness Main-Agent protocols, run shared-worktree flows with `loop`/`hook`/`gate`/checkpoints. |
| **Workflow & Sandbox Control** | `agenv run <ref> [--engine playbook\|native]` · `agenv prepare` · `agenv freeze` · `agenv exec` · `agenv verify` · `agenv inspect-run` · `agenv finish --cleanup` | One-command DAG/native execution OR fine-grained subagent lifecycle primitives (`prepare -> freeze -> exec -> verify -> finish`). |

---

## 5. Built-in 5-Domain Standard Library (`15/15 verified_live`)

All 15 bundled recipes use 5 clean orthogonal domains (`plan`, `build`, `optimize`, `verify`, `research`), pin exact 40-char Git SHAs for remote upstreams, and are live E2E verified (custom domains remain fully supported via `NAME_RE`):

| Domain | # | Canonical 4-Level Coordinate | Kind / Mode | Roles / Summary |
|---|---|---|---|---|
| **`plan`** | 1 | `plan::local::brainstorm::main` | Atomic Agent (ro) | Structured architectural options & concrete execution plan (0 edits). |
| **`build`** | 2 | `build::local::coder::main` | Atomic Agent (rw) | Minimal verified implementation with `tests/**` read-only & SHA-256 locked. |
| | 3 | `build::local::debugger::main` | Atomic Agent (rw) | Root-cause localization & surgical bug repair with frozen tests. |
| | 4 | `build::openautocoder::agentless::main` | Multi-Stage Workflow | `localizer(ro) -> repairer -> validator(ro)` (5/5 live SWE benchmark parity). |
| | 5 | `build::local::smoke-refactor::main` | Atomic Agent (rw) | Tier-0 cross-harness smoke verification across all 4 harnesses. |
| **`optimize`** | 6 | `optimize::dagroup-pku::researchboost::main` | Multi-Stage Workflow | `formulator -> freeze -> optimizer` (CPU MLP 13.6x–38.4x, 4-Gate `N1`, 0 tampering). |
| | 7 | `optimize::local::researchboost::asm-opt` | Derivative Workflow | x86-64 AVX2+FMA (34.9x) & Apple Silicon ARM64 NEON `fmla` (12.6x). |
| | 8 | `optimize::nvlabs::nanolize::main` | MCP Workflow | 4-role code simplification firewall (`-51.7%` to `-58.6%` tokens, 3/3 checks). |
| | 9 | `optimize::codelion::openevolve::main` | Hybrid / `--engine native` | Upstream `openevolve-run` MAP-Elites with frozen `evaluator.py` (20.8s, score `23,598.82`). |
| **`verify`** | 10 | `verify::local::verifier::main` | Atomic Agent (ro) | Independent read-only test, diff-scope & contract certification. |
| | 11 | `verify::local::deep-code-review::main` | Multi-Stage Workflow | `triage(ro) -> reviewer(ro) -> fixer -> reviewer(ro)` (4/4 harnesses live verified). |
| | 12 | `verify::codium-ai::pr-agent::main` | Hybrid Workflow | `reviewer(ro) -> improver` automated PR audit & fixes. |
| | 13 | `verify::trailofbits::trailofbits-skills::main` | Security Agent (ro) | Read-only security audit on `ro-snapshot` + 9 upstream Trail of Bits skills. |
| **`research`** | 14 | `research::stanford-oval::storm::main` | Multi-Stage / `--engine native` | Upstream `STORMWikiRunner` (`Phase 1 -> freeze -> Phase 2`, 14 citations, 0 `~/.storm_local_cache`). |
| | 15 | `research::sakanaai::ai-scientist-v2::main` | Multi-Stage Workflow | 4-phase `ideator -> experimenter -> writer -> reviewer(ro)` with frozen logs/data. |

Reusable MCP servers live separately under [`tools/`](tools/README.md) (`tools/serena`, `tools/browser-use`).

---

## 6. Supported Harnesses (4/4 Live-Verified) & Cross-Platform Sandboxes

| Harness | ID | Protocol / Auto-Bridge | Project-Local Entrypoints | Live Multi-Stage Proof (`agenv run agentless`, Seatbelt + `deepseek-flash`) | Host Dotfiles Touched |
|---|---|---|---|---|---|
| **Antigravity CLI** | `agy` | Auto-managed `GeminiToChatBridge` (`--auto-bridge`) | `.agents/skills/agenv/SKILL.md`, `.agents/agents/agenv-runner*/agent.md` | **PASS** (`83.90s`, `tampered=[]`) | **None** (`~/.gemini` untouched) |
| **DeepSeek Harness** | `dsh` | Native DeepSeek API | `.dsh/skills/agenv/SKILL.md`, `.dsh/agenv-runner.yml`, `AGENTS.md` | **PASS** (`146.78s`, `tampered=[]`) | **None** (`~/.dsh` untouched) |
| **Claude Code** | `claude` | Direct Anthropic API (isolated `HOME` + `CLAUDE_CONFIG_DIR`) | `.claude/skills/agenv/SKILL.md`, `.claude/agents/agenv-runner*.md` | **PASS** (`159.16s`, `tampered=[]`) | **None** (`~/.claude` untouched) |
| **OpenAI Codex CLI** | `codex` | Auto-managed `ResponsesToChatBridge` (`--auto-bridge`) | `.codex/skills/agenv/SKILL.md`, `.codex/agents/agenv-runner*.toml` | **PASS** (`286.38s`, `tampered=[]`) | **None** (`~/.codex` untouched) |

**Cross-Platform Fail-Closed Sandbox Backends:**
- **Linux**: `bwrap` (`--unshare-pid`, `--die-with-parent`, `--ro-bind`, `--tmpfs`, masked home dotdirs) + `docker` fallback.
- **macOS (`darwin`)**: Native Apple Seatbelt `/usr/bin/sandbox-exec` (auto-maps Linux `bwrap` recipes fail-closed; hardened SBPL `0600` profile, `0700` per-invocation scratch dir, `deny file-link`, Keychain/clipboard Mach deny, mirrored hidden paths) + `docker` fallback. Never silently degrades to `none`.

---

## 7. Quick Start — Start in 1 Prompt

Initialize your repository once (`agenv quickstart`), then paste a single prompt into your Main Agent (`claude`, `agy`, `codex`, or `dsh` — see [QUICKSTART.md](QUICKSTART.md) for tailored 1-prompt templates per harness):

```bash
# 1. Install (isolated uv tool or project-local editable venv)
uv tool install /path/to/agenv
# Or check prerequisites (Linux bwrap / macOS Seatbelt / Docker, uv, git)
bash scripts/install.sh --check && agenv doctor --json

# 2. Initialize a project for your Main Agent (zero global dotfile edits)
agenv quickstart --target . --harness claude,agy,codex,dsh --json

# 3. Configure a safe model routing profile (stores env var NAME only, never raw keys)
agenv profile add live-flash --provider openai-compatible \
  --base-url https://api.deepseek.com --api-key-env DEEPSEEK_API_KEY \
  --fast deepseek-flash --balanced deepseek-flash --strong deepseek-flash
agenv profile use live-flash

# 4. Run single role, multi-stage Playbook DAG, OR true upstream native engine
agenv run deep-code-review --target . --task "Audit auth module"
agenv run openevolve --engine native --iterations 5 --target . --model-profile deepseek-test
agenv run storm --engine native --task "QuasarKV Architecture" --target . --model-profile deepseek-test

# 5. Compose, visualize (draw.io HTML Studio), and run multi-primitive Flows
agenv flow render flows/dev-ship-loop.flow.md -o dev-ship-loop.html
agenv flow decompile dev-ship-loop.html -o flows/dev-ship-loop.flow.md --canonical
agenv flow run flows/dev-ship-loop.flow.md --target . --task "Implement & verify feature"

# 6. Let your Main Agent (or you) author & install a brand-new isolated agent in seconds
agenv recipe new sql-auditor --kind verify --readonly --install --json
agenv recipe new my-upstream --kind optimize --from-repo github:org/repo --install --json
agenv recipe validate ./recipes/my-upstream --json
```

---

## 8. Verified Real-Machine Benchmark Summary

Full methodology, logs, and exact telemetry live in [docs/benchmarks/MACOS_LIVE_AB_REPORT.md](docs/benchmarks/MACOS_LIVE_AB_REPORT.md) and [docs/benchmarks/AB_BENCHMARK_REPORT.md](docs/benchmarks/AB_BENCHMARK_REPORT.md).

| Live Benchmark (macOS Seatbelt / Linux `bwrap`, DeepSeek `deepseek-flash`) | Arm A (Raw Upstream / Unisolated) | Arm B (`agenv` Isolated) | Result |
|---|---|---|---|
| **5-Bug Multi-File SWE Suite** (`agentless_5bug_suite.py`) | **5/5 PASS** (mutated all 5 repos in-place) | **5/5 PASS** (`Seatbelt`, `5/5` `tampered=[]`, `5/5` source repos untouched) | **100% pass-rate parity + zero tampering/mutation** |
| **OpenEvolve True Engine** (`openevolve-run`, 3 iters) | `PASS`, `25.14s`, `score=18,376.61` | **`PASS`, `20.79s`, `score=23,598.82`** (`--engine native`, frozen `evaluator.py`) | Higher score, faster wall time, locked evaluator |
| **STORM True Engine** (`STORMWikiRunner`) | `PASS`, `224.80s`, `634w` (unfrozen) | **`PASS`, `201.14s`, `14 citations`** (`--engine native`, frozen Phase 1, `0` `~/.storm_local_cache`) | Grounded citations + zero host pollution |
| **ResearchBoost-Agent** (CPU MLP, 4-Gate A-B-A) | `PASS`, `38.41x`, `N1`, `$1.11` | `PASS`, `13.63x`, `N1`, **`$0.57` (-48.7% cost)**, 26 frozen files | Equivalent `N1` 4-Gate + half cost |
| **NVlabs/nanolize** (`capability_project`, Linux `bwrap`) | `PASS` (`3/3`), `-66.34%` tokens | `PASS` (`3/3`), `-51.67%` tokens, 4-role firewall, 0 repo edits | Full 4-role firewall fidelity |
| **Composable `agenv flow run` Live E2E** (all 3 pillars) | — | **`PASS` (`72.18s`)**: `brainstorm` → `gate::freeze` → `[tool] loop(coder)` → real `git diff` `[tool] hook` (`verifier`) → `gate::verify` | 6 checkpoints, 0 tampering, clean source repo |
| **2nd-Level `workflow -> workflow` Chaining** (`./sub-repair.flow.md` → `deep-code-review`) | — | **`PASS` (`446.03s`, Seatbelt)**: shared worktree, `7` checkpoints, `+9/-7` (`1` file), `gate::verify` PASS | Nested `.flow.md` + 4-stage built-in workflow chained cleanly, `0` host repo edits |
| **`[tool] loop` + `when: tests_failed` + Real `main_agent:` LLM Judge + Rollback** | — | **`PASS` (`161.05s` + `17.71s`)**: conditional `debugger` fired, read-only LLM judge verified both `until` & `[tool] hook`, explicit `gate::rollback` restored `diff_lines=0` | Full deterministic + real LLM judge + rollback loop verified live |
| **Track A (`agenv flow compile`) + External GitHub Self-Authoring (`github:hukkin/tomli`)** | — | **`PASS` (`claude` + Seatbelt)**: Main Agent ran compiled flow AND scaffolded/SHA-pinned (`43a86ade...`)/validated/installed/ran `verify::hukkin::tomli-checker::main` | End-to-end Main-Agent autonomy, `0` host repo edits (total 5-scenario live cost: `0.84 CNY`) |
| **Main-Agent Self-Authoring Live E2E** (`claude` + `SKILL.md`) | — | **`PASS` (`50s`, 6/6 steps)**: `recipe new` → prompt → `validate` → `add` → `registry` → Seatbelt `run` | Caught 2/2 vulns in `app.py`, 0 edits |

---

## 9. Security Model, Docs & Development

- **Threat model & honest boundaries**: [SECURITY.md](SECURITY.md)
- **Quickstart & per-harness 1-prompt onboarding**: [QUICKSTART.md](QUICKSTART.md)
- **Add a new Harness Adapter (Cursor / Windsurf / OpenCode / Gemini CLI)**: [docs/ADAPTER_GUIDE.md](docs/ADAPTER_GUIDE.md)
- **Contributing & Development**: [CONTRIBUTING.md](CONTRIBUTING.md) · [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) · [CHANGELOG.md](CHANGELOG.md)

```bash
# Offline developer verification (0 LLM API cost — 544+ tests, ruff clean)
uv sync --dev
uv run ruff check .
uv run pytest tests/unit tests/integration -q
```
