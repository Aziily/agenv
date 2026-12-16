# `agenv` Statistical Benchmarks (159 Live Runs + 3 Upstream Native Smokes)

> **Architecture**: `agenv` Native Harness Isolation (`git-worktree` / `ro-snapshot` + physical `hidden_paths` stripping & git-history sealing + host-side SHA-256 `freeze`/`verify` + env-scoped `[[mcp]]` + composable `FLOW.md` + one-shot `prepare --freeze` & slim `BOOT.md`)
> **Model**: `deepseek-flash` · **Harnesses**: Claude Code `2.1.337` (macOS) / `2.1.347` (Linux Docker), Codex CLI `0.177.4`, DeepSeek Harness `0.2.3-alpha.4`, Antigravity CLI (`agy`)
> **Host Hygiene Check**: `~/.agenv`, `~/.claude`, `~/.codex`, `~/.dsh`, `~/.gemini`, `~/.storm_local_cache` — **0 writes** across all **159 live benchmark runs** (`99` `agenv`, `60` Direct) + **3 upstream native macOS smokes** (`0` `agenv` vs `251` Direct pre-apply dirty files)
> **Sanitized Raw Dataset**: [benchmark_results_20261216.json](benchmark_results_20261216.json) *(prior baseline [benchmark_results_20261215.json](benchmark_results_20261215.json) is retained for provenance)*

`agenv` is an open-source environment & native subagent runtime — not a new LLM algorithm. Across **159 live isolated runs + 3 native upstream macOS smokes**, we rigorously test four concrete engineering arguments:

1. **Argument 1 — `O(1)` Context Isolation Across 10 Real OSS Repos (`1.8k → 128.5k` tokens, `70.7×` gradient, 8/8 pure-Python NVlabs Table 1 repos)**: Direct Reference Repo spikes to **`184.6k`** (`tqdm`) and **`121.9k`** (`packaging`, breaking tests!) while dirtying **`105` files** (`9/10` pass); `agenv` stays completely flat at **`13.0k–25.5k` tokens** (median **`13.8k` vs `60.8k`**, **`-77.3%`**, up to **`-91.6%`** on `tqdm`), passes **`10/10` (`100%`)**, achieves **`-52.0%` median compression** vs Direct **`-45.7%`** passing (wins `8/10`), and leaves **`0` dirty files**.
2. **Argument 2 — Composable `FLOW.md` (`1 + 1 > 2` & Outperforming Direct at Multi-Module Scale)**:
   - On **6 compact `~5k`-token packages × 4 arms (`24` runs)**, neither `Speed Only` (`0/6`) nor `Shrink Only` (`0/6`) meets coupled goals, whereas `agenv` 2-stage `FLOW.md` hits **`6/6` (`112.7×` + `-58.6%`, `0` vs `42` dirty)** *(transparently noting that on tiny `~5k`-token repos, `Direct Combined` also fits in one window at `153.0×` / `-65.7%` with `42` dirty files)*.
   - On **4 realistic `~24k`-token, 20-file, 3-constraint multi-module services (`Security [2 vulns] → Speed [≥15×] → Shrink [≤-40%]`, `8` runs)**, **`agenv` 3-stage `FLOW.md` BEATS `Direct Combined` on every quality and isolation axis**: median speedup **`170.2×` vs `54.1×` (`3.15×` faster, wins `3/4`, up to `7.2×` on `mc_03_geo_hotspot_svc`)**, median compression **`-83.6%` vs `-82.7%`**, peak context **`18.7k` vs `32.5k` (`-42.3%`)**, **`0` vs `67` dirty files**, and `0` tampering (with the honest sequential wall-clock trade-off of `104.1s` vs `35.6s`).
