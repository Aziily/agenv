# `agenv` 主对话二级子代理派发（`<pkg>::<role>`）与同题 A/B 性能对照报告

> 测试日期：2026-12-09 / 2026-12-10  
> 测试模型：DeepSeek 官方 Anthropic 兼容端点（`deepseek-flash` / `deepseek-flash[1m]`）  
> Harness：独立隔离的 `Claude Code 2.1.337`（`/home/antigravity/bin/claude-local`，独立 `CLAUDE_CONFIG_DIR`）  
> 测试代码：[tests/e2e/test_main_agent_dispatch_and_ab.py](tests/e2e/test_main_agent_dispatch_and_ab.py)

---

## 一、本次架构闭环升级摘要

为支持主对话通过 `agenv` 动态分发多角色 Agent 系统的子代理构成完整闭环，完成了以下核心升级：

1. **二级角色寻址 `<pkg>::<role>` 与角色发现**：
   - 新增 `parse_agent_ref`（`src/agenv/schema.py`）和 `agenv roles <pkg> --json`（`src/agenv/cli.py`）。
   - `agenv prepare <pkg>::<role> --target . [--run-id <existing_run_id>] --json` 支持在同一 `run_id` 隔离工作区内按阶段切换角色，生成角色专属 `BOOT-<role>.md`，并将角色的 `skill_sources` 物化到 `$AGENV_HOME/runs/<run_id>/skills/<role>/<slug>/SKILL.md`。
   - `recipes/nanolize/agenv.toml` 新增三段式角色：`nanolize::discover`（Stage 01）、`nanolize::run`（Stage 02–05）、`nanolize::verify`（Stage 06，只读），保留 `nanolize::orchestrator`。
   - `recipes/researchboost/agenv.toml` 使用两段式角色：`researchboost::formulator`（Phase 1）与 `researchboost::optimizer`（Phase 2，挂载 6 张上游 `SKILL.md` 卡 + `bwrap` 只读裁判）。
2. **统一 CLI 集成钩子（主对话全程只需调用标准 `agenv` CLI）**：
   - `agenv prepare nanolize::<role>` 自动预置隔离 `test-env`、`0600` `runner-env.json`、`claude-runners.json` 及 `runner.json` / `controller-policy.json` / `check-validation.json`。
   - `agenv freeze <run_id>` 对 `researchboost` 自动执行 `freeze_rba_phase1`（生成 `judge.sha256`、隐藏 `formulation/` 与 `prep/`、只读锁定 `bench/`/`numerics/`/`task/`/`targets/`）。
   - `agenv verify <run_id>` 自动分发至 `verify_rba_accept_gate`（瞬态 `task/final-evaluation` + `bwrap` `bench.py check --final` A-B-A + 前后哈希复核）或 `verify_nanolize_job`。
   - `agenv finish <run_id> --cleanup` 对 `nanolize` 自动销毁 `runner-env.json` 并执行隔离环境的 `nanolize stop --all`。

---

## 二、同题 A/B 对照实测结果

### 实验 1：`NVlabs/nanolize` 官方自带 `examples/capability_project`
- **基准目标**：直接复制上游 `NVlabs/nanolize` 仓库自带的 `examples/capability_project`（`core.py`、`shared.py`、`report.py` + 3 个官方契约测试 `check_core.py`/`check_shared.py`/`check_report.py`，基线 `1,016` tokens）。
- **Arm A（原生上游直跑）**：直接调用上游 `nanolize` CLI 跑完无交互 4 角色防火墙流程。
- **Arm B（`agenv` 普通主对话双子代理闭环）**：目标仓库仅执行 `agenv init --bootloader`（无静态 `nanolize` agent 文件），启动**普通主对话**（不传 `--agent`），由主对话自主执行 `agenv roles` → `agenv prepare nanolize::discover` → 派发 `agenv-runner` #1 → `agenv prepare nanolize::run --run-id` → 派发 `agenv-runner` #2 → `agenv verify` → `agenv finish --cleanup`。

