<p align="center">
  <a href="https://aziily.github.io/agpkg/">
    <img src="docs/assets/agpkg-hero-banner.svg" alt="agpkg — Isolated environments for coding agents" width="100%" />
  </a>
</p>

<p align="center">
  <strong>English</strong> · <a href="README_CN.md">简体中文</a>
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-0F172A.svg?style=flat-square" alt="License: MIT" /></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/Python-3.11%2B-009B72.svg?style=flat-square" alt="Python 3.11+" /></a>
  <a href="SECURITY.md"><img src="https://img.shields.io/badge/Platforms-Linux%20%7C%20macOS-4F46E5.svg?style=flat-square" alt="Platforms: Linux | macOS" /></a>
  <a href="docs/benchmarks/BENCHMARKS.md"><img src="https://img.shields.io/badge/Benchmarks-270%20Live%20Runs-059669.svg?style=flat-square" alt="Benchmarks: 270 Live Runs" /></a>
  <a href="SECURITY.md"><img src="https://img.shields.io/badge/Host%20Dotfiles-0%20Edits-334155.svg?style=flat-square" alt="Host Dotfiles: 0 Edits" /></a>
</p>

<p align="center">
  <a href="https://aziily.github.io/agpkg/"><strong>Docs Site</strong></a> ·
  <a href="https://aziily.github.io/agpkg/#launch-demo"><strong>38s Demo</strong></a> ·
  <a href="#benchmarks"><strong>270-Run Benchmarks</strong></a> ·
  <a href="#architecture"><strong>Architecture</strong></a> ·
  <a href="#quickstart"><strong>Quickstart</strong></a>
</p>

<p align="center">
  Run specialist coding agents in isolated environments and detached Git worktrees using your existing harness (<code>claude</code>, <code>codex</code>, <code>dsh</code>, <code>agy</code>) — with independent host-side SHA-256 verification before any patch touches your repo.
</p>

---

## 38-Second Walkthrough

<p align="center">
  <a href="https://aziily.github.io/agpkg/#launch-demo">
    <img src="site/assets/agpkg-launch-poster.png" alt="Watch the 38-second 1080p agpkg walkthrough: Host Session to Isolated Env + Worktree Sandbox to SHA-256 Verified Patch" width="92%" />
  </a>
</p>

<p align="center">
  <sub>Click the poster above to play the <strong>38s 1080p interactive walkthrough</strong> on the <a href="https://aziily.github.io/agpkg/#launch-demo">agpkg Docs Site</a> (local copy: <a href="site/assets/agpkg-launch-demo.mp4"><code>site/assets/agpkg-launch-demo.mp4</code></a>).</sub>
</p>

---

## Quickstart

**Prerequisites:** an existing Git repository, Python 3.11+, and at least one configured harness (`claude`, `codex`, `dsh`, or `agy`).

### Install

```bash
uv tool install git+https://github.com/Aziily/agpkg.git
agpkg doctor --json
```

Choose either the **CLI workflow** or **Start in 1 Prompt** below (they are alternatives, not sequential steps).

### Option A · CLI workflow (3 steps)

```bash
# 1. Initialize this repository (project-local only; never edits ~/.claude, ~/.codex, ~/.dsh, or ~/.gemini)
agpkg quickstart --target . --harness auto --json

# 2. Run a workflow inside a detached Git worktree (prints a run_id)
agpkg run deep-code-review --target . --task "Audit auth flow"
```

After inspecting the printed `run_id` (if no defects require edits, the diff is empty and nothing needs applying):

```bash
# 3. Check the verified patch first, then apply explicitly to a branch
RUN_ID="<run-id-from-step-2>"
agpkg apply "$RUN_ID" --check
agpkg apply "$RUN_ID" --branch feat/verified-change
```

### Option B · Start in 1 Prompt

Paste into Claude Code (`claude`), Codex CLI (`codex`), DeepSeek Harness (`dsh`), or Antigravity (`agy`), replacing `<harness>` with your active harness:

