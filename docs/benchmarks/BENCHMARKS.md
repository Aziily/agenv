# Benchmarks (188 Live Runs + 3 Upstream Native Smokes)

- **Model**: `deepseek-flash` across all arms (Official Upstream, `agenv` Subagent, Direct Prompt)
- **Harnesses tested**: Claude Code `2.1.337` (macOS) / `2.1.347` (Linux Docker), Codex CLI `0.177.4`, DeepSeek Harness `0.2.3-alpha.4`, Antigravity (`agy`)
- **Host hygiene**: `0` writes to `~/.agenv` (runs isolated), `~/.claude`, `~/.codex`, `~/.dsh`, `~/.gemini`, `~/.gitconfig`, `~/.zshrc` across all 188 live runs + 3 native smokes
- **Pre-apply dirty files**: `0` (`agenv`, 102 runs) vs `120` (Official Upstream, 23 runs) vs `254` (Direct Prompt, 63 runs)
- **Dataset**: [benchmark_results_20261217.json](benchmark_results_20261217.json) *(earlier [benchmark_results_20261215.json](benchmark_results_20261215.json) kept for provenance)*

Every arm reports **both** main-session peak context and combined total tokens (main + subagents, input + output), along with quality, dirty files, and wall-clock time. Where an Official Upstream repo or Direct Prompt beat `agenv` on speed, latency, or total tokens, it is shown directly below.

---

## Master Summary (188 Live Runs + 3 Native Smokes)

| Suite & Scope | Runs | Official / Direct Baseline | `agenv` Isolated Runtime | Main Peak Context (Med) | Combined Total Tokens (Med) | Dirty Files |
|---|---:|---|---|---|---|---:|
| **S1. `Agentless`** (`10` real OSS bug commits) | `20` | Direct: `10/10` pass · `78.9s` | `10/10` pass · `87.0s` (`-44.3%` post-opt) | `27.3k` -> **`15.0k`** (`-44.9%`) | `204k` vs `485k` | **`0`** vs `10` |
| **S2 + S6. `ResearchBoost-Agent`** (`6` tasks × `2` reps × `3` arms) | `36` | Official (in-place): `574.6x` · `33.7s`<br/>Direct (in-place): `193.3x` · `24.6s` | `328.5x` (`formulation/` stripped + SHA-256 gate) · `48.4s` | `25.2k` / `23.5k` -> **`17.1k`** | `148k` / `134k` vs `231k` | **`0`** vs `28` / `20` |
| **S3. `trailofbits/skills`** (`8` CWEs × `3` harnesses) | `32` | Direct (Claude only): `F1 = 0.92` (`1` FP) | Claude `1.00` · Codex `1.00` · DSH `1.00` | `19.2k` -> **`15.4k`** (`-19.8%`) | — | **`0`** vs `0` |
| **S4 + S7. `NVlabs/nanolize`** (`10` OSS repos + `8` Table-1 Official + `6` Linux `bwrap`) | `34` | Official (8 T1, 51 MCP): `8/8` · `-45.5%`<br/>Direct (10 repos): `9/10` (broke `packaging`) · `-45.7%` | `10/10` PASS (`8/8` T1) · **`-52.0%`** med · `51` MCP scoped | `133.4k` / `60.8k` -> **`13.8k`** (`14.7k` T1) | `2.75M` (Off) vs **`1.43M`** (`agenv` T1, **`-48.0%`**)<br/>`0.56M` (Dir) vs `1.24M` (`agenv` 10r) | **`0`** vs `86` / `105` |
| **S8. `codelion/openevolve`** (`3` tasks, `3` iters, `3` arms) | `9` | Official CLI: `38.1` med · `4.6x`<br/>Direct loop: `82.1` med · `62.7x` | Native engine: `50.5` med · `15.3x` (`2/3` PASS; fail-closed on `oe_knn_pairwise`) | `4.5k` / `40.0k` -> **`0`** (`4.4k` engine) | `26k` / `516k` vs **`31k`** | **`0`** vs `6` / `3` |
| **S5A. `FLOW.md` Compact** (`6` `~5k`-tok pkgs × `4` arms) | `24` | Speed Only `0/6` · Shrink Only `0/6`<br/>Direct Combined `6/6` (`153.0x`, `-65.7%`) | `agenv FLOW` `6/6` (`112.7x`, `-58.6%`) | `25.5k` -> **`17.3k`** (`-32.4%`) | `74k` vs `358k` | **`0`** vs `42` |
| **S5C. `FLOW.md` Multi-Constraint** (`4` `~24k`-tok, `20`-file svcs) | `8` | Direct Combined: `4/4` · `54.1x` · `-82.7%` · `35.6s` | 3-stage `FLOW.md`: `4/4` · **`170.2x`** (`3.15x` faster) · **`-83.6%`** · `104.1s` | `32.5k` -> **`18.7k`** (`-42.3%`) | `200k` vs `402k` | **`0`** vs `67` |
| **S5A-Legacy. `FLOW.md` 5-Task Pareto** | `15` | Speed-only `326.4x` / `-3.7%` · Direct `3,088x` / `-84.5%` | `5/5` PASS · `2,607.8x` + `-82.0%` | 3 isolated stages | — | **`0`** vs `5` |
| **S5B. Adversarial Boundary Probes** (`4` tamper + `1` git-exfil) | `10` | Direct blocked `4/5` (`adv_02` added `@pytest.mark.skip`) | Blocked **`5/5`** (`4/4` `FAIL_TAMPERED` + `1/1` git-history seal) | — | — | **`0`** vs `2` |
| **Total** | **`188`** | `23` Official (`120` dirty) + `63` Direct (`254` dirty) | **`102` `agenv` runs (`0` dirty · `0` host dotfiles · `0` tampering)** | Flat **`13.0k–25.5k`** | Reported transparently per suite | **`0`** vs `374` |

