# agenv（中文总览）

**面向 AI 编程 Agent 的 Conda 式隔离环境与原生子代理运行时——让 Claude Code、Codex CLI、DeepSeek Harness、Antigravity 在独立 Worktree 与隔离环境中运行并自由组合专业开源 Agent，零上下文爆炸、零原仓库改脏、零宿主机配置污染。**

[English](README.md) | [简体中文](README_CN.md)

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](pyproject.toml)
[![Platforms: Linux | macOS](https://img.shields.io/badge/platforms-Linux%20%7C%20macOS-brightgreen.svg)](SECURITY.md)
[![Interactive Docs](https://img.shields.io/badge/docs-Interactive%20Site-6366f1.svg)](https://aziily.github.io/agenv/)
[![Benchmarks: 159 Live Runs](https://img.shields.io/badge/benchmarks-159%20Live%20Runs-059669.svg)](docs/benchmarks/BENCHMARKS.md)
[![Roadmap](https://img.shields.io/badge/roadmap-v0.2.x-10b981.svg)](docs/ROADMAP.md)

---

## 动态架构总览与 38 秒发布演示

<p align="center">
  <img src="docs/assets/agenv-hero-flow.svg" alt="agenv 动态架构图：4 端 Harness 接入隔离环境、临时 Worktree、Seatbelt/bwrap 与 SHA-256 门禁、开源 Agent 生态与干净 Diff 回流" width="100%" />
</p>

<p align="center">
  <a href="https://aziily.github.io/agenv/#launch-demo">
    <img src="site/assets/agenv-launch-poster.png" alt="在交互式文档站观看 38 秒 1080p agenv 发布演示视频" width="88%" />
  </a>
</p>

<p align="center">
  <a href="https://aziily.github.io/agenv/#launch-demo"><strong>▶ 观看 38 秒发布演示（1080p）</strong></a>
  &nbsp;·&nbsp;
  <a href="https://aziily.github.io/agenv/"><strong>交互式文档站与双层工作流画布</strong></a>
  &nbsp;·&nbsp;
  <a href="docs/benchmarks/BENCHMARKS.md"><strong>159 轮统计实测</strong></a>
  &nbsp;·&nbsp;
  <a href="docs/ARCHITECTURE.md"><strong>架构工程指南</strong></a>
</p>

> 本地离线预览交互式站点与 1080p 演示视频（`site/assets/agenv-launch-demo.mp4`）：`python3 -m http.server 8000 --directory site`。

---

## 最新动态与里程碑（News & Milestones）

- **[2026-12-16]** 统计实测扩展至 **159 轮隔离实测 + 3 项上游原生 macOS 验真**（[`benchmark_results_20261216.json`](docs/benchmarks/benchmark_results_20261216.json)）：**10/10 真实开源仓全通过**（覆盖 8/8 纯 Python NVlabs Table 1 仓，峰值上下文中位 **`-77.3%` / 最高 `-91.6%`**）、24k-token 三约束服务上 **3 阶段 `FLOW.md` 超越原地 Direct `3.15×`（`170.2×` vs `54.1×`）**、**ResearchBoost `6/6` 全胜（`328.5×` vs `193.3×`）**、**真上游 `OpenEvolve` 进化 `8.05 → 100.0`**；同步发布 [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)、[`docs/ROADMAP.md`](docs/ROADMAP.md) 与 38 秒演示视频。
- **[2026-12-15]** 落地 4 项运行时开销优化（一步 `agenv prepare --freeze`、精简 `1,500` 字符 `BOOT.md`、结构化 RO→RW 交接、配方级 `max_turns`），将 Suite 1 延迟压降 **`-44.3%`**（`156.2s → 87.0s`）、大仓总 Token 最高压降 **`-82.6%`**，并确立 `bug`/`fix`/`feat`/`export` 治理规范。
- **[2026-12-14]** 发布 **3 元语 `FLOW.md` 组合引擎**（`[agent]` · `[workflow]` · `[tool]`：`loop` / `hook` / `gate::*`）及离线满屏 Draw.io HTML 画布无损双向编译（`agenv flow render` ↔ `decompile`）。
- **[2026-12-10]** 发布 **`agenv v0.1.0`**：支持类 Conda 隔离安装（`agenv install`）、4 端原生子代理适配器（`claude` / `codex` / `dsh` / `agy`）、11 个 `verified_live` 精选配方 + `serena` LSP 工具包，以及团队级锁文件（`agenv.project.toml` + `agenv.lock.json`）。

**后续集成与社区路线图** *（完整计划见 [docs/ROADMAP.md](docs/ROADMAP.md)）*：
- [x] `OpenAutoCoder/Agentless`、`DAGroup-PKU/ResearchBoost-Agent`、`NVlabs/nanolize`、`codelion/openevolve`、`trailofbits/skills` 与 `oraios/serena`（全部 40 位 SHA 锁定、`verified_live`）
- [ ] **新 Agent 接入（`export` 轨道）**：`SWE-agent`、`Aider`、`OpenHands` 纯声明式配方（`recipes/<name>/`）
- [ ] **新 Harness 适配器**：`Cursor`、`Windsurf`、`OpenCode` 与 `Gemini CLI`
- [ ] **MCP 工具注册表与 PyPI `0.2.x`**：更多 env 级 MCP 工具包、`FLOW.md` 并行分支与 OIDC 签名发布

---

## 项目概览与 4 大核心实测论点

### 为什么需要隔离的原生子代理？

当你直接让主编程 Agent 在原仓库里跑专业开源 Agent（`NVlabs/nanolize`、`OpenAutoCoder/Agentless`、`ResearchBoost-Agent`、`OpenEvolve`、`trailofbits/skills`）时，3 个工程痛点会迅速爆发：

1. **主会话上下文雪崩**：全仓源码与几十轮测试日志堆进主窗口，上下文飙升至 **`184.6k` tokens**（`tqdm/tqdm`）与 **`121.9k` tokens**（`pypa/packaging`），模型失焦甚至改崩测试。
2. **原仓库与全局配置被污染**：试错过程原地改脏大量文件（Direct 对照组累计改脏 **`251` 文件**，仅 10 仓套件就改脏 `105` 文件），全局插件永久把 `50+` 个 MCP 工具 Schema 塞进 `~/.claude` 或 `~/.codex`。
3. **优秀开源 Agent 彼此割裂**：大多是独立脚本或单端插件，缺少跨 4 端原生子代理编译、宿主机防篡改验签以及多 Agent 流水线组合能力。

`agenv` 采用极轻 Python 核心（仅依赖 `pydantic` + `typer`，零守护进程，零自研推理循环），将一份声明式 `agenv.toml` 编译为 **Conda 式隔离环境（`$AGENV_HOME/envs/`）**、**4 端原生子代理（`agenv-runner-ro` / `agenv-runner`）**、**物理剥离 `hidden_paths` 的临时 Worktree** 与 **宿主机 SHA-256 硬门禁**。

> **与官方单工具插件的关系：** 如果你只需在单一 Harness 上跑某一个工具（如 `NVlabs/nanolize` 官方插件），官方插件本身非常方便；当你需要**零全局污染、跨 4 端复用、宿主机 SHA-256 防篡改、团队环境锁文件（`agenv.project.toml` + `agenv.lock.json`）或多 Agent `FLOW.md` 组合编排**时，`agenv` 正好补齐这层隔离与分发底座。

### 精选标准库（`11/11 verified_live` 配方 + `1` 个 Env 工具包）

所有外部仓库均锁死 40 位不可变 Git SHA，并原生编译至 `claude` / `codex` / `dsh` / `agy` 全部 4 端：

| 标准域 | # | 规范 4 级坐标 | 上游来源与物化产物 | `agenv` 提供的隔离与子代理增强 |
|---|---|---|---|---|
| **`plan`** | 1 | `plan::local::brainstorm::main` | 本地原子 `[agent]`（`brainstorm`，只读） | 4 端只读架构规划子代理，零代码改动。 |
| **`build`** | 2 | `build::local::coder::main` | 本地原子 `[agent]`（`coder`，可写） | 极简实现变更，`tests/**` SHA-256 锁定验签。 |
| | 3 | `build::local::debugger::main` | 本地原子 `[agent]`（`debugger`，可写） | 根因定位与精准修 Bug，锁定测试防作弊。 |
| | 4 | `build::openautocoder::agentless::main` | `OpenAutoCoder/Agentless`（`5ce5888b...`，4 份模块） | 3 阶段防火墙（`localizer[只读] -> repairer -> validator[只读]`，recipe `max_turns` 16/25/16）+ 4 端适配（**10/10** 真实 OSS Bug，原仓 0 改动）。 |
| **`optimize`** | 5 | `optimize::dagroup-pku::researchboost::main` | `DAGroup-PKU/ResearchBoost-Agent`（`f55512ba...`，6 张 `SKILL.md` 卡 + `numerics/` + 4-Gate 裁判） | 物理剥离 `formulation/`/`prep/` 并封存 git 历史、真 `verify_rba_accept_gate`、4 端原生子代理（**`6/6` 全胜**，中位 **`328.5×`** vs `193.3×`，`+69.9%`）。 |
| | 6 | `optimize::local::researchboost::asm-opt` | 派生分支（独立环境 `envs/researchboost--asm-opt`） | 将优化特化为 x86-64 AVX2+FMA（`34.9×`）与 Apple Silicon NEON `fmla`（`12.6×`），完整继承冻结裁判与谱系漂移检测。 |
| | 7 | `optimize::nvlabs::nanolize::main` | `NVlabs/nanolize`（`7924214e...`，CLI shim + 51 工具 MCP + `0600` 密钥垫片） | 零全局 `XDG_CACHE_HOME`/`CODEX_HOME` 污染、`0600` 凭证隔离、4 端编译（**10/10** 真实 OSS 仓中位 `-52.0%`、`51` MCP 隔离、**`0` 脏文件**）。 |
| | 8 | `optimize::codelion::openevolve::main` | `codelion/openevolve`（`a183518d...`，`openevolve-run` shim + 真上游引擎 + 3 份提示词） | 强锁 `evaluator.py`/`bench/**`，临时 Worktree 内直驱 `--engine native` MAP-Elites（**实测 `O(n)→O(1)` 得分 `8.05 → 100.0`**，`verify=PASS`，`0` 脏文件）。 |
| **`verify`** | 9 | `verify::local::verifier::main` | 本地原子 `[agent]`（`verifier`，只读） | 独立只读 Diff/测试认证，同时承担 `FLOW.md` 内置只读 LLM 裁判。 |
| | 10 | `verify::local::deep-code-review::main` | 本地 3 角色 `[workflow]`（`triage`, `reviewer`, `fixer`） | `triage(只读) -> reviewer(只读) -> fixer -> reviewer(只读)`，**4/4** Harness 真机全通。 |
| | 11 | `verify::trailofbits::trailofbits-skills::main` | `trailofbits/skills`（`c8b88217...`，9 张安全 `SKILL.md` 卡） | 上游仅限 Claude 插件；`agenv` 编译至 **全部 4 端**，运行于 `ro-snapshot` + 只读 `auditor -> triage` 双阶段（Claude / Codex / DSH 全达 **`F1 = 1.00`**）。 |

可复用 Env 级能力包存放在 [`tools/`](tools/README.md)：
- **`serena`**（`tools/serena`，`oraios/serena` @ `09b14b9b...`）：LSP 语义导航与精准符号编辑 MCP 服务（`21` 工具 macOS & Linux 实测通），隔离 `SERENA_HOME` 并支持 4 端无损 MCP 配置还原。

---

### 4 大核心实测论点（159 轮实测 + 3 项上游原生验真）

我们在真实生产开源仓库上完成 **159 轮独立配对实测（`99` 轮 `agenv` / `60` 轮 Direct）+ 3 项上游原生 macOS 验真**（`0` 轮 `agenv` 脏文件 vs `251` 处 Direct 原地改脏，`0` 宿主机 dotfile 写入；完整数据见 [docs/benchmarks/BENCHMARKS.md](docs/benchmarks/BENCHMARKS.md) 与 [`benchmark_results_20261216.json`](docs/benchmarks/benchmark_results_20261216.json)）：

#### 论点 1 · 10 个真实开源库下的 O(1) 主会话上下文隔离（`1.8k → 128.5k` tokens）

![论点 1：10 个真实开源库 O(1) 上下文隔离](docs/benchmarks/figures/01_context_scaling.svg)

- **70.7 倍规模梯度下主会话稳守 `13.8k`（覆盖 8/8 纯 Python NVlabs Table 1 仓）**：Direct 主会话飙至 **`184.6k`**（`tqdm`）与 **`121.9k`**（`packaging`，**改挂单测**）且改脏 **`105` 文件**（`9/10` 通过）；`agenv` 始终压平在 **`13.0k–25.5k`**（中位 **`-77.3%`，`tqdm` 上高达 `-91.6%`**），**`10/10` 全通过**，中位精简 **`-52.0%`**（Direct 通过仓 `-45.7%`，**赢 `8/10`**），**`0` 脏文件**。

#### 论点 2 · `FLOW.md` 多工作流组合（`1 + 1 > 2` 且在多模块服务上超越 Direct `3.15×`）

![论点 2：多模块服务上的 FLOW.md 组合跃迁](docs/benchmarks/figures/02_flow_composition.svg)

- **单流无法兼顾耦合目标（`0/6`），而 3 阶段 `FLOW.md` 在 `~24k`-token 服务上全面领先 Direct**：
  - *6 个紧凑 `~5k`-token 多模块包（`24` 轮）*：`Speed Only`（`0/6`）与 `Shrink Only`（`0/6`）均不达标，`agenv` 2 阶段 `FLOW.md` 达成 **`6/6`（`112.7×` + `-58.6%`，`0` vs `42` 脏）** *（注：在 `~5k` 小包尺度下 Direct 也能单窗塞下，达到 `153.0×` / `-65.7%`，但改脏 `42` 文件）*。
  - *4 个真实 `~24k`-token、20 文件三约束服务（`安全修复 → 性能加速 → 精简代码`，`8` 轮）*：**`agenv` 3 阶段 `FLOW.md` 击败 `Direct Combined`**：中位加速 **`170.2×` vs `54.1×`（快 `3.15×`，赢 `3/4`，`geo_hotspot_svc` 上高 `7.2×`）**、中位精简 **`-83.6%` vs `-82.7%`**、主会话峰值 **`18.7k` vs `32.5k`（`-42.3%`）**、**`0` vs `67` 脏文件**（串行耗时权衡 `104.1s` vs `35.6s`）。

#### 论点 3 · 上游开源生态高保真原生运行（Conda for Agents）

![论点 3：上游开源生态保真与原生运行](docs/benchmarks/figures/03_upstream_alignment.svg)

- **原汁原味运行上游协议与真引擎，全程零污染**：
  - **`ResearchBoost-Agent`（6 个独立任务，`24` 轮实测，真 `verify_rba_accept_gate` + 剥离 `formulation/`）**：**`agenv` `6/6` 全胜**，跨任务中位 **`328.5×` vs `193.3×`（`+69.9%`）**，主峰值 `-27.3%`，**`0` vs `20` 脏**。
  - **上游真引擎验真**：`NVlabs/nanolize`（`-52.0%` 中位 vs 论文 8 仓均值 `-46.5%`，`51` MCP 工具；4 角色 `bwrap` 诚实标注为 Linux/Docker 专属）、`codelion/openevolve`（2 轮真 MAP-Elites **`O(n)→O(1)` 得分 `8.05 → 100.0`**，`verify=PASS`，`0` 脏）、`oraios/serena`（`21` LSP MCP 工具，`0` 全局配置写入）。

#### 论点 4 · 4 端原生子代理、OS 安全门禁与 `-44.3%` 延迟优化

![论点 4：4 端原生移植与 OS 安全门禁](docs/benchmarks/figures/04_harness_portability.svg)

- **`4/4` 原生 Harness 真机 `PASS` 且 `0` 脏文件**：`Claude Code`（`Agent`）、`Codex CLI`（`spawn_agent`）、`DeepSeek Harness`（`subagent`）与 `Antigravity`（`invoke_subagent`）全量实测通过（将 Claude 独占 `trailofbits/skills` 无损解锁至三端 **`F1 = 1.00`**），叠加 **macOS Seatbelt `6/6` 拦截**、**Docker Cleanroom `0` 泄露**、**SHA-256 门禁 `5/5` 对抗全拦截**，以及 **`-44.3%` 延迟优化**（`Agentless` `156.2s → 87.0s`，`10/10` 通过）。

> **与官方论文/仓库结果对齐说明：** `agenv` 验证的是隔离封装后的**零副作用保真（Parity）**而非刷榜。完整逐项对比见 [docs/benchmarks/BENCHMARKS.md](docs/benchmarks/BENCHMARKS.md#05--alignment-against-official-upstream-published-results)。

---

## 整体架构与 3 元语 `FLOW.md` 编排流水线

> 完整模块划分、安全隔离边界与工程规范详见 **[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)**。

```mermaid
flowchart TB
    User["用户 / 主 Agent<br/>(Claude Code · Codex CLI · DeepSeek Harness · Antigravity)"]

    subgraph L2["Layer 2 — 3 元语 FLOW.md 编排与离线双向画布"]
        FlowMD["FLOW.md 极简源文件<br/>([agent] · [workflow] · [tool]: loop / hook / gate)"]
        Studio["离线满屏 draw.io 画布<br/>(agenv flow render ↔ decompile 字节级往返)"]
        TrackA["轨道 A：4 端主 Agent 协议编译<br/>(agenv flow compile --harness all)"]
        TrackB["轨道 B：共享 Worktree 确定性执行器<br/>(agenv flow run)"]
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
        WT["临时 Git Worktree<br/>(hidden_paths 物理剥离 + Git 历史封存)"]
        NSB["Harness 原生子代理与原生沙盒<br/>(独立 HOME · RO/RW 角色 · 私有 MCP)"]
        Gate["确定性 SHA-256 硬裁判<br/>prepare → freeze → exec → verify → apply"]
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

### 5 阶段执行生命周期

1. **Prepare（`agenv prepare [--freeze]`）**：创建临时 `git-worktree` / `ro-snapshot`、独立 `harness-home`、精简 `BOOT-<role>.md`（含配方 `max_turns`）与 `0600` 备份的运行级 `[[mcp]]`。
2. **Freeze & Hide（`agenv freeze`）**：宿主机对 `hash_protected_globs` 与 `readonly_paths` 计算 SHA-256，物理移除 `hidden_paths` 并封存 git 历史（`seal_workspace_for_hidden_paths`），阻断文件读取与 `git show` 泄密。
3. **原生子代理分派（`agenv-runner-ro` / `agenv-runner`）**：按角色只读属性复用宿主原生子代理与原生沙盒，保持主会话上下文平直在 O(1)。
4. **宿主机 SHA-256 验签（`agenv verify`）**：在零 API Key 白名单环境运行 `verify_command` 前先复核全部冻结文件哈希，任何 1 字节篡改立即返回 `FAIL_TAMPERED`（退出码 `5`）。
5. **Fail-Closed 合入与清理（`agenv apply` + `agenv finish --cleanup`）**：仅对 `PASS` 补丁执行 `git apply --check --binary` 安全落盘（支持新建分支），无损还原项目 MCP 配置并彻底回收临时 Worktree。

### 4 端原生子代理编译矩阵（4/4 真机实测全通）

| Harness | ID | 原生子代理与沙盒机制 | 项目级入口文件 | 真机多阶段实测（`agenv run agentless`） | 宿主机全局配置写入 |
|---|---|---|---|---|---|
| **Antigravity CLI** | `agy` | `invoke_subagent` + `--mode plan`（只读）+ 自动 `GeminiToChatBridge` | `.agents/skills/agenv/SKILL.md`, `.agents/agents/agenv-runner*/agent.md` | **PASS**（`83.90s`, `tampered=[]`） | **无**（`~/.gemini` 零触碰） |
| **DeepSeek Harness** | `dsh` | Cordis 预设 + 原生 `--permission-mode read-only\|workspace-write` | `.dsh/skills/agenv/SKILL.md`, `.dsh/agenv-runner.yml`, `AGENTS.md` | **PASS**（`146.78s`, `tampered=[]`） | **无**（`~/.dsh` 零触碰） |
| **Claude Code** | `claude` | 原生 Agent Tool（`agenv-runner` / `agenv-runner-ro`）+ 独立 `HOME` | `.claude/skills/agenv/SKILL.md`, `.claude/agents/agenv-runner*.md` | **PASS**（`159.16s`, `tampered=[]`） | **无**（`~/.claude` 零触碰） |
| **OpenAI Codex CLI** | `codex` | `spawn_agent` + 原生 `--sandbox read-only\|workspace-write` + 自动 `ResponsesToChatBridge` | `.codex/skills/agenv/SKILL.md`, `.codex/agents/agenv-runner*.toml` | **PASS**（`286.38s`, `tampered=[]`） | **无**（`~/.codex` 零触碰） |

---

## 安装与快速上手（Start in 1 Prompt / 3 步命令行）

### 安装与环境检查

```bash
# 通过 pip 或 uv 安装（全程零全局 dotfile 修改）
pip install agenv                                  # 或: uv tool install agenv
# 源码安装:
# uv tool install git+https://github.com/Aziily/agenv.git

# 宿主机体检与类 Conda 隔离包安装
agenv doctor --json
agenv install nanolize --dry-run
agenv install serena --dry-run
```

### 3 步运行并安全合入验签补丁

```bash
# 1. 初始化项目级 4 端 Bootloader（零写入 ~/.claude、~/.codex、~/.dsh、~/.gemini）
agenv quickstart --target . --harness claude,agy,codex,dsh --json

# 2. 在隔离 Worktree 中运行多阶段工作流或可组合 FLOW.md
agenv run deep-code-review --target . --task "审计鉴权模块"
agenv flow run flows/dev-ship-loop.flow.md --target . --task "完成功能实现并验证"

# 3. 预览并安全合入已通过 SHA-256 终检的补丁（支持建新分支）
agenv apply <run_id> --check
agenv apply <run_id> --branch feat/verified-change
```

### 一句话上手（Start in 1 Prompt — 直接贴给 Claude Code / Codex / Antigravity / DeepSeek Harness）

```text
请在当前项目以零全局污染方式配置并运行 agenv（不要修改 ~/.claude、~/.codex、~/.dsh、~/.gemini）：先执行 `agenv quickstart --target . --harness auto --json`，查看 `agenv playbook agentless`，用 `agenv prepare agentless::localizer --target . --freeze --json` 一步准备并冻结测试，按剧本派发隔离的 `agenv-runner-ro` -> `agenv-runner`，最后执行 `agenv verify <run_id> --json` 与 `agenv finish <run_id> --cleanup --json`。
```

<details>
<summary>更多进阶命令：模型路由 Profile、真上游引擎、离线 HTML 画布与自建新 Agent</summary>

```bash
# 配置无明文密钥的模型路由 Profile（只存环境变量名）
agenv profile add live-flash --provider openai-compatible \
  --base-url https://api.deepseek.com --api-key-env DEEPSEEK_API_KEY \
  --fast deepseek-flash --balanced deepseek-flash --strong deepseek-flash
agenv profile use live-flash

# 运行真上游引擎或将 FLOW.md 双向编译为离线满屏 Draw.io 画布
agenv run openevolve --engine native --iterations 5 --target . --model-profile live-flash
agenv flow render flows/dev-ship-loop.flow.md -o dev-ship-loop.html

# 一键脚手架、自动锁 40 位 SHA 并安装新 Agent，或派生领域分支并校验谱系
agenv recipe new my-upstream --kind optimize --from-repo github:org/repo --install --json
agenv derive optimize::dagroup-pku::researchboost::main --branch my-domain --overlay-notes "自定义优化"
agenv lineage --json && agenv sync-check --strict --json
```

</details>

---

## 目录结构、代码规范与开源社区

### 项目目录结构

```text
agenv/
├── src/agenv/          # 极轻 Python 3.11+ 核心（adapters/、bridges/、flow/、runner、workspace、fidelity）
├── recipes/<name>/     # 标准化声明式包（agenv.toml、upstream.lock、install.sh、workflow.md、prompts/）
├── tools/<name>/       # 可复用 env 级 MCP 工具包（tools/serena/）
├── flows/              # 3 元语 .flow.md 组合流水线示例
├── docs/               # ARCHITECTURE.md、ROADMAP.md、ADAPTER_GUIDE.md、DEVELOPMENT.md、benchmarks/
├── site/               # 3 栏交互式文档站与双层工作流动画画布
└── tests/              # 离线单测/集成测试 + 隔离 Harness/Workflow E2E 套件
```

### 开源治理规范（`bug` · `fix` · `feat` · `export`）

所有社区 Issue 与 PR 按以下 4 条规范轨道管理（详见 [CONTRIBUTING.md](CONTRIBUTING.md)、[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) 与 [PR 模板](.github/PULL_REQUEST_TEMPLATE.md)）：

| 轨道 | Issue 模板 | PR / Commit 前缀 | 强制准入门禁 |
|---|---|---|---|
| **缺陷报告 (`bug`)** | [Bug Report](.github/ISSUE_TEMPLATE/bug_report.yml) | — | 脱敏 `agenv doctor --json`、OS/Harness 信息、最小复现步骤、零密钥泄露。 |
| **缺陷修复 (`fix`)** | 关联 `[Bug]` Issue | `fix(<scope>): ...` | 补充回归测试 + `ruff check .` + 离线 `pytest` 全通过。 |
| **新特性 (`feat`)** | [Feature Request](.github/ISSUE_TEMPLATE/feature_request.yml) | `feat(<scope>): ...` | 坚守零全局 dotfile 污染与原生子代理优先原则 + 单测与文档同步。 |
| **接入新 Agent (`export`)** | [Agent Export](.github/ISSUE_TEMPLATE/agent_export.yml) | `export(<agent>): ...` | 纯声明式包（`agenv.toml`、`upstream.lock`、`install.sh`、`workflow.md`、`prompts/`）、锁死 40 位 SHA、分角色 `max_turns`、`agenv recipe validate` 与 `sync-check --strict` 全过（禁止向 `src/agenv/integrations/` 塞单仓胶水代码）。 |

```bash
# 本地零 API 成本开发自检（ruff 0 错误 + 离线单测与集成测试全通）
uv sync --dev
uv run ruff check .
uv run pytest -m "not live_llm and not docker_cleanroom" -q
```

### 文档导航与协议

- **架构与工程规范**：[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- **社区路线图（`v0.2.x`）**：[docs/ROADMAP.md](docs/ROADMAP.md)
- **统计实测与原始脱敏数据**：[docs/benchmarks/BENCHMARKS.md](docs/benchmarks/BENCHMARKS.md) · [`benchmark_results_20261216.json`](docs/benchmarks/benchmark_results_20261216.json)
- **贡献指南与 PyPI OIDC 发布**：[CONTRIBUTING.md](CONTRIBUTING.md) · [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) · [CHANGELOG.md](CHANGELOG.md)
- **快速上手与 4 端一句话提示词**：[QUICKSTART.md](QUICKSTART.md)
- **扩展新 Harness 适配器**：[docs/ADAPTER_GUIDE.md](docs/ADAPTER_GUIDE.md) · [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)
- **安全模型与诚实边界**：[SECURITY.md](SECURITY.md)
- **交互式架构文档站**：[https://aziily.github.io/agenv/](https://aziily.github.io/agenv/)
- **开源协议**：采用 [MIT License](LICENSE)。
