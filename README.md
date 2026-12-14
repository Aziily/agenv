# agenv

**Isolated agent environments, 4-harness native subagent building, OS kernel sandboxing, and composable `FLOW.md` workflows — so your coding agent can run specialist agents cleanly without polluting your session, your repository, or your machine.**

[English](README.md) | [简体中文](README_CN.md)

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](pyproject.toml)
[![Platforms: Linux | macOS](https://img.shields.io/badge/platforms-Linux%20%7C%20macOS-brightgreen.svg)](SECURITY.md)
[![Interactive Docs](https://img.shields.io/badge/docs-Interactive%20Site-6366f1.svg)](https://aziily.github.io/agenv/)

> **Interactive Docs:** Explore animated architecture diagrams and all 15 agents + 2 MCP tools at **[https://aziily.github.io/agenv/](https://aziily.github.io/agenv/)** (or locally via `python3 -m http.server 8000 --directory site`).

---

## 1. What Is `agenv` and What Does It Do?

`agenv` is a lightweight (`pydantic` + `typer`, zero daemon) **environment manager and composable subagent runtime for AI coding agents** — think **`conda` + OS sandboxing + multi-agent workflow composition** built directly for your daily Main Agent (**Claude Code**, **Antigravity**, **Codex CLI**, and **DeepSeek Harness**).

### What You Can Do With It
1. **Turn any specialist open-source agent into an isolated, cross-harness subagent**
   - Top open-source workflows (`ResearchBoost-Agent`, `NVlabs/nanolize`, `OpenAutoCoder/Agentless`, `OpenEvolve`, `Stanford STORM`, `AI-Scientist-v2`, `PR-Agent`, `Trail of Bits skills`) were each built as standalone scripts or single-tool plugins — **none of them ship with multi-harness subagent adapters, read-only/writable role firewalls, automatic protocol bridges, or cross-OS kernel sandboxing**.
   - `agenv` pins each upstream repo to an exact 40-char Git SHA, installs its dependencies into an isolated `$AGENV_HOME/envs/` runtime, and compiles it into native subagents for **all 4 harnesses (`claude`, `agy`, `codex`, `dsh`)** with zero Main-Agent context pollution.
2. **Protect your codebase, tests, and machine at the OS kernel level**
   - Every run executes inside an ephemeral `git-worktree` or `ro-snapshot` with fail-closed OS sandboxing (**Linux `bwrap`**, **macOS native Seatbelt `/usr/bin/sandbox-exec`**, or **Docker**) and deterministic **SHA-256 `freeze` / `verify`** gates.
   - Your main repo stays untouched until you accept `diff.patch`, and your global host dotfiles (`~/.claude`, `~/.codex`, `~/.dsh`, `~/.gemini`, `~/.agenv`) are never modified.
3. **Compose agents, workflows, and control tools like Lego (`[agent]` · `[workflow]` · `[tool]`)**
   - Chain single roles (`[agent]`), multi-stage or nested `.flow.md` pipelines (`[workflow]`, e.g., `ResearchBoost -> nanolize -> deep-code-review`), and control/guardrail tools (`[tool] loop`, `[tool] hook`, `[tool] gate::freeze|verify|checkpoint|rollback`, `[tool] mcp::*`) on a single shared isolated worktree.
   - Compile any `FLOW.md` bidirectionally into a **zero-CDN, full-screen draw.io-style interactive HTML canvas** — view full-screen by default, click `Edit` for select-first visual editing, and decompile back to byte-for-byte canonical Markdown.
4. **Let your Main Agent scaffold & install new isolated agents on its own**
   - Run `agenv recipe new <name> --from-repo github:owner/repo --install` (or let your Main Agent run it) to auto-pin the upstream 40-char SHA via `git ls-remote`, validate Schema v1.1 + assets, and immediately expose the new agent in your registry and visual Studio.

---

## 2. Quick Start — Start in 1 Prompt

### Install & Check Your Machine (Zero Global Dotfile Changes)

```bash
# Install agenv as an isolated uv tool (or editable venv)
uv tool install /path/to/agenv

# Verify OS sandbox backend (Linux bwrap / macOS Seatbelt / Docker), uv, and git
bash scripts/install.sh --check && agenv doctor --json
```

### Start in 1 Prompt Inside Your Project

Initialize project-local bootloaders once (`agenv quickstart` — touches only your project directory, never `~/.claude`, `~/.codex`, `~/.dsh`, or `~/.gemini`), then paste a single prompt into your Main Agent (see [QUICKSTART.md](QUICKSTART.md) for per-harness 1-prompt templates):

```bash
# 1. Install project-local subagent bootloaders for your harness(es)
agenv quickstart --target . --harness claude,agy,codex,dsh --json

# 2. Configure a safe model routing profile (stores env var NAME only, never raw keys)
agenv profile add live-flash --provider openai-compatible \
  --base-url https://api.deepseek.com --api-key-env DEEPSEEK_API_KEY \
  --fast deepseek-flash --balanced deepseek-flash --strong deepseek-flash
agenv profile use live-flash

# 3. Run a multi-stage workflow DAG, a true upstream engine, OR a composable FLOW.md
agenv run deep-code-review --target . --task "Audit auth module"
agenv run openevolve --engine native --iterations 5 --target . --model-profile live-flash
agenv run storm --engine native --task "QuasarKV Architecture" --target . --model-profile live-flash
agenv flow run flows/dev-ship-loop.flow.md --target . --task "Implement & verify feature"

# 4. Preview & land a verified run's patch onto your repo (or a fresh branch)
agenv apply <run_id> --check
agenv apply <run_id> --branch feat/verified-change

# 5. Visualize & edit any flow in the offline full-screen HTML Studio (lossless round-trip)
agenv flow render flows/dev-ship-loop.flow.md -o dev-ship-loop.html
agenv flow decompile dev-ship-loop.html -o flows/dev-ship-loop.flow.md --canonical

# 6. Scaffold, validate & install a brand-new isolated agent (local or external GitHub repo)
agenv recipe new sql-auditor --kind verify --readonly --install --json
agenv recipe new my-upstream --kind optimize --from-repo github:org/repo --install --json
agenv recipe validate ./recipes/my-upstream --json
```

---

## 3. System Architecture & How Execution Works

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

    subgraph L1["Layer 1 — 5-Domain Catalog & 4-Harness Orchestrator"]
        Catalog["15 Verified Recipes + 2 MCP Tools<br/>plan · build · optimize · verify · research"]
        Author["Self-Authoring & Lineage<br/>recipe new/validate/add · derive · rebase"]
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

### Four Ways to Run

1. **Main-Agent Plug-in Mode (`agenv quickstart` / `init` / `flow compile`)**: Your Main Agent reads a thin skill (`<200` words) and dispatches isolated native subagents (`agenv-runner-ro` for read-only roles, `agenv-runner` for writable roles) via `agenv prepare` → `agenv freeze` → `agenv exec` → `agenv verify` → `agenv finish --cleanup`. Your main conversation stays concise and clean.
2. **One-Command Multi-Stage Playbook DAG (`agenv run <workflow>`)**: Automatically sequences every role in `workflow.recommended_flow` (e.g., `agentless`: `freeze -> localizer(ro) -> repairer(rw) -> validator(ro) -> verify`), passes sanitized `<prior_stage_handoff untrusted_data="true">` summaries between stages, and auto-manages ephemeral loopback protocol bridges (`ResponsesToChatBridge` for `codex`, `GeminiToChatBridge` for `agy`) with real API keys kept strictly in bridge memory.
3. **True Upstream Native Engine (`agenv run <workflow> --engine native`)**: Directly drives upstream algorithm engines (`codelion/openevolve` `openevolve-run` MAP-Elites and `stanford-oval/storm` two-phase `STORMWikiRunner`) inside `agenv`'s OS sandbox with mandatory SHA-256 frozen `evaluator.py` / Phase-1 evidence and zero host `$HOME` pollution.
4. **Composable Multi-Workflow Runtime (`agenv flow run <file.flow.md>`)**: Runs arbitrary combinations of `[agent]`, `[workflow]` (including recursive `.flow.md` files), and `[tool]` (`loop`, `hook`, `gate::*`) on a **single shared isolated `git-worktree`** with automatic git checkpoints, deterministic rollback on failure or `[tool] gate::verify` / `[tool] gate::rollback`, real `git diff --numstat` metrics, and a built-in read-only LLM judge (`verify::local::verifier::main`) for `main_agent:` natural-language clauses.

---

## 4. Unified 3-Pillar Flow Algebra (`[agent]` · `[workflow]` · `[tool]`)

`agenv` separates **how a block executes** (3 peer top-level pillars in `[...]`) from **where it comes from and what domain it belongs to** (4-level Provenance Coordinate `<domain>::<source>::<name>::<branch>[@<role>]`):

| Pillar | Canonical Syntax | Sub-Kinds / Compact Form | Role in Flow |
|---|---|---|---|
| **`[agent]`** | `[agent] plan::local::brainstorm::main` | `[agent] plan::brainstorm` · `@role` | Single isolated role/subagent (can also target one role inside a multi-role recipe, e.g., `[agent] verify::local::deep-code-review::main@reviewer`). |
| **`[workflow]`** | `[workflow] optimize::dagroup-pku::researchboost::main` | `[workflow] optimize::researchboost` · `[workflow] ./sub.flow.md` | Multi-stage recipe OR recursive nested `.flow.md` file — supports 2nd-level shared-worktree chaining like `sub-repair -> deep-code-review` or `researchboost -> nanolize`. |
| **`[tool]`** | `[tool] loop` / `[tool] while` | `` `[tool] loop` (max=5, until: `pytest passes AND main_agent: ...`): `` | Bounded control-flow iteration (`1..50`) with deterministic + read-only LLM `main_agent:` exit predicates. |
| | `[tool] hook` | `` - **id** `[tool] hook` (on: `after_loop_iter`, when: `diff_lines >= 120 OR main_agent: ...`): run ... `` | Event-triggered (`after_step`, `after_loop_iter`, `before_promote`, `on_diff_changed`) isolated chain driven by real git diff metrics & optional LLM judgment. |
| | `[tool] gate::<op>` | `[tool] gate::freeze(tests/**)` · `gate::verify` · `gate::checkpoint` · `gate::rollback` | **Zero-LLM deterministic host-side guardrails**: SHA-256 file lock, sandboxed tamper + test verification (`FAIL_TAMPERED` on 1-byte edit), worktree checkpoint & rollback. |
| | `[tool] mcp::<name>` | `[tool] mcp::serena` · `[tool] mcp::browser-use` | Optional run-scoped external MCP capability servers mounted from [`tools/`](tools/README.md) (see note below). |

> **Native Subagents First (Why `[[mcp]]` Exists):** `agenv`'s own control plane, environment management, and subagent orchestration use **100% native Harness subagents + CLI** — no MCP server is required to run `agenv`. Optional `[[mcp]]` declarations exist solely to isolate external upstream tools whose own runtime interface happens to be MCP (e.g., `nanolize`'s 51-tool code-analysis MCP, `serena` LSP, `browser-use` CDP), scoped strictly to `run_dir` / `harness_home` across all 4 harnesses (`claude`, `codex`, `agy`, `dsh`) without touching global dotfiles.

*(Legacy `[gate]`, bare `loop`/`while`, and bare `## Hooks` remain 100% backward compatible and auto-normalize on `agenv flow format`.)*

### Example `FLOW.md` ([flows/dev-ship-loop.flow.md](flows/dev-ship-loop.flow.md) — ~180 Tokens)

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

- **Full-Screen View-First Studio (`100vw × 100vh`)**: Clean light-first dot-grid canvas (with Dark mode toggle), cursor-centered zoom, drag pan, multi-viewport auto-fit, distinct left-bar accents for `AGENT`, `WORKFLOW`, and `TOOL · GATE/LOOP/HOOK/MCP`, plus 5-domain pills.
- **Select-First `Edit` Drawer (Hidden by Default)**: Click `Edit` in the top-right pill to edit using embedded catalog dropdowns (`#agenv-flow-catalog`) — pick `Agent | Workflow | Tool`, Domain, Recipe, `@Role`, Gate/Loop/Hook presets with minimal typing, test triggers in the built-in Simulator, and export byte-for-byte lossless `.flow.md` or `.html`.

---

## 5. Built-in 5-Domain Catalog (`15/15 verified_live` + `2` MCP Tools) & Unique `agenv` Isolation

Every external upstream repo below is **pinned to a real 40-char Git SHA** and wrapped with **4-harness subagent compilation (`claude` / `agy` / `codex` / `dsh`), role-split read-only vs writable firewalls, isolated `.venv`/shims, ephemeral worktrees, OS kernel sandboxing, and SHA-256 verification** — capabilities none of these upstream projects provide natively:

| Domain | # | Canonical 4-Level Coordinate | Source & Materialized Upstream Assets | What `agenv` Adds Beyond Upstream |
|---|---|---|---|---|
| **`plan`** | 1 | `plan::local::brainstorm::main` | Local atomic `[agent]` (`brainstorm`, ro) | Read-only architectural planning in isolated worktree across all 4 harnesses. |
| **`build`** | 2 | `build::local::coder::main` | Local atomic `[agent]` (`coder`, rw) | Minimal verified implementation with `tests/**` read-only + SHA-256 locked. |
| | 3 | `build::local::debugger::main` | Local atomic `[agent]` (`debugger`, rw) | Root-cause surgical bug repair with frozen tests & deterministic verify. |
| | 4 | `build::openautocoder::agentless::main` | `OpenAutoCoder/Agentless` (`5ce5888b...`, 4 upstream modules) | Splits into 3-phase firewall (`localizer[ro] -> repairer[rw] -> validator[ro]`) + Seatbelt/`bwrap` + 4 harnesses (5/5 SWE parity, 0 source-repo edits). |
| | 5 | `build::local::smoke-refactor::main` | Local atomic `[agent]` (`worker`, rw) | Tier-0 cross-harness anti-tamper & sandbox verification fixture. |
| **`optimize`** | 6 | `optimize::dagroup-pku::researchboost::main` | `DAGroup-PKU/ResearchBoost-Agent` (`f55512ba...`, 6 upstream `SKILL.md` cards + `numerics/` + 4-Gate judge) | Cross-OS Seatbelt/`bwrap`/Docker firewall, host-only `task/final-evaluation` marker, dual SHA-256 judge lock, 4-harness subagents (`13.6x–38.4x`, `N1`). |
| | 7 | `optimize::local::researchboost::asm-opt` | Derived branch (`lineage.parent = researchboost`, isolated `envs/researchboost--asm-opt`) | Swaps PyTorch/GPU optimization for x86-64 AVX2+FMA (`34.9x`) & Apple Silicon NEON `fmla` (`12.6x`) while inheriting Frozen Judge & lineage drift tracking. |
| | 8 | `optimize::nvlabs::nanolize::main` | `NVlabs/nanolize` (`7924214e...`, pip CLI + `nanolize` shim + 51-tool MCP + 0600 credential shim) | Zero-global `XDG_CACHE_HOME`/`CODEX_HOME`, 0600 secret isolation, 4-harness compilation, deterministic verify (`-51.7%` to `-58.6%` tokens, `3/3` checks). |
| | 9 | `optimize::codelion::openevolve::main` | `codelion/openevolve` (`a183518d...`, `openevolve-run` shim + native engine driver + 3 upstream prompts) | Fail-closed SHA-256 lock on `evaluator.py`/`bench/**`, OS sandbox around `--engine native` MAP-Elites, independent RO `evaluator_auditor` (`20.8s`, score `23,598.82`). |
| **`verify`** | 10 | `verify::local::verifier::main` | Local atomic `[agent]` (`verifier`, ro) | Independent read-only diff/test certification & built-in Flow NL judge. |
| | 11 | `verify::local::deep-code-review::main` | Local 3-role `[workflow]` (`triage`, `reviewer`, `fixer`) | `triage(ro) -> reviewer(ro) -> fixer -> reviewer(ro)` with frozen tests (4/4 harnesses live verified). |
| | 12 | `verify::codium-ai::pr-agent::main` | `Codium-ai/pr-agent` (`c5af43a1...`, `pr-agent` CLI shim + 4 upstream TOML prompt suites) | Offline local-diff review without GitHub tokens, RO `reviewer` vs RW `improver` split in isolated worktree across 4 harnesses. |
| | 13 | `verify::trailofbits::trailofbits-skills::main` | `trailofbits/skills` (`c8b88217...`, 9 upstream security `SKILL.md` cards) | Upstream is Claude-plugin-only; `agenv` compiles all 9 cards to **all 4 harnesses** on `ro-snapshot` with RO `auditor -> triage` split. |
| **`research`** | 14 | `research::stanford-oval::storm::main` | `stanford-oval/storm` (`fb951af7...`, `knowledge_storm` pkg + native 2-phase `STORMWikiRunner` driver) | Phase 1 → SHA-256 frozen evidence/outline → Phase 2 writer (`14 citations`), redirects `$HOME/.storm_local_cache` & `HF_HOME` into sandbox (`0` host pollution). |
| | 15 | `research::sakanaai::ai-scientist-v2::main` | `SakanaAI/AI-Scientist-v2` (`e248f3b4...`, 6 upstream protocol & config artifacts) | 4-phase firewall (`ideator -> experimenter -> writer -> reviewer(ro)`) freezing `data/` & `logs/` and hiding `ideation_scratch/` from blind reviewer. |

Reusable MCP servers live under [`tools/`](tools/README.md):
- **`serena`** (`tools/serena`, `oraios/serena` @ `09b14b9b...`): LSP semantic navigation & editing MCP server with isolated `SERENA_HOME` and 4-harness lossless MCP config restore.
- **`browser-use`** (`tools/browser-use`, `browser-use/browser-use` @ `8e6a1c11...`): Scoped CDP browser automation & QA MCP server with telemetry disabled and dedicated workspace cleanup.

---

## 6. Supported Harnesses (4/4 Live-Verified) & Complete CLI Tooling

| Harness | ID | Native Subagent Mechanism & Auto-Bridge | Project-Local Entrypoints | Live Multi-Stage Proof (`agenv run agentless`, Seatbelt + `deepseek-flash`) | Host Dotfiles Touched |
|---|---|---|---|---|---|
| **Antigravity CLI** | `agy` | `invoke_subagent` + auto-managed `GeminiToChatBridge` | `.agents/skills/agenv/SKILL.md`, `.agents/agents/agenv-runner*/agent.md` | **PASS** (`83.90s`, `tampered=[]`) | **None** (`~/.gemini` untouched) |
| **DeepSeek Harness** | `dsh` | Cordis presets (`--patch .dsh/agenv-runner.yml`) + native API | `.dsh/skills/agenv/SKILL.md`, `.dsh/agenv-runner.yml`, `AGENTS.md` | **PASS** (`146.78s`, `tampered=[]`) | **None** (`~/.dsh` untouched) |
| **Claude Code** | `claude` | Native Agent Tool (`agenv-runner` / `agenv-runner-ro`) + isolated `HOME` | `.claude/skills/agenv/SKILL.md`, `.claude/agents/agenv-runner*.md` | **PASS** (`159.16s`, `tampered=[]`) | **None** (`~/.claude` untouched) |
| **OpenAI Codex CLI** | `codex` | `spawn_agent` + auto-managed `ResponsesToChatBridge` | `.codex/skills/agenv/SKILL.md`, `.codex/agents/agenv-runner*.toml` | **PASS** (`286.38s`, `tampered=[]`) | **None** (`~/.codex` untouched) |

### CLI & Main-Agent Tooling Reference (All Commands Support `--json`)

| Category | Commands | Purpose |
|---|---|---|
| **Bootstrap & Health** | `agenv quickstart` · `agenv init` · `agenv doctor` · `agenv status` | Zero-pollution project-local bootloader install for 4 harnesses, OS sandbox kernel probe, project dashboard. |
| **Environments & Locks** | `agenv env create/list/inspect/rm/activate/deactivate/export` · `agenv project init` · `agenv sync [--frozen]` | Conda-style isolated `.venv`s & shims under `$AGENV_HOME/envs/` (derivative branches namespaced to prevent collisions), deterministic `agenv.lock.json`. |
| **Profiles & Bridges** | `agenv profile add/list/use/check/rm` · `agenv bridge responses` · `agenv bridge gemini` | Safe non-secret routing profiles (stores env var *names* only) + loopback protocol translators (auto-managed by `agenv run --auto-bridge`). |
| **Discovery & Lineage** | `agenv registry` · `agenv playbook <ref>` · `agenv roles <ref>` · `agenv derive` · `agenv lineage` · `agenv sync-check` · `agenv rebase` | Browse the 5-domain catalog, inspect playbooks, derive & rebase domain variants without duplicating upstream repos. |
| **Self-Authoring** | `agenv recipe new <name> [--from-repo <url>] [--readonly] [--install]` · `agenv recipe validate <dir>` · `agenv recipe add/list/rm` | Scaffold, auto-SHA-pin, validate, and install new isolated agents (by short name or 4-level coord) directly into the registry & HTML Studio. |
| **Composable Flows** | `agenv flow validate/format/render/decompile/compile/run` | Validate/format `FLOW.md`, render/decompile the draw.io HTML Studio, compile 4-harness Main-Agent protocols, run shared-worktree flows. |
| **Execution & Landing** | `agenv run <ref> [--engine playbook\|native]` · `agenv apply <run_id> [--check] [--branch <name>]` · `agenv prepare` · `agenv freeze` · `agenv exec` · `agenv verify` · `agenv inspect-run` · `agenv finish --cleanup` | One-command DAG/native execution, fail-closed verified patch landing (`agenv apply`), or fine-grained subagent lifecycle primitives (`prepare -> freeze -> exec -> verify -> finish`). |

---

## 7. Real-Machine Benchmark & Stress-Test Summary

Full methodology, logs, and exact telemetry live in [docs/benchmarks/MACOS_LIVE_AB_REPORT.md](docs/benchmarks/MACOS_LIVE_AB_REPORT.md) and [docs/benchmarks/AB_BENCHMARK_REPORT.md](docs/benchmarks/AB_BENCHMARK_REPORT.md).

| Live Verification (macOS Seatbelt / Linux `bwrap`, DeepSeek `deepseek-flash`) | Arm A (Raw Upstream / Unisolated) | Arm B (`agenv` Isolated) | Result |
|---|---|---|---|
| **5-Bug Multi-File SWE Suite** (`agentless_5bug_suite.py`) | **5/5 PASS** (mutated all 5 repos in-place) | **5/5 PASS** (`Seatbelt`, `5/5` `tampered=[]`, `5/5` source repos untouched) | **100% pass-rate parity + zero tampering/mutation** |
| **OpenEvolve True Engine** (`openevolve-run`, 3 iters) | `PASS`, `25.14s`, `score=18,376.61` | **`PASS`, `20.79s`, `score=23,598.82`** (`--engine native`, frozen `evaluator.py`) | Higher score, faster wall time, locked evaluator |
| **STORM True Engine** (`STORMWikiRunner`) | `PASS`, `224.80s`, `634w` (unfrozen) | **`PASS`, `201.14s`, `14 citations`** (`--engine native`, frozen Phase 1, `0` `~/.storm_local_cache`) | Grounded citations + zero host pollution |
| **ResearchBoost-Agent** (CPU MLP, 4-Gate A-B-A) | `PASS`, `38.41x`, `N1`, `$1.11` | `PASS`, `13.63x`, `N1`, **`$0.57` (-48.7% cost)**, 26 frozen files | Equivalent `N1` 4-Gate + half cost |
| **NVlabs/nanolize** (`capability_project`, Linux `bwrap`) | `PASS` (`3/3`), `-66.34%` tokens | `PASS` (`3/3`), `-51.67%` tokens, 4-role firewall, 0 repo edits | Full 4-role firewall fidelity |
| **Composable `agenv flow run` Live E2E** (all 3 pillars) | — | **`PASS` (`72.18s`)**: `brainstorm` → `gate::freeze` → `[tool] loop(coder)` → real `git diff` `[tool] hook` (`verifier`) → `gate::verify` | 6 checkpoints, 0 tampering, clean source repo |
| **2nd-Level `workflow -> workflow` Chaining** (`./sub-repair.flow.md` → `deep-code-review`) | — | **`PASS` (`446.03s`, Seatbelt)**: shared worktree, `7` checkpoints, `+9/-7` (`1` file), `gate::verify` PASS | Nested `.flow.md` + 4-stage built-in workflow chained cleanly |
| **`[tool] loop` + `when: tests_failed` + Real `main_agent:` LLM Judge + Rollback** | — | **`PASS` (`161.05s` + `17.71s`)**: conditional `debugger` fired, read-only LLM judge verified both `until` & `[tool] hook`, explicit `gate::rollback` restored `diff_lines=0` | Full deterministic + real LLM judge + rollback loop verified live |
| **Track A (`agenv flow compile`) + External GitHub Self-Authoring (`github:hukkin/tomli`)** | — | **`PASS` (`claude` + Seatbelt)**: Main Agent ran compiled flow AND scaffolded/SHA-pinned (`43a86ade...`)/validated/installed/ran `verify::hukkin::tomli-checker::main` | End-to-end Main-Agent autonomy, `0` host repo edits (`0.84 CNY` across all 5 stress tests) |

---

## 8. Security Model, Docs & Development

- **Threat model & honest boundaries**: [SECURITY.md](SECURITY.md)
- **Quickstart & per-harness 1-prompt onboarding**: [QUICKSTART.md](QUICKSTART.md)
- **Add a new Harness Adapter (Cursor / Windsurf / OpenCode / Gemini CLI)**: [docs/ADAPTER_GUIDE.md](docs/ADAPTER_GUIDE.md)
- **Contributing & Development**: [CONTRIBUTING.md](CONTRIBUTING.md) · [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) · [CHANGELOG.md](CHANGELOG.md)

```bash
# Offline developer verification (0 LLM API cost — 559+ tests, ruff clean)
uv sync --dev
uv run ruff check .
uv run pytest tests/unit tests/integration -q
```
