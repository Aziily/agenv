# `agenv` macOS ARM64 真机全量实测 & DeepSeek API 4-Harness / 11-Workflow / A/B 对等报告

> 实测日期：2026-12-12  
> 真机环境：macOS 26.6.2（Apple Silicon `arm64`），Python `3.13.12`（`.venv`），原生 Apple Seatbelt（`/usr/bin/sandbox-exec`）+ Docker Desktop `29.5.2`（`linux/aarch64`，含真实 Linux `bwrap`）  
> 实测模型端点：DeepSeek 官方 API（`https://api.deepseek.com` OpenAI 协议 & `https://api.deepseek.com/anthropic` Anthropic 协议，`deepseek-flash` / `deepseek-v4-pro`）  
> 隔离红线核查：全部 4 款 Harness（`claude 2.1.337`、`codex 0.177.3`、`dsh 0.2.3-alpha.4`、`agy 1.5.30`）均通过项目内 `.harness/`（已 gitignore）独立隔离运行；自动快照监控的宿主机全局目录（`~/.claude`、`~/.codex`、`~/.dsh`、`~/.gemini/config`、`~/.gemini/antigravity-cli`、`~/.agenv`、`~/.bashrc`）全程零变更、零密钥泄露、零残留进程/容器。

---

## 一、4/4 主流 Harness 真机全量实测矩阵（macOS Seatbelt + 真实 DeepSeek API）

在零全局污染前提下，对全部 **4 款官方 Agent Harness** 进行了真实 DeepSeek API 下的 `smoke-refactor` 单阶段与 `deep-code-review` 多子代理 + macOS 原生 Seatbelt 内核隔离实测，**4/4 全部通过**：

| Harness | 实测版本 | 接入协议 / Bridge | `smoke-refactor` | `deep-code-review` 原生多子代理 + Seatbelt | 关键实测指标 |
| --- | --- | --- | --- | --- | --- |
| **Claude Code (`claude`)** | `2.1.337` | DeepSeek Anthropic 直连 | **PASS** (`15.09s`) | **PASS** (`78.6s`) | `spawned=2` (`agenv-runner-ro=1`, `agenv-runner=1`)，**15 次 Seatbelt exec**，`verify: PASS` |
| **Antigravity CLI (`agy`)** | `1.5.30` | `agenv bridge gemini` (`GeminiToChatBridge` 零 OAuth) | **PASS** (`20.66s`) | **PASS** (`95.38s`) | `subagent_done=2`（2 个独立子会话），`coordinator_agenv_exec=0`，**2 次 Seatbelt exec**，`verify: PASS` |
| **OpenAI Codex CLI (`codex`)** | `0.177.3` | `agenv bridge responses` (`ResponsesToChatBridge`) | **PASS** (`20.70s`) | **PASS** (`68.00s`) | `collab_events=6`（2 个独立子线程），`coordinator_agenv_exec=0`，Seatbelt `pytest -q` (`rc=0`)，`verify: PASS` |
| **DeepSeek Harness (`dsh`)** | `0.2.3-alpha.4` | DeepSeek 原生 API | **PASS**（已通过） | **PASS** (`89.23s`) | `subagent_calls=2`（2 个独立子会话 depth=1），`coordinator_direct_edits=0`，Seatbelt `pytest -q` (`rc=0`)，`verify: PASS` |

### `agenv` Conda-Style 一键编排 CLI 真机实测（`profile` / `project` / `sync --frozen` / `run`）
- `agenv profile add/use/check` → `agenv project init` → `agenv sync` → `agenv sync --frozen` → `agenv status` → `agenv run deep-code-review::reviewer`：
  - **`--harness claude`（自定义 `live-dpsk` Profile + Seatbelt）**：**PASS**，`harness_returncode=0`，`effective_sandbox="seatbelt"`，**9/9 次受审 Seatbelt exec**，`verify: PASS`，`cleanup: CLEANED`
  - **`--harness dsh`（自定义 `live-dpsk-dsh` Profile + Seatbelt）**：**PASS**，`harness_returncode=0`，`effective_sandbox="seatbelt"`，`verify: PASS`，`cleanup: CLEANED`
- Docker 沙盒后端 E2E（`tests/e2e/harnesses/test_docker_sandbox_e2e.py`）：**PASS**（`17.59s`，零残留容器）。

---

## 二、三大代表性上游项目同题 A/B 对等实测（原项目 Arm A vs `agenv` Arm B）

