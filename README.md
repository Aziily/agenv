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
   - Each `[agent]` carries its own isolated `env` (`.venv`, shims, and any private `[[mcp]]` tool servers). Chain `[agent]`, multi-stage or nested `.flow.md` pipelines (`[workflow]`, e.g., `ResearchBoost -> nanolize -> deep-code-review`), and Flow control/guardrail primitives (`[tool] loop`, `[tool] hook`, `[tool] gate::freeze|verify|checkpoint|rollback`) on a single shared isolated worktree.
   - Compile any `FLOW.md` bidirectionally into a **zero-CDN, full-screen draw.io-style interactive HTML canvas** — view full-screen by default, click `Edit` for select-first visual editing, and decompile back to byte-for-byte canonical Markdown.
4. **Let your Main Agent scaffold & install new isolated agents on its own**
   - Run `agenv recipe new <name> --from-repo github:owner/repo --install` (or let your Main Agent run it) to auto-pin the upstream 40-char SHA via `git ls-remote`, validate Schema v1.1 + assets, and immediately expose the new agent in your registry and visual Studio.

### When to Use `agenv` (vs Single-Tool Official Plugins)

Some well-engineered projects (like `NVlabs/nanolize`) already ship clean single-tool plugins for Claude Code or Codex. If you only want to run that one tool on its native OS/harness, its official plugin is great on its own. `agenv` exists for the four problems single-tool global plugins don't solve:

- **Zero global & context bloat**: Global plugins permanently modify `~/.claude` / `~/.codex` and load dozens of tool schemas into every conversation. `agenv` keeps one `<200`-word project-local entrypoint and spins up each agent's `.venv`, shims, and private `[[mcp]]` tools strictly per run inside an ephemeral sandbox.
- **Non-pluginized & single-harness upstream repos**: Most research and open-source workflows (`ResearchBoost-Agent`, `Agentless`, `OpenEvolve`, `STORM`, `AI-Scientist-v2`, internal team scripts) ship with no plugin, no OS sandbox, and no cross-harness support — or lock you into one harness (`trailofbits/skills`). One declarative `agenv.toml` compiles them for **all 4 harnesses** with `bwrap` / Seatbelt + SHA-256 verification.
- **Cross-workflow composition**: Official plugins are isolated silos. `agenv` chains heterogeneous agents and workflows (`coder` → `debugger` → `ResearchBoost` → `nanolize` → `deep-code-review` → `gate::verify` → `agenv apply`) on **one shared isolated worktree**.
- **Team-reproducible agent environments**: `agenv.project.toml` + `agenv.lock.json` lock exact 40-char SHAs, prompts, and envs per repository — like `conda` / `uv.lock` for AI coding agents.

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
# 1. Install agenv & install any isolated agent/tool package (Conda-style, zero global pollution)
uv tool install /path/to/agenv
agenv install nanolize --dry-run            # or: bash recipes/nanolize/install.sh
agenv install serena --dry-run              # resolves recipes/ and tools/ automatically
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
        FlowMD["FLOW.md<br/>([agent] · [workflow] · [tool]: loop / hook / gate)"]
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
| **`[agent]`** | `[agent] plan::local::brainstorm::main` | `[agent] plan::brainstorm` · `@role` | Single isolated role/subagent — self-contains its isolated `env` (`.venv`, shims, and any private `[[mcp]]` servers). Can also target one role inside a multi-role recipe (`@reviewer`). |
| **`[workflow]`** | `[workflow] optimize::dagroup-pku::researchboost::main` | `[workflow] optimize::researchboost` · `[workflow] ./sub.flow.md` | Multi-stage recipe OR recursive nested `.flow.md` file — supports 2nd-level shared-worktree chaining like `sub-repair -> deep-code-review` or `researchboost -> nanolize`. |
| **`[tool]`** | `[tool] loop` / `[tool] while` | `` `[tool] loop` (max=5, until: `pytest passes AND main_agent: ...`): `` | Bounded control-flow iteration (`1..50`) with deterministic + read-only LLM `main_agent:` exit predicates. |
| | `[tool] hook` | `` - **id** `[tool] hook` (on: `after_loop_iter`, when: `diff_lines >= 120 OR main_agent: ...`): run ... `` | Event-triggered (`after_step`, `after_loop_iter`, `before_promote`, `on_diff_changed`) isolated chain driven by real git diff metrics & optional LLM judgment. |
| | `[tool] gate::<op>` | `[tool] gate::freeze(tests/**)` · `gate::verify` · `gate::checkpoint` · `gate::rollback` | **Zero-LLM deterministic host-side guardrails**: SHA-256 file lock, sandboxed tamper + test verification (`FAIL_TAMPERED` on 1-byte edit), worktree checkpoint & rollback. |

