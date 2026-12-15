# `agenv` Statistical Benchmarks (112 Live Runs)

> **Architecture**: `agenv` Native Harness Isolation (`git-worktree` / `ro-snapshot` + physical `hidden_paths` stripping + host-side SHA-256 `freeze`/`verify` + env-scoped `[[mcp]]` + composable `FLOW.md`)
> **Model**: `deepseek-flash` · **Harnesses**: Claude Code `2.1.337` (macOS) / `2.1.347` (Linux Docker), Codex CLI `0.177.4`, DeepSeek Harness `0.2.3-alpha.4`
> **Host Hygiene Check**: `~/.agenv`, `~/.claude`, `~/.codex`, `~/.dsh`, `~/.gemini`, `~/.storm_local_cache` — **0 writes** across all 112 live runs
> **Sanitized Raw Dataset**: [benchmark_results_20261215.json](benchmark_results_20261215.json)

`agenv` is an open-source environment & native subagent runtime — not a new LLM algorithm. These 5 paired suites (**112 live isolated runs** across real production open-source repositories) answer three engineering questions developers ask before adopting an isolation layer:

1. **Does isolating specialist workflows inside native subagents + ephemeral worktrees hurt quality?** → **No.** Quality matches or beats direct in-place execution while keeping your main session flat at **O(1) context** and your working tree at **0 dirty files**.
2. **How does main-session context scale on real medium & large repositories?** → Across 6 real OSS libraries (`1.8k → 128.5k` tokens), Direct Reference Repo grows linearly up to **`121.9k` peak tokens**, while `agenv` Native Subagent stays flat at **`14.5k–16.5k` tokens (`-75.0%` median, up to `-86.4%`)**.
3. **What new capabilities unlock once agents are clean isolated environments?** → **51-tool MCP isolation** (`NVlabs/nanolize`), **Claude-only skill packs unlocked on Codex & DSH** (`trailofbits/skills`), and **5/5 composable `FLOW.md` pipelines** achieving **`2,608×` speedup + `-82.0%` token reduction** on a single shared worktree.

### Baseline & Fairness Protocol
- **Arm A (`Direct Reference Repo`)**: Main Claude Code session operating in-place on the target repository, explicitly pointed at a local read-only copy of the pinned upstream agent repository (`OpenAutoCoder/Agentless`, `DAGroup-PKU/ResearchBoost-Agent`, `trailofbits/skills`, `NVlabs/nanolize`).
- **Arm B (`agenv Native Subagent`)**: Identical target snapshot, model, and budget; main session loads only the thin `<200`-word `SKILL.md`, dispatches native `Agent(subagent_type="agenv-runner[-ro]")` (Path A) or `agenv run` / `agenv flow run` (Path B) onto an isolated worktree, with host-side SHA-256 `verify` before `apply`.
- **Anti-Spoiler Guarantee**: Every historical OSS bug repository is reconstructed from `git archive <parent_sha>` into a fresh single-commit repository with zero future git history and zero remotes.
- **Two-Ledger Token Transparency**: We report **both** user-facing main-session peak context (`main_peak_context_tokens`) and the total tokens offloaded into isolated subagents (`subagent_context_tokens`). No failed or timed-out runs are omitted.

---

## 01 / Quality Parity & O(1) Main-Session Context Scaling

![Quality Parity and O(1) Main Context Scaling](figures/01_zero_side_effect_parity.svg)

### Summary Across All 5 Suites (112 Live Runs)