| 基准项目 | 执行环境 | Arm A（原生上游 / 直跑对照） | Arm B（`agenv` Playbook + 原生多子代理） | 质量与隔离对等结论 |
| --- | --- | --- | --- | --- |
| **1. `DAGroup-PKU/ResearchBoost-Agent`**（CPU 3 层 MLP + 真实上游 `numerics/` + 4-Gate A-B-A） | macOS ARM64 + 原生 Seatbelt | `PASS`（`final=true`），**`38.41×`** 加速，Tier **`N1`**，`0` 篡改，`275.15s`，估算成本 `$1.11` | `PASS`（`final=true`），**`13.63×`** 加速，Tier **`N1`**，`0` 篡改，`6/6` 上游 Skill Cards 物化，`by_type: {"agenv-runner-ro": 1, "agenv-runner": 1}`，`291.69s`，估算成本 **`$0.57`**（较未舍入 `$1.107 → $0.568` 降 **-48.7%**） | 100% 4-Gate + `N1` 等价（单轮加速比差异源于 LLM 优化方案随机性，均远超 `1.2×` 门槛），完整读写分离两阶段接力 + 26 文件 SHA-256 冻结 |
| **2. `NVlabs/nanolize`**（官方 `examples/capability_project`） | Docker Desktop Linux ARM64 + 真实 `bwrap` | `PASS`，**`3/3`** checks，`1,016 → 342` tokens（**-66.34%**），4 角色防火墙 + `bwrap`，`64.86s` | `PASS`，**`3/3`** checks，`1,016 → 491` tokens（**-51.67%**），4 角色防火墙 + `bwrap`，`by_type: {"agenv-runner": 2}`，`164.62s`，`CLEANED` | 100% 能力与 4 角色防火墙保真，原仓库 0 改动 |
| **3. `OpenAutoCoder/Agentless`**（多文件计费缺陷 `order_ledger`） | macOS ARM64 + 原生 Seatbelt | `PASS`（`pytest -q`），`sandbox="none"`，原地改写原仓库，`12.63s`，估算成本 `$0.12` | `PASS`（`pytest -q`），**6 次 Seatbelt exec**，SHA-256 冻结测试 `tampered_files=[]`，原仓库 0 改动，`by_type: {"agenv-runner-ro": 1, "agenv-runner": 1}`，`57.13s`，估算成本 `$0.45` | 100% 测试通过对等，额外获得只读定位防火墙 + 防篡改锁 + Worktree 隔离 |

---

## 三、全量 11/11 精选工作流真机实测结果汇总

| # | 4 级坐标（Coord） | 实测 Harness & 沙盒 | 实测状态 | 关键验收数据 |
| --- | --- | --- | --- | --- |
| 1 | `smoke::local::smoke-refactor::main` | `claude`/`codex`/`dsh`/`agy` + Seatbelt | **PASS (4/4)** | 4/4 Harness 全通（`15s–21s`），原仓库 0 改动 |
| 2 | `review::local::deep-code-review::main` | `claude`/`codex`/`dsh`/`agy` + Seatbelt | **PASS (4/4)** | 4/4 Harness 原生多子代理 + Seatbelt + `verify: PASS` |
| 3 | `optimize::dagroup-pku::researchboost::main` | `claude` + Seatbelt | **PASS (A/B)** | Arm A `38.41×` / Arm B `13.63×`，4-Gate + `N1` + `0` 篡改 |
| 4 | `optimize::local::researchboost::asm-opt` | `claude` + Apple Silicon NEON + Seatbelt | **PASS** | **`12.57×`** SGEMM 加速（`0.897 → 11.274 GFLOPS`），反汇编检出 ARM64 `fmla`，`0` 篡改，`186.93s` |
| 5 | `simplify::nvlabs::nanolize::main` | `claude` + Docker Linux `bwrap` | **PASS (A/B)** | Arm A `-66.34%` / Arm B `-51.67%` tokens，`3/3` checks，4 角色防火墙验证通过 |
| 6 | `repair::openautocoder::agentless::main` | `claude` + Seatbelt | **PASS (A/B)** | Arm A / Arm B 均通过 `pytest -q`，Arm B 6 次 Seatbelt + `tampered_files=[]` |
| 7 | `evolve::codelion::openevolve::main` | `claude` + Seatbelt | **PASS** | **`443.26×`** 加速（`303.52 ms → 0.68 ms`），Seatbelt 阻断冻结 `evaluator.py` 写入，`17.37s` |
| 8 | `security::trailofbits::trailofbits-skills::main` | `dsh` | **PASS** | `3/3` 漏洞全部检出（SQLi / CMDi / MD5），`27.75s` |
| 9 | `review::codium-ai::pr-agent::main` | `claude` + Seatbelt | **PASS** | `spawned=2`, `completed=2`，审查 + 改进闭环通过，`55.41s` |
| 10 | `research::stanford-oval::storm::main` | `claude` + Seatbelt | **PASS** | `spawned=2`, `completed=2`，冻结证据/大纲 + 引用综述闭环通过，`113.01s` |
| 11 | `science::sakanaai::ai-scientist-v2::main` | `claude` + Seatbelt | **PASS** | `spawned=4`, `completed=4`，4 阶段科研流水线全通，`92.11s` |