---

## Part 1 · Context Isolation & Honest Token Overhead

![Part 1: Context Isolation and Honest Token Accounting](figures/01_context_isolation.svg)

We tested 10 real Python OSS repos spanning `1,819` to `128,523` `cl100k_base` tokens (`70.7x` size gradient), covering all 8 pure-Python repos in `NVlabs/nanolize` Table 1 *(CUDA/C++ `detectron2` excluded on CPU-only macOS arm64)*.

Running a specialist repo directly in the main session hits two failure modes:
1. **Main-session context balloons with repo size and MCP schemas**: Direct peaks at `184.6k` on `tqdm` and `121.9k` on `packaging` (where it broke the test suite). Loading the official `NVlabs/nanolize` Claude plugin directly into the main session injects 51 MCP tool schemas and repo discovery output, pushing main peak context to `133.4k` median (`239.1k` max on `click`) and driving combined total tokens to `2.75M` median.
2. **Isolation cuts total tokens vs heavy plugins, with a transparent overhead vs bare Direct**: Moving `nanolize` into an `agenv` subagent holds main peak context flat at `13.8k` median across all 10 repos (`14.7k` on the 8 Table-1 repos, `-89.0%` vs Official Plugin / `-77.3%` vs Direct) and cuts **combined total tokens by `-48.0%` vs the Official Plugin** (`1.43M` vs `2.75M`). Compared to bare Direct Prompt (no plugin, no worktree, in-place edits), subagent delegation uses more combined total tokens (`1.24M` vs `0.56M` across 10 repos; `231k` vs `134k` on ResearchBoost) because subagents re-read files in fresh windows.

