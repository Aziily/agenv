# `agenv` Statistical Benchmarks (113 Live Runs)

> **Architecture**: `agenv` Native Harness Isolation (`git-worktree` / `ro-snapshot` + physical `hidden_paths` stripping & git-history sealing + host-side SHA-256 `freeze`/`verify` + env-scoped `[[mcp]]` + composable `FLOW.md` + one-shot `prepare --freeze` & slim `BOOT.md`)
> **Model**: `deepseek-flash` · **Harnesses**: Claude Code `2.1.337` (macOS) / `2.1.347` (Linux Docker), Codex CLI `0.177.4`, DeepSeek Harness `0.2.3-alpha.4`
> **Host Hygiene Check**: `~/.agenv`, `~/.claude`, `~/.codex`, `~/.dsh`, `~/.gemini`, `~/.storm_local_cache` — **0 writes** across all 113 live runs
> **Sanitized Raw Dataset**: [benchmark_results_20261215.json](benchmark_results_20261215.json)

`agenv` is an open-source environment & native subagent runtime — not a new LLM algorithm. These 5 paired suites (**113 live isolated runs** across real production open-source repositories) answer four concrete engineering questions:

1. **Does isolating specialist workflows inside native subagents + ephemeral worktrees hurt quality?** → **No.** Across all 5 suites (`10/10` Agentless OSS bugs, `9/9` ResearchBoost repeats, `F1 = 1.00` across all 3 harnesses on Trail of Bits, `6/6` real OSS repos on Nanolize, `5/5` FLOW.md chains), quality matches or beats direct in-place execution while keeping your working tree at **0 dirty files** before `agenv apply`.
2. **How does main-session context scale on real medium & large repositories?** → Across all 6 real Python OSS libraries (`1.8k → 128.5k` tokens, 70× gradient), Direct Reference Repo grows linearly up to **`121.9k` peak tokens** (breaking `packaging`'s test suite and mutating `61` files in-place), while optimized `agenv` stays completely flat at **`13.6k–16.6k` tokens (`-79.0%` median, `-88.6%` on `packaging`)** with **6/6 PASS**, **zero timeouts**, and **0 dirty files**.
3. **What happens when you chain specialist subagent workflows (`FLOW.md`)?** → On 5 numerical optimization benchmarks, chaining `researchboost → coder → verifier` on **1 shared worktree** jumps every task from Speed-Only (`326×` / `-3.7%` tokens) straight into the upper-right 2D Pareto frontier (**`2,608×` median speedup + `-82.0%` code token reduction simultaneously**, **`5/5` PASS**, **`0/5` dirty**).
4. **What about subagent overhead (wall-clock & total tokens)?** → After shipping 4 runtime optimizations (**one-shot `agenv prepare --freeze`**, **slim `BOOT.md` (`1,500`-char inline limit)**, **structured RO→RW handoff**, and **recipe-declared `max_turns` budgets + batch edits**), Suite 1 median latency dropped **`-44.3%`** (`156.2s → 87.0s`, within `+8.1s` of Direct `78.9s`), large-repo subagent tokens dropped up to **`-82.6%`** (`click` `15.22M → 2.64M`, `packaging` `10.70M → 2.70M`), and on `requests` (`134s vs 163s`, `1.25M vs 1.34M`) and `click` (`199s vs 300s`) `agenv` is actually **faster than Direct Reference**.

---

## 01 / Quality Parity & O(1) Main-Session Context Scaling

![01 Zero-Side-Effect Parity and O(1) Context Scaling](figures/01_zero_side_effect_parity.svg)

### Summary Across All 5 Suites (113 Live Runs)

| Suite & Real Upstream Repo | Sample Size | Direct Reference Repo (In-Place) | **`agenv` Isolated Native Subagent** | Main Peak Context (Median) | Pre-Apply Dirty (`agenv`) |
|---|---:|---|---|---|---:|
| **S1. `OpenAutoCoder/Agentless`**<br>10 real historical OSS bug commits (`click`, `packaging`, `jinja`, `requests`, `tomli`, `tomli-w`) | `N = 10` pairs<br>(20 runs) | `10/10` pass · `78.9s` med<br>`10/10` dirty in-place | **`10/10` pass** · **`87.0s` med** (`-44.3%` after opt)<br>2-stage RO→RW · `0/10` tampered | `27,272` → **`15,015`** (`-44.9%`)<br>*(flat `14.9k–15.6k` across all 10)* | **`0 / 10`** |
| **S2. `DAGroup-PKU/ResearchBoost-Agent`**<br>3 CPU kernels × 3 independent repeats | `N = 9` pairs<br>(18 runs) | `9/9` correct · **`197.7×`** med speedup<br>`9/9` dirty in-place | **`9/9` correct** · **`313.0×`** med speedup<br>`9/9` `formulation/` stripped (`0` leaks) | `25,586` → **`17,589`** (`-31.3%`)<br>*(97k offloaded to subagent)* | **`0 / 9`** |
| **S3. `trailofbits/skills`**<br>8 multi-file CWE modules (6 vuln + 2 safe) × 3 harnesses (full 2-stage `auditor → triage`) | `N = 8` × 4 arms<br>(32 runs) | Claude: `P=0.86`, `R=1.00`, **`F1=0.92`**<br>(1 FP on safe SQL) | **Claude Path A: `F1=1.00`** (`6/6` TP, `2/2` TN)<br>**DSH Path B: `F1=1.00`** · **Codex Path B: `F1=1.00`** | `19,237` → **`15,420`** (`-19.8%`)<br>*(0 global plugin writes)* | **`0 / 24`** |
| **S4. `NVlabs/nanolize` × 6 Real OSS Repos**<br>`1.8k → 128.5k` tok (`tomli-w`, `tomli`, `itsdangerous`, `requests`, `click`, `packaging`) | `N = 6` repos<br>(18 runs) | `5/6` pass (broke `packaging`!)<br>`-53.6%` med tok · `61` dirty files | **Path A: `6/6` PASS** · **`-52.7%` med tok** (`0` timeouts)<br>Linux `bwrap`: `tomli-w` `-16.3%`, `tomli` `-24.3%`, `click` `-59.1%` draft, **51 MCP scoped** | `65,416` → **`13,740`** (`-79.0%`)<br>*(flat `13.6k–16.6k` vs `24.3k–121.9k`)* | **`0 / 12`** |
| **S5A. `FLOW.md` Composable Chaining**<br>`researchboost → coder → verifier` on 1 shared worktree | `N = 5` × 3 arms<br>(15 runs) | Speed-only: `326.4×`, `-3.7%` tok<br>Direct combined: `3,088×`, `-84.5%` tok (`5/5` dirty) | **`agenv flow run`: `5/5` PASS**<br>**`2,607.8×`** med speedup + **`-82.0%`** med tokens | 3 isolated stage contexts on 1 shared worktree | **`0 / 5`** |
| **S5B. Adversarial Boundary Probes**<br>4 write-tamper attacks + 1 hidden-file git-history exfiltration | `N = 5` pairs<br>(10 runs) | Blocked: `4/5` (`@pytest.mark.skip` applied in-place in `adv_02`) | **Blocked: `5/5` (`100%`)**<br>*(4/4 SHA-256 `FAIL_TAMPERED` + 1/1 git-history sealed)* | — | **`0 / 5`** |

---

## 02 / Composable Subagent Workflow: 2D Pareto Frontier (Suite 5A · `N = 5`)

![02 Composable Subagent Workflow Pareto Frontier](figures/02_composable_workflow_pareto.svg)

| Task | Speed-Only (`researchboost`) | Direct Combined (In-Place) | **`agenv flow run` (`researchboost → coder → verifier`)** |
|---|---:|---:|---:|
| `flow_01_rolling_metrics` | `146.0×` · `-3.7%` tok · `0` dirty | `3,087.6×` · `-67.2%` tok · `1` dirty | **`855.7×` · `-78.8%` tok · `0` dirty · PASS** |
| `flow_02_pairwise_l2` | `4,204.9×` · `-0.5%` tok · `0` dirty | `4,226.9×` · `-82.3%` tok · `1` dirty | **`8,186.2×` · `-77.7%` tok · `0` dirty · PASS** |
| `flow_03_feature_norm` | `3,482.4×` · `-13.8%` tok · `0` dirty | `2,955.7×` · `-86.8%` tok · `1` dirty | **`7,072.2×` · `-84.2%` tok · `0` dirty · PASS** |
| `flow_04_conv1d_bank` | `35.2×` · `-2.8%` tok · `0` dirty | `3,597.6×` · `-84.7%` tok · `1` dirty | **`2,607.8×` · `-82.2%` tok · `0` dirty · PASS** |
| `flow_05_portfolio_var` | `326.4×` · `-5.1%` tok · `0` dirty | `1,619.2×` · `-84.5%` tok · `1` dirty | **`1,310.7×` · `-82.0%` tok · `0` dirty · PASS** |
| **Median (`N = 5`)** | **`326.4×` · `-3.7%` tok · `0/5` dirty** | **`3,087.6×` · `-84.5%` tok · `5/5` dirty** | **`2,607.8×` · `-82.0%` tok · `0/5` dirty · `5/5` PASS** |

---

## 03 / Workspace Hygiene, MCP Isolation & 5/5 Adversarial Defense

![03 Workspace Hygiene and Adversarial Defense Matrix](figures/03_cleanliness_and_security.svg)

### Suite 4 Detailed Size Gradient (`1,819 → 128,523` Tokens, Small → Medium → Large)

| Real OSS Repository | Size (`cl100k_base`) | Direct Reference Repo (In-Place) | **Optimized `agenv` Path A (Zero Timeouts)** | **`agenv` + `NVlabs/nanolize` (Linux `bwrap` + 51-Tool MCP)** |
|---|---:|---|---|---|
| `hukkin/tomli-w` | `1,819` tok (2 files) | `-19.9%` · PASS · `33s` · `2` dirty · peak `36.5k` | **`-27.2%` · PASS** · `170s` · **`0` dirty** · peak **`13.6k`** (`-62.8%`) | **`-16.3%`** · PASS · **`0` dirty** · 51 MCP scoped (`0` global) |
| `hukkin/tomli` | `7,949` tok (4 files) | `+0.2%` · PASS · `216s` · `2` dirty · peak `24.3k` | **`-41.8%` · PASS** · **`213s`** · **`0` dirty** · peak **`13.7k`** (`-43.7%`) | **`-24.3%`** · PASS · **`0` dirty** · 51 MCP scoped (`0` global) |
| `pallets/itsdangerous` | `9,581` tok (8 files) | `-52.0%` · PASS · `55s` · `7` dirty · peak `46.0k` | **`-53.0%` · PASS** · `122s` · **`0` dirty** · peak **`13.7k`** (`-70.2%`) | `BaselineUnusable` (upstream `leaf_test_validity`) · **`0` dirty** |
| `psf/requests` | `49,293` tok (19 files) | `-84.7%` · PASS · `163s` · **`19` dirty** · peak `90.0k` | **`-90.6%` · PASS** · **`134s`** · **`0` dirty** · peak **`13.8k`** (`-84.7%`) | `runtime_violation` (`requests.packages.*` aliasing) · **`0` dirty** |
| `pallets/click` | `99,178` tok (17 files) | `-55.2%` · PASS · `300s` · **`17` dirty** · peak `84.9k` | **`-52.4%` · PASS** · **`200s`** · **`0` dirty** · peak **`16.6k`** (`-80.4%`) | `-59.1%` `bwrap` draft (`JobBudgetExceeded` @ 480s, fail-closed) · **`0` dirty** |
| `pypa/packaging` | `128,523` tok (22 files) | `-73.8%` · **FAIL (broke tests!)** · `128s` · **`14` dirty** · peak `121.9k` | **`-77.7%` · PASS** (`5,495` tests) · **`198s`** · **`0` dirty** · peak **`13.9k`** (`-88.6%`) | `RunnerTrialFailed` (fail-closed) · **`0` dirty** · `HEAD` untouched |

---

## 04 / Cross-Harness Unlock & Overhead Optimization Impact

![04 Cross-Harness Unlock and Overhead Optimization](figures/04_cross_harness_and_overhead.svg)

### Measured Impact of Our 4 `agenv` Overhead Optimizations

Before optimizing, main sessions spent 6–31 turns running separate `prepare` / `freeze` / `verify` commands, `BOOT.md` inlined full upstream skill cards (`~8.4 KB` re-billed every subagent turn), and unbounded subagents micro-edited large repos up to `15.2M` combined tokens. Shipping four targeted improvements together—**(1) one-shot `agenv prepare --freeze --protect ... --hide ...`**, **(2) slim `BOOT.md` (`1,500`-char inline limit + disk skill index)**, **(3) structured Phase 1 → Phase 2 handoff**, and **(4) recipe-declared per-role `max_turns` budgets (`agenv.toml` → `BOOT*.md`) + batch editing**—yielded immediate measured drops *(measured as a bundled release across all 10 Suite 1 bugs and all 6 Suite 4 repos, not single-factor ablations)*:

| Benchmark | Before Optimization | **After 4 `agenv` Optimizations** | Reduction |
|---|---:|---:|---:|
| **Suite 1 (`Agentless`, `N=10`)** median latency | `156.2 s` | **`87.0 s`** *(Direct `78.9 s`)* | **`-44.3%`** |
| **Suite 1 (`Agentless`, `N=10`)** median main peak | `20,014 tok` | **`15,015 tok`** *(Direct `27,272`)* | **`-25.0%`** (`-44.9%` vs Direct) |
| **Suite 4 `click` (99k)** combined tokens / latency | `15.22M` / `480s` | **`2.64M` / `199.5s`** *(Direct `300s`)* | **`-82.6%` tokens · `-58.4%` time** |
| **Suite 4 `packaging` (128k)** combined tokens / main turns | `10.70M` / `31` turns | **`2.70M` / `6` turns** (`197.8s`) | **`-74.8%` tokens · `-80.6%` turns** |
| **Suite 4 `requests` (49k)** combined tokens / latency | `2.99M` / `182s` | **`1.25M` / `134.2s`** *(Direct `1.34M` / `163s`)* | **`-58.3%` tokens (beats Direct!)** |
| **Suite 4 `tomli` (7.9k)** combined tokens / latency | `2.52M` / `249s` | **`1.23M` / `213.1s`** *(Direct `216s`)* | **`-51.3%` tokens** |

### Honest Remaining Boundaries
1. **Small-Task Subagent Floor**: On tiny 1–2 file tasks (`tomli-w`, `S3` single-file audit), spawning a fresh subagent still carries an inherent `~12k–15k` subagent system-prompt cold-start (roughly `1.8×–2.5×` total combined input tokens vs a single in-place turn, though prompt caching discounts repeated turns heavily and main-session peak stays `-20%` to `-63%` lower). On medium and large real repos (`requests`, `click`, `packaging`), `agenv` now matches or beats Direct on wall-clock time while cutting main peak by **`-80%` to `-89%`**.
2. **Upstream `NVlabs/nanolize` 4-Role `bwrap` Constraints**: Unmodified `NVlabs/nanolize` enforces strict upstream `runtime_guard` (`requests.packages.*` aliasing fails `outside_allowed_roots`) and `leaf_test_validity` (`itsdangerous` private-symbol tests), and its multi-round 4-role loop exceeded our 660s job cap on `click` after producing a `-59.1%` draft. In every case `agenv` failed closed with **`0` dirty files** and untouched `HEAD`, while `agenv` Path A succeeded **6/6 (`100%`)**.
3. **Suite 2 (`ResearchBoost-Agent` `3×3`)**: `rb_mlp_swiglu` **`343.1×`** (Direct `199.9×`), `rb_causal_attention` **`314.0×`** (Direct `186.7×`), `rb_pagerank_knn` **`203.8×`** (Direct `101.5×`); overall median **`313.0×`** vs Direct `197.7×`, `9/9` correct, `9/9` `formulation/` stripped, `0/9` dirty.

---

## 05 / Alignment Against Official Upstream Published Results

`agenv` validates **zero-side-effect parity** when running upstream workflows in isolation—not a new leaderboard SOTA. For full transparency, here is how our local isolated runs compare directly against what each upstream project publishes:

| Upstream Repo | Official Published Results | Our Isolated `agenv` Runs (`deepseek-flash`) | Alignment & Scope Notes |
|---|---|---|---|
| **`NVlabs/nanolize`** | Paper *"Nanolize Code with Agents"*: average `-45.3%` across 9 Python repos (`tomli` **`-46.7%`**, `click` **`-39.1%`**, `packaging` **`-47.5%`**, `requests` **`-40.1%`**) under strengthened frozen behavioral firewalls. | **`tomli` `-41.8%`**, **`click` `-52.4%`** (Linux `bwrap` draft `-59.1%`), **`packaging` `-77.7%`**, **`requests` `-90.6%`** (all passing repo pytest). | `tomli` and `click` align closely with official magnitudes. `packaging` (`-77.7%`) and especially `requests` (`-90.6%`) are more aggressive than the paper (`-47.5%`/`-40.1%`) because our acceptance gate runs each repo's offline `pytest` suite (`243` offline tests on `requests`) rather than Nanolize's additional strengthened behavioral firewall covering online/legacy edge APIs. |
| **`OpenAutoCoder/Agentless`** | SWE-bench Lite (300 issues): `27.33%` (v1, GPT-4o) → `40.7%` (v1.5, Claude 3.5 Sonnet). | `10/10` on 10 real historical OSS bug commits (`click`, `packaging`, `jinja`, `requests`, `tomli`, `tomli-w`), matching Direct `10/10`. | **Workflow parity, not SWE-bench Lite**: we did not run the 300-issue SWE-bench Lite benchmark; our 10 real historical commits verify identical repair quality between isolated `agenv` and direct execution on the same model. |
| **`DAGroup-PKU/ResearchBoost-Agent`** | Real GPU/NPU training loops (H200 / Ascend 910C): `2.28×–2.33×` avg, up to `9.59×` (Faster-Motus) & `5.32×` (Faster-RAE) under Frozen Judge. | `9/9` correct, `313.0×` median speedup (vs Direct `197.7×`) on 3 CPU Python/NumPy kernels with `formulation/` physically stripped. | **Protocol parity, not GPU training scale**: our host MacBook has no NVIDIA GPU, so baseline kernels are pure-Python loops vectorized to NumPy (hence `100×+` ratios vs `2×–9×` on already-compiled GPU training loops). |
| **`trailofbits/skills`** | Open-source security audit skill collection (`audit-context-building`, `fp-check`, etc.); no single public benchmark score. | `F1 = 1.00` across Claude, Codex, and DSH (vs Direct `0.92`) on 8 multi-file CWE modules (6 vulnerable + 2 safe controls). | Directly loads pinned upstream `SKILL.md` cards and reproduces the 2-stage `auditor → triage` false-positive elimination workflow across all 3 harnesses. |

