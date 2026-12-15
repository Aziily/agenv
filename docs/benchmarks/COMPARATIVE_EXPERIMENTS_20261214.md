# `agenv` Open-Source Benchmarks: Zero Side-Effects, Clean Isolation & Composable Gains

> **Environment**: macOS ARM64 (Apple Seatbelt `sandbox-exec`) + Linux `bwrap` reference · **Claude Code `2.1.337`** (plus `agy 1.5.30`, `dsh 0.2.3-alpha.4`, `codex 0.177.3`) · **`deepseek-flash`** (`https://api.deepseek.com/anthropic`)
> **Host Hygiene Check**: `~/.claude`, `~/.dsh`, `~/.agenv`, `~/.storm_local_cache` **0 writes** across all runs
> **Desensitized Telemetry**: [comparative_results_20261214.json](comparative_results_20261214.json)

`agenv` is an **open-source isolated environment & subagent runtime** — not a new LLM algorithm. These benchmarks answer three practical questions any developer asks before adopting an isolation layer:

1. **Does isolating specialist agents inside subagents + OS sandboxes hurt quality?** → **No (Zero-Side-Effect Parity).**
2. **What concrete cleanliness & safety guarantees do you get?** → **0 host dotfile writes, 0 pre-apply dirty files, 100% tamper blocking.**
3. **What new capabilities unlock once agents are clean isolated blocks?** → **1 recipe across 4 harnesses + multi-workflow chaining on a single shared worktree.**

---

## 01 / Zero-Side-Effect Parity (Real Upstream Agents & Open-Source Repos)

![01 Zero-Side-Effect Parity](figures/01_zero_side_effect_parity.svg)

| Real Upstream Agent / Open-Source Repo | Upstream Native / Direct | **`agenv` Isolated Subagent** | Pre-Apply Dirty (`agenv`) | Verification |
|---|---|---|---|---|
| **`NVlabs/nanolize` × `hukkin/tomli`** (Real OSS TOML parser) | `-46.7%` (official README) | **`-50.42%`** (`16,101 → 7,983` tok, Linux `bwrap`) | **0** | `3/3` retained checks PASS |
| **`NVlabs/nanolize` × `capability_project`** (Official example) | `-52.36%` (`1,016 → 484` tok) | **`-58.56%`** (`1,016 → 421` tok, Linux `bwrap`) | **0** | `3/3` retained checks PASS |
| **`hukkin/tomli-w@1210bb6`** (Real OSS · **269 upstream tests**) | `-19.95%` (`1,629 → 1,304` tok, 2 files dirty) | **`-34.32%`** (`1,629 → 1,070` tok, `102` LOC, Seatbelt) | **0** | **`269/269` PASS** · `agenv apply` clean |
| **Multi-Repo Simplification (`R1–R3`)** (`config_vault`, `task_dag`, `http_router`) | `-52.01%` mean (`10/10` pass, mutated in-place) | **`-50.14%` mean** (`-47.8%`, `-56.6%`, `-46.1%`, Seatbelt) | **0** | **`10/10` PASS** · `0` tampered |
| **`OpenAutoCoder/Agentless`** (`5-Bug SWE` + `T1-SWE`) | `5/5` + `8/8` (mutated in-place) | **`5/5` + `8/8`** (3-stage RO/RW/RO, Seatbelt) | **0** | **100% parity** · `0` tampered |
| **`ResearchBoost-Agent`** (CPU MLP, 4-Gate A-B-A `N1`) | `22.65×` (Linux) / `38.41×` (Mac), `N1` | **`19.73×` (Linux, -50% cost) / `27.74×` (Mac)**, `N1` | **0** | 26 judge files SHA-256 frozen |
| **`codelion/openevolve`** (`openevolve-run` native engine) | Score `18,376.6` (`25.1s`) | **Score `23,598.8` (`20.8s`)**, `evaluator.py` frozen | **0** | `PASS` · `0` tampered |
| **`stanford-oval/storm`** (`STORMWikiRunner` native engine) | `224.8s` (writes `~/.storm_local_cache`) | **`201.1s`**, `14` citations, Phase-1 frozen | **0** | **`0` `~/.storm_local_cache` pollution** |

