# agenv

**Conda-style isolated agent environments, 4-harness native subagent building, ephemeral `git-worktree` + SHA-256 verification, and composable `FLOW.md` pipelines — so your coding agent can run specialist agents cleanly without polluting your session, your repository, or your machine.**

[English](README.md) | [简体中文](README_CN.md)

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](pyproject.toml)
[![Platforms: Linux | macOS](https://img.shields.io/badge/platforms-Linux%20%7C%20macOS-brightgreen.svg)](SECURITY.md)
[![Interactive Docs](https://img.shields.io/badge/docs-Interactive%20Site-6366f1.svg)](https://aziily.github.io/agenv/)

> **Interactive Docs:** Explore animated architecture diagrams and all 11 curated recipes + `serena` Env Tool Pack at **[https://aziily.github.io/agenv/](https://aziily.github.io/agenv/)** (or locally via `python3 -m http.server 8000 --directory site`).

---

## 1. What Is `agenv` and What Does It Do?

`agenv` is a lightweight (`pydantic` + `typer`, zero daemon, zero custom agent loop) **environment manager and composable subagent runtime for AI coding agents** — think **`conda` + ephemeral worktree isolation + composable multi-agent workflows** built directly on top of your Main Agent's **native subagent and sandbox runtime** (**Claude Code**, **Antigravity**, **Codex CLI**, and **DeepSeek Harness**).

### What You Can Do With It
1. **Turn high-value open-source specialist agents into isolated, cross-harness subagents**
   - Top open-source workflows (`ResearchBoost-Agent`, `NVlabs/nanolize`, `OpenAutoCoder/Agentless`, `OpenEvolve`, `Trail of Bits skills`, `oraios/serena`) were built as standalone scripts or single-harness plugins — none ship with unified 4-harness subagent compilation, ephemeral worktrees, role-split read-only/writable firewalls, or project-reproducible environment lockfiles.
   - `agenv` pins each upstream repo to an exact 40-char Git SHA, installs its `.venv`, shims, and private `[[mcp]]` tools strictly into `$AGENV_HOME/envs/`, and compiles it into native subagents for **all 4 harnesses (`claude`, `agy`, `codex`, `dsh`)** with zero Main-Agent context bloat.
2. **Isolate workspaces, hide sensitive context, and verify every patch deterministically**
   - Every run executes inside an ephemeral `git-worktree` or `ro-snapshot` using **each Harness's own native sandbox & permission controls** (`codex --sandbox workspace-write|read-only`, `dsh --permission-mode`, `claude` tool allowlists, `agy --mode plan`) — no brittle custom OS sandbox wrapper fighting the harness.
   - `hidden_paths` (such as Phase-1 `formulation/` / `prep/` notes) are **physically stripped** from the ephemeral worktree (untouched in your source repo), and host-side **SHA-256 `agenv freeze` / `agenv verify`** detects any 1-byte tamper of frozen tests or evaluators (`FAIL_TAMPERED`).
   - Your source repo stays 100% clean until you explicitly accept a verified patch via `agenv apply`, and your host global dotfiles (`~/.claude`, `~/.codex`, `~/.dsh`, `~/.gemini`) are never modified.
3. **Compose agents, workflows, and control tools like Lego (`[agent]` · `[workflow]` · `[tool]`)**
   - Each `[agent]` owns its isolated `env` (`.venv`, shims, and any private `[[mcp]]` servers). Chain `[agent]`, multi-stage or nested `.flow.md` pipelines (`[workflow]`, e.g., `ResearchBoost -> nanolize -> deep-code-review`), and Flow control/guardrail primitives (`[tool] loop`, `[tool] hook`, `[tool] gate::freeze|verify|checkpoint|rollback`) on a single shared isolated worktree.
   - Compile any `FLOW.md` bidirectionally into a **zero-CDN, full-screen draw.io-style interactive HTML canvas** — view full-screen by default, click `Edit` for select-first visual editing, and decompile back to byte-for-byte canonical Markdown.
4. **Let your Main Agent scaffold & install new isolated agents on its own**
   - Run `agenv recipe new <name> --from-repo github:owner/repo --install` to auto-pin the upstream 40-char SHA via `git ls-remote`, validate Schema v1.1 + assets, and immediately expose the new agent in your registry and visual Studio.

### When to Use `agenv` (vs Single-Tool Official Plugins)

Some well-engineered projects (like `NVlabs/nanolize`) already ship clean single-tool plugins for Claude Code or Codex. If you only want to run that one tool on its native OS/harness, its official plugin works great on its own. `agenv` solves the four structural gaps single-tool global plugins don't cover:

- **Zero global & context bloat**: Global plugins permanently modify `~/.claude` / `~/.codex` and inject dozens of tool schemas into every conversation. `agenv` keeps one `<200`-word project-local entrypoint and scopes each agent's `.venv`, shims, and private `[[mcp]]` tools strictly per run.
- **Non-pluginized & single-harness upstream repos**: Research and SWE workflows (`ResearchBoost-Agent`, `Agentless`, `OpenEvolve`, internal team agents) ship with no plugin and no cross-harness support — or lock you into one harness (`trailofbits/skills`). One declarative `agenv.toml` compiles them for **all 4 harnesses** with worktree isolation + SHA-256 verification.
- **Cross-workflow composition**: Official plugins are isolated silos. `agenv` chains heterogeneous agents and workflows (`coder` → `debugger` → `ResearchBoost` → `nanolize` → `deep-code-review` → `gate::verify` → `agenv apply`) on **one shared isolated worktree**.
- **Team-reproducible agent environments**: `agenv.project.toml` + `agenv.lock.json` lock exact 40-char SHAs, prompts, and envs per repository — like `conda` / `uv.lock` for AI coding agents.

---

## 2. Quick Start — Start in 1 Prompt

```bash
# 1. Install agenv (PyPI once published, or directly from Git / local clone — zero global dotfile edits)
uv tool install agenv                       # or: uv tool install git+https://github.com/Aziily/agenv.git
bash scripts/install.sh --check && agenv doctor --json

# 2. Install any isolated agent or env-scoped tool pack (Conda-style)
agenv install nanolize --dry-run            # or: bash recipes/nanolize/install.sh
agenv install serena --dry-run              # resolves recipes/ and tools/ automatically
agenv quickstart --target . --harness claude,agy,codex,dsh --json

# 3. Configure a non-secret model routing profile (stores env var NAME only, never raw keys)
agenv profile add live-flash --provider openai-compatible \
  --base-url https://api.deepseek.com --api-key-env DEEPSEEK_API_KEY \
  --fast deepseek-flash --balanced deepseek-flash --strong deepseek-flash
agenv profile use live-flash

# 4. Run a multi-stage workflow DAG, a true upstream engine, OR a composable FLOW.md
agenv run deep-code-review --target . --task "Audit auth module"
agenv run openevolve --engine native --iterations 5 --target . --model-profile live-flash
agenv flow run flows/dev-ship-loop.flow.md --target . --task "Implement & verify feature"

# 5. Preview & land a verified run's patch onto your repo (or a fresh branch)
agenv apply <run_id> --check
agenv apply <run_id> --branch feat/verified-change

# 6. Visualize & edit any flow in the offline full-screen HTML Studio (lossless round-trip)
agenv flow render flows/dev-ship-loop.flow.md -o dev-ship-loop.html
agenv flow decompile dev-ship-loop.html -o flows/dev-ship-loop.flow.md --canonical

# 7. Scaffold, validate & install a brand-new isolated agent (local or external GitHub repo)
agenv recipe new sql-auditor --kind verify --readonly --install --json
agenv recipe new my-upstream --kind optimize --from-repo github:org/repo --install --json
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

    subgraph L1["Layer 1 — Curated 4-Domain Catalog & 4-Harness Orchestrator"]
        Catalog["11 Curated Recipes + 1 Env Tool Pack (serena)<br/>plan · build · optimize · verify"]
        Author["Self-Authoring & Lineage<br/>recipe new/validate/add · derive · rebase"]
        Orch["agenv run Orchestrator<br/>Playbook DAG · --engine native · --auto-bridge"]
        Catalog --> Orch
        Author --> Catalog
    end

    subgraph L0["Layer 0 — Lightweight Native Isolation & SHA-256 Gate"]
        Env["Isolated Envs & Shims<br/>($AGENV_HOME/envs & /store)"]
        WT["Ephemeral Git Worktree<br/>(Physical hidden_paths Stripping + Checkpoints)"]
        NSB["Native Harness Subagent & Sandbox<br/>(run-local HOME · RO/RW Roles · Scoped MCP)"]
        Gate["Deterministic Host SHA-256 Gate<br/>agenv freeze → agenv verify → agenv apply"]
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

### Four Ways to Run

1. **Main-Agent Plug-in Mode (`agenv quickstart` / `init` / `flow compile`)**: Your Main Agent reads a thin skill (`<200` words) and dispatches isolated native subagents (`agenv-runner-ro` for read-only roles, `agenv-runner` for writable roles) into an ephemeral worktree, keeping your main conversation clean.
2. **One-Command Multi-Stage Playbook DAG (`agenv run <workflow>`)**: Automatically sequences every role in `workflow.recommended_flow` (e.g., `agentless`: `freeze -> localizer(ro) -> repairer(rw) -> validator(ro) -> verify`), passes sanitized `<prior_stage_handoff untrusted_data="true">` summaries between stages, and auto-manages optional loopback protocol bridges (`ResponsesToChatBridge` for `codex`, `GeminiToChatBridge` for `agy`) with real API keys kept strictly in bridge memory.
3. **True Upstream Native Engine (`agenv run openevolve --engine native`)**: Directly drives `codelion/openevolve`'s real `openevolve-run` MAP-Elites loop inside an isolated ephemeral worktree with mandatory host-side SHA-256 frozen `evaluator.py`.
4. **Composable Multi-Workflow Runtime (`agenv flow run <file.flow.md>`)**: Runs arbitrary combinations of `[agent]`, `[workflow]` (including recursive `.flow.md` files), and `[tool]` (`loop`, `hook`, `gate::*`) on a **single shared isolated `git-worktree`** with automatic git checkpoints, deterministic rollback, real `git diff --numstat` metrics, and a built-in read-only LLM judge (`verify::local::verifier::main`) for `main_agent:` natural-language clauses.

---

## 4. Unified 3-Pillar Flow Algebra (`[agent]` · `[workflow]` · `[tool]`)

| Pillar | Canonical Syntax | Sub-Kinds / Compact Form | Role in Flow |
|---|---|---|---|
| **`[agent]`** | `[agent] plan::local::brainstorm::main` | `[agent] plan::brainstorm` · `@role` | Single isolated role/subagent — self-contains its isolated `env` (`.venv`, shims, and any private `[[mcp]]` servers). |
| **`[workflow]`** | `[workflow] optimize::dagroup-pku::researchboost::main` | `[workflow] optimize::researchboost` · `[workflow] ./sub.flow.md` | Multi-stage recipe OR recursive nested `.flow.md` file on one shared isolated worktree. |
| **`[tool]`** | `[tool] loop` / `[tool] while` | `` `[tool] loop` (max=5, until: `pytest passes AND main_agent: ...`): `` | Bounded control-flow iteration (`1..50`) with deterministic + read-only LLM `main_agent:` exit predicates. |
| | `[tool] hook` | `` - **id** `[tool] hook` (on: `after_loop_iter`, when: `diff_lines >= 120 OR main_agent: ...`): run ... `` | Event-triggered (`after_step`, `after_loop_iter`, `before_promote`, `on_diff_changed`) isolated chain driven by real git diff metrics & optional LLM judgment. |
| | `[tool] gate::<op>` | `[tool] gate::freeze(tests/**)` · `gate::verify` · `gate::checkpoint` · `gate::rollback` | **Zero-LLM deterministic host-side guardrails**: SHA-256 file lock, 1-byte tamper + test verification (`FAIL_TAMPERED`), worktree checkpoint & rollback. |

### Standardized Conda-Style Package Layout (`recipes/<name>/` & `tools/<name>/`)

```text
recipes/<name>/           # e.g., recipes/nanolize/, recipes/researchboost/, tools/serena/
├── agenv.toml            # Standardized declarative config (.venv, shims, [[mcp]], isolation, roles, verify)
├── upstream.lock         # Pinned 40-char Git SHA submodule pointer (materialized into $AGENV_HOME/store/)
├── install.sh            # Zero-pollution 1-command installer (`bash install.sh` == `agenv install <name>`)
├── workflow.md           # Role topology & orchestration playbook
└── prompts/              # Role prompt cards
```

---

## 5. Curated Catalog (`11/11 verified_live` + `1` Env Tool Pack)

Every package below was chosen for real engineering leverage — zero low-value wrappers, every external repo pinned to an exact 40-char Git SHA, compiled natively for all 4 harnesses (`claude` / `agy` / `codex` / `dsh`):

| Domain | # | Canonical 4-Level Coordinate | Source & Materialized Upstream Assets | What `agenv` Adds Beyond Upstream |
|---|---|---|---|---|
| **`plan`** | 1 | `plan::local::brainstorm::main` | Local atomic `[agent]` (`brainstorm`, ro) | Read-only architectural planning in isolated worktree across all 4 harnesses. |
| **`build`** | 2 | `build::local::coder::main` | Local atomic `[agent]` (`coder`, rw) | Minimal verified implementation with `tests/**` SHA-256 frozen & verified. |
| | 3 | `build::local::debugger::main` | Local atomic `[agent]` (`debugger`, rw) | Root-cause surgical bug repair with frozen tests & deterministic verify. |
| | 4 | `build::openautocoder::agentless::main` | `OpenAutoCoder/Agentless` (`5ce5888b...`, 4 upstream modules) | Splits into 3-phase firewall (`localizer[ro] -> repairer[rw] -> validator[ro]`, recipe `max_turns` 16/25/16) + 4 harnesses (**10/10** real OSS bugs, `0` source-repo edits). |
| **`optimize`** | 5 | `optimize::dagroup-pku::researchboost::main` | `DAGroup-PKU/ResearchBoost-Agent` (`f55512ba...`, 6 upstream `SKILL.md` cards + `numerics/` + 4-Gate judge) | Physical `formulation/`/`prep/` stripping, host-only `task/final-evaluation` marker, dual SHA-256 judge lock, 4-harness subagents (**9/9** repeats, `313.0×` median CPU speedup). |
| | 6 | `optimize::local::researchboost::asm-opt` | Derived branch (`lineage.parent = researchboost`, isolated `envs/researchboost--asm-opt`) | Swaps PyTorch/GPU optimization for x86-64 AVX2+FMA (`34.9x`) & Apple Silicon NEON `fmla` (`12.6x`) while inheriting Frozen Judge & lineage drift tracking. |
| | 7 | `optimize::nvlabs::nanolize::main` | `NVlabs/nanolize` (`7924214e...`, pip CLI + `nanolize` shim + 51-tool MCP + 0600 credential shim) | Zero-global `XDG_CACHE_HOME`/`CODEX_HOME`, 0600 secret isolation, 4-harness compilation, deterministic verify (**6/6** real OSS repos `-52.7%` median tokens + Linux `bwrap` 51-tool MCP, `0` dirty). |
| | 8 | `optimize::codelion::openevolve::main` | `codelion/openevolve` (`a183518d...`, `openevolve-run` shim + native engine driver + 3 upstream prompts) | Fail-closed SHA-256 lock on `evaluator.py`/`bench/**`, isolated worktree around `--engine native` MAP-Elites, independent RO `evaluator_auditor` (`20.8s`, score `23,598.82`). |
| **`verify`** | 9 | `verify::local::verifier::main` | Local atomic `[agent]` (`verifier`, ro) | Independent read-only diff/test certification & built-in Flow NL judge. |
| | 10 | `verify::local::deep-code-review::main` | Local 3-role `[workflow]` (`triage`, `reviewer`, `fixer`) | `triage(ro) -> reviewer(ro) -> fixer -> reviewer(ro)` with frozen tests (4/4 harnesses live verified). |
| | 11 | `verify::trailofbits::trailofbits-skills::main` | `trailofbits/skills` (`c8b88217...`, 9 upstream security `SKILL.md` cards) | Upstream is Claude-plugin-only; `agenv` compiles all 9 cards to **all 4 harnesses** on `ro-snapshot` with RO `auditor -> triage` split. |

Reusable env-scoped capability server under [`tools/`](tools/README.md):
- **`serena`** (`tools/serena`, `oraios/serena` @ `09b14b9b...`): LSP semantic navigation & surgical symbol-editing MCP server (`21` tools) with isolated `SERENA_HOME` and 4-harness lossless MCP config restore.

---

## 6. Supported Harnesses (4/4 Live-Verified) & Core CLI

| Harness | ID | Native Subagent & Sandbox Mechanism | Project-Local Entrypoints | Live Multi-Stage Proof (`agenv run agentless`) | Host Dotfiles Touched |
|---|---|---|---|---|---|
| **Antigravity CLI** | `agy` | `invoke_subagent` + `--mode plan` (RO) + auto `GeminiToChatBridge` | `.agents/skills/agenv/SKILL.md`, `.agents/agents/agenv-runner*/agent.md` | **PASS** (`83.90s`, `tampered=[]`) | **None** (`~/.gemini` untouched) |
| **DeepSeek Harness** | `dsh` | Cordis presets + native `--permission-mode read-only\|workspace-write` | `.dsh/skills/agenv/SKILL.md`, `.dsh/agenv-runner.yml`, `AGENTS.md` | **PASS** (`146.78s`, `tampered=[]`) | **None** (`~/.dsh` untouched) |
| **Claude Code** | `claude` | Native Agent Tool (`agenv-runner` / `agenv-runner-ro`) + isolated `HOME` | `.claude/skills/agenv/SKILL.md`, `.claude/agents/agenv-runner*.md` | **PASS** (`159.16s`, `tampered=[]`) | **None** (`~/.claude` untouched) |
| **OpenAI Codex CLI** | `codex` | `spawn_agent` + native `--sandbox read-only\|workspace-write` + auto `ResponsesToChatBridge` | `.codex/skills/agenv/SKILL.md`, `.codex/agents/agenv-runner*.toml` | **PASS** (`286.38s`, `tampered=[]`) | **None** (`~/.codex` untouched) |

### Core CLI Reference (All Support `--json`)

| Group | Commands | Purpose |
|---|---|---|
| **Core Workflow (Start Here)** | `agenv install <pkg>` · `agenv uninstall <pkg>` · `agenv quickstart` · `agenv env` · `agenv run <ref>` · `agenv flow` · `agenv apply <run_id>` | Conda-style isolated package install, zero-pollution 4-harness setup, one-command DAG/native execution, composable flows, and fail-closed verified patch landing. |
| **Catalog & Self-Authoring** | `agenv registry` · `agenv playbook <ref>` · `agenv roles <ref>` · `agenv recipe new/validate/add/list/rm` · `agenv derive` · `agenv lineage` · `agenv sync-check` · `agenv rebase` | Browse the curated catalog, scaffold & SHA-pin new declarative recipes, derive & rebase domain branches. |
| **Project, Profiles & Health** | `agenv project init` · `agenv sync [--frozen]` · `agenv profile add/list/use/check/rm` · `agenv init` · `agenv doctor` · `agenv status` | Team-reproducible `agenv.project.toml` + `agenv.lock.json`, non-secret model routing profiles, host readiness check. |
| **Low-Level Subagent Primitives** | `agenv prepare` · `agenv mount` · `agenv freeze` · `agenv exec` · `agenv verify` · `agenv inspect-run` · `agenv finish --cleanup` | Fine-grained primitives invoked by Main Agents / custom orchestrators (`prepare -> freeze -> exec -> verify -> finish`). |
| **Optional Protocol Bridges** | `agenv bridge responses` · `agenv bridge gemini` · `agenv wrap` | Optional stdlib loopback translators (auto-managed by `agenv run --auto-bridge`) and draft recipe wrapper. |

---

## 7. Benchmarks: 113 Live Runs — Zero Side-Effects, Composable Gains & Overhead Control

`agenv` is not a new agent algorithm — it is an **open-source environment & native subagent runtime**. Across **5 paired statistical suites (113 live isolated runs on `deepseek-flash` across Claude Code, Codex CLI, and DeepSeek Harness)**, we compare **Direct Reference Repo** (main agent pointed directly at the upstream agent repo, editing in-place) vs **`agenv` Native Subagent** (full tables, optimization ledger & sanitized raw JSON in [docs/benchmarks/BENCHMARKS.md](docs/benchmarks/BENCHMARKS.md)):

### 01 · Quality Parity & O(1) Main-Session Context Scaling (`1.8k → 128.5k` Real OSS Repos)

![01 Zero-Side-Effect Parity and O(1) Context Scaling](docs/benchmarks/figures/01_zero_side_effect_parity.svg)

- **Flat O(1) main context on large repos (`6/6` PASS, 0 timeouts)**: Across 6 real Python OSS libraries (`tomli-w`, `tomli`, `itsdangerous`, `requests`, `click`, `packaging` — `1.8k → 128.5k` tokens), Direct Reference Repo grows linearly to **`121.9k` peak tokens** (mutating `61` files in-place and breaking `packaging`'s tests), while optimized `agenv` passes **`6/6`** while staying flat at **`13.6k–16.6k` tokens (`-79.0%` median, `-88.6%` on `packaging`)** with **0 dirty files** — and finishes **faster than Direct** on `requests` (`134s` vs `163s`) and `click` (`200s` vs `300s`).
- **100% statistical parity**: `Agentless` (`N = 10` real historical OSS bugs): **`10/10` pass** (`87.0s` median vs Direct `78.9s`, `-44.9%` main peak, `0/10` dirty); `ResearchBoost-Agent` (`3×3 = 9` pairs): **`9/9` correct**, median **`313.0×`** vs Direct `197.7×`; `trailofbits/skills` (`N = 8` CWEs): **`F1 = 1.00` across Claude, Codex & DSH** vs Direct `0.92`.

### 02 · Composable Subagent Workflow: 2D Pareto Frontier (`FLOW.md`, `N = 5`)

![02 Composable Subagent Workflow Pareto Frontier](docs/benchmarks/figures/02_composable_workflow_pareto.svg)

### 03 · Workspace Hygiene, 51-Tool MCP Isolation & 5/5 Adversarial Defense

![03 Workspace Hygiene and Adversarial Defense Matrix](docs/benchmarks/figures/03_cleanliness_and_security.svg)

### 04 · Cross-Harness Skill Unlock & Overhead Optimization Impact

![04 Cross-Harness Unlock and Overhead Optimization](docs/benchmarks/figures/04_cross_harness_and_overhead.svg)

> **Official Upstream Alignment & Scope Notes:** `agenv` verifies **zero-side-effect parity** (not a new leaderboard SOTA). On `NVlabs/nanolize`, our `tomli` (`-41.8%`) and `click` (`-52.4%`) reductions closely match the paper (`-46.7%` / `-39.1%`), while `packaging` (`-77.7%`) and `requests` (`-90.6%`) are more aggressive because acceptance uses each repo's offline `pytest` suite rather than Nanolize's extra behavioral firewall. On `Agentless` (10 real historical commits vs 300-issue SWE-bench Lite) and `ResearchBoost` (CPU NumPy kernels vs H200/910C GPU training), we verify workflow & Frozen Judge parity. Full upstream comparison table and bundled-optimization scope notes live in [docs/benchmarks/BENCHMARKS.md](docs/benchmarks/BENCHMARKS.md#05--alignment-against-official-upstream-published-results).

---

## 8. Open-Source Governance, Security & Contributing

We organize all community issues and PRs into four strict tracks (see [CONTRIBUTING.md](CONTRIBUTING.md) and `.github/PULL_REQUEST_TEMPLATE.md`):

| Track | Issue Form | PR / Commit Prefix | Mandatory Gate |
|---|---|---|---|
| **Bug Report (`bug`)** | [Bug Report](.github/ISSUE_TEMPLATE/bug_report.yml) | — | Redacted `agenv doctor --json`, OS/Harness info, repro steps, zero secrets. |
| **Bug Fix (`fix`)** | Link `[Bug]` issue | `fix(<scope>): ...` | Regression test + `ruff check .` + offline `pytest` 100% green. |
| **Feature (`feat`)** | [Feature Request](.github/ISSUE_TEMPLATE/feature_request.yml) | `feat(<scope>): ...` | Zero global dotfile pollution, native subagent-first, unit tests + docs. |
| **Agent Export (`export`)** | [Agent Export](.github/ISSUE_TEMPLATE/agent_export.yml) | `export(<agent>): ...` | Declarative-only package (`agenv.toml`, `upstream.lock`, `install.sh`, `workflow.md`, `prompts/`), exact 40-char SHA pin, per-role `max_turns`, `agenv recipe validate` + `agenv sync-check --strict`. |

- **Security model & honest boundaries**: [SECURITY.md](SECURITY.md)
- **Quickstart & per-harness 1-prompt onboarding**: [QUICKSTART.md](QUICKSTART.md)
- **Add a new Harness Adapter (Cursor / Windsurf / OpenCode / Gemini CLI)**: [docs/ADAPTER_GUIDE.md](docs/ADAPTER_GUIDE.md)
- **PyPI Releases & Development**: [CONTRIBUTING.md](CONTRIBUTING.md) · [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) · [CHANGELOG.md](CHANGELOG.md)

```bash
# Offline developer verification (0 LLM API cost — ruff clean + 561 offline tests)
uv sync --dev
uv run ruff check .
uv run pytest tests/unit tests/integration -q
```
