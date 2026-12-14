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

## 五、深度对齐升级与真实 `deepseek-flash` 全量 A/B 验收（多阶段 DAG / 自动桥 / `--engine native` / 5-Bug SWE）

全部 4 项深度升级均已完成 **真实 DeepSeek 官方 `deepseek-flash`（DeepSeek-V4.1-Flash）API + 真实 macOS 原生 Seatbelt** 真机实测（此前因余额耗尽临时采用 Mock 的条目已 100% 替换为真 API 实测数据；本轮 4 大套件 + `agenv flow run` 真机实测累计总消耗 **`2.65 CNY`**，`299.84 → 297.19 CNY`）：

### 1. 真上游算法引擎 CLI 闭环（`agenv run --engine native`）同题 A/B 实测

| 上游引擎 | Arm A（裸跑原生上游引擎） | Arm B（`agenv run --engine native`，Seatbelt + SHA-256 冻结） | 对齐与隔离结论 |
| --- | --- | --- | --- |
| **`codelion/openevolve`**（`openevolve-run`, 3 iters） | `PASS`，`25.14s`，`gen=1`，`combined_score=18,376.61`，`correctness=1.0` | **`PASS`**，**`20.79s`**，`gen=2`，**`combined_score=23,598.82`**，`correctness=1.0`，`tampered=[]`，原仓库 `0` 改动 | 质量与耗时均优于裸跑，且 `evaluator.py` 全程 Seatbelt 只读 + SHA-256 锁死 |
| **`stanford-oval/storm`**（`STORMWikiRunner`, `max_conv_turn=2`, `max_perspective=2`） | `PASS`，`224.80s`，`634 words`（单次无冻结） | **`PASS`**，**`201.14s`**（P1 `144.34s` → SHA-256 冻结 → P2 `56.69s`），`304 words`，**`14 citations`**，`tampered=[]`，`0` `~/.storm_local_cache` 污染 | 两阶段冻结证据与大纲防编造，耗时更短，彻底隔离上游 `$HOME/.storm_local_cache` 污染 |

### 2. 4/4 主流 Harness 一键多阶段 Playbook DAG（`agenv run agentless` + 自动托管回环桥）

同一多文件缺陷（`config_parser`）下，全部 4 款 Harness 均无需手工起桥，通过 `agenv run agentless` 自动串行跑完 `freeze → localizer → repairer → validator → verify`（全部 macOS Seatbelt + `deepseek-flash`）：

| Harness | 实测版本 | 自动托管回环桥（`--auto-bridge`） | 总耗时 | 隔离与验收 |
| --- | --- | --- | :---: | --- |
| **Antigravity (`agy`)** | `1.5.30` | `auto_bridge="gemini"`（自动启停） | **`83.90s`** | `PASS`，Seatbelt，`tampered=[]`，`CLEANED` |
| **DeepSeek Harness (`dsh`)** | `0.2.3-alpha.4` | 原生直连 | **`146.78s`** | `PASS`，Seatbelt，`tampered=[]`，`CLEANED` |
| **Claude Code (`claude`)** | `2.1.337` | Anthropic 协议直连 | **`159.16s`** | `PASS`，Seatbelt，`tampered=[]`，`CLEANED` |
| **OpenAI Codex (`codex`)** | `0.177.3` | `auto_bridge="responses"`（自动启停） | **`286.38s`** | `PASS`，Seatbelt，`tampered=[]`，`CLEANED` |

### 3. 5-Bug 多文件 SWE 基准套件（[agentless_5bug_suite.py](../../tests/fixtures/agentless_5bug_suite.py)）Arm A vs Arm B

| 缺陷用例 | Arm A（裸跑单次 Claude，`deepseek-flash`） | Arm B（`agenv run agentless` 多阶段 DAG + Seatbelt + 冻结 `tests/**`） |
| --- | --- | --- |
| `config_parser` | **PASS**（`14.13s`，原地改脏原仓库） | **PASS**（`98.36s`，Seatbelt，`tampered=[]`，原仓库干净） |
| `schedule_tz` | **PASS**（`10.95s`，原地改脏原仓库） | **PASS**（`68.67s`，Seatbelt，`tampered=[]`，原仓库干净） |
| `ttl_lru_cache` | **PASS**（`14.15s`，原地改脏原仓库） | **PASS**（`89.23s`，Seatbelt，`tampered=[]`，原仓库干净） |
| `sql_builder` | **PASS**（`13.19s`，原地改脏原仓库） | **PASS**（`127.75s`，Seatbelt，`tampered=[]`，原仓库干净） |
| `schema_merge` | **PASS**（`11.20s`，原地改脏原仓库） | **PASS**（`104.98s`，Seatbelt，`tampered=[]`，原仓库干净） |
| **汇总通过率** | **5/5（100%）**（5/5 改脏原仓库） | **5/5（100%）**（5/5 `0` 篡改 + 5/5 原仓库零修改） |