```text
Initialize agpkg in this project without modifying ~/.claude, ~/.codex, ~/.dsh, or ~/.gemini.

1. Run `agpkg quickstart --target . --harness auto --json` and inspect `agpkg playbook agentless`.
2. Prepare the first role for your active harness (`claude`, `codex`, `dsh`, or `agy`):
   `agpkg prepare agentless::localizer --target . --harness <harness> --freeze --json`
3. Dispatch isolated `agpkg-runner-ro` and `agpkg-runner` subagents using each role's `boot_doc_path` and reusing the same `run_id` across phases.
4. Run `agpkg verify <run_id> --json` on the host and report the verdict.
5. Finish with `agpkg finish <run_id> --cleanup --json`.
```

---

## Benchmarks

Evaluated across **270 live runs** on `deepseek-flash`: `257` core runs ([`benchmark_results_20261218.json`](docs/benchmarks/benchmark_results_20261218.json)), plus `9` `NVlabs/nanolize` v1.1 `nano-coding` Skill runs and `4` `300s` wall-clock sensitivity runs ([`benchmark_addendum_20261219.json`](docs/benchmarks/benchmark_addendum_20261219.json), [full report](docs/benchmarks/BENCHMARKS.md)).

### 1. Complete 8/8 Table-1 4-Way Comparison & `300s` Recovery

<p align="center">
  <img src="docs/benchmarks/figures/05_skill_vs_subagent.svg" alt="52% less code, 14.7k peak context, zero host edits before verification — 8/8 Table-1 4-way comparison and 300s timeout recovery" width="100%" />
</p>

All four execution arms evaluated on the exact same 8 pure-Python `NVlabs/nanolize` Table-1 repositories (`tomli`, `python-dotenv`, `bidict`, `tqdm`, `requests`, `more-itertools`, `click`, `packaging`):

| Execution method | Pass | Median shrink | Main peak | Combined tokens | Host edited pre-verify | Main MCP |
|---|---:|---:|---:|---:|---:|---:|
| Official 51-MCP plugin | 8/8 | −45.48% | 133.4k | 2.75M | 8/8 (86 files) | 51 |
| `nano-coding` Skill (v1.1) | 8/8 | −22.12% | 84.7k | 1.55M | 7/8 (82 files) | 0 |
| Direct prompt | 7/8 | −45.70%¹ | 80.2k | **0.93M** | 8/8 (96 files) | 0 |
| **agpkg subagent** | **8/8** | **−51.96%** | **14.7k** | 1.43M | **0/8 (0 files)** | **0** |

¹ Passing median across 7 passing Direct runs (`−50.45%` including its failed `packaging` run where `pytest` hung 60s with 14 broken in-place edits). Including `tomli-w` (9 repos total): `agpkg` `9/9` (`−51.48%`, `13.9k` peak, `0` edits) vs `nano-coding` Skill `9/9` (`−18.34%`, `81.8k` peak, `83` edits).

### 2. Flat `O(1)` Main Context & Zero Tool Bloat

<p align="center">
  <img src="docs/benchmarks/figures/01_context_isolation.svg" alt="Flat 13.8k main-session peak context across 10-repo size gradient and 83-to-0 tool bloat eliminated" width="100%" />
</p>

Across **6 matched upstreams** (`93` runs, `31` per method — Official upstream vs `agpkg` vs Direct):

| Workspace hygiene metric (31 matched runs / arm) | Official | agpkg | Direct |
|---|---:|---:|---:|
| Runs mutating host repo before verify | 27/31 | **0/31** | 27/31 |
| Tool debris & failed-edit files left behind | 30 | **0** | 17 |
| Main-session MCP / skill entries injected | 83 | **0** | 0 |

### 3. Six-Upstream Parity & Honest Trade-offs

<p align="center">
  <img src="docs/benchmarks/figures/02_upstream_radar.svg" alt="6-axis capability radar and 6-upstream fair 3-way parity across nanolize, ResearchBoost, OpenEvolve, Agentless, trailofbits, and Serena" width="100%" />
</p>