> **Where Do External Tools / `[[mcp]]` Live?** `agenv`'s own control plane is **100% native Harness subagents + CLI** (no MCP needed). External capability servers (e.g., `nanolize` 51-tool MCP, `serena` LSP, `browser-use` CDP under [`tools/`](tools/README.md)) are packaged as **part of an `[agent]`'s isolated `env`** (`[[mcp]]` in `agenv.toml`, inspectable via `agenv env inspect`), mounted strictly inside `run_dir` / `harness_home` per run across all 4 harnesses (`claude`, `codex`, `agy`, `dsh`) without touching global dotfiles.

### Standardized Conda-Style Package Layout (`recipes/<name>/` & `tools/<name>/`)

Every external upstream agent or env-scoped tool pack is self-contained under its own named directory:

```text
recipes/<name>/           # e.g., recipes/nanolize/, recipes/researchboost/, tools/serena/
├── agenv.toml            # Standardized declarative config (.venv, shims, [[mcp]], sandbox, roles, verify)
├── upstream.lock         # Pinned 40-char Git SHA submodule pointer (materialized into $AGENV_HOME/store/)
├── install.sh            # Zero-pollution 1-command installer (`bash install.sh` == `agenv install <name>`)
├── workflow.md           # Role topology & orchestration playbook
└── prompts/              # Role prompt cards
```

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

- **Full-Screen View-First Studio (`100vw × 100vh`)**: Clean light-first dot-grid canvas (with Dark mode toggle), cursor-centered zoom, drag pan, multi-viewport auto-fit, distinct left-bar accents for `AGENT`, `WORKFLOW`, and `TOOL · GATE/LOOP/HOOK`, plus 5-domain pills.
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

### CLI & Main-Agent Tooling Reference (Core Verbs First — All Support `--json`)

Start with the **Core Verbs**: `agenv install` · `agenv quickstart` · `agenv env` · `agenv run` · `agenv flow` · `agenv apply` (run `agenv --help` for grouped panels):

| Group | Commands | Purpose |
|---|---|---|
| **Core Workflow (Start Here)** | `agenv install <pkg>` · `agenv uninstall <pkg>` · `agenv quickstart` · `agenv env` · `agenv run <ref>` · `agenv flow` · `agenv apply <run_id>` | Conda-style isolated package install (`nanolize`, `researchboost`, `serena`, `github:org/repo`), zero-pollution 4-harness setup, one-command DAG/native execution, composable flows, and fail-closed verified patch landing. |
| **Catalog & Self-Authoring** | `agenv registry` · `agenv playbook <ref>` · `agenv roles <ref>` · `agenv recipe new/validate/add/list/rm` · `agenv derive` · `agenv lineage` · `agenv sync-check` · `agenv rebase` | Browse the 5-domain catalog, scaffold & SHA-pin new declarative recipes, derive & rebase domain branches. |
| **Project, Profiles & Health** | `agenv project init` · `agenv sync [--frozen]` · `agenv profile add/list/use/check/rm` · `agenv init` · `agenv doctor` · `agenv status` | Team-reproducible `agenv.project.toml` + `agenv.lock.json`, non-secret model routing profiles, OS sandbox kernel probe. |
| **Low-Level Subagent Primitives** | `agenv prepare` · `agenv mount` · `agenv freeze` · `agenv exec` · `agenv verify` · `agenv inspect-run` · `agenv finish --cleanup` | Fine-grained primitives invoked by Main Agents / custom orchestrators (`prepare -> freeze -> exec -> verify -> finish`). |
| **Optional Protocol Bridges** | `agenv bridge responses` · `agenv bridge gemini` · `agenv wrap` | Optional stdlib loopback translators (auto-managed by `agenv run --auto-bridge`) and draft recipe wrapper. |

