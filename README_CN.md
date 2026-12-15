# agenv（中文总览）

**面向 AI 编程 Agent 的 Conda 式隔离环境与原生子代理运行时——让 Claude Code、Codex CLI、Antigravity、DeepSeek Harness 在独立 Worktree 与隔离环境中运行并自由组合专业开源 Agent，零上下文爆炸、零原仓库改脏、零宿主机配置污染。**

[English](README.md) | [简体中文](README_CN.md)

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](pyproject.toml)
[![Platforms: Linux | macOS](https://img.shields.io/badge/platforms-Linux%20%7C%20macOS-brightgreen.svg)](SECURITY.md)
[![Interactive Docs](https://img.shields.io/badge/docs-Interactive%20Site-6366f1.svg)](https://aziily.github.io/agenv/)

<p align="center">
  <img src="docs/assets/agenv-hero-flow.svg" alt="agenv 动态架构图：隔离环境、原生子代理、临时 Worktree、宿主机 SHA-256 门禁与安全合入" width="100%" />
</p>

> **交互式文档站与 54 秒演示视频：** [https://aziily.github.io/agenv/](https://aziily.github.io/agenv/)（本地预览：`python3 -m http.server 8000 --directory site`）。

---

## 1. 为什么要做 `agenv`？我们做了什么？

当你直接让主编程 Agent 在原仓库里跑专业开源 Agent（如 `NVlabs/nanolize`、`OpenAutoCoder/Agentless`、`ResearchBoost-Agent`、`OpenEvolve`、`Trail of Bits skills`）时，通常会立刻遇到 3 个工程痛点：

1. **主会话上下文雪崩**：全仓源码与几十轮测试日志堆进同一个主窗口，上下文随仓库规模线性膨胀（`pypa/packaging` 上飙至 `121.9k` tokens），模型失焦甚至改崩测试。
2. **原仓库与全局环境被污染**：试错过程原地改脏几十个文件（6 仓实测改脏 `61` 文件）；全局插件永久改写 `~/.claude` / `~/.codex`，把 `51` 个 MCP 工具塞进后续每一次对话。
3. **优秀开源 Agent 彼此割裂**：大多是独立脚本或单端插件，缺少跨 4 端原生子代理编译、宿主机防篡改验签以及多 Agent 流水线组合能力。

### 我们的设计（极轻核心，零守护进程，仅依赖 `pydantic` + `typer`）

- **类 Conda 隔离环境分发**：每个上游仓库锁死 40 位 Git SHA，把 `.venv`、CLI shims 和私有 `[[mcp]]` 装进 `$AGENV_HOME/envs/`，宿主机 `~/.claude` / `~/.codex` / `~/.dsh` / `~/.gemini` 全程零写入。
- **充分利用 4 端原生子代理与原生沙盒**：一份声明式 `agenv.toml`（含角色只读边界与 recipe 级 `max_turns` 预算）同时编译给 **Claude Code / Antigravity / Codex CLI / DeepSeek Harness**，主会话峰值稳守 **O(1)（`13.6k–16.6k`）**。
- **临时 Worktree + 物理隐藏 + 宿主机 SHA-256 硬门禁**：每次任务跑在独立 `git-worktree` / `ro-snapshot`，物理剥离并封存 `hidden_paths`（阻断 `git show` 泄密），`agenv verify` 检测任何 1 字节测试/裁判篡改与 `.pyc` 投毒，只有 `PASS` 补丁才能经 `agenv apply` 合入。
- **3 元语 `FLOW.md` 自由组合（双向离线 Draw.io 画布）**：用 `[agent]`、`[workflow]` 与 `[tool]`（`loop`、`hook`、`gate::freeze|verify|checkpoint|rollback`）在一条共享 Worktree 上串联异构工作流，并支持字节级无损双向编译为离线满屏 HTML 画布。

> **与官方单工具插件的关系：** 如果你只需在单一 Harness 上跑某一个工具（如 `NVlabs/nanolize` 官方插件），官方插件本身就很好用；当你需要**零全局污染、跨 4 端复用、宿主机 SHA-256 防篡改、团队环境锁文件（`agenv.project.toml` + `agenv.lock.json`）或多 Agent 组合编排**时，`agenv` 正好补齐这层隔离与分发底座。

---

## 2. 快速上手（3 步跑通，或直接贴 1 句话）

```bash
# 1. 安装 agenv 与体检（零全局 dotfile 写入）
uv tool install agenv                         # 或: uv tool install git+https://github.com/Aziily/agenv.git
agenv doctor --json

# 2. 初始化项目级 4 端 Bootloader 并运行多阶段隔离工作流
agenv quickstart --target . --harness claude,agy,codex,dsh --json
agenv run deep-code-review --target . --task "审计鉴权模块"

# 3. 预览并安全合入已通过 SHA-256 终检的补丁（可建新分支）
agenv apply <run_id> --check
agenv apply <run_id> --branch feat/verified-change
```

**或者直接把这一句贴给 Claude Code / Codex / Antigravity / DeepSeek Harness：**
```text
请在当前项目以零全局污染方式配置并运行 agenv（不要修改 ~/.claude、~/.codex、~/.dsh、~/.gemini）：先执行 `agenv quickstart --target . --harness auto --json`，查看 `agenv playbook agentless`，用 `agenv prepare agentless::localizer --target . --freeze --json` 一步准备并冻结测试，按剧本派发隔离的 `agenv-runner-ro` -> `agenv-runner`，最后执行 `agenv verify <run_id> --json` 与 `agenv finish <run_id> --cleanup --json`。
```

<details>
<summary>更多进阶用法：类 Conda 安装包、模型路由配置、可组合 <code>FLOW.md</code>、HTML 画布与自建新 Agent</summary>

```bash
# 类 conda 一键安装隔离 Agent 或 Env 工具包
agenv install nanolize --dry-run
agenv install serena --dry-run

# 配置无明文密钥的模型路由 Profile（只存环境变量名）
agenv profile add live-flash --provider openai-compatible \
  --base-url https://api.deepseek.com --api-key-env DEEPSEEK_API_KEY \
  --fast deepseek-flash --balanced deepseek-flash --strong deepseek-flash
agenv profile use live-flash

# 运行真上游引擎或可组合 FLOW.md（并双向编译离线满屏画布）
agenv run openevolve --engine native --iterations 5 --target . --model-profile live-flash
agenv flow render flows/dev-ship-loop.flow.md -o dev-ship-loop.html
agenv flow run flows/dev-ship-loop.flow.md --target . --task "完成功能实现并验证"

# 一键脚手架、自动锁 40 位 SHA 并安装新 Agent
agenv recipe new my-upstream --kind optimize --from-repo github:org/repo --install --json
```

</details>

---

## 3. 整体架构

```mermaid
flowchart TB
    User["用户 / 主 Agent<br/>(Claude Code · Antigravity · Codex · DSH)"]

    subgraph L2["Layer 2 — 三大一级元语层与双向可视化画布"]
        FlowMD["FLOW.md 极简源文件<br/>([agent] · [workflow] · [tool]: loop / hook / gate)"]
        Studio["离线满屏 draw.io 画布<br/>(agenv flow render ↔ decompile 字节级往返)"]
        TrackA["轨道 A：4 端主 Agent 协议编译<br/>(agenv flow compile --harness all)"]
        TrackB["轨道 B：确定性编排运行时<br/>(agenv flow run — 共享 Worktree 接力链)"]
        FlowMD <--> Studio
        FlowMD --> TrackA
        FlowMD --> TrackB
    end

    subgraph L1["Layer 1 — 精选 4 域目录、自建工具与 4 端编排器"]
        Catalog["11 个精选配方 + 1 个 Env 工具包 (serena)<br/>plan · build · optimize · verify"]
        Author["主 Agent 自建与谱系派生<br/>recipe new/validate/add · derive · rebase"]
        Orch["agenv run 编排器<br/>Playbook DAG · --engine native · --auto-bridge"]
        Catalog --> Orch
        Author --> Catalog
    end

    subgraph L0["Layer 0 — 轻量化原生隔离与宿主机 SHA-256 门禁"]
        Env["独立环境与 Shims<br/>($AGENV_HOME/envs & /store)"]
        WT["临时 Git Worktree<br/>(hidden_paths 物理剥离 + 自动 Checkpoint)"]
        NSB["Harness 原生子代理与原生沙盒<br/>(独立 HOME · RO/RW 角色 · 私有 MCP)"]
        Gate["确定性 SHA-256 硬裁判<br/>agenv freeze → agenv verify → agenv apply"]
        Env --> WT --> NSB --> Gate
    end

    User --> TrackA
    User --> TrackB
    User --> Orch
    TrackA -.->|"零污染调起隔离 Subagent"| Orch
    TrackB --> Orch
    Orch --> L0
    Gate -->|"输出验签 diff.patch + PASS/FAIL"| User
```

---

## 4. 精选标准库（11/11 实测配方 + 1 个 Env 工具包）

只保留真正高价值的外部开源 Agent 与零依赖编排积木，所有外部仓库均锁死 40 位 Git SHA 并编译至 4 端原生子代理：

| 标准域 | # | 规范 4 级坐标 | 上游来源与物化产物 | `agenv` 独立提供的隔离与子代理增强 |
|---|---|---|---|---|
| **`plan`** | 1 | `plan::local::brainstorm::main` | 本地原子 `[agent]`（`brainstorm`，只读） | 4 端只读架构规划子代理，零代码改动。 |
| **`build`** | 2 | `build::local::coder::main` | 本地原子 `[agent]`（`coder`，可写） | 极简实现变更，`tests/**` SHA-256 锁定验签。 |
| | 3 | `build::local::debugger::main` | 本地原子 `[agent]`（`debugger`，可写） | 根因定位与精准修 Bug，锁定测试防作弊。 |
| | 4 | `build::openautocoder::agentless::main` | `OpenAutoCoder/Agentless`（`5ce5888b...`，4 份上游模块） | 拆分为 3 阶段防火墙（`localizer[只读] -> repairer -> validator[只读]`，recipe `max_turns` 16/25/16）+ 4 端适配（**10/10** 真实 OSS Bug，原仓库 0 改动）。 |
| **`optimize`** | 5 | `optimize::dagroup-pku::researchboost::main` | `DAGroup-PKU/ResearchBoost-Agent`（`f55512ba...`，6 张上游 `SKILL.md` 卡 + `numerics/` + 4-Gate 裁判） | 物理剥离 `formulation/`/`prep/`、宿主机独占 `task/final-evaluation` 标记、双 SHA-256 锁定、4 端原生子代理（**9/9** 重复验证，CPU 中位 `313.0×`）。 |
| | 6 | `optimize::local::researchboost::asm-opt` | 派生分支（独立环境 `envs/researchboost--asm-opt`） | 将 PyTorch 优化特化为 x86-64 AVX2+FMA（`34.9x`）与 Apple Silicon NEON `fmla`（`12.6x`），完整继承冻结裁判与谱系漂移检测。 |
| | 7 | `optimize::nvlabs::nanolize::main` | `NVlabs/nanolize`（`7924214e...`，pip CLI + `nanolize` shim + 51 工具 MCP + 0600 密钥垫片） | 零全局 `XDG_CACHE_HOME`/`CODEX_HOME` 污染、0600 凭证隔离、4 端编译与确定性验收（**6/6** 真实 OSS 仓中位 `-52.7%` tokens + Linux `bwrap` 51-Tool MCP，`0` 脏文件）。 |
| | 8 | `optimize::codelion::openevolve::main` | `codelion/openevolve`（`a183518d...`，`openevolve-run` shim + 真上游引擎驱动 + 3 份上游提示词） | 强锁 `evaluator.py`/`bench/**`，临时 Worktree 内直驱 `--engine native` MAP-Elites，配独立只读 `evaluator_auditor`（`20.79s`, `score=23,598.82`）。 |
| **`verify`** | 9 | `verify::local::verifier::main` | 本地原子 `[agent]`（`verifier`，只读） | 独立只读 Diff/测试认证，同时承担 Flow 内置只读 LLM 裁判。 |
| | 10 | `verify::local::deep-code-review::main` | 本地 3 角色 `[workflow]`（`triage`, `reviewer`, `fixer`） | `triage(只读) -> reviewer(只读) -> fixer -> reviewer(只读)`，4/4 Harness 真机全通。 |
| | 11 | `verify::trailofbits::trailofbits-skills::main` | `trailofbits/skills`（`c8b88217...`，9 张上游安全 `SKILL.md` 卡） | 上游原本仅限 Claude 插件；`agenv` 将其编译至 **全部 4 端 Harness**，运行于 `ro-snapshot` + 只读 `auditor -> triage` 双阶段。 |

可复用 Env 级工具包存放在 [`tools/`](tools/README.md)：
- **`serena`**（`tools/serena`，`oraios/serena` @ `09b14b9b...`）：LSP 语义导航与精准符号编辑 MCP 服务（`21` 工具），隔离 `SERENA_HOME` 并支持 4 端无损 MCP 配置还原。

---

## 5. 统计级真机实测（113 轮）：零副作用、组合流帕累托增益与开销优化

`agenv` 不是在发明一种新算法，而是一个纯粹的**开源 Agent 隔离环境与原生子代理运行时**。我们在真实生产开源仓库上跑完 **5 大配对统计套件（共 113 轮独立实测，`deepseek-flash`，覆盖 Claude Code / Codex CLI / DeepSeek Harness）**，严格对比 **Direct Reference Repo**（让主 Agent 直接参考对应上游 Agent 仓库原地作业）与 **`agenv` 原生子代理**（完整数据、降本优化前后对照与脱敏原始 JSON 见 [docs/benchmarks/BENCHMARKS.md](docs/benchmarks/BENCHMARKS.md)）：

### 01 · 效果无损对等与 O(1) 主会话上下文缩放（`1.8k → 128.5k` 真实开源库梯度）

![01 隔离零副作用对等验证与 O(1) 上下文缩放](docs/benchmarks/figures/01_zero_side_effect_parity.svg)

- **大仓库主会话上下文稳守 O(1)（`6/6` 全通，0 超时）**：横跨 6 个真实开源库（`tomli-w` → `packaging`，`1.8k → 128.5k` tokens），Direct Reference 主会话峰值随仓库规模线性飙升至 **`121.9k` tokens**（原地改脏 `61` 个文件，把 `packaging` 单测改挂）；优化后的 `agenv` 原生子代理 **`6/6` 全部通过**，主会话峰值压平在 **`13.6k–16.6k` tokens（中位 `-79.0%`，`packaging` 上高达 `-88.6%`）**，`apply` 前 **0 脏文件**，且在 `requests`（`134s vs 163s`）与 `click`（`200s vs 300s`）上**比原地直跑更快**。
- **100% 统计级效果对等**：`Agentless`（`N = 10` 真实开源历史 Bug）**`10/10` 全通过**（中位耗时 `87.0s`，比优化前 `-44.3%`，主会话峰值 `-44.9%`，**`0/10` 脏仓库**）；`ResearchBoost-Agent`（`3×3 = 9` 组）**`9/9` 正确**，中位 **`313.0×`**（Direct `197.7×`）；`trailofbits/skills`（`N = 8` CWE）**Claude / Codex / DSH 三端全达 `F1 = 1.00`**（Direct `0.92`）。

### 02 · 组合 Subagent Workflow 效果：二维帕累托跃迁（`FLOW.md`，`N = 5`）

![02 组合 Subagent Workflow 二维帕累托前沿](docs/benchmarks/figures/02_composable_workflow_pareto.svg)

### 03 · 工作区 0 污染、51-Tool MCP 隔离与 5/5 对抗防御矩阵

![03 工作区干净度与对抗安全防御矩阵](docs/benchmarks/figures/03_cleanliness_and_security.svg)

### 04 · 跨端技能解锁与 4 项 `agenv` 开销优化实测对比

![04 跨端技能解锁与开销优化对比](docs/benchmarks/figures/04_cross_harness_and_overhead.svg)

> **与官方论文/仓库结果对齐说明：** `agenv` 验证的是隔离封装后的**零副作用保真（Parity）**而非刷榜。`NVlabs/nanolize` 上 `tomli`（`-41.8%`）与 `click`（`-52.4%`）与官方论文（`-46.7%` / `-39.1%`）高度同量级，`packaging`（`-77.7%`）与 `requests`（`-90.6%`）因用各仓离线 `pytest` 验收而非官方强化行为防火墙故删减更激进；`Agentless`（10 个真实历史提交，非 SWE-bench 300 题）与 `ResearchBoost`（CPU NumPy 内核，非 H200/910C GPU 训练）均验证流程与防作弊协议对齐。完整逐项对照见 [docs/benchmarks/BENCHMARKS.md](docs/benchmarks/BENCHMARKS.md#05--alignment-against-official-upstream-published-results)。

---

## 6. 开源贡献规范（`bug` · `fix` · `feat` · `export`）、安全边界与文档

所有社区 Issue 与 PR 按以下 4 条规范轨道管理（详见 [CONTRIBUTING.md](CONTRIBUTING.md) 与 [PR 模板](.github/PULL_REQUEST_TEMPLATE.md)）：

| 轨道 | Issue 模板 | PR / Commit 前缀 | 强制准入门禁 |
|---|---|---|---|
| **缺陷报告 (`bug`)** | [Bug Report](.github/ISSUE_TEMPLATE/bug_report.yml) | — | 脱敏 `agenv doctor --json`、OS/Harness 信息、最小复现步骤、零密钥泄露。 |
| **缺陷修复 (`fix`)** | 关联 `[Bug]` Issue | `fix(<scope>): ...` | 补充回归测试 + `ruff check .` + 离线 `pytest` 全通过。 |
| **新特性 (`feat`)** | [Feature Request](.github/ISSUE_TEMPLATE/feature_request.yml) | `feat(<scope>): ...` | 坚守零全局 dotfile 污染与原生子代理优先原则 + 单测与文档同步。 |
| **接入新 Agent (`export`)** | [Agent Export](.github/ISSUE_TEMPLATE/agent_export.yml) | `export(<agent>): ...` | 纯声明式包（`agenv.toml`、`upstream.lock`、`install.sh`、`workflow.md`、`prompts/`）、锁死 40 位 SHA、分角色 `max_turns`、`agenv recipe validate` 与 `sync-check --strict` 全过（禁止向 `src/agenv/integrations/` 塞单仓胶水代码）。 |

- **安全模型与诚实边界**：[SECURITY.md](SECURITY.md)（原生 Harness 沙盒 + 临时 Worktree + `hidden_paths` 物理剥离 + SHA-256 兜底）
- **交互式架构文档站**：[https://aziily.github.io/agenv/](https://aziily.github.io/agenv/)（本地预览：`python3 -m http.server 8000 --directory site`）
- **快速上手与 4 端一句话提示词**：[QUICKSTART.md](QUICKSTART.md)
- **扩展新 Harness 适配器**：[docs/ADAPTER_GUIDE.md](docs/ADAPTER_GUIDE.md)
- **PyPI 发布流程与本地开发**：[CONTRIBUTING.md](CONTRIBUTING.md) · [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) · [CHANGELOG.md](CHANGELOG.md)

```bash
# 本地零 API 成本开发自检（ruff 0 错误 + 568 项离线单测与集成测试）
uv sync --dev
uv run ruff check .
uv run pytest tests/unit tests/integration -q
```