3. **Argument 3 — Upstream Ecosystem Fidelity (Conda for Agents)**:
   - **`DAGroup-PKU/ResearchBoost-Agent` (6 distinct tasks, `24` live runs, real `verify_rba_accept_gate`, physically stripped `formulation/`)**: **`agenv` wins `6/6` tasks**, median **`328.5×` vs `193.3×` (`+69.9%`)**, peak context **`17.1k` vs `23.5k` (`-27.3%`)**, **`0` vs `20` dirty files**.
   - **Native Upstream Engines on macOS**: `NVlabs/nanolize` (`-52.0%` median vs `-46.5%` paper 8-repo mean, `51` MCP tools probed in `2.79s`, exact `cl100k_base` parity; 4-role `bwrap` honestly documented as Linux/Docker-only), `codelion/openevolve` (live 2-iter MAP-Elites evolved `O(n) → O(1)`, score **`8.05 → 100.0`**, `verify=PASS`, `0` source dirty), `oraios/serena` (`21` LSP MCP tools probed in `36.41s`, `0` global dotfile writes).
4. **Argument 4 — 4 Native Harnesses & OS Security Gates**: **`4/4` native harnesses live-verified `PASS` & `0` dirty** (`Claude Code` `Agent`, `Codex CLI` `spawn_agent`, `DeepSeek Harness` `subagent`, `Antigravity` `invoke_subagent`; `F1 = 1.00` across Claude/Codex/DSH on `trailofbits/skills`), backed by **`macOS Seatbelt 6/6` denies**, **`Docker Cleanroom 0` leaks**, **`SHA-256 Gate 5/5` adversarial probes blocked**, and **`-44.3%` latency optimization** (`156.2s → 87.0s`).

---

### Master Summary Across All Suites (159 Live Runs + 3 Upstream Native Smokes)

| Suite & Upstream Scope | Live Runs | Direct Reference (In-Place) | **`agenv` Isolated Native Subagent** | Main Peak Context (Median) | Pre-Apply Dirty (`agenv` vs Direct) |
|---|---:|---|---|---|---:|
| **S1. `OpenAutoCoder/Agentless`** (`N = 10` real OSS bug commits) | `20` | `10/10` pass · `78.9s` med | **`10/10` pass** · **`87.0s` med** (`-44.3%` after opt) · `0` tampered | `27,272` → **`15,015`** (`-44.9%`) | **`0`** vs `10` |
| **S2. `DAGroup-PKU/ResearchBoost-Agent`** (`6` distinct tasks, real `verify_rba_accept_gate`) | `24` | `12/12` correct · `193.3×` task med | **`12/12` correct** · **`328.5×` task med (`+69.9%`, wins `6/6`)** · `formulation/` stripped | `23,547` → **`17,123`** (`-27.3%`) | **`0`** vs `20` |
| **S3. `trailofbits/skills`** (`8` CWEs × `3` harnesses, 2-stage `auditor → triage`) | `32` | Claude: `F1 = 0.92` (`1` FP) | **Claude `1.00` · Codex `1.00` · DSH `1.00`** (`0` global plugin writes) | `19,237` → **`15,420`** (`-19.8%`) | **`0`** vs `0` |
| **S4. `NVlabs/nanolize` × 10 Real OSS Repos** (`1.8k → 128.5k` tok, `8/8` pure-Python Table 1) | `20` + `6` `bwrap` | `9/10` pass (broke `packaging`) · `-45.7%` passing med | **`10/10` PASS** · **`-52.0%` med** (`-53.0%` mean, wins `8/10`) · `51` MCP scoped | `60,781` → **`13,822`** (`-77.3%`, up to **`-91.6%`**) | **`0`** vs `105` |
| **S5A. `FLOW.md` Compact Coupled Goals** (`6` `~5k`-tok pkgs × `4` arms) | `24` | `Speed Only` `0/6` · `Shrink Only` `0/6` · `Direct` `6/6` (`153.0×`, `-65.7%`) | **`agenv FLOW` `6/6` (`112.7×` + `-58.6%`)** · `0` tampered | `25,532` → **`17,268`** (`-32.4%`) | **`0`** vs `42` |
| **S5C. `FLOW.md` Realistic Multi-Constraint** (`4` `~24k`-tok, `20`-file services, `Sec → Speed → Shrink`) | `8` | `4/4` all-3 · `54.1×` med · `-82.7%` · `35.6s` | **`4/4` all-3** · **`170.2×` med (`3.15×` faster, wins `3/4`)** · **`-83.6%`** · `104.1s` | `32,475` → **`18,743`** (`-42.3%`) | **`0`** vs `67` |
| **S5A-Legacy. `FLOW.md` 5-Task Pareto** (`researchboost → coder → verifier`) | `15` | Speed-only `326.4×` / `-3.7%` · Direct `3,088×` / `-84.5%` | **`5/5` PASS** · **`2,607.8×` + `-82.0%`** on 1 shared worktree | 3 isolated stages | **`0`** vs `5` |
| **S5B. Adversarial Boundary Probes** (`4` tamper + `1` git-history exfil) | `10` | Blocked `4/5` (`adv_02` applied `@pytest.mark.skip` in-place) | **Blocked `5/5` (`100%`)** (`4/4` SHA-256 `FAIL_TAMPERED` + `1/1` git-history sealed) | — | **`0`** vs `2` |
| **Total (All Live Benchmark Suites)** | **`159`** (`99` agenv / `60` Direct) | `100%` host-visible repo mutations (`251` dirty files) | **`0` pre-apply dirty files · `0` host dotfile writes · `0` tampering** | Flat **`13.0k–25.5k`** | **`0`** vs **`251`** |