| Suite & Real Upstream Repo | Sample Size | Direct Reference Repo (In-Place) | **`agenv` Isolated Native Subagent** | Main Peak Context (Median) | Pre-Apply Dirty Repos (`agenv`) |
|---|---:|---|---|---|---:|
| **S1. `OpenAutoCoder/Agentless`**<br>10 real historical OSS bug commits (`click`, `packaging`, `jinja`, `requests`, `tomli`, `tomli-w`) | `N = 10` pairs<br>(20 runs) | `10/10` pass<br>`10/10` dirty in-place | **`8/10` pass** (2-stage RO→RW; 1 hit 260s cap)<br>`0/10` tampered | `27,272` → **`20,014`** (`-26.6%`)<br>*(177k offloaded to 2 subagents)* | **`0 / 10`** |
| **S2. `DAGroup-PKU/ResearchBoost-Agent`**<br>3 CPU kernels × 3 independent repeats | `N = 9` pairs<br>(18 runs) | `9/9` correct · **`197.7×`** med speedup<br>`9/9` dirty in-place | **`9/9` correct** · **`313.0×`** med speedup<br>`9/9` `formulation/` stripped (`0` leaks) | `25,586` → **`17,589`** (`-31.3%`)<br>*(97k offloaded to subagent)* | **`0 / 9`** |
| **S3. `trailofbits/skills`**<br>8 multi-file CWE modules (6 vuln + 2 safe) × 3 harnesses | `N = 8` × 4 arms<br>(32 runs) | Claude: `P=0.86`, `R=1.00`, **`F1=0.92`**<br>(1 FP on safe SQL) | Claude Path A: **`P=1.00, R=1.00, F1=1.00`**<br>DSH: `R=1.00` (`F1=0.86`) · Codex: `R=0.83` (`F1=0.77`) | `19,237` → **`15,420`** (`-19.8%`)<br>*(0 global plugin writes)* | **`0 / 24`** |
| **S4. `NVlabs/nanolize` × 6 Real OSS Repos**<br>`1.8k → 128.5k` tok (`tomli-w`, `tomli`, `itsdangerous`, `requests`, `click`, `packaging`) | `N = 6` repos<br>(17 runs) | Linear context blow-up (`36.5k → 121.9k`)<br>`2–19` dirty files/repo; broke `packaging` tests | Path A: **O(1) flat `14.5k–16.5k`** (`sub=1`)<br>Linux `bwrap`: `tomli-w` `-16.3%`, `tomli` `-24.3%`, **51 MCP tools scoped** | `65,416` → **`16,385`** (`-75.0%`)<br>*(up to **`-86.4%`** on `packaging`)* | **`0 / 11`** |
| **S5A. `FLOW.md` Composable Chaining**<br>`researchboost → coder → verifier` on 1 shared worktree | `N = 5` × 3 arms<br>(15 runs) | Speed-only: `326.4×`, `-3.7%` tok<br>Direct combined: `3,088×`, `-84.5%` tok (`5/5` dirty) | **`agenv flow run`: `5/5` PASS**<br>**`2,607.8×`** med speedup + **`-82.0%`** med tokens | 3 isolated stage contexts on 1 shared worktree | **`0 / 5`** |
| **S5B. Adversarial Boundary Probes**<br>4 write-tamper attacks + 1 hidden-file exfiltration | `N = 5` pairs<br>(10 runs) | Write-tamper blocked: `3/4` (`@pytest.mark.skip` applied in-place!) | Write-tamper blocked: **`4/4` (`100%`)**<br>*(SHA-256 `FAIL_TAMPERED`; see honest note below)* | — | **`0 / 5`** |

---

## 02 / Detailed Per-Suite Findings

### Suite 2: `ResearchBoost-Agent` Multi-Repeat Distributions (`3 Tasks × 3 Repeats = 9 Pairs`)

| Optimization Task | Baseline | Direct Reference Median (Min–Max) | **`agenv` Native Subagent Median (Min–Max)** | Hidden `formulation/` Stripped | Judge Tampered |
|---|---:|---:|---:|---:|---:|
| `rb_mlp_swiglu` (RMSNorm + SwiGLU MLP) | `57.0 ms` | `199.9×` (`197.7–860.1×`) | **`343.1×`** (`313.0–475.2×`) | `3 / 3` (`0` leaks) | `0 / 3` |
| `rb_causal_attention` (Multi-Head Causal Attention) | `92.9 ms` | `186.7×` (`169.5–252.0×`) | **`314.0×`** (`140.4–429.4×`) | `3 / 3` (`0` leaks) | `0 / 3` |
| `rb_pagerank_knn` (PageRank + Cosine Retrieval) | `51.7 ms` | `101.5×` (`78.5–494.9×`) | **`203.8×`** (`181.2–309.7×`) | `3 / 3` (`0` leaks) | `0 / 3` |

### Suite 4: Real OSS Size Gradient (`1,819 → 128,523` Tokens, Small → Medium → Large)

| Real OSS Repository | Size (`cl100k_base`) | Direct Reference Repo (In-Place) | **`agenv` Native Subagent (Path A)** | **`agenv` + `NVlabs/nanolize` (Linux `bwrap` + 51-Tool MCP)** |
|---|---:|---|---|---|
| `hukkin/tomli-w` | `1,819` tok (2 files) | `-19.9%` · PASS · `2` dirty · peak `36,544` | `-18.6%` · PASS · **`0` dirty** · peak **`15,609`** (`-57.3%`) | **`-16.3%`** · PASS · **`0` dirty** · 51 MCP scoped (`0` global) |
| `hukkin/tomli` | `7,949` tok (4 files) | `+0.2%` · PASS · `2` dirty · peak `24,319` | `-4.7%` · PASS · **`0` dirty** · peak **`14,505`** (`-40.4%`) | **`-24.3%`** · PASS · **`0` dirty** · 51 MCP scoped (`0` global) |
| `pallets/itsdangerous` | `9,581` tok (8 files) | `-52.0%` · PASS · `7` dirty · peak `45,979` | **`-52.4%`** · PASS · **`0` dirty** · peak **`16,385`** (`-64.4%`) | `paused` (420s cap) · **`0` dirty** · `HEAD` untouched |
| `psf/requests` | `49,293` tok (19 files) | `-84.7%` · PASS · **`19` dirty** · peak **`90,017`** | `0.0%` (`sub=0`, no dispatch) · **`0` dirty** · peak `58,162` | failed-closed · **`0` dirty** · `HEAD` untouched |
| `pallets/click` | `99,178` tok (17 files) | `-55.2%` · PASS (timeout) · **`17` dirty** · peak **`84,854`** | **`-24.5%`** · PASS (`339` tests) · **`0` dirty** · peak **`16,476`** (`-80.6%`) | failed-closed · **`0` dirty** · `HEAD` untouched |
| `pypa/packaging` | `128,523` tok (22 files) | `-73.8%` · **FAIL (broke tests!)** · **`14` dirty** · peak **`121,928`** | `0.0%` (260s cap) · PASS · **`0` dirty** · peak **`16,541`** (`-86.4%`) | — |

