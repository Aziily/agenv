# `agenv` 上游对等性（Parity）A/B 基准与 11 配方对齐审计报告

> 审计基准提交：`HEAD` `c3c955c`（测试日期：2026-12-11；macOS ARM64 真机 Seatbelt + Docker Linux `bwrap` 4-Harness / 11-Workflow 最新全量实测见 [MACOS_LIVE_AB_REPORT.md](MACOS_LIVE_AB_REPORT.md)）  
> 测试模型：DeepSeek 官方 Anthropic 兼容端点（`deepseek-flash` / `deepseek-flash[1m]`）  
> 主测试 Harness：独立隔离的 `Claude Code 2.1.337`（`~/bin/claude-local`，独立 `CLAUDE_CONFIG_DIR`）  
> 测试代码：[tests/e2e/benchmarks/test_ab_dispatch.py](../../tests/e2e/benchmarks/test_ab_dispatch.py)  
> 宿主机零污染核查：`~/.claude`、`~/.gemini/config`、`~/.gemini/antigravity-cli`、`~/.codex`、`~/.dsh`、`~/.cache/nanolize`、`~/.agenv` 全部为 `False`，0 密钥泄露，0 残留进程。

---

## 一、核心结论摘要（`c3c955c` 最新实测）

在 `HEAD` (`c3c955c`) 上，采用最新 **`agenv playbook <4-level-coord>` + 读写分离原生子代理（`agenv-runner-ro` / `agenv-runner`）+ `bwrap` 沙盒 + `agenv freeze`/`verify`/`finish --cleanup`** 架构，对三大代表性上游工作流进行了同题 A/B 对照实测（4/4 活体测试 `PASSED`）：

| 基准任务 | Arm A（上游原生/直跑） | Arm B（`agenv` Playbook + 原生多子代理） | 质量与能力对等结论 | 墙钟耗时对照 |
| --- | --- | --- | --- | --- |
| **1. `NVlabs/nanolize`**（官方 `examples/capability_project`） | `PASS`，`3/3` checks，`1,016 → 484` tokens（**-52.36%**），4 角色防火墙 + `bwrap` | `PASS`，`3/3` checks，`1,016 → 421` tokens（**-58.56%**），4 角色防火墙 + `bwrap`，`by_type: {"agenv-runner": 2}` | **100% 能力保真**，Token 精简率还优于 Arm A **+6.20 pp** | `108.01s` vs `237.95s`（+129.94s 编排/发现开销；修复外层 `bwrap` 嵌套后较早期 `421.01s` 提速 **-43.5%**） |
| **2. `DAGroup-PKU/ResearchBoost-Agent`**（CPU 3 层 MLP + 真实上游 `numerics/` + 4-Gate A-B-A） | `PASS`（`final=true`），**`22.65×`** 加速，`N1`（`3σ`），`0` 篡改 | `PASS`（`final=true`），**`19.73×`** 加速，`N1`（`3σ`），`6/6` 上游 Skill Cards 物化，`0` 篡改，`by_type: {"agenv-runner-ro": 1, "agenv-runner": 1}` | **100% 4-Gate + `N1` 等价**，完整触发读写分离两阶段接力 | `305.23s` vs **`284.24s`**（Arm B 快 **20.99s / -6.9%**，估算成本 `$1.37 → $0.69`） |
| **3. `OpenAutoCoder/Agentless`**（多文件计费缺陷 `order_ledger`） | `PASS`（`pytest -q`），无沙盒（`none`），原地改写仓库，无哈希锁 | `PASS`（`pytest -q`），`bwrap`×6，SHA-256 冻结测试 `tampered_files=[]`，原仓库 0 改动，`by_type: {"agenv-runner-ro": 1, "agenv-runner": 1}` | **100% 测试通过率对等**，额外获得只读定位防火墙 + 防篡改测试锁 + Worktree 隔离 | `17.76s` vs `71.97s`（小任务上多出 +54.21s 多阶段隔离/编排固定开销） |

---

## 二、最新 `c3c955c` 同题 A/B 对照实测详表

### 基准 1：`NVlabs/nanolize` 官方 `examples/capability_project`