| 指标 | Arm A（原生上游直跑） | Arm B（主对话派发 2×`agenv-runner`） | 对比结论 |
| --- | --- | --- | --- |
| **任务验收 (`ok`)** | **PASS (`true`)** | **PASS (`true`)** | 完全一致 |
| **通过的 Retained Checks** | **3 / 3** | **3 / 3** | 完全一致 |
| **原始 Tokens → 交付 Tokens** | `1,016 → 429` | `1,016 → 324` | Arm B 压缩率更高 |
| **Token 精简率** | **-57.78%** | **-68.11%** | 能力保真且表现相当/略优 |
| **上游 4 角色防火墙 + `bwrap`** | `claude_author`, `claude_controller`, `claude_role` | `claude_author`, `claude_controller`, `claude_role` | 100% 完整保留 |
| **主对话原生子代理派发 (`subagent_stats`)** | `0`（脚本直跑） | **`spawned: 2, completed: 2, by_type: {"agenv-runner": 2}`** | 实证主对话两次真实派发子代理 |
| **端到端墙钟耗时** | `83.48s` | `421.01s` | Arm B 多出主对话编排 + `runner-trial` 预检开销 |
| **原仓库 / 进程 / 密钥 / 全局配置** | 干净 / 0 残留 / 0 泄露 | 干净 / 0 残留 / 0 泄露 | 零污染红线通过 |

---

### 实验 2：`DAGroup-PKU/ResearchBoost-Agent` CPU 3 层 MLP（真实上游 `numerics/` + 4-Gate A-B-A）
- **基准目标**：确定性 3 层 MLP CPU 训练任务 + 原样复制的上游 `numerics/` 裁判库 + 完整 4-Gate `bench.py check --final`（A-B-A 计时 + 确定性逐位 + 1-seed `3σ` 统计校验）。
- **Arm A（直接启动单阶段优化器）**：直接拉起 `agenv-researchboost-optimizer` 跑优化并通过 `verify_rba_accept_gate`。
- **Arm B（`agenv` 普通主对话双子代理闭环）**：目标仓库仅执行 `agenv init --bootloader`（无静态 `researchboost` agent 文件），启动**普通主对话**（不传 `--agent`），由主对话自主执行 `agenv roles` → `agenv prepare researchboost::formulator` → 派发 `agenv-runner` #1（基线自检认证） → `agenv freeze`（锁定 `judge.sha256` 26 文件） → `agenv prepare researchboost::optimizer --run-id`（物化 6 张上游 `SKILL.md` 卡） → 派发 `agenv-runner` #2（`bwrap` 只读裁判下优化） → `agenv verify` → `agenv finish --cleanup`。

| 指标 | Arm A（直接优化器） | Arm B（主对话派发 2×`agenv-runner`） | 对比结论 |
| --- | --- | --- | --- |
| **4-Gate 终检 (`bench.py check --final`)** | **PASS (`final=true`)** | **PASS (`final=true`)** | 完全一致 |
| **实测 A-B-A 加速比 (`speedup`)** | **22.25×** | **21.94×** | 偏差仅 1.4%，性能几乎完全一致 |
| **数值等价等级 (`measured_tier`)** | **N1 (`3σ` 内等价)** | **N1 (`3σ` 内等价)** | 完全一致 |
| **物化上游 Skill Cards 数量** | 内联 6 张 | **6 / 6 物化至 `skills/optimizer/*/SKILL.md`** | 真实加载并生效 |
| **主对话原生子代理派发 (`subagent_stats`)** | `0`（直接 `--agent`） | **`spawned: 2, completed: 2, by_type: {"agenv-runner": 2}`** | 实证主对话完成两阶段子代理接力 |
| **沙盒审计与防篡改** | 全程 `bwrap`，0 篡改 | `formulator` & `optimizer` 全程 `bwrap`，26 文件 0 篡改 | 防火墙完整生效 |
| **端到端墙钟耗时（Arm B 含双子代理与终检）** | ~330s | `365.47s` | 额外编排开销仅 ~10% |
| **原仓库 / 密钥 / 全局配置** | 干净 / 0 泄露 / 0 污染 | 干净 / 0 泄露 / 0 污染 | 零污染红线通过 |

---

## 三、仍存在的客观边界（透明说明）

1. **`agy`（Antigravity CLI）真机对话尚未实跑**：本容器未配置 Google OAuth / `GEMINI_API_KEY`，`agy` 侧完成了 `.agents/agents/agenv-runner/agent.md`、`.agents/skills/agenv/SKILL.md` 与 `.agents/mcp_config.json` 规范对齐与单测验证。
2. **`Codex` / `dsh` Adapter 尚未编写**：按 `SPEC.md` 1.3 节保留扩展位。
3. **耗时开销观察**：在 `nanolize` Arm B 中，主对话两段式派发（含 `nanolize::discover` 校验与 `nanolize::run` 中的 `runner-trial`）耗时 `421s` vs Arm A 的 `83s`（主要因为 Arm B 多执行了 `runner-trial` 预检和多次 LLM 轮询 `job-status`）；后续可通过给 `nanolize::run` 提供内置阻塞等待参数（`nanolize wait <job_id>` 或封装单条等待命令）大幅削减主/子代理轮询轮次与成本。