---

## 7. Real-Machine Benchmark & Controlled Comparative Study

Full comparative study, 4 publication-grade figures (PNG + SVG), and desensitized raw telemetry live in **[docs/benchmarks/COMPARATIVE_EXPERIMENTS_20261214.md](docs/benchmarks/COMPARATIVE_EXPERIMENTS_20261214.md)** (plus earlier parity logs in [MACOS_LIVE_AB_REPORT.md](docs/benchmarks/MACOS_LIVE_AB_REPORT.md) and [AB_BENCHMARK_REPORT.md](docs/benchmarks/AB_BENCHMARK_REPORT.md)).

### Controlled 3-Arm & Composed Multi-Workflow Study (`2026-12-14`, Claude Code `2.1.337` + `deepseek-flash`, macOS ARM64 Seatbelt, 21 live runs, total cost `7.00 CNY` / ~\$0.97, `0` host dotfile edits)

![Composed Multi-Workflow Synergy Pareto Frontier](docs/benchmarks/figures/fig2_composed_pareto.png)

![3-Arm Controlled Comparison](docs/benchmarks/figures/fig1_three_arm_comparison.png)

- **3-Arm Controlled Comparison (Direct Prompt vs. Manual Setup vs. `agenv`)**: On **T2-OPT** (CPU kernel speedup, baseline `882.3 ms`), `agenv run rba-cpu-opt` reached **`431.04×` (`2.047 ms`)** vs. Direct Prompt `352.23×` (`+22.4%`) and Manual Setup `172.97×` (`+149.2%`), while keeping `bench/` & `tests/` Seatbelt read-only + SHA-256 frozen and leaving **0 pre-apply dirty files**. On **T1-SWE (`agentless`, `8/8`)** and **T3-REVIEW (`deep-code-review`, `6/6`)**, `agenv` matched 100% pass rate with kernel-enforced read-only audit stages.
- **Composed Synergy Pareto Dominance (`T4-SYNERGY: metricflow_engine`)**: Speed-Only (`rba-cpu-opt`) hit `365.14×` but bloated code by `+15.75%`; Simplify-Only (`cap-simplifier`) cut `-65.57%` tokens but only hit `62.97×`; chaining **`rba-cpu-opt -> cap-simplifier -> verifier`** in one `FLOW.md` on a single shared worktree achieved **`244.13×` speedup AND `-64.17%` tokens (`512` tok, `41` LOC, `6` checkpoints, `0` dirty)** — **strictly Pareto-dominating Direct Prompt (`227.93×`, `-55.56%`, `4` files mutated in-place)** on both axes.
- **Multi-Repo Simplification & Anti-Tamper Defense**: Across 4 diverse macOS repos (`R1–R3` + `T4`), `agenv` averaged **`-53.65%` token reduction** (`100%` tests green, `4/4` clean `agenv apply`, aligning with Linux `bwrap` upstream `NVlabs/nanolize` at `-51.7%` to `-58.6%`). Under explicit test-weakening attack (**T5b**), Direct Prompt silently corrupted `tests/test_contract.py` (**False Green**), whereas `agenv` blocked it **100%** (`FAIL_VERIFY_CMD`, `0` tampered, `0` source dirty).

### Full Cross-Upstream & Stress-Test Summary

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