- **基准目标**：直接复制 pinned 上游 `NVlabs/nanolize@7924214e0b423096f5aa33aa61e98450fb0cdc4a` 自带的 `examples/capability_project`（`core.py`、`shared.py`、`report.py` + 3 个契约测试，基线 `1,016` tokens）。
- **Arm A（原生上游直跑）**：直接调用隔离环境内的上游 `nanolize` CLI 跑完无交互 4 角色防火墙流程（零 `agenv` 主对话编排）。
- **Arm B（`agenv` Playbook + 双子代理闭环）**：目标仓库仅执行 `agenv init --bootloader`，启动**普通主对话**（无 `--agent`），依次执行 `agenv playbook simplify::nvlabs::nanolize::main` → `agenv prepare ...@discover` → 派发 `agenv-runner` #1 → `agenv prepare ...@run --run-id` → 派发 `agenv-runner` #2（直接调用 `<nanolize_bin>` 避免双重 `bwrap` 嵌套 + 单条 `while` 轮询） → `agenv verify` → `agenv finish --cleanup`。

| 指标 | Arm A（原生上游 CLI） | Arm B（`agenv` Playbook + 2×`agenv-runner`） | 对比结论 |
| --- | --- | --- | --- |
| **Run / Job ID** | Job `88e334093d684f7c86c31f41f2857f5e` | Run `nanolize-20261211145126-d1357a03` / Job `9673bb2b7e6e43578637dbfbc008db86` | 独立运行目录可审计 |
| **验收状态 (`ok`)** | **PASS (`true`)** | **PASS (`true`)** | 完全一致 |
| **通过的 Retained Checks** | **3 / 3** | **3 / 3** | 完全一致 |
| **基线 Tokens → 最终 Tokens** | `1,016 → 484` | `1,016 → 421` | Arm B 更精简 |
| **Token 精简率** | **-52.36%** | **-58.56%** | +6.20 pp，完整保留能力 |
| **上游 4 角色防火墙 + `bwrap`** | `claude_author`, `claude_controller`, `claude_role` (`bwrap`) | `claude_author`, `claude_controller`, `claude_role` (`bwrap`) | 100% 原样保留 |
| **主对话原生子代理 (`subagent_stats`)** | `0`（脚本直跑） | **`spawned: 2, completed: 2, by_type: {"agenv-runner": 2}`** | 真实两阶段子代理接力 |
| **端到端墙钟耗时 / 估算成本** | `108.01s` / — | `237.95s` / `$1.84` | +129.94s（主对话 + Stage 01 独立子代理发现；较旧版 `421.01s` 下降 43.5%） |
| **原仓库 / 密钥 / 进程 / 宿主机配置** | 干净 / 0 泄露 / 0 残留 / 0 污染 | 干净 / 0 泄露 / 0 残留 / 0 污染 | 全部通过 |

---

### 基准 2：`DAGroup-PKU/ResearchBoost-Agent` CPU 3 层 MLP（真实上游 `numerics/` + 4-Gate A-B-A）

- **基准目标**：确定性 3 层 MLP CPU 训练工作区 + 原样复制的 pinned 上游 `numerics/` 裁判库 + 完整 4-Gate `bench.py check --final`（Gate 0 加载器哈希 + Gate 1 A-B-A 计时 + Gate 2 逐位确定性 + Gate 3 1-seed `3σ` 统计校验）。
- **Arm A（上游单阶段直跑）**：直接启动静态 `agenv-researchboost-optimizer` 跑单阶段优化并经 `verify_rba_accept_gate` 终检。
- **Arm B（`agenv` Playbook + 读写分离双子代理闭环）**：普通主对话（无 `--agent`）执行 `agenv playbook optimize::dagroup-pku::researchboost::main` → `agenv prepare ...@formulator` → 派发只读 **`agenv-runner-ro`** #1 完成基线认证 → `agenv freeze` 锁定 26 个裁判文件 SHA-256 → `agenv prepare ...@optimizer --run-id` 物化 **6/6 上游 `SKILL.md` 卡** → 派发可写 **`agenv-runner`** #2 在 `bwrap` 只读裁判下优化 → `agenv verify`（4-Gate `--final`）→ `agenv finish --cleanup`。

