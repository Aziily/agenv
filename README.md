# agenv

Conda-style isolated environments and native subagent execution for specialist AI coding workflows — run upstream repos in ephemeral worktrees with host SHA-256 verification, zero global dotfile edits, and flat main-session context.

[English](README.md) | [简体中文](README_CN.md)

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](pyproject.toml)
[![Platforms: Linux | macOS](https://img.shields.io/badge/platforms-Linux%20%7C%20macOS-brightgreen.svg)](SECURITY.md)
[![Interactive Docs](https://img.shields.io/badge/docs-Interactive%20Site-6366f1.svg)](https://aziily.github.io/agenv/)
[![Benchmarks: 188 Live Runs](https://img.shields.io/badge/benchmarks-188%20Live%20Runs-059669.svg)](docs/benchmarks/BENCHMARKS.md)
[![Roadmap](https://img.shields.io/badge/roadmap-v0.2.x-10b981.svg)](docs/ROADMAP.md)

---

## Architecture Overview & 38s Demo

<p align="center">
  <img src="docs/assets/agenv-hero-flow.svg" alt="agenv architecture flow: harnesses into isolated agent environments, ephemeral worktree, OS sandbox and SHA-256 gate, upstream workflows, and verified diff landing" width="100%" />
</p>

<p align="center">
  <a href="https://aziily.github.io/agenv/#launch-demo">
    <img src="site/assets/agenv-launch-poster.png" alt="Watch the 38-second agenv 1080p walkthrough on the Docs Site" width="88%" />
  </a>
</p>

<p align="center">
  <a href="https://aziily.github.io/agenv/#launch-demo"><strong>▶ Watch 38s Walkthrough (1080p)</strong></a>
  &nbsp;·&nbsp;
  <a href="https://aziily.github.io/agenv/"><strong>Docs Site &amp; Workflow Studio</strong></a>
  &nbsp;·&nbsp;
  <a href="docs/benchmarks/BENCHMARKS.md"><strong>188-Run Benchmarks</strong></a>
  &nbsp;·&nbsp;
  <a href="docs/ARCHITECTURE.md"><strong>Architecture Guide</strong></a>
</p>

> Preview the static site and 1080p video (`site/assets/agenv-launch-demo.mp4`) locally with `python3 -m http.server 8000 --directory site`.

---

## News & Roadmap

- **[2026-12-17]** Completed **188 live benchmark runs + 3 native smokes** ([`benchmark_results_20261217.json`](docs/benchmarks/benchmark_results_20261217.json)) adding true 3-way comparisons (Official Upstream Repo vs `agenv` Subagent vs Direct Prompt on `deepseek-flash`) across `NVlabs/nanolize` (8/8 Table-1 repos, `-89.0%` peak context and `-48.0%` combined tokens vs official 51-tool plugin), `ResearchBoost-Agent` (6 tasks × 2 reps), and `codelion/openevolve` (3 tasks × 3 iters).
- **[2026-12-15]** Landed 4 runtime overhead optimizations (`agenv prepare --freeze`, 1,500-char `BOOT.md`, structured RO->RW handoff, recipe per-role `max_turns`), cutting `Agentless` median latency `-44.3%` (`156.2s -> 87.0s`) and large-repo combined tokens up to `-82.6%`.
- **[2026-12-14]** Added 3-pillar `FLOW.md` composition (`[agent]`, `[workflow]`, `[tool]` `loop`/`hook`/`gate::*`) and offline round-trip Draw.io HTML rendering (`agenv flow render` / `decompile`).
- **[2026-12-10]** Tagged `v0.1.0` with `$AGENV_HOME/envs/` isolation, 4 native harness adapters, 11 built-in recipes + `serena` MCP pack, and `agenv.project.toml` + `agenv.lock.json` lockfiles.

**Roadmap (`v0.2.x`)** *(full list in [docs/ROADMAP.md](docs/ROADMAP.md); `agenv` focuses on specialist capability workflows and has no plans to wrap generic coding agents)*:
- [ ] **New Harness Adapters**: `Cursor` and `OpenCode`
- [ ] **Registry & PyPI `0.2.x`**: env-scoped MCP registry (`tools/`), parallel `FLOW.md` branches, and signed OIDC PyPI releases

---

## Core Design & 188-Run Evaluation

Running specialist upstream repos (`NVlabs/nanolize`, `ResearchBoost-Agent`, `OpenEvolve`, `Agentless`, `trailofbits/skills`) directly inside a main coding session breaks down in practice: repo reads and 50-tool MCP plugins blow up the context window, failed attempts dirty dozens of files in-place (`374` dirty files across Official + Direct arms in our benchmarks), and tests or evaluators can be edited silently.

`agenv` (`pydantic` + `typer`, no daemon, no custom LLM loop) puts each specialist in its own `$AGENV_HOME/envs/` environment, runs it via native subagents inside an ephemeral worktree, and checks frozen files with host-side SHA-256 before `git apply`. All 188 live runs below use `deepseek-flash` and report both **main peak context** and **combined total tokens** honestly ([full dataset](docs/benchmarks/benchmark_results_20261217.json)).

### Part 1 · Context Isolation & Honest Token Overhead

![Part 1: Context Isolation and Honest Token Accounting](docs/benchmarks/figures/01_context_isolation.svg)

Across 10 Python OSS repos (`1.8k -> 128.5k` tokens, `70.7x` gradient, covering 8/8 pure-Python `NVlabs/nanolize` Table-1 repos):

- **Main-session context stays flat**: Direct Prompt climbs to `184.6k` on `tqdm` and `121.9k` on `packaging` (breaking tests, `9/10` pass, `105` dirty files). Loading the official `nanolize` 51-tool plugin in-session pushes main peak context to `133.4k` median (`239.1k` max on `click`). `agenv` holds main peak context flat at **`13.8k` median** (`13.0k–25.5k`, **`-77.3%`** vs Direct, **`-89.0%`** vs Official Plugin, up to `-91.6%` on `tqdm`), passes **`10/10`**, and leaves **`0` dirty files**.
- **Honest combined token accounting (main + subagent, input + output)**: Isolating `nanolize`'s 51 MCP tools into a subagent cuts combined total tokens **`-48.0%`** vs the Official Plugin (`1.43M` vs `2.75M` median on the 8 Table-1 repos). Against bare Direct Prompt (no plugin, in-place edits), subagent delegation spends more combined total tokens because each subagent starts with a clean window: `1.24M` vs `0.56M` across the 10 repos (where Direct failed `packaging`), and `231k` vs `148k` (Official) / `134k` (Direct) on `ResearchBoost-Agent`.

### Part 2 · Upstream Consistency — Fair 3-Way Comparison

![Part 2: Fair 3-Way Comparison on deepseek-flash](docs/benchmarks/figures/02_upstream_3way.svg)

Isolating upstream specialist repos into subagents reproduces upstream behavior without letting heavy plugin schemas inflate every turn of the main session. All three arms ran on identical tasks with `deepseek-flash` (`three_way_summary` in [`benchmark_results_20261217.json`](docs/benchmarks/benchmark_results_20261217.json)):

| Upstream Repo & Scope | Metric | Official Upstream Repo | `agenv` Subagent | Direct Prompt |
|---|---|---|---|---|
| **`NVlabs/nanolize`**<br/>8/8 Table-1 pure-Python repos<br/>*(Paper: `-47.1%` med / `-46.5%` mean)* | Compression (med) / Pass<br/>Main Peak Context (med / max)<br/>Combined Total Tokens (med)<br/>Dirty Files / Main MCP Bloat | `-45.5%` · `8/8`<br/>`133.4k` / `239.1k`<br/>`2.75M`<br/>`86` dirty · `51` MCP | **`-52.0%`** · **`8/8`**<br/>**`14.7k`** / **`25.5k`**<br/>**`1.43M`** (`-48.0%` vs Off)<br/>**`0`** dirty · **`0`** MCP | `-45.7%` · `7/8` *(failed `packaging`)*<br/>`80.2k` / `184.6k`<br/>`0.93M`<br/>`96` dirty · `0` MCP |
| **`ResearchBoost-Agent`**<br/>6 tasks × 2 reps (`verify_rba_accept_gate`) | Speedup (across-task med)<br/>Main Peak Context (med)<br/>Combined Total Tokens (med)<br/>Dirty Files / `formulation/` | **`574.6x`** *(in-place)*<br/>`25.2k`<br/>`148k`<br/>`28` dirty · not stripped | `328.5x` *(`formulation/` stripped)*<br/>**`17.1k`**<br/>`231k`<br/>**`0`** dirty · physically stripped | `193.3x`<br/>`23.5k`<br/>`134k`<br/>`20` dirty · not stripped |
| **`codelion/openevolve`**<br/>3 tasks × 3 iters (`openevolve-run`) | Score (med) / Verify<br/>Main Peak Context (med)<br/>Combined Total Tokens (med)<br/>Dirty Files / Wall-Clock | `38.1` · `3/3`* *(no gate)*<br/>`4.5k`<br/>`26k`<br/>`6` dirty · `42.9s` | **`50.5`** · `2/3` PASS* *(fail-closed)*<br/>**`0`** (`4.4k` engine)<br/>`31k`<br/>**`0`** dirty · `53.6s` | **`82.1`** · `3/3`<br/>`40.0k`<br/>**`516k`** (`17x` tokens)<br/>`3` dirty · `145.9s` |

*Trade-offs and caveats:*
- **`nanolize` on macOS**: `bwrap` is a Linux kernel namespace tool; without Linux or Docker, `nanolize`'s unattended 4-role `bwrap` runner cannot spawn namespaces, so the Official arm runs its live `.claude-plugin` + 51-tool MCP server in-session (our Linux Docker run covers 6 additional `bwrap` runs with `0` dirty files).
- **`ResearchBoost-Agent`**: The Official arm runs in-place without worktree isolation, without stripping `formulation/`, and without host SHA-256 verification; host CPU load during official fixture builds also slightly raised `baseline_ms` (absolute `final_ms` per task is in [docs/benchmarks/BENCHMARKS.md](docs/benchmarks/BENCHMARKS.md)).
- **`openevolve`**: On `oe_knn_pairwise`, `deepseek-flash` hit its 4,096-token output cap inside `openevolve-run` on both Official CLI and `agenv` native (`rc=1`, `30.6k` tokens): Official CLI left dirty config/output dirs at unmodified baseline score `20.0`, while `agenv` failed closed (`verify=FAIL`, `0` dirty). Direct interactive Claude Code scored highest (`82.1`) by spending `~17x` more total tokens (`516k` vs `31k`) and `2.7x` longer wall-clock time.

### Part 3 · Composable Workflows (`FLOW.md`)

![Part 3: Composable FLOW.md Pipelines](docs/benchmarks/figures/03_flow_composition.svg)

`FLOW.md` chains specialists on **one shared ephemeral worktree** using three primitives:
- `[agent] <coord>` — isolated single-role subagent with its own `.venv`, shims, and private `[[mcp]]`.
- `[workflow] <coord | ./sub.flow.md>` — multi-stage recipe or nested flow.
- `[tool]` — `loop (max=N, until: ...)`, `hook (on: after_step|after_loop_iter, when: diff_lines >= N)`, and zero-LLM host gates `gate::freeze` / `gate::verify` / `gate::checkpoint` / `gate::rollback`.

| Benchmark Suite | Arm | Joint Goal Met | Median Speedup | Median Shrink | Main Peak | Combined Tokens | Dirty Files | Wall-Clock |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| **Part A · Compact** (`6` `~5k`-tok pkgs × `4` arms) | `Speed Only` (RBA) | `0 / 6` | `127.8x` | `-6.1%` | `14.2k` | `121k` | `0` | `43.0s` |
| | `Shrink Only` (Nanolize) | `0 / 6` | `0.65x` | `-59.4%` | `14.4k` | `150k` | `0` | `68.1s` |
| | `Direct Combined` (in-place) | `6 / 6` | **`153.0x`** | **`-65.7%`** | `25.5k` | **`74k`** | `42` | **`28.5s`** |
| | `agenv FLOW` (2-stage) | `6 / 6` | `112.7x` | `-58.6%` | **`17.3k`** | `358k` | **`0`** | `135.3s` |
| **Part C · Realistic** (`4` `~24k`-tok, `20`-file svcs: `Sec -> Speed -> Shrink`) | `Direct Combined` (in-place) | `4 / 4` | `54.1x` | `-82.7%` | `32.5k` | **`200k`** | `67` | **`35.6s`** |
| | **`agenv` 3-Stage `FLOW.md`** | **`4 / 4`** | **`170.2x`** (`3.15x` faster) | **`-83.6%`** | **`18.7k`** (`-42.3%`) | `402k` | **`0`** | `104.1s` |

Single specialists fail coupled goals (`0/6`). On tiny `~5k`-token packages, one-shot `Direct Combined` fits everything in one window and finishes faster (dirtying `42` files). Once codebases reach realistic multi-module size (`~24k` tokens, 20 files, 3 coupled constraints), separating security, speedup, and shrinking into checkpointed subagents beats Direct by `3.15x` on speedup (`170.2x` vs `54.1x`) and `-42.3%` on main peak context with `0` dirty files, at the cost of `2x` combined tokens (`402k` vs `200k`) and `104.1s` vs `35.6s` sequential wall-clock time.

### Part 4 · How Isolation & Subagent Orchestration Work

![Part 4: Environment Isolation and Subagent Orchestration](docs/benchmarks/figures/04_isolation_and_orchestration.svg)

`agenv` compiles the same declarative `agenv.toml` to native subagents across Claude Code (`Agent`), Codex CLI (`spawn_agent`), DeepSeek Harness (`subagent`), and Antigravity (`invoke_subagent`) without modifying `~/.claude`, `~/.codex`, `~/.dsh`, or `~/.gemini`. All four harnesses pass end-to-end live runs with `0` dirty files and `0` host dotfile writes (for details, see [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)).

Mechanically, each run follows one deterministic pipeline:
1. **Env store (`$AGENV_HOME/envs/` + `/store/`)**: Pins upstream source to a 40-char Git SHA (`upstream.lock`), builds a private `.venv` + CLI shims, and scopes `[[mcp]]` configs with `0600` backups restored on exit.
2. **Ephemeral workspace & sealing**: Provisions a detached `git-worktree` (or `ro-snapshot`), physically strips `hidden_paths`, seals git history (`seal_workspace_for_hidden_paths`) so `git show` cannot read removed files, and runs inside the harness's OS sandbox (macOS Seatbelt `6/6` denies / Linux `bwrap` / Docker cleanroom `0` leaks).
3. **Fresh per-stage subagent + Host SHA-256 Gate**: Dispatches `agenv-runner-ro` (read-only) or `agenv-runner` (writable) with slim `BOOT-<role>.md` and per-role `max_turns`. Before running `verify_command` in a zero-API-key allowlisted environment, `agenv verify` re-hashes every frozen file (`os.O_NOFOLLOW`) and exits `5` (`FAIL_TAMPERED`) on any 1-byte change (`5/5` adversarial probes blocked).
4. **Checkpoints & fail-closed landing**: `FLOW.md` stages write git checkpoints and roll back on verification failure; `agenv apply` only lands `PASS` runs after `git apply --check --binary`.

---

## Installation & Quickstart

### Install

```bash
pip install agenv                                  # or: uv tool install agenv
# From source:
# uv tool install git+https://github.com/Aziily/agenv.git

agenv doctor --json
agenv install nanolize --dry-run
agenv install serena --dry-run
```

### 3-Command Quickstart

```bash
# 1. Write project-local bootloaders (never edits ~/.claude, ~/.codex, ~/.dsh, ~/.gemini)
agenv quickstart --target . --harness claude,agy,codex,dsh --json

# 2. Run a workflow or FLOW.md pipeline inside an ephemeral worktree
agenv run deep-code-review --target . --task "Audit auth module"
agenv flow run flows/dev-ship-loop.flow.md --target . --task "Implement and verify feature"

# 3. Preview and land the verified patch
agenv apply <run_id> --check
agenv apply <run_id> --branch feat/verified-change
```

### Start in 1 Prompt

Paste into Claude Code (`claude`), Codex CLI (`codex`), DeepSeek Harness (`dsh`), or Antigravity (`agy`):

```text
Initialize agenv locally without editing ~/.claude, ~/.codex, ~/.dsh, or ~/.gemini: run `agenv quickstart --target . --harness auto --json`, inspect `agenv playbook agentless`, prepare `agentless::localizer` with `agenv prepare agentless::localizer --target . --freeze --json`, dispatch isolated `agenv-runner-ro` -> `agenv-runner`, then run `agenv verify <run_id> --json` and `agenv finish <run_id> --cleanup --json`.
```

<details>
<summary>Model profiles, native engines, HTML canvas, and recipe lineage</summary>

```bash
# Non-secret model routing profile (stores env var name only, never raw keys)
agenv profile add live-flash --provider openai-compatible \
  --base-url https://api.deepseek.com --api-key-env DEEPSEEK_API_KEY \
  --fast deepseek-flash --balanced deepseek-flash --strong deepseek-flash
agenv profile use live-flash

# Native upstream engine or offline Draw.io HTML round-trip
agenv run openevolve --engine native --iterations 5 --target . --model-profile live-flash
agenv flow render flows/dev-ship-loop.flow.md -o dev-ship-loop.html

# Inspect registry, scaffold a recipe, or derive and sync-check a branch
agenv registry --json
agenv recipe new my-upstream --kind optimize --from-repo github:org/repo --install --json
agenv derive optimize::dagroup-pku::researchboost::main --branch my-domain --overlay-notes "Custom optimization"
agenv lineage --json && agenv sync-check --strict --json
```

</details>

### CLI Reference (all commands support `--json`)

| Group | Commands |
|---|---|
| **Workflows** | `agenv install <pkg>` · `agenv uninstall <pkg>` · `agenv quickstart` · `agenv env` · `agenv run <ref>` · `agenv flow` · `agenv apply <run_id>` |
| **Catalog & Lineage** | `agenv registry` · `agenv playbook <ref>` · `agenv roles <ref>` · `agenv recipe new/validate/add/list/rm` · `agenv derive` · `agenv lineage` · `agenv sync-check` · `agenv rebase` |
| **Project & Profiles** | `agenv project init` · `agenv sync [--frozen]` · `agenv profile add/list/use/check/rm` · `agenv init` · `agenv doctor` · `agenv status` |
| **Primitives & Bridges** | `agenv prepare` · `agenv mount` · `agenv freeze` · `agenv exec` · `agenv verify` · `agenv inspect-run` · `agenv finish --cleanup` · `agenv bridge responses\|gemini` · `agenv wrap` |

---

## Project Structure, Engineering Standards & Contributing

```text
agenv/
├── src/agenv/          # Python 3.11+ core (adapters/, bridges/, flow/, runner, workspace, fidelity)
├── recipes/<name>/     # Declarative recipes (agenv.toml, upstream.lock, install.sh, workflow.md, prompts/)
├── tools/<name>/       # Env-scoped MCP tool packs (tools/serena/)
├── flows/              # Composable .flow.md pipelines
├── docs/               # ARCHITECTURE.md, ROADMAP.md, ADAPTER_GUIDE.md, DEVELOPMENT.md, benchmarks/
├── site/               # Static docs portal & workflow studio
└── tests/              # Offline unit/integration + isolated E2E suites
```

Issues and PRs follow four tracks ([CONTRIBUTING.md](CONTRIBUTING.md), [PR template](.github/PULL_REQUEST_TEMPLATE.md)):

| Track | Issue Form | Commit Prefix | Gate |
|---|---|---|---|
| **`bug`** | [Bug Report](.github/ISSUE_TEMPLATE/bug_report.yml) | — | Redacted `agenv doctor --json`, OS/harness versions, minimal repro, no secrets. |
| **`fix`** | Link `[Bug]` | `fix(<scope>): ...` | Regression test + `ruff check .` + offline `pytest` green. |
| **`feat`** | [Feature Request](.github/ISSUE_TEMPLATE/feature_request.yml) | `feat(<scope>): ...` | Zero global dotfile edits, native subagent dispatch, unit tests + docs. |
| **`export`** | [Agent Export](.github/ISSUE_TEMPLATE/agent_export.yml) | `export(<agent>): ...` | Declarative package only (`agenv.toml`, 40-char `upstream.lock`, `install.sh`, `workflow.md`, `prompts/`), per-role `max_turns`, `agenv recipe validate` + `agenv sync-check --strict` (no per-repo glue in `src/agenv/integrations/`). |

```bash
# Offline dev verification (0 API cost)
uv sync --dev
uv run ruff check .
uv run pytest -m "not live_llm and not docker_cleanroom" -q
```

---

## Built-in Package Catalog

11 built-in recipes (`recipes/`) + 1 env-scoped MCP tool pack (`tools/serena`), each pinned to a 40-char Git SHA where backed by an upstream repo:

| Domain | Canonical Coordinate | Upstream / Source | Notes |
|---|---|---|---|
| `plan` | `plan::local::brainstorm::main` | Local atomic `[agent]` (RO) | Read-only planning in isolated worktree. |
| `build` | `build::local::coder::main` | Local atomic `[agent]` (RW) | Scoped edits with `tests/**` SHA-256 frozen. |
| `build` | `build::local::debugger::main` | Local atomic `[agent]` (RW) | Root-cause bug repair with frozen tests. |
| `build` | `build::openautocoder::agentless::main` | `OpenAutoCoder/Agentless` (`5ce5888b`) | `localizer[RO] -> repairer[RW] -> validator[RO]`, `10/10` real OSS bugs. |
| `optimize` | `optimize::dagroup-pku::researchboost::main` | `DAGroup-PKU/ResearchBoost-Agent` (`f55512ba`) | 6 `SKILL.md` cards + `numerics/`, stripped `formulation/`, `verify_rba_accept_gate`. |
| `optimize` | `optimize::local::researchboost::asm-opt` | Derived (`researchboost::asm-opt`) | x86-64 AVX2+FMA (`34.9x`) & Apple Silicon NEON (`12.6x`) overlay with lineage checks. |
| `optimize` | `optimize::nvlabs::nanolize::main` | `NVlabs/nanolize` (`7924214e`) | Isolated CLI shim + 51-tool run-scoped MCP + `0600` creds (`-52.0%` med, `10/10` repos). |
| `optimize` | `optimize::codelion::openevolve::main` | `codelion/openevolve` (`a183518d`) | `--engine native` MAP-Elites with SHA-256 frozen `evaluator.py`. |
| `verify` | `verify::local::verifier::main` | Local atomic `[agent]` (RO) | Independent read-only diff/test certifier and `FLOW.md` `main_agent:` judge. |
| `verify` | `verify::local::deep-code-review::main` | Local 3-role `[workflow]` | `triage[RO] -> reviewer[RO] -> fixer[RW] -> reviewer[RO]` with frozen tests. |
| `verify` | `verify::trailofbits::trailofbits-skills::main` | `trailofbits/skills` (`c8b88217`) | 9 security `SKILL.md` cards compiled across harnesses on `ro-snapshot` (`F1 = 1.00`). |
| `tools` | `code-nav::oraios::serena::main` (`tools/serena`) | `oraios/serena` (`09b14b9b`) | 21-tool LSP MCP pack with isolated `SERENA_HOME` and verbatim config restore. |

### Links & License

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) · [docs/ROADMAP.md](docs/ROADMAP.md) · [docs/benchmarks/BENCHMARKS.md](docs/benchmarks/BENCHMARKS.md) · [`benchmark_results_20261217.json`](docs/benchmarks/benchmark_results_20261217.json)
- [QUICKSTART.md](QUICKSTART.md) · [docs/ADAPTER_GUIDE.md](docs/ADAPTER_GUIDE.md) · [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)
- [CONTRIBUTING.md](CONTRIBUTING.md) · [SECURITY.md](SECURITY.md) · [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) · [CHANGELOG.md](CHANGELOG.md)
- Docs Site: [https://aziily.github.io/agenv/](https://aziily.github.io/agenv/) · License: [MIT](LICENSE)