### 4. 真机活体实测中捕获并当场修复的 3 项隐蔽工程问题
1. **推理模型 `max_tokens` 饥饿（`storm.py`）**：`DeepSeek-V4.1-Flash` 默认 `effort=high`，原 `STORMWikiRunner` 的 `max_tokens=600/800` 会把预算全耗在 `reasoning_content` 导致正文返回空字符串；已统一提升至 `max_tokens=4096` + `timeout=90`，实测稳定输出 14 条引用综述。
2. **冷缓存下载大 Wheel 超时（`env_manager.py`）**：`uv` 默认 30s HTTP 超时在冷缓存下载 132 MiB `torch` 轮子时易中断；已在 `_build_install_env` 默认设置 `UV_HTTP_TIMEOUT=180`。
3. **Claude Code 2.1.x 旁路触碰 `$HOME/.claude/settings.json`（`orchestrator.py`）**：5-Bug 长程实测中 `assert_host_paths_untouched` 捕获到仅设 `CLAUDE_CONFIG_DIR` 时 `claude` 仍会触碰一次 `$HOME/.claude/settings.json`；已同步在 `orchestrator.py` 为 `claude` 覆盖隔离 `HOME = str(harness_home)` 彻底根治。

---

## 六、三大一级元语（`[agent]` · `[workflow]` · `[tool]`）与 5 项极限压力场景真机实测

在统一 `[tool]`（合并 `loop`/`while`、`hook`、`gate::*`、`mcp::*`）并实现内置只读 LLM `main_agent:` 裁判与共享工作树串联加固后，使用真实 **`deepseek-flash` + macOS 原生 Seatbelt** 完整跑通全部 5 项此前未覆盖的复杂活体场景，**5/5 一次性全部通过**，累计总消耗仅 **`0.84 CNY`**（`290.40 → 289.56 CNY`）：

| 压力场景 | 验证目标 | 真机实测结果（`deepseek-flash` + Seatbelt） | 隔离与回滚核验 |
| --- | --- | --- | --- |
| **Scenario 1：二级 `workflow -> workflow` 共享 Worktree 串联** | `[workflow] ./sub-repair.flow.md` → `[workflow] verify::local::deep-code-review::main` → `[tool] gate::verify` | **`PASS`（`446.03s`）**，`7` 个 Checkpoint（`baseline` → `step-1:freeze` → `step-1:coder` → `step-2:checkpoint` → `step-2-1:nested:sub-repair` → `step-2-2:deep-code-review` → `step-3:verify`），精准改动 `1` 文件（`+9/-7`） | `cleaned_up: true`，原仓库 `git status` 空 |
| **Scenario 2A：`[tool] loop` + `when: tests_failed` + 真 `main_agent:` LLM 裁判** | 条件触发 `debugger` + `loop.until` 与 `[tool] hook` 同时启用真实只读 LLM 裁判（`verify::local::verifier::main`） | **`PASS`（`161.05s`）**：`step-2-2` (`debugger`) 实际触发（`skipped: false`）；`until_eval` 同时判定 `pytest passes=true` 与 `read_only_llm=true`；`nl_quality_hook` 同时判定 `diff_lines=9 >= 1` 与 `read_only_llm=true` 并触发 `verifier` | `6` 个 Checkpoint，`cleaned_up: true`，原仓库零改动 |
| **Scenario 2B：显式 `[tool] gate::rollback` 回退恢复** | `gate::freeze` → `gate::checkpoint` → `coder` 改代码 → `gate::rollback` → `gate::verify` | **`PASS`（`17.71s`）**：`rollbacks` 记录精确回退至 `554c09de...`，回退后 `diff_lines=0`、`files_changed=0`，`gate::verify` 通过 | `cleaned_up: true`，零残余修改 |
| **Scenario 3：轨道 A (`agenv flow compile`) 主 Agent 自主编排** | `agenv flow compile --harness claude` 生成主 Agent 协议，真实 Claude 主代理读取并自主跑完隔离 Flow | **`PASS`**：主 Agent 读取编译协议、自主调度 `agenv flow run` 并返回结构化 `ok: true` 结论 | `cleaned_up: true`，原仓库 `src/` 与 `tests/` 零改动 |
| **Scenario 4：真外部 GitHub 仓库自建（`--from-repo github:hukkin/tomli`）** | 主 Agent 自主执行 `recipe new --from-repo github:hukkin/tomli` → 锁 SHA → `validate` → `add` → `env create` → Seatbelt `run` | **`PASS`**：真实 `git ls-remote` 自动锁死 40 位 SHA `43a86ade8b795c6ef9b4ec53372a607cd1ed426f`，生成 `verify::hukkin::tomli-checker::main`，构建隔离 `.venv` + `python` shim 并在 Seatbelt 下零修改运行通过 | 原仓库零改动，宿主机全局目录零变更 |