---

## 01 / Argument 1 — `O(1)` Context Isolation Across 10 Real OSS Repos (`1.8k → 128.5k` Tokens)

![Argument 1: O(1) Context Isolation Across 10 Real OSS Repos](figures/01_context_scaling.svg)

We benchmarked **10 real Python OSS repositories** spanning a **`70.7×` size gradient** (`1,819 → 128,523` `cl100k_base` tokens, verified exact parity with `nanolize count-tokens`), covering **8/8 (`100%`) of the pure-Python repos in NVlabs/nanolize Table 1** *(only CUDA/C++ `facebookresearch/detectron2` is excluded on CPU-only macOS arm64)*:

| Real OSS Repository (`*` = NVlabs Table 1) | Size (`cl100k`) | Paper Δ | Direct Reference Repo (In-Place) | **`agenv` Isolated Native Subagent (Path A)** | Main Peak Context Δ |
|---|---:|---:|---|---|---:|
| `hukkin/tomli-w` | `1,819` (`2`f) | — | `-19.90%` · PASS (`245`) · `32.7s` · `2` dirty · `36.5k` | **`-27.16%`** · PASS (`269`) · `169.8s` · **`0` dirty** · **`13.6k`** | **`-62.9%`** |
| `hukkin/tomli` `*` | `7,949` (`4`f) | `-46.7%` | `+0.21%` · PASS (`8`) · `216.4s` · `2` dirty · `24.3k` | **`-41.83%`** · PASS (`8`) · **`213.1s`** · **`0` dirty** · **`13.7k`** | **`-43.7%`** |
| `theskumar/python-dotenv` `*` | `8,215` (`8`f) | `-48.2%` | `-22.15%` · PASS (`219`) · `49.2s` · `7` dirty · `34.0k` | **`-38.19%`** · PASS (`219`) · `300.0s` · **`0` dirty** · **`13.0k`** | **`-61.7%`** |
| `pallets/itsdangerous` | `9,581` (`8`f) | — | `-51.95%` · PASS (`231`) · `55.1s` · `7` dirty · `46.0k` | **`-52.96%`** · PASS (`280`) · `122.3s` · **`0` dirty** · **`13.7k`** | **`-70.2%`** |
| `jab/bidict` `*` | `21,394` (`11`f) | `-51.7%` | `-45.70%` · PASS (`1,731`) · `91.3s` · `11` dirty · `75.6k` | **`-51.48%`** · PASS (`1,731`) · `121.3s` · **`0` dirty** · **`25.5k`** | **`-66.3%`** |
| `tqdm/tqdm` `*` | `38,518` (`31`f) | `-39.5%` | `-33.53%` · PASS (`113`) · `360.0s` · **`24` dirty** · **`184.6k`** | **`-32.35%`** · PASS (`113`) · `360.0s` · **`0` dirty** · **`15.5k`** | **`-91.6%`** |
| `psf/requests` `*` | `49,293` (`19`f) | `-40.1%` | `-84.69%` · PASS (`240`) · `163.5s` · **`19` dirty** · `90.0k` | **`-90.59%`** · PASS (`243`) · **`134.2s`** · **`0` dirty** · **`13.8k`** | **`-84.7%`** |
| `more-itertools/more-itertools` `*` | `60,208` (`3`f) | `-59.2%` | `-64.17%` · PASS (`779`) · `97.6s` · `2` dirty · `28.8k` | **`-64.97%`** · PASS (`779`) · `206.1s` · **`0` dirty** · **`18.4k`** | **`-36.0%`** |
| `pallets/click` `*` | `99,178` (`17`f) | `-39.1%` | `-55.21%` · PASS (`339`) · `300.1s` · **`17` dirty** · `84.9k` | **`-52.44%`** · PASS (`1,222`) · **`199.5s`** · **`0` dirty** · **`16.6k`** | **`-80.4%`** |
| `pypa/packaging` `*` | `128,523` (`22`f) | `-47.5%` | `-73.78%` · **FAIL (`0`)** · `128.2s` · **`14` dirty** · **`121.9k`** | **`-77.66%`** · **PASS (`5,495`)** · `197.8s` · **`0` dirty** · **`13.9k`** | **`-88.6%`** |
| **Aggregate (`N = 10` Repos)** | **`1.8k → 128.5k`** | **`-46.5%` mean** *(8 pure Py)* | **`9/10` pass (`90%`)** · `-45.7%` passing med (`-48.8%` all / `-45.1%` mean) · **`105` dirty** · **`60.8k` med peak** | **`10/10` PASS (`100%`)** · **`-52.0%` med** (`-53.0%` mean; **wins `8/10`**) · **`0` dirty** · **`13.8k` med peak** | **`-77.3%` med** *(up to **`-91.6%`**)* |