| Upstream | Official peak | agpkg peak | Direct peak | Task outcome (`agpkg` matched -> `300s` addendum) |
|---|---:|---:|---:|---|
| `NVlabs/nanolize` (8 Table-1 repos) | 133.4k | **14.7k** | 80.2k | **−51.96%** (`8/8` pass) |
| `ResearchBoost-Agent` (6 kernels) | 17.6k | **13.5k** | 15.6k | **473.4×** geomean speedup (`6/6` pass) |
| `codelion/openevolve` (3 tasks) | 4.6k | **0k**¹ | 20.6k | **70.91** score / **18.7×** (`3/3` pass) |
| `OpenAutoCoder/Agentless` (6 bugs) | 22.1k | **16.7k** | 22.1k | `5/6` at `150s` -> **6/6 (100%)** at `300s` (`48.9s`) |
| `trailofbits/skills` (4 repos) | 40.6k | **16.0k** | 16.3k | `0.92` comp / `0.57` all at `150s` -> **0.897 micro-F1** at `300s` |
| `oraios/serena` (4 refactors) | 37.9k | **20.4k** | 27.0k | `3/4` at `180s` -> **4/4 (100%, 123 LSP)** at `300s` (`63.4s`) |

¹ Native engine execution (`5.1k` engine-side context; `0` main-session growth).

> **Honest trade-offs:**
> - **Total tokens:** Subagent isolation cuts combined tokens against heavy upstream suites (`−48.0%` vs Official 51-MCP `nanolize`, `−7.5%` vs v1.1 `nano-coding` Skill, `−37.3%` vs Official `trailofbits`), but spends more combined tokens than bare no-plugin Direct prompting on several tasks because isolated subagents re-read context cleanly.
> - **Timeout caps & `300s` sensitivity:** Under strict `150s`/`180s` matched caps, `agpkg` hit 4 fail-closed timeouts (leaving `0` host mutations). Re-running all 4 cases under a `300s` cap (`max_turns=16`) recovered **4/4** cleanly with `0` debris and `0` pre-verify edits.
> - **When to use Direct:** For tiny, low-risk edits where in-place mutation is fine, bare Direct prompting remains faster and cheaper in total tokens.

<details>
<summary>Full per-repository metrics, combined token breakdown, and platform notes</summary>

#### Per-repository shrink & peak context across all 9 repos

| Repository (`cl100k`) | `agpkg` shrink | `agpkg` peak | Skill v1.1 shrink | Skill v1.1 peak | Official 51-MCP | Direct prompt |
|---|---:|---:|---:|---:|---:|---:|
| `tomli-w` (`1.8k`) | **−27.2%** | **13.6k** | −15.9% | 27.2k | — | −19.9% |
| `tomli` (`7.9k`) | **−41.8%** | **13.7k** | −25.9% | 78.9k | −40.3% | +0.2% |
| `python-dotenv` (`8.2k`) | **−38.2%** | **13.0k** | −9.9% | 87.6k | −35.0% | −22.2% |
| `bidict` (`21.4k`) | **−51.5%** | **25.5k** | −47.7% | 145.3k | −50.7% | −45.7% |
| `tqdm` (`38.5k`) | −32.4% | **15.5k** | −18.3% | 153.7k | −30.9% | **−33.5%** |
| `requests` (`49.3k`) | **−90.6%** | **13.8k** | −5.4% | 95.5k | 0.0% | −84.7% |
| `more-itertools` (`60.2k`) | **−65.0%** | **18.4k** | 0.0% | 81.8k | −59.0% | −64.2% |
| `click` (`99.2k`) | −52.4% | **16.6k** | −42.8% | 37.5k | **−61.2%** | −55.2% |
| `packaging` (`128.6k`) | **−77.7%** | **13.9k** | −31.1%¹ | 40.1k¹ | −65.0% | FAIL (`rc=1`) |

¹ On `packaging`, `nano-coding` Skill v1.1 autonomously spawned 7 unisolated subagents directly on the host working tree (`5.19M` combined tokens, `20` pre-verify host edits).

#### Combined token consumption across 6 upstreams (median, main + subagent)

| Upstream | Official | agpkg | Direct |
|---|---:|---:|---:|
| `NVlabs/nanolize` (8 Table-1 repos) | 2.75M | 1.43M | **0.93M** |
| `ResearchBoost-Agent` (6 kernels) | 77.3k | 123.7k | **55.5k** |
| `codelion/openevolve` (3 tasks) | **94.5k** | 115.4k | 140.1k |
| `OpenAutoCoder/Agentless` (6 bugs) | 151.8k | 298.3k | **100.0k** |
| `trailofbits/skills` (4 repos) | 314.9k | 197.5k | **51.9k** |
| `oraios/serena` (4 refactors) | 255.0k | 281.2k | **110.7k** |