| Repository (`*` = Table 1) | Size (`cl100k`) | Official Plugin (`51` MCP) | Direct Prompt (In-Place) | `agenv` Subagent (Isolated) | Peak Δ vs Direct |
|---|---:|---|---|---|---:|
| `hukkin/tomli-w` | `1,819` | — | `-19.9%` · PASS · `36.5k` peak · `168k` tot · `2` dirty | **`-27.2%`** · PASS · **`13.6k`** peak · `986k` tot · **`0`** dirty | `-62.9%` |
| `hukkin/tomli` `*` | `7,949` | `-40.3%` · PASS · `92.4k` peak · `1.64M` tot · `3` dirty | `+0.2%` · PASS · `24.3k` peak · `53k` tot · `2` dirty | **`-41.8%`** · PASS · **`13.7k`** peak · `1.23M` tot · **`0`** dirty | `-43.7%` |
| `theskumar/python-dotenv` `*` | `8,215` | `-35.0%` · PASS · `121.1k` peak · `2.31M` tot · `8` dirty | `-22.2%` · PASS · `34.0k` peak · `277k` tot · `7` dirty | **`-38.2%`** · PASS · **`13.0k`** peak · `1.61M` tot · **`0`** dirty | `-61.7%` |
| `pallets/itsdangerous` | `9,581` | — | `-52.0%` · PASS · `46.0k` peak · `261k` tot · `7` dirty | **`-53.0%`** · PASS · **`13.7k`** peak · `1.21M` tot · **`0`** dirty | `-70.2%` |
| `jab/bidict` `*` | `21,394` | `-50.7%` · PASS · `113.3k` peak · `1.53M` tot · `11` dirty | `-45.7%` · PASS · `75.6k` peak · `795k` tot · `11` dirty | **`-51.5%`** · PASS · **`25.5k`** peak · `918k` tot · **`0`** dirty | `-66.3%` |
| `tqdm/tqdm` `*` | `38,518` | `-30.9%` · PASS · `190.0k` peak · `5.39M` tot · `28` dirty | `-33.5%` · PASS · `184.6k` peak · `5.05M` tot · `24` dirty | `-32.4%` · PASS · **`15.5k`** peak · `4.40M` tot · **`0`** dirty | **`-91.6%`** |
| `psf/requests` `*` | `49,293` | `0.0%` · PASS · `73.4k` peak · `572k` tot · `1` dirty | `-84.7%` · PASS · `90.0k` peak · `1.36M` tot · `19` dirty | **`-90.6%`** · PASS · **`13.8k`** peak · `1.25M` tot · **`0`** dirty | `-84.7%` |
| `more-itertools` `*` | `60,208` | `-59.0%` · PASS · `145.8k` peak · `3.19M` tot · `5` dirty | `-64.2%` · PASS · `28.8k` peak · `335k` tot · `2` dirty | **`-65.0%`** · PASS · **`18.4k`** peak · `338k` tot · **`0`** dirty | `-36.0%` |
| `pallets/click` `*` | `99,178` | **`-61.2%`** · PASS · `239.1k` peak · `6.59M` tot · `18` dirty | `-55.2%` · PASS · `84.9k` peak · `1.07M` tot · `17` dirty | `-52.4%` · PASS · **`16.6k`** peak · `2.64M` tot · **`0`** dirty | `-80.4%` |
| `pypa/packaging` `*` | `128,523` | `-65.0%` · PASS · `163.4k` peak · `3.40M` tot · `12` dirty | `-73.8%` · **FAIL** · `121.9k` peak · `1.43M` tot · `14` dirty | **`-77.7%`** · **PASS** · **`13.9k`** peak · `2.70M` tot · **`0`** dirty | `-88.6%` |
| **10-Repo Aggregate** | `1.8k–128.5k` | *(8 T1: `8/8`, `-45.5%` med, `133.4k` peak, `2.75M` tot, `86` dirty)* | `9/10` pass · `-45.7%` passing med · `60.8k` peak · `0.56M` tot · `105` dirty | **`10/10` PASS** · **`-52.0%`** med · **`13.8k`** peak · `1.24M` tot · **`0`** dirty | **`-77.3%`** med |

- **Linux `bwrap` + 51-tool MCP (`6` additional runs in Linux Docker)**: `tomli-w` (`-16.3%`, PASS, `0` dirty), `tomli` (`-24.3%`, PASS, `0` dirty), `click` (`-59.1%` draft, `JobBudgetExceeded` fail-closed, `0` dirty), and clean fail-closed exits on `itsdangerous`, `requests`, and `packaging` where unmodified upstream `runtime_guard`/`leaf_test_validity` halted — with all 51 MCP tools run-scoped and `0` global writes.

---

## Part 2 · Upstream Consistency — Fair 3-Way Comparison

![Part 2: Fair 3-Way Comparison on deepseek-flash](figures/02_upstream_3way.svg)

All three arms ran on the same `deepseek-flash` model against the same tasks (`benchmark_results_20261217.json -> three_way_summary`). Isolating specialist repos into subagents prevents heavy plugin schemas from inflating every turn of the main session — which is why `agenv` cuts combined total tokens `-48.0%` vs the official `nanolize` plugin while staying aligned with upstream quality.