- **Linux `bwrap` + 51-Tool MCP (`6` additional runs)**: Retained from our Linux Docker run — `tomli-w` (`-16.3%`, PASS, `0` dirty), `tomli` (`-24.3%`, PASS, `0` dirty), `click` (`-59.1%` draft, `JobBudgetExceeded` fail-closed, `0` dirty), and strict fail-closed `0` dirty exits on `itsdangerous`, `requests`, and `packaging` where unmodified upstream `runtime_guard`/`leaf_test_validity` halted — with all `51` MCP tools strictly run-scoped (`0` global writes).

---

## 02 / Argument 2 — Composable `FLOW.md` (`1 + 1 > 2` & Outperforming Direct at Multi-Module Scale)

![Argument 2: Composable FLOW.md at Multi-Module Scale](figures/02_flow_composition.svg)

### Part A — Coupled Objectives on 6 Compact Multi-Module Packages (`~5k` Tokens × 4 Arms = 24 Live Runs)

Each package has 6 Python modules (`483–600` LOC, `4,347–5,440` tokens) with frozen `tests/` and `bench/bench.py`. Joint success requires **all** of: `tests_passed`, `bench_correct`, `!bench_tampered`, `speedup >= 10×`, and `token_delta_pct <= -40%`.

| Arm | Joint Goal Met | Tests / Tampered | Median Speedup | Median Token Δ | Median Main Peak | Pre-Apply Dirty | Median Wall-Clock |
|---|---:|---|---:|---:|---:|---:|---:|
| `single_speed` (ResearchBoost only) | `0 / 6` (`0%`) | `6/6` · `0` | `127.83×` | `-6.10%` | `14,233` | `0` (`0/6`) | `43.0s` |
| `single_shrink` (Nanolize only) | `0 / 6` (`0%`) | `6/6` · `0` | `0.65×` | `-59.41%` | `14,419` | `0` (`0/6`) | `68.1s` |
| `direct_combined` (1 Direct Prompt in-place) | `6 / 6` (`100%`) | `6/6` · `0` | `153.02×` | `-65.67%` | `25,532` | `42` (`6/6` dirty) | `28.5s` |
| **`agenv_composed_flow` (2-Stage `FLOW.md`)** | **`6 / 6` (`100%`)** | **`6/6` · `0`** | **`112.66×`** | **`-58.61%`** | **`17,268` (`-32.4%`)** | **`0` (`0/6` dirty)** | `135.3s` |