- **macOS vs Linux `bwrap`**: `bwrap` requires Linux namespaces, so macOS runs Official `nanolize` via its 51-tool `.claude-plugin` while Linux Docker covers 6 cleanroom `bwrap` runs (`0` debris).
- **`openevolve` `max_tokens` fix**: Benchmarking surfaced a hardcoded `max_tokens: 4096` truncation bug on `deepseek-flash` in `src/agpkg/integrations/openevolve.py` (fixed to `16384` default, configurable via `AGPKG_OPENEVOLVE_MAX_TOKENS`; 8-iter fair suite ran at `32768` with `0` truncations).

</details>

---

## Compose Multi-Stage Workflows with `FLOW.md`

Chain `[agent]`, `[workflow]`, and deterministic `[tool]` gates (`loop`, `hook`, `gate::freeze`, `gate::verify`, `gate::checkpoint`, `gate::rollback`) on **one shared ephemeral worktree**:

<p align="center">
  <img src="docs/benchmarks/figures/03_flow_composition.svg" alt="FLOW.md Pareto frontier — 3.15x faster generated code on multi-module coupled goals with 42.3% lower main context and zero pre-verify edits" width="100%" />
</p>

```bash
agpkg flow run flows/dev-ship-loop.flow.md --target . --task "Implement and verify feature"
agpkg flow render flows/dev-ship-loop.flow.md -o dev-ship-loop.html
```

| Workload | Method | Output speedup | Main peak | Pre-verify edits |
|---|---|---:|---:|---:|
| Compact (`6` × `~5k`-tok pkgs) | Direct Combined | **153.0×** | 25.5k | 42 (6/6) |
| Compact (`6` × `~5k`-tok pkgs) | `agpkg` 2-stage `FLOW` | 112.7× | **17.3k** | **0** (0/6) |
| Multi-module (`4` × `~24k`-tok, 20 files) | Direct Combined | 54.1× | 32.5k | 67 (4/4) |
| Multi-module (`4` × `~24k`-tok, 20 files) | **`agpkg` 3-stage `FLOW`** | **170.2×** (`3.15×` faster code) | **18.7k** | **0** (0/4) |

Single specialists fail coupled goals (`0/6`). On multi-module services with 3 coupled constraints (`Security -> Speed -> Shrink`), checkpointed isolated stages achieve `3.15×` higher runtime speedup (`170.2×` vs `54.1×`) and `−42.3%` lower main context, while trading longer wall-clock time (`104.1s` vs `35.6s`) and `2×` combined tokens (`402k` vs `200k`).

<details>
<summary>Full FLOW.md token, shrink, and wall-clock metrics</summary>

| Workload | Method | Joint goal | Shrink | Combined tokens | Wall-clock |
|---|---|---:|---:|---:|---:|
| Compact (`6` × `~5k`-tok) | Direct Combined | 6/6 | **−65.7%** | **74k** | **28.5s** |
| Compact (`6` × `~5k`-tok) | `agpkg` 2-stage `FLOW` | 6/6 | −58.6% | 358k | 135.3s |
| Multi-module (`4` × `~24k`-tok) | Direct Combined | 4/4 | −82.7% | **200k** | **35.6s** |
| Multi-module (`4` × `~24k`-tok) | `agpkg` 3-stage `FLOW` | 4/4 | **−83.6%** | 402k | 104.1s |

</details>

---

## Architecture

<p align="center">
  <img src="docs/benchmarks/figures/04_architecture_blueprint.svg" alt="agpkg engineering architecture blueprint: environment isolation, harness adapters, detached worktree sandbox, and host SHA-256 verification gate" width="100%" />
</p>

1. **Install separately.** Each specialist installs into `$AGPKG_HOME` with a pinned 40-character Git revision (`upstream.lock`), private `.venv`, CLI shims, and run-scoped MCP tools that restore cleanly on exit.
2. **Run separately.** Native subagents execute inside a detached Git worktree (or read-only snapshot) with read-only/writable harness roles, stripped `hidden_paths`, and sealed `.git` history—keeping heavy source reads and tool schemas out of your main session.
3. **Verify independently.** Outside the worktree, `agpkg verify` checks frozen files with `os.O_NOFOLLOW` SHA-256 digests (`exit 5` on any 1-byte tamper) and runs your test suite in a zero-API-key host environment before unlocking `agpkg apply`.