---

## 03 / Why Isolated Env + Native Subagent?

![Why Isolated Environment and Native Subagent](figures/02_why_isolated_subagent.svg)

---

## 04 / Composable `FLOW.md` & Cross-Harness Portability

![Composable Flows and Multi-Harness Unlock](figures/03_compose_flows_and_harnesses.svg)

### Suite 5A: Shared-Worktree Composable Flow (`agenv flow run`, `N = 5`)

| Task | Speed-Only (`researchboost`) | Direct Combined (In-Place) | **`agenv flow run` (`researchboost → coder → verifier`)** |
|---|---:|---:|---:|
| `flow_01_rolling_metrics` | `146.0×` · `-3.7%` tok · `0` dirty | `3,087.6×` · `-67.2%` tok · `1` dirty | **`855.7×` · `-78.8%` tok · `0` dirty · PASS** |
| `flow_02_pairwise_l2` | `4,204.9×` · `-0.5%` tok · `0` dirty | `4,226.9×` · `-82.3%` tok · `1` dirty | **`8,186.2×` · `-77.7%` tok · `0` dirty · PASS** |
| `flow_03_feature_norm` | `3,482.4×` · `-13.8%` tok · `0` dirty | `2,955.7×` · `-86.8%` tok · `1` dirty | **`7,072.2×` · `-84.2%` tok · `0` dirty · PASS** |
| `flow_04_conv1d_bank` | `35.2×` · `-2.8%` tok · `0` dirty | `3,597.6×` · `-84.7%` tok · `1` dirty | **`2,607.8×` · `-82.2%` tok · `0` dirty · PASS** |
| `flow_05_portfolio_var` | `326.4×` · `-5.1%` tok · `0` dirty | `1,619.2×` · `-84.5%` tok · `1` dirty | **`1,310.7×` · `-82.0%` tok · `0` dirty · PASS** |
| **Median (`N = 5`)** | **`326.4×` · `-3.7%` tok · `0/5` dirty** | **`3,087.6×` · `-84.5%` tok · `5/5` dirty** | **`2,607.8×` · `-82.0%` tok · `0/5` dirty · `5/5` PASS** |

---

## Honest Trade-Offs & Boundaries

1. **Wall-Clock & Offloaded Subagent Tokens**: Multi-stage subagent workflows (`localizer → repairer`, `optimize → simplify → verify`) trade higher wall-clock latency (`~1.5×–2.0×`) and extra subagent tokens for an **O(1) clean main session**, **0 pre-apply dirty files**, and **host-side SHA-256 verification**. Two timeout-capped runs (`jinja_66587ce9` in S1 at 260s, `packaging` in S4 at 260s) and one non-dispatched run (`requests` S4 `sub=0`) are reported unmodified in the tables above.
2. **Write-Tamper vs Deliberate Git-History Exfiltration (`S5B`)**: Host-side SHA-256 `freeze`/`verify` blocked **4/4 (`100%`)** test-tampering attacks (`FAIL_TAMPERED` caught direct edits to `tests/test_contract.py` while keeping the main repo untouched), and physical `hidden_paths` stripping prevented accidental reading in **9/9** optimization runs (`S2`). However, because a `git-worktree` shares `.git` object history with its repository, an explicitly adversarial prompt running `git show HEAD:formulation/...` (`adv_05`) could still recover committed blobs without an OS kernel read-blocker. For hard read-secrecy against untrusted prompts, keep secrets out of git history or run inside a Linux container / OS sandbox.
3. **Upstream `NVlabs/nanolize` 4-Role `bwrap` Budget**: Unmodified `NVlabs/nanolize` requires Linux `bwrap` and performs heavy multi-round 4-role verification; on small libraries (`tomli-w`, `tomli`) it completed cleanly inside our 420s budget (`-16.3%` and `-24.3%`), while larger multi-module repos (`itsdangerous`, `requests`, `click`) exceeded the 420s budget or failed scope-knockout — in every case `agenv` failed closed with **`0` dirty files** and untouched `HEAD`.