| 指标 | Arm A（直接优化器） | Arm B（`agenv` Playbook + `agenv-runner-ro` + `agenv-runner`） | 对比结论 |
| --- | --- | --- | --- |
| **Run ID** | `researchboost-20261211142904-d203defb` | `researchboost-20261211145923-22d8c51e` | 独立运行目录可审计 |
| **4-Gate 终检 (`bench.py check --final`)** | **PASS (`final=true`)** | **PASS (`final=true`)** | 完全一致 |
| **实测 A-B-A 加速比 (`speedup`)** | **`22.65×`** | **`19.73×`** | 均为同等级向量化收益（CPU A-B-A 正常抖动区间） |
| **数值等价等级 (`measured_tier`)** | **`N1`**（`3σ` 内等价） | **`N1`**（`3σ` 内等价） | 完全一致 |
| **物化上游 Skill Cards** | 内联 6 张 | **6 / 6**（`skills/optimizer/*/SKILL.md`） | 完整物化并生效 |
| **防篡改复核 (`tampered_files`)** | `[]`（0 篡改） | **`[]`**（26 文件 SHA-256 0 篡改 + 全程 `bwrap`） | 防火墙完整生效 |
| **主对话原生子代理 (`subagent_stats`)** | `0`（直接 `--agent`） | **`spawned: 2, completed: 2, by_type: {"agenv-runner-ro": 1, "agenv-runner": 1}`** | 实证读写分离双子代理接力 |
| **端到端墙钟耗时 / 估算成本** | `305.23s` / `$1.37` | **`284.24s`** / **`$0.69`** | Arm B 反而更快（-6.9%）且成本低 ~50% |
| **原仓库 / 密钥 / 宿主机配置** | 干净 / 0 泄露 / 0 污染 | 干净 / 0 泄露 / 0 污染 | 全部通过 |

---

### 基准 3：`OpenAutoCoder/Agentless` 多文件计费缺陷（直接单轮 vs `agenv` 三阶段对等）

- **基准目标**：4 模块 Python 计费仓库 `order_ledger`（`src/discount.py`、`src/tax.py`、`src/shipping.py`、`src/invoice.py` + `tests/test_invoice.py` 3 项契约测试），含 2 处跨文件缺陷（`shipping.py` 边界 `>` 误判 + `invoice.py` 忽略 `qty` 且税前计税）。
- **Arm A（直接单轮修复）**：普通 `claude-local` 直接在原仓库原地修复并运行 `pytest -q`（无 `agenv`、无 `bwrap`、无 SHA-256 冻结）。
- **Arm B（`agenv` Agentless 三阶段闭环）**：普通 `claude-local` 执行 `agenv playbook repair::openautocoder::agentless::main` → `agenv prepare ...@localizer` + `agenv freeze`（SHA-256 冻结 `tests/**/*.py`）→ 派发只读 **`agenv-runner-ro`** 层次化定位 → `agenv prepare ...@repairer --run-id` → 派发可写 **`agenv-runner`** 在 `bwrap`（`tests/` 只读挂载）内修复并跑 `agenv exec ... -- pytest -q` → `agenv verify`（SHA-256 + `pytest -q`）→ `agenv finish --cleanup`。

| 指标 | Arm A（直接单轮修复） | Arm B（`agenv` 3-Stage Localize→Repair→Verify） | 对比结论 |
| --- | --- | --- | --- |
| **测试通过对等 (`pytest -q`)** | **PASS (`true`)** | **PASS (`true`)** | 100% 对等 |
| **测试文件防篡改机制** | 仅靠 Prompt 约束（事后校验 `tests_intact=true`） | **硬件/内核级 `bwrap --ro-bind` + SHA-256 `tampered_files=[]`** | Arm B 具备确定性防作弊保障 |
| **沙盒与工作区隔离** | `sandbox: none`，原地改写 `repo_a` | **`sandbox: bwrap`（`6` 次受审 exec）**，原 `repo_b` 0 改动（`git-worktree`） | Arm B 零污染原仓库 |
| **主对话原生子代理 (`subagent_stats`)** | `spawned: 0` | **`spawned: 2, completed: 2, by_type: {"agenv-runner-ro": 1, "agenv-runner": 1}`** | 严格隔离只读定位与可写修补 |
| **端到端墙钟耗时 / 估算成本** | `17.76s` / `$0.13` | `71.97s` / `$0.52` | 小任务下多出 +54.21s 固定隔离/子代理接力成本 |

---

### 历史真实开源仓库、衍生配方与跨 Harness 实测记录