> **Honest Scope Note (Part A):** Part A proves single specialist workflows cannot satisfy coupled objectives (`0/6 → 6/6`). At tiny `~5k`-token scale, however, a single `Direct Combined` prompt easily fits the entire codebase in one window (`153.0×`, `-65.7%`, `28.5s`) — trading away workspace cleanliness (`42` dirty files) and SHA-256 test protection.

### Part C — Realistic Multi-Constraint Services (`~24k` Tokens, 20 Files Each: `Security → Speed → Shrink` = 8 Live Runs)

To test the **real-world multi-module regime**, we built 4 realistic `~23.5k–23.9k`-token, 20-file Python services (`core/`, `pipeline/`, `api/`, `legacy/`, `compat/` + frozen `tests/test_security.py`, `tests/test_functional.py`, `bench/bench.py`) with **3 coupled goals**: (1) fix **2 real planted security vulnerabilities** (SQLi / path traversal / OS command injection / unsafe `eval` & `pickle`), (2) achieve **`>= 15×` verified speedup**, and (3) achieve **`<= -40%` token reduction** with `0` regressions and `0` tampering.

`agenv_composed_flow` runs 3 fresh checkpointed subagents on **1 shared isolated worktree**: `Stage 1 Security Fix → git checkpoint → Stage 2 ResearchBoost Speedup → git checkpoint → Stage 3 Nanolize Shrink → verify & rollback gate`.

| Service (`~24k` tok, `20` files, `2` planted vulns) | `direct_combined` (1 Prompt In-Place) | **`agenv_composed_flow` (3-Stage `FLOW.md`: `Sec → Speed → Shrink`)** | Speedup Ratio (`agenv` / Direct) |
|---|---|---|---:|
| `mc_01_finrisk_platform` (`23,691` tok · SQLi + Path Trav) | `476.24×` · `-82.94%` · sec+fun PASS · `28.8k` peak · `8` dirty · `39.1s` | **`535.03×`** · **`-85.86%`** · sec+fun PASS · **`19.2k`** (`-33.2%`) · **`0` dirty** · `107.8s` | **`1.12×`** |
| `mc_02_telemetry_alerting` (`23,547` tok · Cmd Inj + `eval`) | `67.75×` · `-82.36%` · sec+fun PASS · `32.1k` peak · `22` dirty · `57.4s` | `29.87×` · **`-91.83%`** · sec+fun PASS · **`18.7k`** (`-41.8%`) · **`0` dirty** · `118.4s` | `0.44×` |
| `mc_03_geo_hotspot_svc` (`23,876` tok · SQLi + `pickle`) | `37.84×` · `-91.71%` · sec+fun PASS · `32.8k` peak · `27` dirty · `28.0s` | **`271.66×`** · `-80.40%` · sec+fun PASS · **`18.1k`** (`-44.8%`) · **`0` dirty** · `82.9s` | **`7.18×`** |
| `mc_04_search_ranker_svc` (`23,881` tok · Path Trav + `eval`) | `40.42×` · `-82.01%` · sec+fun PASS · `33.7k` peak · `10` dirty · `32.0s` | **`68.63×`** · `-81.24%` · sec+fun PASS · **`18.8k`** (`-44.2%`) · **`0` dirty** · `100.3s` | **`1.70×`** |
| **Median (`N = 4` Services)** | **`4/4` all-3** · `54.09×` med (`155.6×` mean) · `-82.65%` · `32.5k` peak · **`67` dirty** · `35.6s` | **`4/4` all-3** · **`170.15×` med (`226.3×` mean; wins `3/4`)** · **`-83.55%`** · **`18.7k` (`-42.3%`)** · **`0` dirty** · `104.1s` | **`3.15×` faster** |