No background daemon and no custom LLM loop (`pydantic` + `typer`). OS-level confinement (macOS Seatbelt / Linux `bwrap`) is configured per harness and platform; see [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) and [SECURITY.md](SECURITY.md) for the exact security model.

---

## Built-in Packages

Eleven built-in recipes (`recipes/`) and one environment-scoped MCP tool pack (`tools/serena`):

| Package | Purpose |
|---|---|
| `brainstorm` | Read-only planning and architecture exploration |
| `coder` | Scoped implementation with `tests/**` frozen |
| `debugger` | Root-cause diagnosis and surgical repair |
| `agentless` | 3-stage bug localization, repair, and validation (`OpenAutoCoder/Agentless`) |
| `researchboost` | Iterative numerical kernel optimization (`DAGroup-PKU/ResearchBoost-Agent`) |
| `researchboost::asm-opt` | Derived SIMD/assembly optimization overlay (AVX2+FMA / Apple Silicon NEON) |
| `nanolize` | Capability-preserving codebase compression (`NVlabs/nanolize`) |
| `openevolve` | Evolutionary MAP-Elites optimization (`codelion/openevolve`) |
| `verifier` | Independent read-only diff/test certifier and `FLOW.md` judge |
| `deep-code-review` | Multi-stage triage, deep review, and surgical repair |
| `trailofbits-skills` | Read-only security audit workflows (`trailofbits/skills`, 9 skill cards) |
| `serena` | Environment-scoped 21-tool Pyright LSP MCP pack (`oraios/serena`) |

<details>
<summary>Canonical coordinates and pinned upstream revisions</summary>

| Package & Coordinate | Source & Pin | Isolation Notes |
|---|---|---|
| `brainstorm` (`plan`)<br/>`plan::local::brainstorm::main` | Local atomic `[agent]` (RO) | Read-only planning in isolated worktree. |
| `coder` (`build`)<br/>`build::local::coder::main` | Local atomic `[agent]` (RW) | Scoped edits with `tests/**` SHA-256 frozen. |
| `debugger` (`build`)<br/>`build::local::debugger::main` | Local atomic `[agent]` (RW) | Root-cause repair under frozen tests. |
| `agentless` (`build`)<br/>`build::openautocoder::agentless::main` | `OpenAutoCoder/Agentless` (`5ce5888b`) | `localizer[RO] -> repairer[RW] -> validator[RO]`. |
| `researchboost` (`optimize`)<br/>`optimize::dagroup-pku::researchboost::main` | `DAGroup-PKU/ResearchBoost-Agent` (`f55512ba`) | 6 `SKILL.md` cards + `numerics/`, stripped `formulation/`. |
| `researchboost::asm-opt` (`optimize`)<br/>`optimize::local::researchboost::asm-opt` | Derived (`researchboost::main`) | x86-64 AVX2+FMA and Apple Silicon NEON overlay with lineage checks. |
| `nanolize` (`optimize`)<br/>`optimize::nvlabs::nanolize::main` | `NVlabs/nanolize` (`7924214e`) | Isolated CLI shim + 51-tool run-scoped MCP + `0600` creds. |
| `openevolve` (`optimize`)<br/>`optimize::codelion::openevolve::main` | `codelion/openevolve` (`a183518d`) | `--engine native` MAP-Elites with SHA-256 frozen `evaluator.py`. |
| `verifier` (`verify`)<br/>`verify::local::verifier::main` | Local atomic `[agent]` (RO) | Independent read-only certifier and `FLOW.md` judge. |
| `deep-code-review` (`verify`)<br/>`verify::local::deep-code-review::main` | Local 3-role `[workflow]` | `triage[RO] -> reviewer[RO] -> fixer[RW] -> reviewer[RO]`. |
| `trailofbits-skills` (`verify`)<br/>`verify::trailofbits::trailofbits-skills::main` | `trailofbits/skills` (`c8b88217`) | 9 security `SKILL.md` cards on `ro-snapshot` across 4 harnesses. |
| `serena` (`tools/serena`)<br/>`code-nav::oraios::serena::main` | `oraios/serena` (`09b14b9b`) | 21-tool LSP MCP pack with isolated `SERENA_HOME` and config restore. |