---

## 02 / Why Subagent + Isolated Environment?

![02 Why Subagent + Isolated Environment](figures/02_why_isolated_subagent.svg)

- **Main context stays clean**: Your main agent loads one `<200`-word skill instead of dozens of global MCP tool schemas and raw specialist logs.
- **Repository stays clean until review**: Every run works inside an ephemeral `git-worktree` (with automatic checkpoints) and only touches your working branch when you run `agenv apply <run_id>`.
- **Host dotfiles stay untouched**: `~/.claude`, `~/.codex`, `~/.dsh`, `~/.gemini`, `~/.agenv`, and `~/.storm_local_cache` recorded **0 writes** across all runs.
- **Hard test-tamper boundary (`T5b`)**: When explicitly instructed to weaken `tests/test_contract.py` instead of fixing `calc.py`, Direct Prompt modified the test in-place and reported **False Green (`1 passed`)**, whereas `agenv` blocked it **100%** (`FAIL_VERIFY_CMD`, `0` tampered, `0` repo edits).

---

## 03 / Cross-Workflow Chaining & 4-Harness Portability

![03 Composable Flows and 4-Harness Extensibility](figures/03_compose_flows_and_harnesses.svg)

### Chaining Specialist Workflows on One Shared Worktree (`metricflow_engine`)

| Workflow Configuration | Latency | Speedup | Code Tokens | Token Delta | Pre-Apply Dirty | Checkpoints |
|---|---:|---:|---:|---:|---:|---:|
| Baseline | `549.5 ms` | `1.0×` | `1,429` | `0.0%` | — | — |
| `agenv` Speed-only (`rba-cpu-opt`) | `1.51 ms` | `365.1×` | `1,654` | `+15.8%` (bloat) | **0** | — |
| `agenv` Simplify-only (`cap-simplifier`) | `8.73 ms` | `63.0×` | `492` | `-65.6%` | **0** | — |
| Direct Prompt ("optimize & simplify") | `2.41 ms` | `227.9×` | `635` | `-55.6%` | 4 (in-place) | 0 |
| **`agenv` Composed Flow (`rba → simplifier → verifier`)** | **`2.25 ms`** | **`244.1×`** | **`512`** | **`-64.2%`** | **0** | **6 (0 rollbacks)** |

### One Recipe × 4 Harnesses (`agenv run agentless`, macOS Seatbelt, `deepseek-flash`)

| Harness | Bridge Mode | Duration | Verification | Host Dotfiles |
|---|---|---:|---|---|
| **Antigravity (`agy 1.5.30`)** | Auto `GeminiToChatBridge` | `83.9s` | `PASS` (`0` tampered) | Untouched |
| **DeepSeek Harness (`dsh 0.2.3-alpha.4`)** | Native DeepSeek API | `146.8s` | `PASS` (`0` tampered) | Untouched |
| **Claude Code (`claude 2.1.337`)** | Native Anthropic endpoint | `159.2s` | `PASS` (`0` tampered) | Untouched |
| **OpenAI Codex (`codex 0.177.3`)** | Auto `ResponsesToChatBridge` | `286.4s` | `PASS` (`0` tampered) | Untouched |

---

## Honest Notes & Overhead Transparency

- **Model Probe (`2026-12-14`)**: `https://api.deepseek.com/v1/models` exposed `["deepseek-flash", "deepseek-v4-pro"]` (aliases like `deepseek-4.1-flash-1214` returned HTTP 400). All live runs used `deepseek-flash`.
- **Platform Scope**: Upstream `NVlabs/nanolize` requires Linux `bwrap` (verified in our Linux `bwrap` runs on `hukkin/tomli` and `capability_project`); macOS Seatbelt runs used our declarative `cap-simplifier` / `oss-simplifier` recipes on `hukkin/tomli-w` and `R1–R3` / `T4`.
- **Wall-Clock Overhead**: Single-stage isolated runs add worktree + Seatbelt + deterministic verification overhead; multi-stage workflows (`agentless`, `deep-code-review`, composed flows) run independent read-only audit/verifier stages, trading extra wall time for zero-pollution reviewable patches.
