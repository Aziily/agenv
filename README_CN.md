# agenv（中文总览）

**面向 AI 编程主 Agent 的「类 Conda 隔离环境管理器 + 4 端原生子代理构建器 + 临时 Worktree / SHA-256 防篡改终检 + 可组合 `FLOW.md` 工作流引擎」——充分利用各 Harness 原生子代理与原生沙盒，让你的主 Agent 以零上下文污染、零仓库改脏、零宿主机污染的方式调用与编排专业 Agent。**

[English](README.md) | [简体中文](README_CN.md)

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](pyproject.toml)
[![Platforms: Linux | macOS](https://img.shields.io/badge/platforms-Linux%20%7C%20macOS-brightgreen.svg)](SECURITY.md)
[![Interactive Docs](https://img.shields.io/badge/docs-Interactive%20Site-6366f1.svg)](https://aziily.github.io/agenv/)

> **交互式架构文档站：** [https://aziily.github.io/agenv/](https://aziily.github.io/agenv/)（本地预览：`python3 -m http.server 8000 --directory site`）。

---

## 1. `agenv` 是什么？用来做什么？为什么轻量化？

`agenv` 是一个极轻量（仅依赖 `pydantic` + `typer`，零常驻守护进程、不自造 Agent Loop、不重复造 OS 内核沙盒）的 **AI Agent 隔离环境管理与子代理编排框架**——可以理解为 **面向 AI Agent 的 `conda` + 隔离 Worktree + 可组合工作流运行时**，直接插拔到你日常使用的主 Agent（**Claude Code**、**Antigravity**、**Codex CLI**、**DeepSeek Harness**）中。

### 核心能力与实用场景
1. **把高价值开源专业 Agent 独立封装为 4 端原生子代理**
   - 精选社区真正有工程杠杆的项目（`ResearchBoost-Agent`、`NVlabs/nanolize`、`OpenAutoCoder/Agentless`、`OpenEvolve`、`Trail of Bits skills`、`oraios/serena`），每个上游仓库精确锁定 40 位 Git SHA，把 `.venv`、CLI shims 和私有 `[[mcp]]` 服务装进独立 `$AGENV_HOME/envs/`，一次性编译为 **Claude Code / Antigravity / Codex / DeepSeek Harness** 4 端原生子代理。
2. **轻量化但坚固的隔离路径：原生 Harness 沙盒 + 临时 Worktree + 物理隐藏 + 宿主机 SHA-256 终检**
   - 直接复用各 Harness 自身成熟的原生沙盒与权限模式（`codex --sandbox workspace-write|read-only`、`dsh --permission-mode`、`claude` 工具白名单、`agy --mode plan`），不再叠加沉重且容易冲突的自定义内核沙盒层。
   - 每次运行切出独立 `git-worktree` / `ro-snapshot`；`hidden_paths`（如 Phase-1 的 `formulation/`、`prep/`）在临时 Worktree 中**物理剥离**（原仓库完好无损且不进入 `diff.patch`），同时阻断 Shell 与原生 Read 工具偷看。
   - 宿主机确定性 **SHA-256 `freeze` / `verify`** 校验任何 1 字节测试/裁判篡改（立报 `FAIL_TAMPERED`），只有验收通过的补丁才允许经 `agenv apply` 合入原仓库；宿主机 `~/.claude` / `~/.codex` / `~/.dsh` / `~/.gemini` 全程零写入。
3. **三大同格元语（`[agent]` · `[workflow]` · `[tool]`）自由组合长程工作流**
   - 用极省 Token 的 `FLOW.md`（复杂流程仅 ~180 tokens）把原子代理（`[agent]`）、可递归嵌套的多阶段工作流（`[workflow]`，如 `ResearchBoost -> nanolize -> deep-code-review`）以及流程控制与确定性门禁（`[tool] loop`/`while`、`[tool] hook`、`[tool] gate::freeze|verify|checkpoint|rollback`）串联在同一条共享隔离 Worktree 上。
   - 支持**字节级无损双向编译**为离线满屏 draw.io 风格 HTML 画布：默认 100% 满屏纯看图，点右上角 `Edit` 展开全选择式编辑抽屉，改完一键导出或反向还原为规范 `FLOW.md`。
4. **让主 Agent 自己就能脚手架、锁 SHA、校验并安装新 Agent 环境**
   - 一条 `agenv recipe new <name> --from-repo github:owner/repo --install` 即可自动 `git ls-remote` 锁 40 位 SHA、生成规范 Schema v1.1 + prompt 模板并注册进全局目录与可视化画布。

---

## 2. 快速上手（30 秒跑通）

```bash
# 1. 安装 agenv 与体检（仅需 uv / git / python3，零全局 dotfile 写入）
uv tool install /path/to/agenv
bash scripts/install.sh --check && agenv doctor --json

# 2. 像 conda install 一样安装任意隔离 Agent 或 Env 工具包
agenv install nanolize --dry-run            # 或直接执行: bash recipes/nanolize/install.sh
agenv install serena --dry-run              # 自动识别 recipes/ 与 tools/ 目录下的包
agenv quickstart --target . --harness claude,agy,codex,dsh --json

# 3. 配置安全模型路由（只存环境变量名，拒绝明文 Key 落盘）
agenv profile add live-flash --provider openai-compatible \
  --base-url https://api.deepseek.com --api-key-env DEEPSEEK_API_KEY \
  --fast deepseek-flash --balanced deepseek-flash --strong deepseek-flash
agenv profile use live-flash

# 4. 一键运行多阶段 DAG / 真上游引擎 / 可组合 Flow
agenv run deep-code-review --target . --task "审计鉴权模块"
agenv run openevolve --engine native --iterations 5 --target . --model-profile live-flash
agenv flow run flows/dev-ship-loop.flow.md --target . --task "完成功能实现并验证"

# 5. 预览并安全合入已通过 verify 终检的隔离补丁（可建新分支）
agenv apply <run_id> --check
agenv apply <run_id> --branch feat/verified-change

# 6. 双向编译离线满屏 draw.io 交互画布（字节级无损往返）
agenv flow render flows/dev-ship-loop.flow.md -o dev-ship-loop.html
agenv flow decompile dev-ship-loop.html -o flows/dev-ship-loop.flow.md --canonical
```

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
| | 4 | `build::openautocoder::agentless::main` | `OpenAutoCoder/Agentless`（`5ce5888b...`，4 份上游模块） | 拆分为 3 阶段防火墙（`localizer[只读] -> repairer -> validator[只读]`）+ 4 端适配（5/5 SWE 全通，原仓库 0 改动）。 |
| **`optimize`** | 5 | `optimize::dagroup-pku::researchboost::main` | `DAGroup-PKU/ResearchBoost-Agent`（`f55512ba...`，6 张上游 `SKILL.md` 卡 + `numerics/` + 4-Gate 裁判） | 物理剥离 `formulation/`/`prep/`、宿主机独占 `task/final-evaluation` 标记、双 SHA-256 锁定、4 端原生子代理（`13.6x–38.4x`，`N1`）。 |
| | 6 | `optimize::local::researchboost::asm-opt` | 派生分支（独立环境 `envs/researchboost--asm-opt`） | 将 PyTorch 优化特化为 x86-64 AVX2+FMA（`34.9x`）与 Apple Silicon NEON `fmla`（`12.6x`），完整继承冻结裁判与谱系漂移检测。 |
| | 7 | `optimize::nvlabs::nanolize::main` | `NVlabs/nanolize`（`7924214e...`，pip CLI + `nanolize` shim + 51 工具 MCP + 0600 密钥垫片） | 零全局 `XDG_CACHE_HOME`/`CODEX_HOME` 污染、0600 凭证隔离、4 端编译与确定性验收（`-50.4%` ~ `-58.6%` tokens，`3/3` checks）。 |
| | 8 | `optimize::codelion::openevolve::main` | `codelion/openevolve`（`a183518d...`，`openevolve-run` shim + 真上游引擎驱动 + 3 份上游提示词） | 强锁 `evaluator.py`/`bench/**`，临时 Worktree 内直驱 `--engine native` MAP-Elites，配独立只读 `evaluator_auditor`（`20.79s`, `score=23,598.82`）。 |
| **`verify`** | 9 | `verify::local::verifier::main` | 本地原子 `[agent]`（`verifier`，只读） | 独立只读 Diff/测试认证，同时承担 Flow 内置只读 LLM 裁判。 |
| | 10 | `verify::local::deep-code-review::main` | 本地 3 角色 `[workflow]`（`triage`, `reviewer`, `fixer`） | `triage(只读) -> reviewer(只读) -> fixer -> reviewer(只读)`，4/4 Harness 真机全通。 |
| | 11 | `verify::trailofbits::trailofbits-skills::main` | `trailofbits/skills`（`c8b88217...`，9 张上游安全 `SKILL.md` 卡） | 上游原本仅限 Claude 插件；`agenv` 将其编译至 **全部 4 端 Harness**，运行于 `ro-snapshot` + 只读 `auditor -> triage` 双阶段。 |

可复用 Env 级工具包存放在 [`tools/`](tools/README.md)：
- **`serena`**（`tools/serena`，`oraios/serena` @ `09b14b9b...`）：LSP 语义导航与精准符号编辑 MCP 服务（`21` 工具），隔离 `SERENA_HOME` 并支持 4 端无损 MCP 配置还原。

---

## 5. 统计级真机实测（113 轮）：零副作用、O(1) 主会话上下文与组合增益

`agenv` 不是在发明一种新算法，而是一个纯粹的**开源 Agent 隔离环境与原生子代理运行时**。我们在真实生产开源仓库上跑完 **5 大配对统计套件（共 113 轮独立实测，`deepseek-flash`，覆盖 Claude Code / Codex CLI / DeepSeek Harness）**，严格对比 **Direct Reference Repo**（让主 Agent 直接参考对应上游 Agent 仓库原地作业）与 **`agenv` 原生子代理**（完整数据与脱敏原始 JSON 见 [docs/benchmarks/BENCHMARKS.md](docs/benchmarks/BENCHMARKS.md)）：

### 01 · 效果无损对等与 O(1) 主会话上下文缩放（`1.8k → 128.5k` 真实开源库梯度）

![01 隔离零副作用对等验证与 O(1) 上下文缩放](docs/benchmarks/figures/01_zero_side_effect_parity.svg)

- **大仓库主会话上下文稳守 O(1)（`6/6` 全通）**：横跨 6 个真实开源库（`tomli-w` / `tomli` / `itsdangerous` / `requests` / `click` / `packaging`，`1.8k → 128.5k` tokens），Direct Reference 主会话峰值随仓库规模线性飙升至 **`121.9k` tokens**（原地改脏 `61` 个文件，甚至把 `packaging` 单测改挂）；而 `agenv` 原生子代理 **`6/6` 全部通过（中位精简 `-58.3%`，`packaging` 精简 `-89.3%` 且 5,495/5,495 单测全过）**，主会话峰值稳守 **`15.6k–27.1k` tokens（中位 `-72.6%`，最高 `-78.4%`）**，且 `apply` 前 **0 脏文件**。
- **100% 统计级效果对等与对抗防御**：`Agentless`（`N = 10` 真实开源历史 Bug）**`10/10` 全通过**（**`0/10` 脏仓库** vs Direct `10/10` 脏）；`ResearchBoost-Agent`（`3 任务 × 3 重复 = 9` 组）**`9/9` 正确**，中位加速比 **`313.0×`**（Direct `197.7×`）；`trailofbits/skills`（`N = 8` CWE，2 阶段 `auditor → triage`）**Claude / Codex / DSH 三端全部达成 `F1 = 1.00`**（Direct `0.92`）；对抗安全探针（`N = 5`）**`5/5`（100%）全部拦截**（4/4 SHA-256 防篡改 + 1/1 `hidden_paths` Git 历史封存防 `git show` 窃取）。
- **51 工具 MCP 按需隔离**：Linux 容器实测真实上游 `NVlabs/nanolize` 4 角色 `bwrap`，**51 个 MCP 工具严格限定在独立 env 内（主会话 0 常驻膨胀）**，`tomli-w` `-16.3%`、`tomli` `-24.3%`、`click` 跑出 `-59.1%` 候选（预算耗尽 fail-closed），全程 **0 脏文件**、主分支 `HEAD` 零触碰。

### 02 · 为什么用 Subagent + 隔离环境？

![02 为什么需要 Subagent 与隔离环境](docs/benchmarks/figures/02_why_isolated_subagent.svg)

### 03 · 共享 Worktree 组合流增益（`N = 5`）与跨 Harness 解锁

![03 跨流组合与多端解锁](docs/benchmarks/figures/03_compose_flows_and_harnesses.svg)

---

## 6. 安全边界与更多文档

- **安全模型与诚实边界**：[SECURITY.md](SECURITY.md)（原生 Harness 沙盒 + 临时 Worktree + `hidden_paths` 物理剥离 + SHA-256 兜底）
- **交互式架构文档站**：[https://aziily.github.io/agenv/](https://aziily.github.io/agenv/)（本地预览：`python3 -m http.server 8000 --directory site`）
- **快速上手与 4 端一句话提示词**：[QUICKSTART.md](QUICKSTART.md)
- **扩展新 Harness 适配器**：[docs/ADAPTER_GUIDE.md](docs/ADAPTER_GUIDE.md)
- **贡献与本地开发**：[CONTRIBUTING.md](CONTRIBUTING.md) · [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)