---

## 四、macOS 真机实测中发现并修复的真实工程问题

1. **macOS 系统代理劫持本地回环 Bridge（Rust `reqwest` / `codex` 502）**：
   - **根因**：宿主机开启系统代理（如 `127.0.0.1:7890`）时，Rust 客户端（`codex 0.177.3`）会将 `http://127.0.0.1:<port>/v1/responses` 发往代理导致 `502 Bad Gateway`。
   - **修复**：在 `src/agenv/orchestrator.py` 新增 `_merge_no_proxy()` 与 `_is_loopback_host()`，当自定义 profile 或 bridge 指向回环地址（`localhost` / `127.0.0.0/8` / `::1`）时合并注入 `NO_PROXY` / `no_proxy`（保留且去重已有条目，并保持通配符 `"*"` 不被破坏），并在 `test_codex_live.py`、`test_agy_live.py` 及 `tests/unit/test_responses_bridge.py` 同步加固。
2. **Apple Seatbelt 禁止嵌套 `sandbox-exec`（`codex` / `dsh` 外层沙盒冲突）**：
   - **根因**：macOS 上 `codex --sandbox workspace-write` 与 `dsh --permission-mode workspace-write` 本身已用 Seatbelt 包裹 bash 工具，内部再调 `agenv exec`（第二层 `sandbox-exec`）会被 macOS 内核直接拒绝。
   - **修复**：在 `src/agenv/orchestrator.py`（及 `test_codex_live.py`、`test_dsh_live.py`）中，仅在 `darwin` 且 `effective_sandbox == "seatbelt"` 的**非只读**角色时，外层可写模式设为 `danger-full-access`（只读角色仍保持 `read-only`，Linux 及 Docker 回退保持 `workspace-write`），由 `agenv exec` 承接精细化 Seatbelt 边界。*安全边界说明：外层放松后，未经过 `agenv exec` 的宿主工具直接调用依靠角色约束、只读模式与 `agenv freeze` + `agenv verify` SHA-256 终检兜底。*
3. **`agenv run` 在 `claude` / `agy` / `dsh` 真实二进制上的参数、隔离与路由对齐**：
   - **`dsh` 官方端点 404**：`dsh 0.2.3-alpha.4` 的内置 `deepseek-official` 提供商在注入 `DEEPSEEK_BASE_URL=https://api.deepseek.com(/v1)` 时会破坏内部路径导致 `HTTP_404`；修复为经 URL 归一化后仅对非官方自定义代理地址注入 `DEEPSEEK_BASE_URL`。
   - **`claude` 无头执行与模型/鉴权映射**：在 `agenv run` 无头模式补齐 `--dangerously-skip-permissions`（只读角色禁用 `Edit,Write,NotebookEdit`），对非官方 Anthropic 兼容网关映射 `ANTHROPIC_AUTH_TOKEN`（避免与官方 `api.anthropic.com` 的 `ANTHROPIC_API_KEY` 冲突），并按 `strong`/`balanced`/`fast` 对应映射 `ANTHROPIC_DEFAULT_OPUS/SONNET/HAIKU_MODEL`。
   - **`agy` 1.5.30 强隔离与只读模式**：原生 `agy` 直接读写 `$HOME/.gemini/antigravity-cli`，因此 `agenv run --harness agy` 直接覆盖 `HOME` 至 run 级 `harness_home`（并保留 `AGY_ISOLATED_HOME`/`GEMINI_CLI_HOME`），自定义 profile 传入 `--settings '{"modelProvider":"gemini"}'` 与 `GOOGLE_GEMINI_BASE_URL`（不透传子代理 frontmatter 枚举值 `--model inherit/flash/pro`），且对 `readonly: true` 角色强制使用 `--mode plan`（不传 `--dangerously-skip-permissions`）。
4. **跨平台活体测试健壮性修复**：
   - 修复 `tests/e2e/workflows/test_asm_derivative.py` 在 ARM64 Apple Silicon 上按 CPU 架构自动选用 NEON `<arm_neon.h>` 提示词；
   - 修复 `tests/e2e/workflows/test_multi_subagent_workflows.py` 的 `storm` PyTorch 检查兼容 macOS 无 `+cpu` 后缀，并将 `import knowledge_storm` 的 `HOME` 隔离到临时目录，彻底防止上游 `knowledge_storm` 在导入时向宿主机 `~/.storm_local_cache` 写入 SQLite 缓存；
   - 修复真实开发机已有 `~/.claude`/`~/.codex`/`~/.dsh`/`~/.gemini/antigravity-cli` 时改用单测试级增量快照（`snapshot_host_paths` / `assert_host_paths_untouched`）严查零变更，避免误报。