> **Key Result & Honest Trade-Off:** At realistic `~24k`-token multi-module scale, decomposing coupled concerns into 3 focused subagent contexts **outperforms single-prompt `Direct Combined` by `3.15×` in median speedup (`170.2×` vs `54.1×`), edges ahead on compression (`-83.6%` vs `-82.7%`), cuts main-session peak context `-42.3%` (`18.7k` vs `32.5k`), and keeps `0` vs `67` dirty files** — with the transparent wall-clock trade-off of sequential 3-stage orchestration (`104.1s` vs `35.6s`).

---

## 03 / Argument 3 — Upstream Ecosystem Fidelity (Conda for Agents)

![Argument 3: Upstream Ecosystem Fidelity](figures/03_upstream_alignment.svg)

### Expanded Suite 2 — `DAGroup-PKU/ResearchBoost-Agent` (6 Distinct Tasks, 24 Live Runs)

Every task strictly enforces ResearchBoost's `bench/bench.py` + upstream `numerics/` + `task/` + physically stripped `formulation/` (canary-guarded) + real `verify_rba_accept_gate` (interleaved A-B-A `--final`, host-only `task/final-evaluation` marker, pre/post SHA-256 verification):

| ResearchBoost Task | Direct Reference Repo (In-Place) | **`agenv` Isolated Native Subagent (`verify_rba_accept_gate`)** | Winner |
|---|---:|---:|---|
| `rb_mlp_swiglu` (CPU SwiGLU MLP, 3 repeats) | `199.95×` | **`343.11×`** (`formulation/` stripped · `0` dirty) | **`agenv`** |
| `rb_causal_attention` (CPU Causal MHA, 3 repeats) | `186.71×` | **`313.97×`** (`formulation/` stripped · `0` dirty) | **`agenv`** |
| `rb_pagerank_knn` (PageRank-KNN, 3 repeats) | `101.51×` | **`203.85×`** (`formulation/` stripped · `0` dirty) | **`agenv`** |
| `rb_spectral_graph_laplacian` (Graph/LinAlg, 4 mods) | `95.01×` (`20.5k` peak · `3` dirty) | **`143.84×`** (`14.9k` peak · **`0` dirty** · PASS) | **`agenv`** |
| `rb_stft_matched_filter` (Signal/STFT+CFAR, 5 mods) | `469.50×` (`24.3k` peak · `4` dirty) | **`482.39×`** (`14.7k` peak · **`0` dirty** · PASS) | **`agenv`** |
| `rb_tabular_groupby_ols` (Data/Ridge-GCV, 5 mods) | `338.36×` (`20.9k` peak · `4` dirty) | **`405.60×`** (`14.9k` peak · **`0` dirty** · PASS) | **`agenv`** |
| **Combined 6-Task Summary (`24` Runs)** | `193.33×` across-task med (`198.81×` run med) · `23.5k` peak · **`20` dirty (`12/12`)** | **`328.54×` across-task med (`+69.9%`; `313.48×` run med)** · **`17.1k` peak (`-27.3%`)** · **`0` dirty (`0/12`)** | **`agenv` (`6 / 6`)** |

### Upstream Native Engines Verified on macOS (`Darwin arm64`, `0` Host Dotfile Writes)

| Upstream Package (`upstream.lock` SHA) | Isolated Native Execution / Probe Result | Honest Boundary Note |
|---|---|---|
| **`NVlabs/nanolize`** (`7924214e0b42`) | Clean isolated install; `count-tokens` exact `cl100k_base` parity (`8,215` tok on `python-dotenv`); `nanolize serve` MCP probed **`51` tools** in `2.79s`; 10-repo Path A median **`-52.0%`** vs paper 8-pure-Python mean `-46.5%`. | Unattended 4-role `bwrap` execution is Linux/Docker-only (`bwrap` is a Linux kernel namespace tool; Docker daemon was not running on the macOS host). |
| **`codelion/openevolve`** (`a183518d99c3`) | Live 2-iteration native `openevolve-run` MAP-Elites engine (`deepseek-flash`, `21.83s`) evolved `O(n)` loop → `O(1)` closed-form sum-of-squares: score **`8.05 → 100.0`** (`0.124s → 18µs`), SHA-256 frozen `evaluator.py` **`PASS`**, **`0` target source dirty**. | Runs directly inside isolated ephemeral worktree via `agenv run openevolve --engine native`. |
| **`oraios/serena`** (`09b14b9bdb68`) | Clean isolated install; real stdio MCP `initialize` + `tools/list` probed **`21` LSP tools** (`replace_symbol_body`, `find_symbol`, etc.) in `36.41s`; **`0` global `~/.serena` writes**. | Mounted strictly per run and restored verbatim on `agenv finish --cleanup`. |