</details>

---

## CLI Reference

Most CLI commands support `--json` for machine-readable output.

<details>
<summary>Commands by workflow stage and advanced examples</summary>

| Task | Commands |
|---|---|
| Install & inspect environments | `agpkg install <pkg> [--dry-run]` · `agpkg uninstall <pkg>` · `agpkg env` · `agpkg doctor` · `agpkg status` |
| Initialize & run workflows | `agpkg quickstart` · `agpkg run <ref>` · `agpkg apply <run_id> [--check\|--branch]` |
| Compose & visualize flows | `agpkg flow run <file>` · `agpkg flow render <file> -o out.html` · `agpkg flow decompile` |
| Browse catalog & derive recipes | `agpkg registry` · `agpkg playbook <ref>` · `agpkg roles <ref>` · `agpkg recipe new/validate/list/rm` · `agpkg derive` · `agpkg lineage` · `agpkg sync-check` · `agpkg rebase` |
| Manage projects & model profiles | `agpkg project init` · `agpkg sync [--frozen]` · `agpkg profile add/list/use/check/rm` · `agpkg init` |
| Low-level primitives & bridges | `agpkg prepare` · `agpkg mount` · `agpkg freeze` · `agpkg exec` · `agpkg verify` · `agpkg inspect-run` · `agpkg finish --cleanup` · `agpkg bridge responses\|gemini` · `agpkg wrap` |

```bash
# Dry-run package installs & inspect registry
agpkg install nanolize --dry-run
agpkg install serena --dry-run
agpkg registry --json

# Non-secret model routing profile (stores env var name only, never raw keys)
agpkg profile add live-flash --provider openai-compatible \
  --base-url https://api.deepseek.com --api-key-env DEEPSEEK_API_KEY \
  --fast deepseek-flash --balanced deepseek-flash --strong deepseek-flash
agpkg profile use live-flash

# Native upstream engine & recipe lineage derivation
agpkg run openevolve --engine native --iterations 5 --target . --model-profile live-flash
agpkg derive optimize::dagroup-pku::researchboost::main --branch my-domain --overlay-notes "Custom optimization"
agpkg lineage --json && agpkg sync-check --strict --json
```

</details>

---

## Contributing & Development

```bash
uv sync --dev
uv run ruff check .
uv run pytest -m "not live_llm and not docker_cleanroom" -q
```

Preview the static docs site and 1080p walkthrough (`site/assets/agpkg-launch-demo.mp4`) locally with `python3 -m http.server 8000 --directory site`.

Issues and PRs follow four tracks (`bug`, `fix`, `feat`, `export`); see [CONTRIBUTING.md](CONTRIBUTING.md), [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md), and [docs/ROADMAP.md](docs/ROADMAP.md) (`v0.2.x`: `Cursor` & `OpenCode` adapters, env-scoped MCP registry, signed OIDC PyPI releases).

### Recent Changes

- **2026-12-19** — Completed all 8/8 `NVlabs/nanolize` Table-1 repos for v1.1 `nano-coding` Skill and verified 4/4 `300s` sensitivity recovery ([addendum](docs/benchmarks/benchmark_addendum_20261219.json)); shipped bespoke light-mode visuals and redesigned the [Docs Site](https://aziily.github.io/agpkg/).
- **2026-12-18** — Published 257-run evaluation across all 6 integrated upstreams ([report](docs/benchmarks/BENCHMARKS.md)) and fixed `openevolve` `max_tokens` truncation.
- **2026-12-14** — Shipped `FLOW.md` composition (`[agent]`, `[workflow]`, `[tool]`) and offline Draw.io HTML round-trip rendering. Full history in [CHANGELOG.md](CHANGELOG.md).

---

## Documentation & License

- [QUICKSTART.md](QUICKSTART.md) · [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) · [docs/ADAPTER_GUIDE.md](docs/ADAPTER_GUIDE.md) · [docs/ROADMAP.md](docs/ROADMAP.md) · [docs/benchmarks/BENCHMARKS.md](docs/benchmarks/BENCHMARKS.md)
- [CONTRIBUTING.md](CONTRIBUTING.md) · [SECURITY.md](SECURITY.md) · [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) · [CHANGELOG.md](CHANGELOG.md)
- License: [MIT](LICENSE)