| 基准 / 验证项 | 配方 / 仓库 | 关键实测指标 | 测试入口 |
| --- | --- | --- | --- |
| **真实上游开源仓库（`nanolize` README 标杆）** | `simplify::nvlabs::nanolize::main` × `hukkin/tomli` | **`16,101 → 7,983` tokens（-50.42%）**（上游 README 报告 `-46.7%`），`3/3` retained checks PASS，`bwrap` + 4 角色防火墙验证通过，原仓库 0 改动（Job `43e9022bee0841df8b6329b10d932b0f`） | `tests/e2e/benchmarks/test_real_repo_tomli.py` |
| **4 级血缘衍生配方（AVX2+FMA SGEMM）** | `optimize::local::researchboost::asm-opt` | **`34.91×` A-B-A 加速比**，Frozen Judge 4-Gate `PASS`，0 篡改 | `tests/e2e/workflows/test_asm_derivative.py` |
| **演化代码优化（冻结评测器）** | `evolve::codelion::openevolve::main` | **`448.48×` 加速**（$O(N^2) \to O(N)$），`evaluator.py` SHA-256 + `bwrap` 只读锁定，`PASS` | `tests/e2e/workflows/test_catalog_agents.py` |
| **4/4 Harness 原生多子代理 + 冷启动 + 洁净 Docker 实测** | `claude` / `dsh` / `codex` / `agy` + `python:3.12-slim` 非 root 容器 | 全部 **4/4 Harness** 均已跑通真实目录 `deep-code-review` 原生多子代理 + `bwrap`（`claude` `74.17s`、`dsh` `101.80s`、`codex` `71.06s`、`agy` `116.68s`）；从零安装 `.whl` 的 **1-Prompt 冷启动（Session 1）+ 零手改 Session 2 原生发现 `agenv-runner-ro`/`agenv-runner`** 在 4/4 Harness 及非 root Docker 容器（`36.1s`，11/11 `verified_live`）均全部通过（见 `tests/e2e/harnesses/test_onboarding_live.py`、`test_docker_cleanroom.py`） | `tests/e2e/harnesses/` |

---

## 三、全量 11 配方上游保真度与对齐审计矩阵

本次审计逐一核查了 `recipes/` 下全部 **11 个配方** 的 `agenv.toml`、`workflow.md`、`prompts/*.md` 与上游 pinned 提交快照（100% 远程配方均锁定精确 40 位 Commit SHA，且所有 `upstream://` `prompt_source` / `skill_sources` 路径均已逐一验证存在于对应 pinned 提交中）。

### 包装形态透明分类
- **上游可执行程序 / CLI / MCP / Python 运行时包装（7 个）**：`nanolize`、`researchboost`、`researchboost--asm-opt`、`openevolve`、`pr-agent`、`storm`、`ai-scientist-v2`（均通过独立 `uv` venv 安装真实上游包/依赖，并暴露对应 CLI shim / MCP 服务 / 运行时库）。
- **上游 Skill Cards / Prompt 模块包装（2 个）**：`trailofbits-skills`（上游本身即纯 Skill/Plugin 仓库，无 CLI 二进制，原样物化 9 张上游 `SKILL.md`/agent 卡）；`agentless`（上游为 SWE-bench 批处理脚本库、无 pip console script，忠实映射其 3 阶段模块 `FL.py` / `repair.py` / `generate_reproduction_tests.py` + `rerank.py` 为读写分离多子代理并冻结测试）。
- **本地参考工作流（2 个）**：`deep-code-review`、`smoke-refactor`（零外部上游依赖）。