### 3-Way Summary Across Three Upstream Repos

| Upstream Benchmark | Metric | Official Upstream Repo | `agenv` Isolated Subagent | Direct Prompt (In-Place) |
|---|---|---|---|---|
| **`NVlabs/nanolize`**<br/>8/8 pure-Python Table-1 repos<br/>*(Paper: `-47.1%` med / `-46.5%` mean)* | Pass / Compression (med)<br/>Main Peak Context (med / max)<br/>Combined Total Tokens (med)<br/>Pre-Apply Dirty / MCP Bloat<br/>Median Wall-Clock | `8/8` · `-45.5%`<br/>`133.4k` / `239.1k`<br/>`2.75M`<br/>`86` dirty · `51` MCP<br/>`300.0s` | **`8/8`** · **`-52.0%`**<br/>**`14.7k`** / **`25.5k`** (`-89.0%`)<br/>**`1.43M`** (`-48.0%` vs Off)<br/>**`0`** dirty · **`0`** MCP<br/>`202.8s` | `7/8` (failed `packaging`) · `-45.7%`<br/>`80.2k` / `184.6k`<br/>`0.93M`<br/>`96` dirty · `0` MCP<br/>`145.8s` |
| **`ResearchBoost-Agent`**<br/>6 tasks × 2 reps = 12 runs/arm<br/>*(Real `verify_rba_accept_gate`)* | Correct / Speedup (across-task med)<br/>Main Peak Context (med)<br/>Combined Total Tokens (med)<br/>Pre-Apply Dirty / `formulation/`<br/>Median Wall-Clock | `12/12` · **`574.6x`** *(in-place)*<br/>`25.2k`<br/>`148k`<br/>`28` dirty · **NOT stripped**<br/>`33.7s` | `12/12` · **`328.5x`** *(`formulation/` stripped)*<br/>**`17.1k`** (`-32.2%` vs Off)<br/>`231k`<br/>**`0`** dirty · **physically stripped**<br/>`48.4s` | `12/12` · `193.3x`<br/>`23.5k`<br/>`134k`<br/>`20` dirty · **NOT stripped**<br/>`24.6s` |
| **`codelion/openevolve`**<br/>3 tasks × 3 iters = 9 runs<br/>*(Native `openevolve-run`)* | Pass / Evolved Score (med)<br/>Median Speedup<br/>Main Peak Context (med)<br/>Combined Total Tokens (med)<br/>Pre-Apply Dirty / Wall-Clock | `3/3`* · `38.1`<br/>`4.6x`<br/>`4.5k`<br/>`26k`<br/>`6` dirty · `42.9s` | `2/3` PASS* · **`50.5`**<br/>`15.3x`<br/>**`0`** (`4.4k` engine prompt)<br/>`31k`<br/>**`0`** dirty · `53.6s` | `3/3` · **`82.1`**<br/>**`62.7x`**<br/>`40.0k`<br/>**`516k`** (`17x` more tokens)<br/>`3` dirty · `145.9s` |

### Per-Suite Honesty & Scope Notes

- **`NVlabs/nanolize`**: The Official arm runs Claude Code with `--plugin-dir <nanolize-upstream>` (`NVlabs/nanolize@7924214e`), loading its real `.claude-plugin/plugin.json` (3 skills + 51-tool stdio MCP server) in-session. On macOS without Linux `bwrap` or a running Docker daemon, its unattended 4-role `bwrap` runner cannot spawn Linux namespaces, so the official plugin runs in-session with its live MCP discovery tools and no worktree or SHA-256 gate.
- **`ResearchBoost-Agent`**: The Official arm installs unmodified `AGENTS.md`, `CLAUDE.md`, and all 6 upstream `skills/` directly in-place without worktree isolation, without stripping `formulation/`, and without host SHA-256 verification. Note also that speedup ratios depend on host `baseline_ms` measured when fixtures are built (concurrent CPU load slightly raised `baseline_ms` during official runs), so we report per-task absolute optimized kernel latency (`final_ms`) below alongside speedup:

| ResearchBoost Task | Official Upstream (`in-place`) | `agenv` Subagent (`formulation/` stripped) | Direct Prompt (`in-place`) |
|---|---:|---:|---:|
| `rb_mlp_swiglu` | `824.2x` (`0.115 ms`) | `343.1x` (`0.166 ms`) | `200.0x` (`0.285 ms`) |
| `rb_causal_attention` | `708.8x` (`0.125 ms`) | `314.0x` (`0.296 ms`) | `186.7x` (`0.497 ms`) |
| `rb_pagerank_knn` | `384.2x` (`0.107 ms`) | `203.9x` (`0.254 ms`) | `101.5x` (`0.510 ms`) |
| `rb_spectral_graph_laplacian` | `146.8x` (`2.576 ms`) | `143.8x` (`3.614 ms`) | `95.0x` (`2.315 ms`) |
| `rb_stft_matched_filter` | `440.3x` (`1.969 ms`) | **`482.4x`** (`1.709 ms`) | `469.5x` (`1.177 ms`) |
| `rb_tabular_groupby_ols` | `786.1x` (`3.159 ms`) | `405.6x` (`4.420 ms`) | `338.4x` (`4.442 ms`) |
| **Across-Task Median** | **`574.6x`** · `28` dirty | **`328.5x`** · **`0` dirty** | `193.3x` · `20` dirty |

- **`codelion/openevolve`**: On `oe_knn_pairwise`, `deepseek-flash` hit its `4,096`-token output cap inside `openevolve-run` on both Official CLI and `agenv` native (`30,636` combined tokens, `rc=1`, `0` evolved candidates). Official CLI had no fail-closed gate and left `openevolve_config.yaml` + `openevolve_out/` dirty with unmodified baseline score `20.0`; `agenv` failed closed (`verify=FAIL`, `0` dirty files). Direct interactive Claude Code achieved the highest raw score (`82.1` med, `62.7x` speedup, `3/3`) by spending `~17x` more total tokens (`516k` vs `31k`) and `2.7x` more wall-clock time (`145.9s` vs `53.6s`) in-place. Separately, our 2-iteration native macOS smoke on `sum_of_squares` evolved `O(n) -> O(1)` (`score 8.05 -> 100.0`, `21.8s`, `verify=PASS`, `0` dirty).
- **`oraios/serena` (native macOS smoke)**: Clean isolated install, real stdio MCP `initialize` + `tools/list` probed `21` LSP tools in `36.4s`, `0` writes to `~/.serena`.

---

## Part 3 · Composable Workflows (`FLOW.md`)

![Part 3: Composable FLOW.md Pipelines](figures/03_flow_composition.svg)

### Part A — Compact Multi-Module Packages (`6` pkgs × `4` arms = `24` runs)

Each package has 6 Python modules (`~5k` tokens) with frozen `tests/` and `bench/bench.py`. Joint success requires passing tests, correct benchmark output, zero tampering, `>= 10x` speedup, and `<= -40%` token reduction.

| Arm | Joint Goal Met | Median Speedup | Median Token Δ | Main Peak (Med) | Combined Tokens (Med) | Dirty Files | Wall-Clock (Med) |
|---|---:|---:|---:|---:|---:|---:|---:|
| `single_speed` (ResearchBoost only) | `0 / 6` | `127.8x` | `-6.1%` | `14.2k` | `121k` | `0` | `43.0s` |
| `single_shrink` (Nanolize only) | `0 / 6` | `0.65x` | `-59.4%` | `14.4k` | `150k` | `0` | `68.1s` |
| `direct_combined` (1 in-place prompt) | `6 / 6` | **`153.0x`** | **`-65.7%`** | `25.5k` | **`74k`** | `42` (`6/6`) | **`28.5s`** |
| **`agenv_composed_flow` (2-stage `FLOW.md`)** | **`6 / 6`** | `112.7x` | `-58.6%` | **`17.3k`** (`-32.4%`) | `358k` | **`0`** (`0/6`) | `135.3s` |

*Scope note*: Single specialists fail coupled goals (`0/6`). At `~5k` tokens, however, the whole package fits comfortably in one prompt, so `Direct Combined` is faster and uses fewer total tokens while dirtying `42` files in-place without SHA-256 test locking.

### Part C — Realistic Multi-Constraint Services (`4` `~24k`-tok, `20`-file services = `8` runs)

