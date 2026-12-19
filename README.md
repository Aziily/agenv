<p align="center">
  <a href="https://aziily.github.io/agpkg/">
    <img src="docs/assets/agpkg-hero-banner.svg" alt="agpkg — Isolated environments for coding agents" width="100%" />
  </a>
</p>

<p align="center">
  <a href="https://aziily.github.io/agpkg/"><strong>Project Page</strong></a> ·
  <a href="https://aziily.github.io/agpkg/#launch-demo"><strong>38s Demo</strong></a> ·
  <a href="#quick-start"><strong>Quick Start</strong></a> ·
  <a href="#benchmarks"><strong>Benchmarks (270 Runs)</strong></a> ·
  <a href="docs/ARCHITECTURE.md"><strong>Architecture</strong></a> ·
  <a href="docs/PRIOR_ART.md"><strong>Prior Art</strong></a> ·
  <a href="README_CN.md"><strong>简体中文</strong></a>
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-0F172A.svg?style=flat-square" alt="License: MIT" /></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/Python-3.11%2B-009B72.svg?style=flat-square" alt="Python 3.11+" /></a>
  <a href="SECURITY.md"><img src="https://img.shields.io/badge/Platforms-Linux%20%7C%20macOS-4F46E5.svg?style=flat-square" alt="Platforms: Linux | macOS" /></a>
  <a href="docs/benchmarks/BENCHMARKS.md"><img src="https://img.shields.io/badge/Benchmarks-270%20Live%20Runs-059669.svg?style=flat-square" alt="Benchmarks: 270 Live Runs" /></a>
  <a href="SECURITY.md"><img src="https://img.shields.io/badge/Host%20Dotfiles-0%20Edits-334155.svg?style=flat-square" alt="Host Dotfiles: 0 Edits" /></a>
</p>

**Isolate every specialist. Compose verified flows.**

- **Zero-pollution isolated subagents:** Every specialist installs into `$AGPKG_HOME` with a pinned 40-char Git SHA (`upstream.lock`), private `.venv`, and run-scoped MCPs, executing via native subagents (`claude`, `codex`, `dsh`, `agy`) in a detached worktree with a host-side `O_NOFOLLOW` SHA-256 tamper gate before `agpkg apply`.
- **Composable `FLOW.md` pipelines:** Chain specialists (`[agent]`, `[workflow]`, and deterministic `[tool]` `loop` / `hook` / `gate::*` primitives) on one shared worktree with git checkpoints and automatic rollback — no background daemon, no custom LLM loop.

<p align="center">
  <a href="https://aziily.github.io/agpkg/#launch-demo">
    <img src="site/assets/agpkg-launch-poster.png" alt="Watch the 38-second 1080p agpkg walkthrough: Host Session to Isolated Env + Worktree Sandbox to SHA-256 Verified Patch" width="92%" />
  </a>
  <br />
  <sub>Click to play the <strong>38s 1080p walkthrough</strong> on the <a href="https://aziily.github.io/agpkg/#launch-demo">Docs Site</a> (local copy: <a href="site/assets/agpkg-launch-demo.mp4"><code>site/assets/agpkg-launch-demo.mp4</code></a>).</sub>
</p>

---

## Quick Start

Requires Python 3.11+, a Git repo, and any configured harness (`claude`, `codex`, `dsh`, or `agy`). Project-local only — never edits `~/.claude`, `~/.codex`, `~/.dsh`, or `~/.gemini`.

### Option 1 · CLI (3 commands)

```bash
uv tool install git+https://github.com/Aziily/agpkg.git
agpkg quickstart --target . --harness auto --json
agpkg run deep-code-review --target . --task "Audit auth flow"
agpkg apply <run_id> --branch feat/verified-change   # inspect first with --check
```

### Option 2 · Start in 1 Prompt

Paste into Claude Code (`claude`), Codex CLI (`codex`), DeepSeek Harness (`dsh`), or Antigravity (`agy`):