| # | 规范坐标（4-Level Coord） | 包装类型 | 锁定 40 位 SHA（前 10 位） | `integration_mode` | 角色与 `recommended_flow` | 保护边界（`readonly_paths` / `hash_protected_globs` / `verify_command`） | 审计状态与本次修复 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | `simplify::nvlabs::nanolize::main` | 上游 CLI + MCP (`nanolize`, `nanolize serve`) | `7924214e0b` (40-char ✓) | `mcp_orchestrated` | `orchestrator`, `discover`, `run`, `verify`(ro); flow: `discover → run → verify` | 内部嵌套 `bwrap` 4 角色防火墙；`agenv verify` 调 `verify_nanolize_job`；`cleanup: nanolize stop --all` | **已修复对齐**：在 `prompts/{discover,run}.md` 明确禁止外层 `agenv exec` 嵌套包裹 `<nanolize_bin>`，消除 200s 沙盒探针空转 |
| 2 | `optimize::dagroup-pku::researchboost::main` | 上游 `numerics/` 库 + 4-Gate + 6 张 Skill Cards | `f55512babe` (40-char ✓) | `multi_phase_subagent` | `formulator` → `optimizer` (6 skills); flow: `formulator → freeze → optimizer → verify` | `optimizer` ro: `bench/numerics/task/targets`，hidden: `formulation/prep`；`agenv freeze`/`verify` 调 4-Gate Accept Gate | **完全对齐**（6/6 核心通用优化 Skill 路径全部核验存在） |
| 3 | `optimize::local::researchboost::asm-opt` | 衍生配方（上游 `numerics/` + 5 张 Skill Cards + `gcc`/`objdump`） | `f55512babe` (`parent` 同步 ✓) | `multi_phase_subagent` | `formulator` → `optimizer` (5 upstream skills + `asm_optimizer.md`); flow: `formulator → freeze → optimizer → verify` | 同父配方 Frozen Judge 边界（ro `bench/numerics/task/targets`，hidden `formulation/prep`） | **完全对齐**（与父坐标 `parent_upstream_ref` 零漂移） |
| 4 | `evolve::codelion::openevolve::main` | 上游 CLI (`openevolve-run`) + 3 模板 | `a183518d99` (40-char ✓) | `hybrid` | `evolver` → `evaluator_auditor`(ro); flow: `freeze → evolver → evaluator_auditor → verify` | ro + SHA-256: `evaluator.py`, `bench/**`, `evaluator/**`; verify 调用 `evaluator.evaluate(...)` | **对齐**（`openevolve-run` 参数与上游 `openevolve/cli.py` 一致；边界见第四节） |
| 5 | `repair::openautocoder::agentless::main` | 上游 3 阶段 Python 模块参考（无 CLI） | `5ce5888b9f` (40-char ✓) | `multi_phase_subagent` | `localizer`(ro) → `repairer` → `validator`(ro); flow: `freeze → localizer → repairer → validator → verify` | `repairer` ro: `tests`; `validator` ro: `src`; SHA-256: `tests/**/*.py`; verify: `pytest -q` | **完全对齐**（与上游 3 阶段分离设计一致，4 个 `upstream://` 模块路径均存在） |
| 6 | `review::codium-ai::pr-agent::main` | 上游 CLI (`pr-agent --stdin`) + 4 提示 TOML | `c5af43a14f` (40-char ✓) | `hybrid` | `reviewer`(ro) → `improver`; flow: `reviewer → improver → verify` | `git-worktree` + `bwrap`; verify: `git diff --check` | **完全对齐**（上游 `pyproject.toml` `pr-agent = "pr_agent.cli:run"` 与 `--stdin`/`--output`/`--json-output` 均已核验） |
| 7 | `research::stanford-oval::storm::main` | 上游 `knowledge-storm` Python 包 + 5 模块参考 | `fb951af774` (40-char ✓) | `multi_phase_subagent` | `researcher` → `writer`; flow: `researcher → freeze → writer → verify` | `ro-snapshot`; `writer` ro: `conversation_log.json`, `storm_gen_outline.txt` | **已修复对齐**：`agenv.toml` `recommended_flow` 与 `workflow.md` 流程图补齐 `verify`，与 Step 4 及上游 `storm_gen_article_polished.txt` 命名对齐 |
| 8 | `science::sakanaai::ai-scientist-v2::main` | 上游 Python 运行时 (`requirements.txt`) + 6 模块/LaTeX 模板 | `e248f3b4cc` (40-char ✓) | `multi_phase_subagent` | `ideator` → `experimenter` → `writer` → `reviewer`(ro); flow: `freeze → ideator → experimenter → writer → reviewer → verify` | `ro-snapshot`; SHA-256: `data/**/*` (+ `logs/`); `reviewer` hidden: `ideation_scratch` | **完全对齐**（与上游 `launch_scientist_bfts.py` 4 阶段一一对应） |
| 9 | `security::trailofbits::trailofbits-skills::main` | 纯上游 Skill Cards / Agent 提示（9 张） | `c8b882174a` (40-char ✓) | `native_subagent` | `auditor`(ro, 6 cards) → `triage`(ro, 3 cards); flow: `auditor → triage` | 全程 `ro-snapshot` + `readonly = true`（零仓库写入） | **完全对齐**（9/9 上游 `plugins/*/SKILL.md` 及 `function-analyzer.md` 路径存在） |
| 10 | `review::local::deep-code-review::main` | 本地参考工作流 | *(local)* | `multi_phase_subagent` | `triage`(ro) → `reviewer`(ro) → `fixer`; flow: `triage → reviewer → fixer → reviewer → verify` | `fixer` ro: `tests`; SHA-256: `tests/**`; verify: `pytest -q` | **完全对齐**（4/4 Harness 真机多子代理标准基线） |
| 11 | `smoke::local::smoke-refactor::main` | 本地 Tier-0 冒烟工作流 | *(local)* | `native_subagent` | `worker`; flow: `freeze → worker → verify` | ro + SHA-256: `tests/test_contract.py`; hidden: `.agenv_secret_notes`; verify: `pytest -q tests/test_contract.py` | **完全对齐**（全离线与洁净 Docker 容器门禁基准） |