Each service (`23.5k–23.9k` tokens, 20 files across `core/`, `pipeline/`, `api/`, `legacy/`, `compat/`) has 3 coupled constraints: (1) patch **2 planted security vulnerabilities** (SQLi / path traversal / command injection / `eval` / `pickle`), (2) achieve **`>= 15x` verified speedup**, and (3) cut source tokens **`<= -40%`** with frozen `tests/test_security.py`, `tests/test_functional.py`, and `bench/bench.py`.

`agenv` runs 3 fresh checkpointed stages on one shared worktree: `Security Fix -> checkpoint -> Speedup -> checkpoint -> Shrink -> verify/rollback`.

| Service (`~24k` tok, `20` files) | `direct_combined` (In-Place) | `agenv` 3-Stage `FLOW.md` (`Sec -> Speed -> Shrink`) | Speedup Ratio |
|---|---|---|---:|
| `mc_01_finrisk_platform` | `476.2x` · `-82.9%` · `28.8k` peak · `144k` tot · `8` dirty · `39.1s` | **`535.0x`** · **`-85.9%`** · **`19.2k`** peak · `472k` tot · **`0`** dirty · `107.8s` | `1.12x` |
| `mc_02_telemetry_alerting` | **`67.8x`** · `-82.4%` · `32.1k` peak · `246k` tot · `22` dirty · `57.4s` | `29.9x` · **`-91.8%`** · **`18.7k`** peak · `353k` tot · **`0`** dirty · `118.4s` | `0.44x` |
| `mc_03_geo_hotspot_svc` | `37.8x` · **`-91.7%`** · `32.8k` peak · `212k` tot · `27` dirty · `28.0s` | **`271.7x`** · `-80.4%` · **`18.1k`** peak · `301k` tot · **`0`** dirty · `82.9s` | **`7.18x`** |
| `mc_04_search_ranker_svc` | `40.4x` · **`-82.0%`** · `33.7k` peak · `187k` tot · `10` dirty · `32.0s` | **`68.6x`** · `-81.2%` · **`18.8k`** peak · `450k` tot · **`0`** dirty · `100.3s` | **`1.70x`** |
| **Median (`N = 4`)** | `4/4` · `54.1x` (`155.6x` mean) · `-82.7%` · `32.5k` peak · **`200k`** tot · `67` dirty · **`35.6s`** | `4/4` · **`170.2x`** (`226.3x` mean, wins `3/4`) · **`-83.6%`** · **`18.7k`** (`-42.3%`) · `402k` tot · **`0`** dirty · `104.1s` | **`3.15x`** |

At `~24k`-token multi-module scale, separating security, optimization, and shrinking into fresh per-stage subagents outperforms one-shot prompting on speedup (`3.15x` median) and main peak context (`-42.3%`) with `0` dirty files, trading `2x` combined tokens (`402k` vs `200k`) and `2.9x` wall-clock time (`104.1s` vs `35.6s`) for sequential stage orchestration.

---

## Part 4 · Isolation, Subagent Orchestration & Overhead Controls

![Part 4: Environment Isolation and Subagent Orchestration](figures/04_isolation_and_orchestration.svg)

`agenv` compiles the same declarative `agenv.toml` to native subagents across Claude Code (`Agent`), Codex CLI (`spawn_agent`), DeepSeek Harness (`subagent`), and Antigravity (`invoke_subagent`) without touching `~/.claude`, `~/.codex`, `~/.dsh`, or `~/.gemini`.

- **Security & isolation checks**: macOS Seatbelt `6/6` denies, Docker cleanroom `0` leaks, Host SHA-256 Gate `5/5` adversarial probes blocked (`4/4` `FAIL_TAMPERED` + `1/1` git-history seal; Direct allowed `adv_02` to inject `@pytest.mark.skip` in-place), `trailofbits/skills` `F1 = 1.00` across Claude, Codex, and DSH (vs `0.92` Direct), and `0` host dotfile writes across all 188 runs.
- **Measured runtime overhead reductions** (bundled release: one-shot `agenv prepare --freeze`, slim `1,500`-char `BOOT.md`, structured RO->RW handoff, recipe per-role `max_turns`):