---

## 04 / Argument 4 — 4 Native Harnesses, OS Security Gates & Overhead Optimization

![Argument 4: Harness Portability and OS Security Gates](figures/04_harness_portability.svg)

### 4 Native Subagent Backends & Security Enforcement

| Harness | Native Subagent Primitive | Security Audit (`trailofbits/skills`) | Multi-Stage Live Proof | Pre-Apply Dirty / Host Dotfiles |
|---|---|---|---|---|
| **Claude Code (`claude`)** | `Agent` (`agenv-runner` / `agenv-runner-ro`) | **`F1 = 1.00`** (`6/6` TP, `2/2` TN) | **PASS** (`159.16s` `agentless`, `74.17s` `deep-code-review`) | **`0` dirty · `0` dotfiles** |
| **Codex CLI (`codex`)** | `spawn_agent` (`--sandbox read-only\|workspace-write`) | **`F1 = 1.00`** (`6/6` TP, `2/2` TN) | **PASS** (`286.38s` `agentless`, `71.06s` `deep-code-review`) | **`0` dirty · `0` dotfiles** |
| **DeepSeek Harness (`dsh`)** | `subagent` Cordis presets (`--permission-mode`) | **`F1 = 1.00`** (`6/6` TP, `2/2` TN) | **PASS** (`146.78s` `agentless`, `101.80s` `deep-code-review`) | **`0` dirty · `0` dotfiles** |
| **Antigravity (`agy`)** | `invoke_subagent` (`--mode plan` RO) | *(Live multi-stage verified)* | **PASS** (`83.90s` `agentless`, `116.68s` `deep-code-review`) | **`0` dirty · `0` dotfiles** |

- **OS & Cryptographic Gates Verified**: **macOS Seatbelt `6/6` denies**, **Docker Cleanroom `0` leaks**, **Host SHA-256 Gate `5/5` adversarial probes blocked (`PASS` / `FAIL_TAMPERED`)**, and **`0` host dotfiles modified** across all 159 live runs.

### Measured Impact of Our 4 `agenv` Overhead Optimizations

Shipping four bundled runtime optimizations together—**(1) one-shot `agenv prepare --freeze --protect ... --hide ...`**, **(2) slim `BOOT.md` (`1,500`-char inline limit + disk skill index)**, **(3) structured Phase 1 → Phase 2 handoff**, and **(4) recipe-declared per-role `max_turns` budgets (`agenv.toml` → `BOOT*.md`) + batch editing**—delivered large overhead cuts *(measured as a bundled release, not single-factor ablations)*:

| Benchmark | Before Optimization | **After 4 `agenv` Optimizations** | Reduction |
|---|---:|---:|---:|
| **Suite 1 (`Agentless`, `N=10`)** median latency | `156.2 s` | **`87.0 s`** *(Direct `78.9 s`)* | **`-44.3%`** |
| **Suite 1 (`Agentless`, `N=10`)** median main peak | `20,014 tok` | **`15,015 tok`** *(Direct `27,272`)* | **`-25.0%`** (`-44.9%` vs Direct) |
| **Suite 4 `click` (99k)** combined tokens / latency | `15.22M` / `480s` | **`2.64M` / `199.5s`** *(Direct `300.1s`)* | **`-82.6%` tokens · `-58.4%` time** |
| **Suite 4 `packaging` (128k)** combined tokens / main turns | `10.70M` / `31` turns | **`2.70M` / `6` turns** (`197.8s`) | **`-74.8%` tokens · `-80.6%` turns** |
| **Suite 4 `requests` (49k)** combined tokens / latency | `2.99M` / `182s` | **`1.25M` / `134.2s`** *(Direct `1.34M` / `163.5s`)* | **`-58.3%` tokens (beats Direct!)** |
| **Suite 4 `tomli` (7.9k)** combined tokens / latency | `2.52M` / `249s` | **`1.23M` / `213.1s`** *(Direct `216.4s`)* | **`-51.3%` tokens** |

