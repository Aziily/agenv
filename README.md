# agpkg

Conda-style isolated environments and native subagent execution for specialist AI coding workflows — run upstream repos in ephemeral worktrees with host SHA-256 verification, zero global dotfile edits, and flat main-session context.

[English](README.md) | [简体中文](README_CN.md)

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](pyproject.toml)
[![Platforms: Linux | macOS](https://img.shields.io/badge/platforms-Linux%20%7C%20macOS-brightgreen.svg)](SECURITY.md)
[![Interactive Docs](https://img.shields.io/badge/docs-Interactive%20Site-6366f1.svg)](https://aziily.github.io/agpkg/)
[![Benchmarks: 257 Live Runs](https://img.shields.io/badge/benchmarks-257%20Live%20Runs-059669.svg)](docs/benchmarks/BENCHMARKS.md)
[![Roadmap](https://img.shields.io/badge/roadmap-v0.2.x-10b981.svg)](docs/ROADMAP.md)

---

## Architecture Overview & 38s Demo

<p align="center">
  <img src="docs/assets/agpkg-overview.svg" alt="agpkg overview: Host Session (O(1) ctx, 0 MCP) -> Env + Sandbox (worktree, Seatbelt/bwrap) -> Verified Patch (SHA-256, 0 debris)" width="100%" />
</p>

<p align="center">
  <a href="https://aziily.github.io/agpkg/#launch-demo">
    <img src="site/assets/agpkg-launch-poster.png" alt="Watch the 38-second agpkg 1080p walkthrough on the Docs Site" width="88%" />
  </a>
</p>

<p align="center">
  <a href="https://aziily.github.io/agpkg/#launch-demo"><strong>▶ Watch 38s Walkthrough (1080p)</strong></a>
  &nbsp;·&nbsp;
  <a href="https://aziily.github.io/agpkg/"><strong>Docs Site &amp; Workflow Studio</strong></a>
  &nbsp;·&nbsp;
  <a href="docs/benchmarks/BENCHMARKS.md"><strong>257-Run Benchmarks</strong></a>
  &nbsp;·&nbsp;
  <a href="docs/ARCHITECTURE.md"><strong>Architecture Guide</strong></a>
</p>

> Preview the static site and 1080p video (`site/assets/agpkg-launch-demo.mp4`) locally with `python3 -m http.server 8000 --directory site`.

---

## News & Roadmap

- **[2026-12-19]** Added head-to-head evaluation against upstream **`NVlabs/nanolize` v1.1 `nano-coding` Skill** (`a642134`, `nano-skill/nano-coding/SKILL.md`, 5 repos from `1.8k -> 128.6k` tokens on `deepseek-flash`, [`nanolize_v1_1_skill_comparison_20261218.json`](docs/benchmarks/nanolize_v1_1_skill_comparison_20261218.json)): `agpkg`'s isolated subagent workflow achieves **`-38.19%`** median shrink vs **`-18.34%`** (`2.08x` deeper), **`6.3x` lower main peak context** (`13.9k` vs `87.6k`), **`-35.5%` fewer combined tokens** (`1.61M` vs `2.50M`), and **`0` vs `56` pre-verify host mutations** (`5/5` pass). Also redesigned the [Docs Site](https://aziily.github.io/agpkg/) and 38s 1080p demo to a responsive light-mode-default product landing page.
- **[2026-12-18]** Completed **257 live benchmark runs + 3 native smokes** ([`benchmark_results_20261218.json`](docs/benchmarks/benchmark_results_20261218.json)), expanding fair 3-way evaluation (Official Upstream vs `agpkg` Subagent vs Direct Prompt on `deepseek-flash`, 93 runs / 31 per arm) to **all 6 integrated external upstreams** (`NVlabs/nanolize`, `ResearchBoost-Agent`, `codelion/openevolve`, `OpenAutoCoder/Agentless`, `trailofbits/skills`, and `oraios/serena`) with authoritative 100-rep idle-CPU kernel timings and clean hygiene separation (`0` vs `30`/`17` debris & failed edits, `0` vs `83` main MCP/plugin bloat, `0/31` vs `27/31` host mutated before verify). Also fixed `src/agpkg/integrations/openevolve.py` `max_tokens` (`4096 -> 16384`, configurable via `AGPKG_OPENEVOLVE_MAX_TOKENS`) uncovered during benchmarking.
- **[2026-12-15]** Landed 4 runtime overhead optimizations (`agpkg prepare --freeze`, 1,500-char `BOOT.md`, structured RO->RW handoff, recipe per-role `max_turns`), cutting `Agentless` median latency `-44.3%` (`156.2s -> 87.0s`) and large-repo combined tokens up to `-82.6%`.
- **[2026-12-14]** Added 3-pillar `FLOW.md` composition (`[agent]`, `[workflow]`, `[tool]` `loop`/`hook`/`gate::*`) and offline round-trip Draw.io HTML rendering (`agpkg flow render` / `decompile`).
- **[2026-12-10]** Tagged `v0.1.0` with `$AGPKG_HOME/envs/` isolation, 4 native harness adapters, 11 built-in recipes + `serena` MCP pack, and `agpkg.project.toml` + `agpkg.lock.json` lockfiles.

**Roadmap (`v0.2.x`)** *(full list in [docs/ROADMAP.md](docs/ROADMAP.md); `agpkg` focuses on specialist capability workflows and has no plans to wrap generic coding agents)*:
- [ ] **New Harness Adapters**: `Cursor` and `OpenCode`
- [ ] **Registry & PyPI `0.2.x`**: env-scoped MCP registry (`tools/`), parallel `FLOW.md` branches, and signed OIDC PyPI releases

---

## Core Design & 257-Run Evaluation

Running specialist upstream repos (`NVlabs/nanolize`, `ResearchBoost-Agent`, `OpenEvolve`, `Agentless`, `trailofbits/skills`, `oraios/serena`) directly inside a main coding session breaks down in practice: repo reads and 21–51-tool MCP/plugin suites blow up the context window (`83` main MCP/plugin entries across Official arms), failed attempts and tool caches leave repo debris (`30` debris & failed-edit files in Official and `17` in Direct across our 6-upstream matrix), and `27/31` Official/Direct runs mutate the live host repo before independent verification.

`agpkg` (`pydantic` + `typer`, no daemon, no custom LLM loop) puts each specialist in its own `$AGPKG_HOME/envs/` environment, runs it via native subagents inside an ephemeral worktree, and checks frozen files with host-side SHA-256 before `git apply`. All 257 live runs below use `deepseek-flash` and report **main peak context**, **combined total tokens**, **debris & failed edits**, **main MCP/plugin bloat**, and **host mutated before verify** honestly ([full dataset](docs/benchmarks/benchmark_results_20261218.json)).

### Part 1 · Context Isolation & Honest Token Overhead

![Part 1: Context Isolation and Honest Token Accounting](docs/benchmarks/figures/01_context_isolation.svg)

Across 10 Python OSS repos (`1.8k -> 128.5k` tokens, `70.7x` gradient, covering 8/8 pure-Python `NVlabs/nanolize` Table-1 repos):

- **Main-session context stays flat**: Direct Prompt climbs to `184.6k` on `tqdm` and fails `packaging` (`9/10` pass). On `packaging` (`128.5k` tokens), `Direct` exited `rc=1` after 22 turns at `121.9k` context leaving `pytest` hanging 60s (`0` passed, `14` broken in-place edits), whereas `agpkg` passed all `5,495` tests in `11.8s` at `13.8k` context (`0` host mutations). Loading the official `nanolize` 51-tool plugin in-session pushes main peak context to `133.4k` median (`239.1k` max on `click`). `agpkg` holds main peak context flat at **`13.8k` median** (`13.0k–25.5k`, **`-77.3%`** vs Direct, **`-89.0%`** vs Official Plugin, up to `-91.6%` on `tqdm`), passes **`10/10`**, and leaves **`0` debris & failed edits** (`0/10` host mutated before verify).
- **Honest combined token accounting (main + subagent, input + output)**: Isolating heavy plugin/skill tool suites into subagents cuts combined total tokens **`-48.0%`** vs Official `nanolize` (`1.43M` vs `2.75M` median on 8 Table-1 repos) and **`-37.3%`** vs Official `trailofbits/skills` (`197.5k` vs `314.9k`). Against bare Direct Prompt (no plugin, in-place edits), subagent delegation spends more combined total tokens because each subagent starts with a fresh window: `1.24M` vs `0.56M` across the 10 repos (where Direct failed `packaging`), `123.7k` vs `55.5k` on `ResearchBoost-Agent`, and `298.3k` vs `100.0k` on `Agentless`.

### Part 2 · Upstream Consistency — Fair 3-Way Comparison (All 6 Upstreams)

![Part 2: 6-Axis Capability Radar and 6-Upstream Fair 3-Way Parity on deepseek-flash](docs/benchmarks/figures/02_upstream_radar.svg)

All 6 integrated external upstreams were evaluated head-to-head (Official Upstream vs `agpkg` Subagent vs Direct Prompt, `93` fair 3-way runs = `31` per arm on `deepseek-flash`; `six_upstream_three_way_summary` in [`benchmark_results_20261218.json`](docs/benchmarks/benchmark_results_20261218.json)). Kernel speedups/scores for `ResearchBoost-Agent` and `OpenEvolve` use sequential **10-warmup + 100-rep idle-CPU timings** against one shared fixed `baseline_ms` per task:

| Upstream & Scope | Quality (`Off / agpkg / Dir`) | Main Peak (`Off / agpkg / Dir`) | Combined Total (`Off / agpkg / Dir`) | Debris & Bloat (`Off / agpkg / Dir`) | Host Mut Pre-Verify |
|---|---|---|---|---|---|
| **`NVlabs/nanolize`**<br/>8 Table-1 repos *(Paper `-47.1%`)* | `-45.5%` / **`-52.0%`** / `-45.7%` (`7/8`) | `133.4k` / **`14.7k`** / `80.2k` | `2.75M` / **`1.43M`** (`-48%`) / `0.93M` | `1 · 51 MCP` / **`0 · 0`** / `14 · 0` | `8/8` / **`0/8`** / `8/8` |
| **`ResearchBoost-Agent`**<br/>6 kernels, 10w+100r idle-CPU, `max_turns=16` | `372.2x` (`344.5x` geo) / **`473.4x`** (`394.7x` geo) / `532.0x` (`400.0x` geo) | `17.6k` / **`13.5k`** / `15.6k` | `77.3k` / `123.7k` / `55.5k` | `3 · 0` / **`0 · 0`** / `2 · 0` | `6/6` / **`0/6`** / `6/6` |
| **`codelion/openevolve`**<br/>3 tasks, 8 iters, `max_tokens=32768`, 10w+100r | `70.59 (18.40x)` / **`70.91 (18.73x)`** / `36.11 (2.00x)` | `4.6k` / **`0`** *(5.1k eng)* / `20.6k` | `94.5k` / `115.4k` / `140.1k` | `6 · 0` / **`0 · 0`** / `1 · 0` | `3/3` / **`0/3`** / `3/3` |
| **`OpenAutoCoder/Agentless`**<br/>6 OSS bugs, 150s | `6/6` / `5/6 (1 TO, 0 mut)` / `6/6` | `22.1k` / **`16.7k`** / `22.1k` | `151.8k` / `298.3k` / `100.0k` | `0 · 0` / **`0 · 0`** / `0 · 0` | `6/6` / **`0/6`** / `6/6` |
| **`trailofbits/skills`**<br/>4 repos, 14 vulns, 150s | `0.93 F1 (3 TO, Claude-only)` / **`0.92` comp (`0.57` all, 2 TO, 4 harnesses)** / `0.97 (1 decoy FP)` | `40.6k` / **`16.0k`** / `16.3k` | `314.9k` / **`197.5k`** (`-37%`) / `51.9k` | `0 · 11 skills` / **`0 · 0`** / `0 · 0` | `0/4` / **`0/4`** / `0/4` |
| **`oraios/serena`**<br/>4 refactors, 21 LSP MCP, 180s | `4/4 (110 LSP)` / `3/4 (118 LSP, 1 TO)` / `4/4 (0 LSP)` | `37.9k` / **`20.4k`** / `27.0k` | `255.0k` / `281.2k` / `110.7k` | `20 · 21 MCP` / **`0 · 0`** / `0 · 0` | `4/4` / **`0/4`** / `4/4` |
| **6-Upstream Aggregate** *(31 runs/arm)* | Parity on completed tasks; fail-closed on caps | **Flat `0–20.4k` across all 6** | **`-48%` / `-37%` vs heavy plugins** | **`0 · 0` vs `30 · 83` Off / `17 · 0` Dir** | **`0/31` vs `27/31` Off & Dir** |

*Trade-offs and caveats:*
- **Timeouts under strict wall-clock caps**: Multi-stage subagent orchestration adds coordinator/startup overhead, hitting the matched `150s`/`180s` cap on 1/6 `Agentless` bugs (`jinja_66587ce9`), 2/4 `trailofbits/skills` repos (`repo2_docfetch`, `repo4_devrunner`, where Official hit 3/4 timeouts while emitting partial inline findings), 1/4 `serena` refactors (`serena_03_return_type_refactor`), and 3/6 `ResearchBoost` runs (which still passed `6/6` correctness with best candidates written before timeout). Because `agpkg` is fail-closed, timed-out writable runs leave **`0` host mutations and `0` debris**.
- **Combined total tokens vs bare Direct**: Subagent isolation cuts combined tokens `-48.0%` vs Official `nanolize` and `-37.3%` vs Official `trailofbits/skills`, but uses more combined tokens than bare no-plugin Direct Prompt (`Agentless` `298.3k` vs `100.0k`; `ResearchBoost` `123.7k` vs `55.5k`; `serena` `281.2k` vs `110.7k`) because isolated stages start with clean context windows.
- **`nanolize` v1.1 `nano-coding` Skill vs `agpkg` Subagent (`5` repos, `1.8k–128.6k` tok, `deepseek-flash`)**: Upstream `NVlabs/nanolize` v1.1 (`a642134`) ships a zero-MCP `nano-coding/SKILL.md` skill that eliminates the 51-tool MCP bloat, and passes `5/5` cleanly. On existing repo shrinking, however, running a skill in-session still loads source reads into the main window (`87.6k` med peak, `153.7k` max) and mutates host files directly (`56` files across `5/5` repos before verify; on `packaging` it autonomously spawned 7 unisolated subagents burning `5.19M` tokens for `-31.1%`). `agpkg`'s isolated subagent workflow beats `nano-coding` on all `5/5` repos: **`-38.19%` vs `-18.34%`** median shrink (`2.08x`), **`13.9k` vs `87.6k`** main peak (`6.3x` lower; `7.9x` lower on the 4-repo overlap with Official 51-MCP), **`1.61M` vs `2.50M`** combined tokens (`-35.5%`), and **`0` vs `56`** pre-verify host edits ([full breakdown](docs/benchmarks/BENCHMARKS.md#skill-vs-isolated-subagent-nvlabsnanolize-v11-nano-coding)). `nano-coding` stays convenient as an always-on greenfield coding skill; `agpkg` is stronger for isolated multi-file repo workflows.
- **`nanolize` on macOS & `openevolve` `max_tokens`**: `bwrap` requires Linux namespaces (so macOS runs the official `nanolize` 51-tool `.claude-plugin` in-session; Linux Docker covers 6 additional `bwrap` runs with `0` debris). On `openevolve`, benchmarking exposed a hardcoded `max_tokens: 4096` truncation bug on `deepseek-flash`; `src/agpkg/integrations/openevolve.py` now defaults to `16384` (overridable via `AGPKG_OPENEVOLVE_MAX_TOKENS`), and the 8-iter fair suite ran at `32768` with `0` truncation warnings.

### Part 3 · Composable Workflows (`FLOW.md`)

![Part 3: Composable FLOW.md Pipelines](docs/benchmarks/figures/03_flow_composition.svg)

`FLOW.md` chains specialists on **one shared ephemeral worktree** using three primitives:
- `[agent] <coord>` — isolated single-role subagent with its own `.venv`, shims, and private `[[mcp]]`.
- `[workflow] <coord | ./sub.flow.md>` — multi-stage recipe or nested flow.
- `[tool]` — `loop (max=N, until: ...)`, `hook (on: after_step|after_loop_iter, when: diff_lines >= N)`, and zero-LLM host gates `gate::freeze` / `gate::verify` / `gate::checkpoint` / `gate::rollback`.

| Benchmark Suite | Arm | Joint Goal Met | Median Speedup | Median Shrink | Main Peak | Combined Tokens | Pre-Verify Host Edits | Wall-Clock |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| **Part A · Compact** (`6` `~5k`-tok pkgs × `4` arms) | `Speed Only` (RBA) | `0 / 6` | `127.8x` | `-6.1%` | `14.2k` | `121k` | `0` | `43.0s` |
| | `Shrink Only` (Nanolize) | `0 / 6` | `0.65x` | `-59.4%` | `14.4k` | `150k` | `0` | `68.1s` |
| | `Direct Combined` (in-place) | `6 / 6` | **`153.0x`** | **`-65.7%`** | `25.5k` | **`74k`** | `42` (`6/6` mut) | **`28.5s`** |
| | `agpkg FLOW` (2-stage) | `6 / 6` | `112.7x` | `-58.6%` | **`17.3k`** | `358k` | **`0`** (`0/6` mut) | `135.3s` |
| **Part C · Realistic** (`4` `~24k`-tok, `20`-file svcs: `Sec -> Speed -> Shrink`) | `Direct Combined` (in-place) | `4 / 4` | `54.1x` | `-82.7%` | `32.5k` | **`200k`** | `67` (`4/4` mut) | **`35.6s`** |
| | **`agpkg` 3-Stage `FLOW.md`** | **`4 / 4`** | **`170.2x`** (`3.15x` faster) | **`-83.6%`** | **`18.7k`** (`-42.3%`) | `402k` | **`0`** (`0/4` mut) | `104.1s` |

Single specialists fail coupled goals (`0/6`). On tiny `~5k`-token packages, one-shot `Direct Combined` fits everything in one window and finishes faster (mutating `42` host files before verification). Once codebases reach realistic multi-module size (`~24k` tokens, 20 files, 3 coupled constraints), separating security, speedup, and shrinking into checkpointed subagents beats Direct by `3.15x` on speedup (`170.2x` vs `54.1x`) and `-42.3%` on main peak context with `0` pre-verify host mutations, at the cost of `2x` combined tokens (`402k` vs `200k`) and `104.1s` vs `35.6s` sequential wall-clock time.

### Part 4 · How Isolation & Subagent Orchestration Work

![Part 4: agpkg Systems Blueprint — Host Process, $AGPKG_HOME, OS Sandbox, Host SHA-256 Gate, and FLOW.md State Machine](docs/benchmarks/figures/04_architecture_blueprint.svg)

`agpkg` compiles the same declarative `agpkg.toml` to native subagents across Claude Code (`Agent`), Codex CLI (`spawn_agent`), DeepSeek Harness (`subagent`), and Antigravity (`invoke_subagent`) without modifying `~/.claude`, `~/.codex`, `~/.dsh`, or `~/.gemini`. All four harnesses pass end-to-end live runs with `0` debris & failed edits, `0` pre-verify host mutations, and `0` host dotfile writes (for details, see [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)).

Mechanically, each run follows one deterministic pipeline:
1. **Env store (`$AGPKG_HOME/envs/` + `/store/`)**: Pins upstream source to a 40-char Git SHA (`upstream.lock`), builds a private `.venv` + CLI shims, and scopes `[[mcp]]` configs with `0600` backups restored on exit.
2. **Ephemeral workspace & sealing**: Provisions a detached `git-worktree` (or `ro-snapshot`), physically strips `hidden_paths`, seals git history (`seal_workspace_for_hidden_paths`) so `git show` cannot read removed files, and runs inside the harness's OS sandbox (macOS Seatbelt `6/6` denies / Linux `bwrap` / Docker cleanroom `0` leaks).
3. **Fresh per-stage subagent + Host SHA-256 Gate**: Dispatches `agpkg-runner-ro` (read-only) or `agpkg-runner` (writable) with slim `BOOT-<role>.md` and per-role `max_turns`. Before running `verify_command` in a zero-API-key allowlisted environment, `agpkg verify` re-hashes every frozen file (`os.O_NOFOLLOW`) and exits `5` (`FAIL_TAMPERED`) on any 1-byte change (`5/5` adversarial probes blocked).
4. **Checkpoints & fail-closed landing**: `FLOW.md` stages write git checkpoints and roll back on verification failure; `agpkg apply` only lands `PASS` runs after `git apply --check --binary`.

---

## Installation & Quickstart

### Install

```bash
pip install agpkg                                  # or: uv tool install agpkg
# From source:
# uv tool install git+https://github.com/Aziily/agpkg.git

agpkg doctor --json
agpkg install nanolize --dry-run
agpkg install serena --dry-run
```

### 3-Command Quickstart

```bash
# 1. Write project-local bootloaders (never edits ~/.claude, ~/.codex, ~/.dsh, ~/.gemini)
agpkg quickstart --target . --harness claude,agy,codex,dsh --json

# 2. Run a workflow or FLOW.md pipeline inside an ephemeral worktree
agpkg run deep-code-review --target . --task "Audit auth module"
agpkg flow run flows/dev-ship-loop.flow.md --target . --task "Implement and verify feature"

# 3. Preview and land the verified patch
agpkg apply <run_id> --check
agpkg apply <run_id> --branch feat/verified-change
```

### Start in 1 Prompt

Paste into Claude Code (`claude`), Codex CLI (`codex`), DeepSeek Harness (`dsh`), or Antigravity (`agy`):

```text
Initialize agpkg locally without editing ~/.claude, ~/.codex, ~/.dsh, or ~/.gemini: run `agpkg quickstart --target . --harness auto --json`, inspect `agpkg playbook agentless`, prepare `agentless::localizer` with `agpkg prepare agentless::localizer --target . --freeze --json`, dispatch isolated `agpkg-runner-ro` -> `agpkg-runner`, then run `agpkg verify <run_id> --json` and `agpkg finish <run_id> --cleanup --json`.
```

<details>
<summary>Model profiles, native engines, HTML canvas, and recipe lineage</summary>

```bash
# Non-secret model routing profile (stores env var name only, never raw keys)
agpkg profile add live-flash --provider openai-compatible \
  --base-url https://api.deepseek.com --api-key-env DEEPSEEK_API_KEY \
  --fast deepseek-flash --balanced deepseek-flash --strong deepseek-flash
agpkg profile use live-flash

# Native upstream engine or offline Draw.io HTML round-trip
agpkg run openevolve --engine native --iterations 5 --target . --model-profile live-flash
agpkg flow render flows/dev-ship-loop.flow.md -o dev-ship-loop.html

# Inspect registry, scaffold a recipe, or derive and sync-check a branch
agpkg registry --json
agpkg recipe new my-upstream --kind optimize --from-repo github:org/repo --install --json
agpkg derive optimize::dagroup-pku::researchboost::main --branch my-domain --overlay-notes "Custom optimization"
agpkg lineage --json && agpkg sync-check --strict --json
```

</details>

### CLI Reference (all commands support `--json`)

| Group | Commands |
|---|---|
| **Workflows** | `agpkg install <pkg>` · `agpkg uninstall <pkg>` · `agpkg quickstart` · `agpkg env` · `agpkg run <ref>` · `agpkg flow` · `agpkg apply <run_id>` |
| **Catalog & Lineage** | `agpkg registry` · `agpkg playbook <ref>` · `agpkg roles <ref>` · `agpkg recipe new/validate/add/list/rm` · `agpkg derive` · `agpkg lineage` · `agpkg sync-check` · `agpkg rebase` |
| **Project & Profiles** | `agpkg project init` · `agpkg sync [--frozen]` · `agpkg profile add/list/use/check/rm` · `agpkg init` · `agpkg doctor` · `agpkg status` |
| **Primitives & Bridges** | `agpkg prepare` · `agpkg mount` · `agpkg freeze` · `agpkg exec` · `agpkg verify` · `agpkg inspect-run` · `agpkg finish --cleanup` · `agpkg bridge responses\|gemini` · `agpkg wrap` |

---

## Project Structure, Engineering Standards & Contributing

```text
agpkg/
├── src/agpkg/          # Python 3.11+ core (adapters/, bridges/, flow/, runner, workspace, fidelity)
├── recipes/<name>/     # Declarative recipes (agpkg.toml, upstream.lock, install.sh, workflow.md, prompts/)
├── tools/<name>/       # Env-scoped MCP tool packs (tools/serena/)
├── flows/              # Composable .flow.md pipelines
├── docs/               # ARCHITECTURE.md, ROADMAP.md, ADAPTER_GUIDE.md, DEVELOPMENT.md, benchmarks/
├── site/               # Static docs portal & workflow studio
└── tests/              # Offline unit/integration + isolated E2E suites
```

Issues and PRs follow four tracks ([CONTRIBUTING.md](CONTRIBUTING.md), [PR template](.github/PULL_REQUEST_TEMPLATE.md)):

| Track | Issue Form | Commit Prefix | Gate |
|---|---|---|---|
| **`bug`** | [Bug Report](.github/ISSUE_TEMPLATE/bug_report.yml) | — | Redacted `agpkg doctor --json`, OS/harness versions, minimal repro, no secrets. |
| **`fix`** | Link `[Bug]` | `fix(<scope>): ...` | Regression test + `ruff check .` + offline `pytest` green. |
| **`feat`** | [Feature Request](.github/ISSUE_TEMPLATE/feature_request.yml) | `feat(<scope>): ...` | Zero global dotfile edits, native subagent dispatch, unit tests + docs. |
| **`export`** | [Agent Export](.github/ISSUE_TEMPLATE/agent_export.yml) | `export(<agent>): ...` | Declarative package only (`agpkg.toml`, 40-char `upstream.lock`, `install.sh`, `workflow.md`, `prompts/`), per-role `max_turns`, `agpkg recipe validate` + `agpkg sync-check --strict` (no per-repo glue in `src/agpkg/integrations/`). |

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

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) · [docs/ROADMAP.md](docs/ROADMAP.md) · [docs/benchmarks/BENCHMARKS.md](docs/benchmarks/BENCHMARKS.md) · [`benchmark_results_20261218.json`](docs/benchmarks/benchmark_results_20261218.json)
- [QUICKSTART.md](QUICKSTART.md) · [docs/ADAPTER_GUIDE.md](docs/ADAPTER_GUIDE.md) · [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)
- [CONTRIBUTING.md](CONTRIBUTING.md) · [SECURITY.md](SECURITY.md) · [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) · [CHANGELOG.md](CHANGELOG.md)
- Docs Site: [https://aziily.github.io/agpkg/](https://aziily.github.io/agpkg/) · License: [MIT](LICENSE)