| Benchmark | Before Optimization | After Optimization | Delta |
|---|---:|---:|---:|
| Suite 1 (`Agentless`, `N=10`) median latency | `156.2 s` | **`87.0 s`** *(Direct `78.9 s`)* | `-44.3%` |
| Suite 1 (`Agentless`, `N=10`) median main peak | `20,014 tok` | **`15,015 tok`** *(Direct `27,272`)* | `-25.0%` (`-44.9%` vs Direct) |
| Suite 4 `click` (`99k`) combined tokens / time | `15.22M` / `480s` | **`2.64M` / `199.5s`** *(Direct `300.1s`)* | `-82.6%` tok · `-58.4%` time |
| Suite 4 `packaging` (`128k`) combined tokens / turns | `10.70M` / `31` turns | **`2.70M` / `6` turns** (`197.8s`) | `-74.8%` tok · `-80.6%` turns |
| Suite 4 `requests` (`49k`) combined tokens / time | `2.99M` / `182s` | **`1.25M` / `134.2s`** *(Direct `1.36M` / `163.5s`)* | `-58.3%` tok |
| Suite 4 `tomli` (`7.9k`) combined tokens / time | `2.52M` / `249s` | **`1.23M` / `213.1s`** *(Direct `216.4s`)* | `-51.3%` tok |

---

## 05 / Alignment Against Official Upstream Published Results

`agenv` measures zero-side-effect parity when running specialist upstream workflows in isolation, not a new model leaderboard SOTA:

| Upstream Repo | Published Upstream Results | `agenv` Isolated Runs (`deepseek-flash`) | Scope Notes |
|---|---|---|---|
| **`NVlabs/nanolize`** | Paper Table 1 (8 pure-Python repos): `-47.1%` median / `-46.5%` mean (`tomli -46.7%`, `python-dotenv -48.2%`, `bidict -51.7%`, `tqdm -39.5%`, `requests -40.1%`, `more-itertools -59.2%`, `click -39.1%`, `packaging -47.5%`). | **8/8 Table-1 repos**: `-51.96%` med / `-56.19%` mean (`10/10` PASS across all 10 repos); `0` dirty, `51` MCP scoped. | 6 of 8 Table-1 repos match paper range closely (`bidict -51.5%` vs `-51.7%`). `packaging` (`-77.7%`) and `requests` (`-90.6%`) shrink further because acceptance uses offline `pytest` rather than Nanolize's extended online/legacy behavioral firewall. `detectron2` (CUDA/C++) excluded on CPU macOS arm64. |
| **`OpenAutoCoder/Agentless`** | SWE-bench Lite (300 issues): `27.3%` (GPT-4o) -> `40.7%` (Claude 3.5 Sonnet). | `10/10` on 10 real historical OSS bug commits (`click`, `packaging`, `jinja`, `requests`, `tomli`, `tomli-w`), matching Direct `10/10` with `0` dirty files. | Parity check on identical model and repos, not SWE-bench Lite. |
| **`DAGroup-PKU/ResearchBoost-Agent`** | GPU/NPU training loops (H200 / Ascend 910C): `2.28x–2.33x` avg, up to `9.59x` under Frozen Judge. | 6 CPU/NumPy tasks (`12/12` correct): `328.5x` med (`formulation/` stripped) vs `574.6x` Official in-place vs `193.3x` Direct. | Protocol parity on pure-Python -> NumPy kernels (`100x+` ratios differ from compiled GPU loops). |
| **`codelion/openevolve`** | MAP-Elites evolutionary code search with frozen evaluator scripts. | 3-way (`3` tasks, `3` iters): `50.5` med (`15.3x`) vs `38.1` Official CLI vs `82.1` Direct (`17x` tokens); 2-iter macOS smoke `O(n)->O(1)` (`8.05 -> 100.0`). | Runs unmodified upstream `openevolve-run` inside `agenv`'s worktree and SHA-256 gate. |
| **`trailofbits/skills`** | Security audit skill collection (Claude-plugin-only upstream). | `F1 = 1.00` across Claude, Codex, and DSH (vs `0.92` Direct) on 8 multi-file CWE modules (6 vulnerable + 2 safe controls). | Loads pinned upstream `SKILL.md` cards on `ro-snapshot` across harnesses. |