---

## 五、深度对齐升级（多阶段 Playbook DAG、自动回环 Bridge 与原生上游引擎接入）

针对单角色编排开销、Prompt 模拟与原生算法引擎差异以及非 Claude Harness 重型工作流覆盖等短板，已完成以下工程升级并在本机 macOS Seatbelt + 真实二进制 / 真实上游包上通过端到端验证：

1. **一键多阶段 Playbook DAG 编排（`agenv run <workflow>`）**：
   - 当省略 `::role` / `@role` 时，`agenv run` 自动按配方 `workflow.recommended_flow` 串行执行完整 DAG（例如 `deep-code-review`: `freeze → triage → reviewer → fixer → reviewer → verify`、`agentless`: `freeze → localizer → repairer → validator → verify`、`storm`: `researcher → freeze → writer → verify`、`nanolize`: `discover → run → verify(role) → verify(gate)`），省去外层主对话 LLM 反复调度往返；在 `freeze` 检查点仅对后续所有可写角色的公共 `readonly_paths` 加锁（避免提前锁死待修补代码），阶段间通过 `<prior_stage_handoff untrusted_data="true">` 传递脱敏摘要，任意阶段失败立即 fail-fast 并保障 `finish --cleanup`。
2. **`codex` / `agy` 自动托管回环 Bridge（`--auto-bridge`）**：
   - 当 `agenv run --harness codex` 或 `--harness agy` 选用远程 Chat Completions 提供商（如 DeepSeek）时，自动在 `ExitStack` 内启停临时 `127.0.0.1:0` 回环 `ResponsesToChatBridge` / `GeminiToChatBridge`（并按每阶段模型 tier 动态同步路由），真实 API Key 仅驻留桥接进程内存（不进入子进程环境变量），已用真实 `codex-local 0.177.3` 与 `agy-local 1.5.30` 二进制在 macOS Seatbelt + **本地 Mock OpenAI 兼容端点**下验证完整闭环（`rc=0`, `CLEANED`）。
3. **真上游算法引擎接入（非纯 Prompt 模拟）**：
   - **`agenv.integrations.openevolve`（`run_openevolve_engine`）**：在 `agenv exec` Seatbelt/bwrap 沙盒与 SHA-256 冻结 `evaluator.py` 保护下，直接运行真实上游 `openevolve-run` MAP-Elites 演化引擎并安全回收 `best_program.py`（本机 Seatbelt + 真实 `openevolve-run` + **本地确定性 Mock LLM 端点**端到端验证：`6.27s`, `generation=1`, `combined_score=75471.62` [Mock Diff 收益], `verify: PASS`, `0` 篡改）。
   - **`agenv.integrations.storm`（`run_storm_engine_phase1` → `freeze_storm_phase1` → `run_storm_engine_phase2`）**：在隔离 `storm` venv 与 Seatbelt 沙盒内直接驱动真实上游 `knowledge_storm.STORMWikiRunner` + `LocalCorpusRM`，并将 `$HOME/.storm_local_cache` 与 `HF_HOME` 强制重定向到工作区内实现零宿主机污染（本机 Seatbelt + 真实 `STORMWikiRunner` + **本地 Mock OpenAI 兼容端点**端到端验证：Phase 1 `8.51s` → SHA-256 冻结 3 份证据文件 → Phase 2 加载真实 `SentenceTransformer("paraphrase-MiniLM-L6-v2")` 输出含引用综述 `53.28s` → `verify: PASS`, `0` 篡改）。
4. **5 题多文件 SWE 基准套件与全量上游引擎 A/B 测试入口**：
   - 新增 5 题贴近 SWE-bench 形态的多文件 Python 缺陷套件（[agentless_5bug_suite.py](../../tests/fixtures/agentless_5bug_suite.py)，5/5 离线基线复现失败）与活体 A/B + 4-Harness 矩阵入口（[test_upstream_engine_ab.py](../../tests/e2e/benchmarks/test_upstream_engine_ab.py)）。
   - *实测透明说明*：触发新一轮付费 DeepSeek 活体 A/B 时，当前测试 Key 余额已耗尽（`/user/balance` 返回 `total_balance: "-0.15" CNY`、`HTTP 402 Insufficient Balance`），因此第 2、3 项端到端验证均在真实 Harness 二进制 / 真实上游包 + 本地 Mock OpenAI 兼容端点下完成；待充值或更换有余额的 Key 后即可直接运行 `pytest -m live_llm tests/e2e/benchmarks/test_upstream_engine_ab.py` 获取付费大模型侧 A/B 实测数值。