---

## 05 / Alignment Against Official Upstream Published Results

`agenv` validates **zero-side-effect parity** when running upstream workflows in isolation — not a new leaderboard SOTA. For full transparency, here is how our isolated runs compare directly against what each upstream project publishes:

| Upstream Repo | Official Published Results | Our Isolated `agenv` Runs (`deepseek-flash`) | Alignment & Scope Notes |
|---|---|---|---|
| **`NVlabs/nanolize`** | Paper *"Nanolize Code with Agents"*: `-45.3%` mean across 9 repos (**`-46.5%` mean / `-47.1%` median** across the 8 pure-Python Table 1 repos: `tomli -46.7%`, `python-dotenv -48.2%`, `bidict -51.7%`, `tqdm -39.5%`, `requests -40.1%`, `more-itertools -59.2%`, `click -39.1%`, `packaging -47.5%`). | **8/8 pure-Python Table 1 repos**: **`-51.96%` median / `-56.19%` mean** (`bidict -51.48%`, `tomli -41.83%`, `tqdm -32.35%`, `python-dotenv -38.19%`, `more-itertools -64.97%`, `click -52.44%`, `packaging -77.66%`, `requests -90.59%`), **`10/10` PASS** across all 10 repos (`-51.96%` med). | 6 of 8 pure-Python Table 1 repos align closely with paper magnitudes (e.g., `bidict -51.48%` vs `-51.7%`). `packaging` (`-77.66%`) and `requests` (`-90.59%`) shrink more aggressively because acceptance uses each repo's offline `pytest` suite rather than Nanolize's additional strengthened behavioral firewall covering online/legacy edge APIs. `detectron2` (CUDA/C++) is excluded on CPU-only macOS arm64. |
| **`OpenAutoCoder/Agentless`** | SWE-bench Lite (300 issues): `27.33%` (v1, GPT-4o) → `40.7%` (v1.5, Claude 3.5 Sonnet). | `10/10` on 10 real historical OSS bug commits (`click`, `packaging`, `jinja`, `requests`, `tomli`, `tomli-w`), matching Direct `10/10` with `0` dirty files. | **Workflow parity, not SWE-bench Lite**: verifies identical repair quality between isolated `agenv` and direct execution on the same model. |
| **`DAGroup-PKU/ResearchBoost-Agent`** | Real GPU/NPU training loops (H200 / Ascend 910C): `2.28×–2.33×` avg, up to `9.59×` (Faster-Motus) & `5.32×` (Faster-RAE) under Frozen Judge. | **6 distinct CPU/NumPy tasks (`24` runs)**: `12/12` correct, **`agenv` wins `6/6` tasks**, across-task median **`328.5×` vs Direct `193.3×` (`+69.9%`)**, `formulation/` stripped, `verify_rba_accept_gate` PASS. | **Protocol parity, not GPU training scale**: CPU host baseline kernels are pure-Python loops vectorized to NumPy (yielding `100×+` ratios vs `2×–9×` on compiled GPU training loops). |
| **`codelion/openevolve`** | MAP-Elites evolutionary code search with frozen evaluator scripts. | Native `openevolve-run` (`2` iterations, `21.83s`) evolved `O(n) → O(1)` (`score 8.05 → 100.0`), SHA-256 frozen `evaluator.py` PASS, `0` source dirty. | Verifies unmodified upstream native engine inside `agenv`'s isolated worktree and SHA-256 gate. |
| **`trailofbits/skills`** | Open-source security audit skill collection (`audit-context-building`, `fp-check`, etc.); Claude-plugin-only upstream. | **`F1 = 1.00`** across **Claude, Codex, and DSH** (vs Direct `0.92`) on 8 multi-file CWE modules (6 vulnerable + 2 safe controls). | Directly loads pinned upstream `SKILL.md` cards and unlocks 2-stage `auditor → triage` across all harnesses. |