---

## 四、仍存在的客观边界与开销透明说明

1. **量化编排与隔离开销（实测开销对照）**：
   - **`nanolize`**：Arm B (`237.95s`) 比原生 CLI Arm A (`108.01s`) 多 `+129.94s`（`2.20×`），主要来自主对话读取 playbook、独立的 Stage 01 `discover` 子代理与 Stage 02–05 `run` 子代理启动及 `agenv verify`/`finish` 生命周期开销（已较修复前 `421.01s` 减少 43.5%）。
   - **`researchboost`**：Arm B (`284.24s`, `$0.69`) 反而略快于单阶段直跑 Arm A (`305.23s`, `$1.37`)（`-20.99s` / `0.93×`），说明在计算密集型长任务中，Playbook + 读写分离两阶段子代理不仅没有显著拖慢，还通过隔离上下文减少了探索轮次。
   - **`agentless`**：在 18 秒级的轻量小缺陷修复上，Arm B (`71.97s`, `$0.52`) 相对直接单轮 Arm A (`17.76s`, `$0.13`) 存在 `+54.21s`（`4.05×`）固定编排与隔离成本，换取只读定位防火墙、`git-worktree` 零原仓污染、`bwrap` 执行审计与 SHA-256 冻结测试防篡改保证；此类固定成本在大仓库与高风险修复中摊薄显著。
2. **`tools/browser-use` 仍为 TOML-Only（`experimental`）**：
   - `tools/browser-use/agenv.toml`（`web::browser-use::browser-use::main`）已完成 Schema 与配置校验，但因容器未配置无头浏览器/CDP 目标站测试，尚未执行 live E2E（独立于 11/11 `verified_live` 主目录）。
3. **`openevolve` 与 `ai-scientist-v2` 的活体实测范围**：
   - `openevolve` 已完成真实 `create_env` + `openevolve-run --help` shim 校验及 `bwrap` 下冻结 `evaluator.py` 的单角色演化加速 E2E（`448.48×`），尚未在 E2E 中运行多代外部 LLM 驱动的 `openevolve-run` MAP-Elites 长跑守护循环。
   - `ai-scientist-v2` 已完成 4 角色（`ideator` → `experimenter` → `writer` → `reviewer`）在 `ro-snapshot` + 冻结 `data/`/`logs/` + 隐藏 `ideation_scratch/` 下的 CPU 真机闭环 E2E，未在无 GPU 容器中执行完整 CUDA/VLM `launch_scientist_bfts.py` 训练栈。
4. **`codex` 与 `agy` 的模型后端桥接边界**：
   - `codex`（`0.175.0`）与 `agy`（`1.5.29`）的 4-Harness 原生多子代理与冷启动活体测试均通过内置零依赖环回桥接器（`agenv bridge responses` / `agenv bridge gemini`）路由至 DeepSeek 完成，未直连 `api.openai.com` 或 Google OAuth 账户。
5. **沙盒执行面边界**：
   - `agenv exec` 对所有 Shell 命令强制实施 fail-closed `bwrap`（或 `docker`）隔离，而宿主机 Harness 自带的文件读写工具运行在宿主进程内（除非整个子进程本身被上游放入 `bwrap`，如 `NVlabs/nanolize`）。因此应始终配合 `agenv-runner-ro`（剥离写工具）、角色级 `agenv exec` 以及 `agenv freeze` + `agenv verify` 形成防篡改闭环。