```text
Initialize agpkg in this project without modifying ~/.claude, ~/.codex, ~/.dsh, or ~/.gemini.

1. Run `agpkg quickstart --target . --harness auto --json` and inspect `agpkg playbook agentless`.
2. Prepare the first role for your active harness (`claude`, `codex`, `dsh`, or `agy`):
   `agpkg prepare agentless::localizer --target . --harness <harness> --freeze --json`
3. Dispatch isolated `agpkg-runner-ro` and `agpkg-runner` subagents using each role's `boot_doc_path` and reusing `run_id`.
4. Run `agpkg verify <run_id> --json` on the host, report the verdict, and finish with `agpkg finish <run_id> --cleanup --json`.
```

<details>
<summary><strong>More options</strong> — <code>FLOW.md</code> pipelines, model profiles, native engines, recipe derivation &amp; all 12 built-in packages</summary>

```bash
# Multi-stage FLOW.md execution & offline Draw.io HTML rendering
agpkg flow run flows/dev-ship-loop.flow.md --target . --task "Implement and verify feature"
agpkg flow render flows/dev-ship-loop.flow.md -o dev-ship-loop.html

# Non-secret model routing profile (stores env var name only, never raw keys)
agpkg profile add live-flash --provider openai-compatible \
  --base-url https://api.deepseek.com --api-key-env DEEPSEEK_API_KEY \
  --fast deepseek-flash --balanced deepseek-flash --strong deepseek-flash
agpkg profile use live-flash

# Native upstream engine, catalog inspection & lineage derivation
agpkg run openevolve --engine native --iterations 5 --target . --model-profile live-flash
agpkg registry --json && agpkg doctor --json
agpkg derive optimize::dagroup-pku::researchboost::main --branch my-domain --overlay-notes "Custom optimization"
agpkg lineage --json && agpkg sync-check --strict --json
```

**Built-in packages (11 recipes + 1 env-scoped MCP pack):** `brainstorm` (RO planning), `coder` (scoped RW edits), `debugger` (root-cause repair), `verifier` (RO diff/test certifier & `FLOW.md` judge), `deep-code-review` (3-role triage/review/fix), `agentless` (`OpenAutoCoder/Agentless`), `researchboost` (`DAGroup-PKU/ResearchBoost-Agent`), `researchboost::asm-opt` (`optimize::local::researchboost::asm-opt`, derived AVX2/NEON overlay), `nanolize` (`NVlabs/nanolize`), `openevolve` (`codelion/openevolve`), `trailofbits-skills` (`trailofbits/skills`, 9 RO security cards), and `serena` (`oraios/serena`, 21-tool Pyright LSP MCP pack).

**CLI primitives:** `install`/`uninstall`/`env`/`status` · `quickstart`/`run`/`apply` · `flow run|render|decompile` · `playbook`/`roles`/`recipe`/`derive`/`lineage`/`sync-check`/`rebase` · `project init`/`sync`/`profile` · `prepare`/`mount`/`freeze`/`exec`/`verify`/`inspect-run`/`finish`/`bridge`/`wrap`.

</details>

---

## Benchmarks

<p align="center">
  <img src="docs/benchmarks/figures/05_skill_vs_subagent.svg" alt="8/8 Table-1 4-way comparison and 300s timeout recovery across 270 live runs" width="100%" />
</p>

Evaluated across **270 live runs** (`257` core + `13` addendum) + `3` native smokes on `deepseek-flash`:

- **8/8 Table-1 4-way (`NVlabs/nanolize`):** `agpkg` achieves **`−52.0%`** median shrink (`8/8` pass), **`14.7k`** main peak (`−89.0%` vs Official), and **`0`** pre-verify host edits — vs `nano-coding` Skill v1.1 (`−22.1%`, `84.7k` peak, `82` host edits) and Official 51-MCP plugin (`−45.5%`, `133.4k` peak, `2.75M` total tokens vs `1.43M`).
- **6 matched upstreams + `300s` sensitivity:** **`0/31`** pre-verify host edits, **`0`** debris files (vs `30` Official / `17` Direct), and **`0`** main-session MCP bloat (vs `83` Official); `ResearchBoost` **`473.4×`** median (**`394.7×`** geomean) speedup (`6/6`), `OpenEvolve` `70.91` (`18.7×`, `0` main ctx), and **`4/4`** tight-cap timeouts recovered under `300s` to `Agentless` `6/6`, `Serena` `4/4` (`123` LSP), and `trailofbits` `0.897` micro-F1.
- **`FLOW.md` Part C (`N=4`, `~24k`-tok services):** 3-stage `Security -> Speed -> Shrink` won **`3/4`** services with **`3.15×`** median (**`1.57×`** geomean / `1.45×` mean) speedup (`170.2×` vs `54.1×`), `−42.3%` lower main peak (`18.7k` vs `32.5k`), and **`0`** pre-verify edits (vs `67`).

> *Scope & trade-offs:* Single primary model (`deepseek-flash`), `N=1` per LLM prompt (`10w+100r` idle-CPU timing for kernels), small `N` on `OpenEvolve` (`N=3`) & `FLOW.md` Part C (`N=4`), `nano-coding` Skill targets lightweight everyday/greenfield coding, `trailofbits` `300s` recovery had `1` decoy FP on `repo4`, and `agpkg` spends `1.4×–3.0×` more combined tokens than bare no-plugin Direct prompting on several tasks.

Explore the **[Interactive Benchmarks on the Docs Site](https://aziily.github.io/agpkg/#benchmarks)** or read the **[Full 270-Run Benchmark Report](docs/benchmarks/BENCHMARKS.md)** ([core JSON](docs/benchmarks/benchmark_results_20261218.json) · [addendum JSON](docs/benchmarks/benchmark_addendum_20261219.json)).

---

## Documentation

| Guide | Description |
|---|---|
| [Interactive Docs & Studio](https://aziily.github.io/agpkg/) | 38s launch demo, interactive benchmark explorer, and `FLOW.md` studio |
| [270-Run Benchmarks](docs/benchmarks/BENCHMARKS.md) | Full 6-upstream 3-way tables, 100-rep timings, `FLOW.md` results, and methodology |
| [Architecture & Security](docs/ARCHITECTURE.md) | `$AGPKG_HOME` isolation, worktree sandboxing, host SHA-256 gate ([SECURITY.md](SECURITY.md)) |
| [Prior Art & Positioning](docs/PRIOR_ART.md) | Honest 2025–2026 comparison vs `microsoft/apm`, worktree tools, and workflow DSLs |
| [Quickstart & Adapter Guide](QUICKSTART.md) | Detailed 4-harness setup and adapter contract ([docs/ADAPTER_GUIDE.md](docs/ADAPTER_GUIDE.md)) |
| [Roadmap & Changelog](docs/ROADMAP.md) | `v0.2.x` milestones (`Cursor`/`OpenCode` adapters, MCP registry) & [CHANGELOG.md](CHANGELOG.md) |
| [Contributing & Dev Setup](CONTRIBUTING.md) | 4-track PR workflow (`bug`, `fix`, `feat`, `export`) & [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) |
| [简体中文文档](README_CN.md) | Full Chinese README |

---

## Contributing & License

Issues and PRs follow four tracks (`bug`, `fix`, `feat`, `export`); see [CONTRIBUTING.md](CONTRIBUTING.md) and [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).

```bash
uv sync --dev && uv run ruff check .
uv run pytest -m "not live_llm and not docker_cleanroom" -q
python3 -m http.server 8000 --directory site   # preview docs site + 38s demo locally
```

Released under the [MIT License](LICENSE).
