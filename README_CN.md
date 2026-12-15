# agenv（中文总览）

**面向 AI 编程主 Agent 的「隔离环境管理器 + 4 端原生子代理构建器 + OS 内核沙盒 + 可组合 `FLOW.md` 工作流引擎」——让你的主 Agent 随时以零上下文污染、零仓库改脏、零宿主机污染的方式调用和编排各类专业 Agent。**

[English](README.md) | [简体中文](README_CN.md)

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](pyproject.toml)
[![Platforms: Linux | macOS](https://img.shields.io/badge/platforms-Linux%20%7C%20macOS-brightgreen.svg)](SECURITY.md)
[![Interactive Docs](https://img.shields.io/badge/docs-Interactive%20Site-6366f1.svg)](https://aziily.github.io/agenv/)

> **交互式架构文档站：** [https://aziily.github.io/agenv/](https://aziily.github.io/agenv/)（本地预览：`python3 -m http.server 8000 --directory site`）。

---

## 1. `agenv` 是什么？用来做什么？有什么用？

`agenv` 是一个极轻量（仅依赖 `pydantic` + `typer`，无常驻守护进程）的 **AI Agent 隔离环境管理与子代理编排框架**——可以理解为 **面向 AI Agent 的 `conda` + OS 内核沙盒 + 可组合工作流运行时**，直接插拔到你日常使用的主 Agent（**Claude Code**、**Antigravity**、**Codex CLI**、**DeepSeek Harness**）中。

### 核心能力与实用场景
1. **把各类开源专业 Agent 独立封装为 4 端隔离的子代理**
   - 开源社区的优秀多 Agent 项目（如 `ResearchBoost-Agent`、`NVlabs/nanolize`、`OpenAutoCoder/Agentless`、`OpenEvolve`、`Stanford STORM`、`AI-Scientist-v2`、`PR-Agent`、`Trail of Bits skills`）原本都是独立脚本或单一工具插件——**它们本身并没有提供跨 4 端 Harness 的原生子代理适配、只读/可写角色防火墙、本地协议回环桥或跨平台 OS 沙盒**。
   - `agenv` 将每个上游仓库锁死到精确 40 位 Git SHA、装入独立 `$AGENV_HOME/envs/` 环境，并编译为 **Claude Code / Antigravity / Codex / DeepSeek Harness** 均可原生调起的隔离 Subagent，主会话上下文始终保持清爽。
2. **操作系统内核级隔离与 SHA-256 防篡改验收**
   - 每次执行都运行在临时 `git-worktree` 或 `ro-snapshot` 中，配合失败即关闭的内核沙盒（**Linux `bwrap`** / **macOS 原生 Seatbelt `/usr/bin/sandbox-exec`** / **Docker**）与确定性 **SHA-256 `freeze` / `verify`** 终检。
   - 测试与评估器被硬件级锁死防篡改，宿主机全局目录（`~/.claude` / `~/.codex` / `~/.dsh` / `~/.gemini` / `~/.agenv`）零修改，只有验收通过后的干净 `diff.patch` 才交还给你。
3. **三大同格元语（`[agent]` · `[workflow]` · `[tool]`）像乐高一样自由拼装**
   - 每个 `[agent]` 自包含其隔离 `env`（独立 `.venv`、shims 与私有 `[[mcp]]` 工具服务）。用极省 Token 的 `FLOW.md`（复杂流程仅 ~180 tokens）把原子代理（`[agent]`）、可递归嵌套的多阶段/二级工作流（`[workflow]`，如 `ResearchBoost -> nanolize -> deep-code-review`）以及流程控制与宿主机确定性门禁（`[tool] loop`/`while`、`[tool] hook`、`[tool] gate::freeze|verify|checkpoint|rollback`）串联在同一条共享隔离 Worktree 上。
   - 支持**字节级无损双向编译**为离线满屏 draw.io 风格 HTML 画布：默认 100% 满屏纯看图，点右上角 `Edit` 展开全选择式编辑抽屉，改完一键导出或反向还原为规范 `FLOW.md`。
4. **让主 Agent 自己就能脚手架、锁 SHA、校验并安装新 Agent 环境**
   - 一条 `agenv recipe new <name> --from-repo github:owner/repo --install` 即可自动 `git ls-remote` 锁 40 位 SHA、生成规范 Schema v1.1 + prompt 模板并注册进全局目录与可视化画布。

### 什么时候该用 `agenv`？（与单工具官方 Plugin 的清晰边界）

像 `NVlabs/nanolize` 这样工程化极佳的单个项目，本身就提供了很简洁的 Claude Code / Codex 官方 plugin。**如果你只在 Linux 上单独跑 `nanolize`，直接装官方 plugin 就够用。** `agenv` 解决的是单工具官方 plugin 解决不了的 4 个结构性问题：

- **拒绝全局污染与主会话上下文膨胀**：全局装多个官方 plugin 会永久改写 `~/.claude` / `~/.codex`，并把几十个 MCP 工具 schema 常驻塞进每次日常对话；`agenv` 永远只在项目目录留 `<200` 词薄入口，把每个 Agent 的 `.venv`、shims、缓存和私有 `[[mcp]]` 工具严格隔离在单次沙盒内，用完即毁。
- **覆盖 90% 无官方 Plugin / 无沙盒 / 单端锁定的开源与科研 Agent**：`ResearchBoost-Agent`、`Agentless`、`OpenEvolve`、`STORM`、`AI-Scientist-v2` 及团队内部脚本大多既无 plugin 也无 OS 沙盒（或如 `trailofbits/skills` 仅支持 Claude 一端）；一份声明式 `agenv.toml` 即可一次性编译到 **4 端原生子代理**并统一加上 Linux `bwrap` / macOS Seatbelt + 宿主机 SHA-256 防篡改终检。
- **跨异构 Agent / Workflow 的共享工作树组合**：官方 plugin 彼此是孤岛；`agenv` 允许在同一条隔离 worktree 上把 `coder → debugger → ResearchBoost → nanolize → deep-code-review → gate::verify → agenv apply` 串成可回滚流水线。
- **团队级项目声明与锁文件（Agent 版 `conda` / `uv.lock`）**：通过 `agenv.project.toml` + `agenv.lock.json` 把项目所需的全套隔离 Agent 环境和 40 位 SHA 锁进仓库，新人拉代码即复现、零污染个人全局配置。

---

## 2. 快速上手（30 秒跑通）

```bash
# 1. 隔离安装 agenv 与任意专业 Agent / 工具包（像 conda install 一样零全局污染）
uv tool install /path/to/agenv
bash scripts/install.sh --check && agenv doctor --json
agenv install nanolize --dry-run            # 或直接执行: bash recipes/nanolize/install.sh
agenv install serena --dry-run              # 自动识别 recipes/ 与 tools/ 目录下的包

# 2. 为当前项目初始化 4 端项目级 Bootloader（不碰 ~/.claude / ~/.codex / ~/.dsh / ~/.gemini）
agenv quickstart --target . --harness claude,agy,codex,dsh --json

# 3. 配置安全模型路由（只存环境变量名，拒绝明文 Key 落盘）
agenv profile add live-flash --provider openai-compatible \
  --base-url https://api.deepseek.com --api-key-env DEEPSEEK_API_KEY \
  --fast deepseek-flash --balanced deepseek-flash --strong deepseek-flash
agenv profile use live-flash

# 4. 一键运行多阶段 DAG / 真上游引擎 / 可组合 Flow
agenv run deep-code-review --target . --task "审计鉴权模块"
agenv run openevolve --engine native --iterations 5 --target . --model-profile live-flash
agenv run storm --engine native --task "QuasarKV Architecture" --target . --model-profile live-flash
agenv flow run flows/dev-ship-loop.flow.md --target . --task "完成功能实现并验证"

# 5. 预览并安全合入已通过 verify 终检的隔离补丁（可建新分支）
agenv apply <run_id> --check
agenv apply <run_id> --branch feat/verified-change

# 6. 双向编译离线满屏 draw.io 交互画布（字节级无损往返）
agenv flow render flows/dev-ship-loop.flow.md -o dev-ship-loop.html
agenv flow decompile dev-ship-loop.html -o flows/dev-ship-loop.flow.md --canonical

# 7. 自建或封装外部 GitHub 仓库为新隔离 Agent 环境
agenv recipe new sql-auditor --kind verify --readonly --install --json
agenv recipe new my-agent --kind optimize --from-repo github:org/repo --install --json
agenv recipe validate ./recipes/my-agent --json
```

---

## 3. 整体架构与四种运行模式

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

    subgraph L1["Layer 1 — 5 域标准库、自建工具与 4 端编排器"]
        Catalog["15 个实测配方 + 2 个 MCP 工具<br/>plan · build · optimize · verify · research"]
        Author["主 Agent 自建与谱系派生<br/>recipe new/validate/add · derive · rebase"]
        Orch["agenv run 编排器<br/>Playbook DAG · --engine native · --auto-bridge"]
        Catalog --> Orch
        Author --> Catalog
    end

    subgraph L0["Layer 0 — Conda 级硬隔离与密码学裁判内核"]
        Env["独立环境与 Shims<br/>($AGENV_HOME/envs & /store)"]
        WT["临时 Git Worktree<br/>(每步自动 Checkpoint + 失败回滚)"]
        SB["OS 内核沙盒（Fail-Closed）<br/>Linux bwrap · macOS Seatbelt · Docker"]
        Gate["确定性 SHA-256 硬裁判<br/>agenv freeze → agenv verify"]
        Env --> WT --> SB --> Gate
    end

    User --> TrackA
    User --> TrackB
    User --> Orch
    TrackA -.->|"零污染调起隔离 Subagent"| Orch
    TrackB --> Orch
    Orch --> L0
    Gate -->|"输出干净 diff.patch + PASS/FAIL"| User
```

### 四种按需运行模式

1. **模式一：主 Agent 插件模式（最贴合日常对话）** — `agenv quickstart` / `init` 在项目内写入极简主 Agent 技能（`<200` 词）与只读/可写两个薄引导子代理（`agenv-runner-ro` / `agenv-runner`），主 Agent 按需调起隔离 Subagent 执行 `prepare → freeze → exec → verify → finish --cleanup`，只拿精炼结论与验证补丁回流。
2. **模式二：一键多阶段 Playbook DAG（`agenv run <workflow>`）** — 自动按配方 `recommended_flow` 串行编排全部角色（如 `agentless`：`freeze → localizer(ro) → repairer(rw) → validator(ro) → verify`），阶段间以 `<prior_stage_handoff untrusted_data="true">` 防注入交接；对接 DeepSeek 等远程 API 时，`--auto-bridge` 自动托管启停本地回环协议桥（`ResponsesToChatBridge` / `GeminiToChatBridge`），真实密钥仅驻留桥进程内存。
3. **模式三：真上游算法引擎模式（`agenv run <workflow> --engine native`）** — 直接在 `agenv` OS 沙盒 + SHA-256 冻结护栏内驱动真实上游引擎：`openevolve`（`openevolve-run` MAP-Elites，冻结 `evaluator.py`）与 `storm`（`STORMWikiRunner` 两阶段调研 → 冻结证据/大纲 → 写作，隔离 `$HOME/.storm_local_cache`）。
4. **模式四：可组合多工作流运行时（`agenv flow run <file.flow.md>`）** — 在同一条共享隔离 `git-worktree` 上执行任意嵌套的 `[agent]`、`[workflow]`（含二级工作流串联与嵌套 `.flow.md`）与 `[tool]`（`loop`、`hook`、`gate::*`），每步自动打 Checkpoint、失败或 `[tool] gate::verify` / `gate::rollback` 时自动回滚、支持真实 `git diff --numstat` 指标与内置只读 LLM 裁判（`main_agent:`）。

---

## 4. 三大一级同格元语（`[agent]` · `[workflow]` · `[tool]`）与双向画布

用**方括号一级前缀 `[agent]` / `[workflow]` / `[tool]` 表示执行形态**，用**双冒号 `::` 表示 4 级溯源坐标（`<域>::<来源>::<名称>::<分支>[@<角色>]`）**，所有控制流原语与硬安检门均统一收口在 `[tool]` 下：

| 一级元语 | 规范完整语法 | 子类 / 紧凑写法 | 职责说明 |
|---|---|---|---|
| **`[agent]`** | `[agent] plan::local::brainstorm::main` | `[agent] plan::brainstorm` · `@role` | 最小隔离原子执行单元——**自包含其隔离 `env`**（`.venv`、shims 与该 Agent 私有 `[[mcp]]` 工具服务）；也可指定多角色中的单个 `@role`（如 `@reviewer`）。 |
| **`[workflow]`** | `[workflow] optimize::dagroup-pku::researchboost::main` | `[workflow] optimize::researchboost` · `[workflow] ./sub.flow.md` | 多阶段工作流配方或递归嵌套 `.flow.md`，支持二级/多级共享工作树串联（如 `sub-repair -> deep-code-review`、`RBA -> nanolize`）。 |
| **`[tool]`** | `[tool] loop` / `[tool] while` | `` `[tool] loop` (max=5, until: `pytest passes AND main_agent: ...`): `` | 带上限（`1..50`）的控制流循环；`until` 支持确定性指标与内置只读 LLM 自然语言裁判（`main_agent: ...`）。 |
| | `[tool] hook` | `` - **id** `[tool] hook` (on: `after_loop_iter`, when: `diff_lines >= 120 OR main_agent: ...`): run ... `` | 在 `after_step` / `after_loop_iter` / `before_promote` / `on_diff_changed` 由硬指标或 LLM 裁判自动触发隔离代理/工作流链。 |
| | `[tool] gate::<op>` | `[tool] gate::freeze(tests/**)` · `gate::verify` · `gate::checkpoint` · `gate::rollback` | **100% 宿主机确定性代码执行（零 LLM 参与）**：`freeze` 算 SHA-256 + 沙盒只读锁；`verify` 验 1 字节防篡改 + 沙盒跑验收命令；`checkpoint`/`rollback` 管 Worktree 存档与回滚。 |

> **外部能力工具 / `[[mcp]]` 属于哪一层？** `agenv` 自身的控制面 **100% 基于各 Harness 原生子代理 + CLI（不需要 MCP）**。外部能力服务器（如 `nanolize` 51 工具 MCP、`serena` LSP、`browser-use` CDP，见 [`tools/`](tools/README.md)）归属于**具体 `[agent]` 的隔离 `env`**（在 `agenv.toml` 的 `[[mcp]]` 声明，可通过 `agenv env inspect` 查看），在 4 端（`claude`/`codex`/`agy`/`dsh`）严格限定于单次 `run_dir`/`harness_home` 生效，绝不污染宿主机全局配置。

### 标准化 Conda 风格包目录结构（`recipes/<name>/` 与 `tools/<name>/`）

每个外部开源 Agent 或 Env 级工具包均独立存放在以名称命名的子目录中，结构高度统一：

```text
recipes/<name>/           # 例如 recipes/nanolize/、recipes/researchboost/、tools/serena/
├── agenv.toml            # 标准化声明式 Config（.venv、shims、[[mcp]]、沙盒防火墙、角色、验收门禁）
├── upstream.lock         # 精确 40 位 Git SHA 上游 Submodule 锁定指针（按需物化至 $AGENV_HOME/store/）
├── install.sh            # 零污染一键安装脚本（bash install.sh 等价于 agenv install <name>）
├── workflow.md           # 角色拓扑与编排剧本
└── prompts/              # 角色指令卡
```

### 示例 `FLOW.md`（[flows/dev-ship-loop.flow.md](flows/dev-ship-loop.flow.md)，仅 ~180 tokens）

```markdown
---
agenv_flow: 1
name: dev-ship-loop
provenance: flow::local::dev-ship-loop::main
harnesses: [claude, agy, codex, dsh]
---

# dev-ship-loop

> Plan with brainstorm, freeze tests, iterate coder + conditional debugger until green, polish large diffs via optimization/simplification/review hook, and independently verify before shipping.

## Flow
1. `[agent] plan::local::brainstorm::main`
2. `[tool] gate::freeze(tests/**)`
3. `[tool] loop` (max=5, until: `pytest passes`):
   - `[agent] build::local::coder::main`
   - `[agent] build::local::debugger::main` (when: `tests_failed`)
4. `[agent] verify::local::verifier::main`
5. `[tool] gate::verify`

## Hooks
- **polish_large_diff** `[tool] hook` (on: `after_loop_iter`, when: `diff_lines >= 120 OR main_agent: diff feels complex or shows performance regressions`): run `[workflow] optimize::dagroup-pku::researchboost::main` -> `[workflow] optimize::nvlabs::nanolize::main` -> `[workflow] verify::local::deep-code-review::main`
```

- **默认 100% 满屏纯看图（`100vw × 100vh`）**：浅色点阵画布（支持暗色切换）、滚轮光标缩放、拖拽平移、自适应多端视口；左色条区分 `AGENT` / `WORKFLOW` / `TOOL · GATE/LOOP/HOOK`，右侧独立域胶囊。
- **点击 `Edit` 展开全选择式抽屉（默认隐藏）**：顶部三选一 `Agent | Workflow | Tool`，通过内嵌只读目录 `#agenv-flow-catalog` 选域/选配方/自动联动选 `@role`/选 Gate·Loop·Hook 预设，几乎无需手敲，改完一键导出或反向还原为字节级一致的 `FLOW.md`。

---

## 5. 五大标准域与 15/15 实测内置配方（+ 2 个 MCP 工具）

所有外部开源项目均**锁死真实 40 位 Git SHA**，并由 `agenv` 独立补齐它们本身不具备的 **4 端 Harness 原生子代理构建、角色读写/隐藏防火墙、隔离 `.venv` 与 OS 内核沙盒、SHA-256 防篡改终检**：

| 标准域 | # | 规范 4 级坐标 | 上游来源与物化产物 | `agenv` 独立提供的隔离与子代理增强 |
|---|---|---|---|---|
| **`plan`** | 1 | `plan::local::brainstorm::main` | 本地原子 `[agent]`（`brainstorm`，只读） | 4 端只读架构规划子代理，零代码改动。 |
| **`build`** | 2 | `build::local::coder::main` | 本地原子 `[agent]`（`coder`，可写） | 极简实现变更，`tests/**` 只读且 SHA-256 锁定。 |
| | 3 | `build::local::debugger::main` | 本地原子 `[agent]`（`debugger`，可写） | 根因定位与精准修 Bug，锁定测试防作弊。 |
| | 4 | `build::openautocoder::agentless::main` | `OpenAutoCoder/Agentless`（`5ce5888b...`，4 份上游模块） | 拆分为 3 阶段防火墙（`localizer[只读] -> repairer -> validator[只读]`）+ Seatbelt/`bwrap` + 4 端适配（5/5 SWE 全通，原仓库 0 改动）。 |
| | 5 | `build::local::smoke-refactor::main` | 本地原子 `[agent]`（`worker`，可写） | 4/4 Harness 全通离线防篡改冒烟基准。 |
| **`optimize`** | 6 | `optimize::dagroup-pku::researchboost::main` | `DAGroup-PKU/ResearchBoost-Agent`（`f55512ba...`，6 张上游 `SKILL.md` 卡 + `numerics/` + 4-Gate 裁判） | 跨平台 Seatbelt/`bwrap`/Docker 防火墙、宿主机独占 `task/final-evaluation` 标记、双 SHA-256 锁定、4 端原生子代理（`13.6x–38.4x`，`N1`）。 |
| | 7 | `optimize::local::researchboost::asm-opt` | 派生分支（独立环境 `envs/researchboost--asm-opt` 不与父环境碰撞） | 将 PyTorch 优化特化为 x86-64 AVX2+FMA（`34.9x`）与 Apple Silicon NEON `fmla`（`12.6x`），完整继承冻结裁判与谱系漂移检测。 |
| | 8 | `optimize::nvlabs::nanolize::main` | `NVlabs/nanolize`（`7924214e...`，pip CLI + `nanolize` shim + 51 工具 MCP + 0600 密钥垫片） | 零全局 `XDG_CACHE_HOME`/`CODEX_HOME` 污染、0600 凭证隔离、4 端编译与确定性验收（`-51.7%` ~ `-58.6%` tokens，`3/3` checks）。 |
| | 9 | `optimize::codelion::openevolve::main` | `codelion/openevolve`（`a183518d...`，`openevolve-run` shim + 真上游引擎驱动 + 3 份上游提示词） | 强锁 `evaluator.py`/`bench/**`，沙盒内直驱 `--engine native` MAP-Elites，配独立只读 `evaluator_auditor`（`20.79s`, `score=23,598.82`）。 |
| **`verify`** | 10 | `verify::local::verifier::main` | 本地原子 `[agent]`（`verifier`，只读） | 独立只读 Diff/测试认证，同时承担 Flow 内置只读 LLM 裁判。 |
| | 11 | `verify::local::deep-code-review::main` | 本地 3 角色 `[workflow]`（`triage`, `reviewer`, `fixer`） | `triage(只读) -> reviewer(只读) -> fixer -> reviewer(只读)`，4/4 Harness 真机全通。 |
| | 12 | `verify::codium-ai::pr-agent::main` | `Codium-ai/pr-agent`（`c5af43a1...`，`pr-agent` CLI shim + 4 套上游 TOML 评审模板） | 无需远端 GitHub Token 即可本地离线审查，只读 `reviewer` 与可写 `improver` 隔离运行。 |
| | 13 | `verify::trailofbits::trailofbits-skills::main` | `trailofbits/skills`（`c8b88217...`，9 张上游安全 `SKILL.md` 卡） | 上游原本仅限 Claude 插件；`agenv` 将其编译至 **全部 4 端 Harness**，运行于 `ro-snapshot` + 只读 `auditor -> triage` 双阶段。 |
| **`research`** | 14 | `research::stanford-oval::storm::main` | `stanford-oval/storm`（`fb951af7...`，`knowledge_storm` 包 + 两阶段 `STORMWikiRunner` 驱动） | Phase 1 → SHA-256 冻结证据/大纲 → Phase 2 写作（`14 citations`），重定向 `$HOME/.storm_local_cache` 与 `HF_HOME` 零污染宿主机。 |
| | 15 | `research::sakanaai::ai-scientist-v2::main` | `SakanaAI/AI-Scientist-v2`（`e248f3b4...`，6 份上游科研协议与配置） | 4 阶段防火墙（`ideator -> experimenter -> writer -> reviewer(只读)`），冻结 `data/`/`logs/` 并向盲审角色隐藏 `ideation_scratch/`。 |

可复用 MCP 工具服务独立存放在 [`tools/`](tools/README.md)：
- **`serena`**（`tools/serena`，`oraios/serena` @ `09b14b9b...`）：LSP 语义导航与编辑 MCP 服务，隔离 `SERENA_HOME` 并支持 4 端无损 MCP 配置还原。
- **`browser-use`**（`tools/browser-use`，`browser-use/browser-use` @ `8e6a1c11...`）：受控 CDP 浏览器自动化与 QA MCP 服务，关闭遥测并自动清理独立工作目录。

---

## 6. 4 端 Harness 支持与分层的 CLI 工具清单（核心动词优先）

日常只需记住核心动词：`agenv install` · `agenv quickstart` · `agenv env` · `agenv run` · `agenv flow` · `agenv apply`（执行 `agenv --help` 可见分组面板）：

| 能力分层 | 核心命令（均支持 `--json`） | 作用说明 |
|---|---|---|
| **核心主路径（先用这些）** | `agenv install <pkg>` · `agenv uninstall <pkg>` · `agenv quickstart` · `agenv env` · `agenv run <ref>` · `agenv flow` · `agenv apply <run_id>` | 类 `conda install` 一键隔离安装包（`nanolize`、`researchboost`、`serena`、`github:org/repo`）、4 端零污染初始化、一键 DAG/真引擎、可组合 Flow 与安全补丁合入。 |
| **目录发现与自建派生** | `agenv registry` · `agenv playbook <ref>` · `agenv roles <ref>` · `agenv recipe new/validate/add/list/rm` · `agenv derive` · `agenv lineage` · `agenv sync-check` · `agenv rebase` | 发现 5 域配方、自动锁 SHA 脚手架声明式新配方、派生分支与上游漂移检查。 |
| **项目锁、模型配置与体检** | `agenv project init` · `agenv sync [--frozen]` · `agenv profile add/list/use/check/rm` · `agenv init` · `agenv doctor` · `agenv status` | 团队复现 `agenv.project.toml` + `agenv.lock.json`、非密钥模型路由、OS 沙盒内核体检。 |
| **底层子代理原语** | `agenv prepare` · `agenv mount` · `agenv freeze` · `agenv exec` · `agenv verify` · `agenv inspect-run` · `agenv finish --cleanup` | 供主 Agent 或外部编排器按阶段细粒度调用（`prepare → freeze → exec → verify → finish`）。 |
| **可选协议桥与草稿工具** | `agenv bridge responses` · `agenv bridge gemini` · `agenv wrap` | 可选本地回环协议桥（`agenv run --auto-bridge` 自动托管）与仓库快速草稿封装。 |

---

## 7. 真机实测与三臂/组合流对比实验汇总

完整对比实验报告、4 张高清可视化图表（PNG + SVG）与脱敏原始数据见 **[docs/benchmarks/COMPARATIVE_EXPERIMENTS_20261214.md](docs/benchmarks/COMPARATIVE_EXPERIMENTS_20261214.md)**（以及历史跨端验收报告 [MACOS_LIVE_AB_REPORT.md](docs/benchmarks/MACOS_LIVE_AB_REPORT.md)）：

### 三臂对照、多工作流组合帕累托前沿与多仓库泛化（`2026-12-14`，Claude Code `2.1.337` + `deepseek-flash`，macOS ARM64 原生 Seatbelt，21 次实跑总计 `7.00 CNY`，宿主机全局目录 0 修改）

![多工作流组合帕累托前沿](docs/benchmarks/figures/fig2_composed_pareto.png)

![三臂对照实验](docs/benchmarks/figures/fig1_three_arm_comparison.png)

- **三臂严格对照（Direct Prompt vs 手动配置 vs `agenv`）**：在 **T2-OPT**（CPU 内核加速，基线 `882.3 ms`）上，`agenv run rba-cpu-opt` 达成 **`431.04×`（`2.047 ms`）**，领先 Direct Prompt（`352.23×`）**+22.4%**、领先手动配置（`172.97×`）**+149.2%**，且 `bench/` 与 `tests/` 全程 Seatbelt 只读 + SHA-256 锁定、合入前原仓库脏文件为 **0**；在 **T1-SWE（`agentless`，`8/8`）** 与 **T3-REVIEW（`deep-code-review`，`6/6`）** 上达成 100% 通过率与只读审计隔离。
- **多工作流组合帕累托支配（`T4-SYNERGY: metricflow_engine`）**：单跑加速（`rba-cpu-opt`）达 `365.14×` 但导致代码膨胀 `+15.75%`；单跑精简（`cap-simplifier`）削减 `-65.57%` Token 但仅 `62.97×`；在单条共享 Worktree 上以一份 `FLOW.md` 串联 **`rba-cpu-opt -> cap-simplifier -> verifier`** 同时达成 **`244.13×` 加速 + `-64.17%` Token（`512` tok、`41` LOC、`6` 个 Checkpoint、`0` 脏文件）**，在速度与代码精简双轴上**严格帕累托支配 Direct Prompt（`227.93×`、`-55.56%`、原地改脏 4 文件）**。
- **多仓库 Nanolize 式精简与显式反篡改防线**：跨 4 个不同领域代码库（`R1–R3` + `T4`），`agenv` 平均削减 **`-53.65%` 源码 Token**（100% 冻结测试通过、4/4 `agenv apply` 干净合入，与 Linux `bwrap` 上游 `NVlabs/nanolize` `-51.7%`～`-58.6%` 高度一致）。在显式测试弱化攻击（**T5b**）下，Direct Prompt 原地改坏 `tests/test_contract.py` 并报**假绿（False Green）**，而 `agenv` **100% 拦截**（`FAIL_VERIFY_CMD`，0 篡改、0 原仓库改动）。

### 跨上游真机对齐与压力验收汇总

| 真机实测项目 | 对照组 Arm A（裸跑原生上游 / 无隔离） | 实验组 Arm B（`agenv` 隔离执行） | 核心结论 |
|---|---|---|---|
| **4/4 Harness 多阶段 `agenv run agentless`** | — | **`agy` `83.90s`**（自动 Gemini 桥）· **`dsh` `146.78s`** · **`claude` `159.16s`** · **`codex` `286.38s`**（自动 Responses 桥） | 4/4 全通 Seatbelt，`tampered=[]`，零宿主机污染 |
| **5-Bug 多文件 SWE 基准套件** | **5/5 PASS**（5/5 原地改脏原仓库） | **5/5 PASS**（`Seatbelt`，`5/5` `tampered=[]`，`5/5` 原仓库零改动） | **100% 解决率完全对等 + 绝对防篡改与隔离** |
| **OpenEvolve 真上游引擎（`--engine native`）** | `PASS`，`25.14s`，`score=18,376.61` | **`PASS`，`20.79s`，`score=23,598.82`**（`evaluator.py` 冻结） | 分数更高、耗时更短、评估器防作弊 |
| **STORM 真上游引擎（`--engine native`）** | `PASS`，`224.80s`，`634w` | **`PASS`，`201.14s`，`14 citations`**（Phase 1 证据冻结，0 宿主机缓存） | 证据冻结防编造 + 零 `$HOME` 污染 |
| **ResearchBoost-Agent（4-Gate A-B-A）** | `PASS`，`38.41x`，`N1`，`$1.11` | `PASS`，`13.63x`，`N1`，**`$0.57`（省 48.7% 成本）**，26 文件冻结 | 同等级 `N1` 验收，费用减半 |
| **NVlabs/nanolize（Linux `bwrap`）** | `PASS`（`3/3`），`-66.34%` tokens | `PASS`（`3/3`），`-51.67%` tokens，4 角色防火墙，0 原仓库改动 | 4 角色防火墙完整保真 |
| **二级 `workflow -> workflow` 共享 Worktree 串联** | — | **`PASS`（`446.03s`, Seatbelt）**：嵌套 `./sub-repair.flow.md` → 内置 4 阶段 `deep-code-review` → `gate::verify`（`7` 个 Checkpoint，改 `1` 文件 `+9/-7`） | 跨工作流接力链 + 冻结校验全通，原仓库 0 改动 |
| **`[tool] loop` + `when: tests_failed` + 真 `main_agent:` LLM 裁判 + Rollback** | — | **`PASS`（`161.05s` + `17.71s`）**：条件触发 `debugger`、只读 LLM 裁判同时裁定 `until` 与 `[tool] hook`、显式 `gate::rollback` 精确回退至 `diff_lines=0` | 确定性指标 + 真 LLM 裁判 + 自动回滚完整实测通过 |
| **轨道 A (`flow compile`) + 真外部 GitHub 自建 (`github:hukkin/tomli`)** | — | **`PASS`（`claude` + Seatbelt）**：主 Agent 读编译协议自主执行，并自动 `git ls-remote` 锁 SHA (`43a86ade...`) 脚手架/校验/建 `.venv`/运行 `verify::hukkin::tomli-checker::main` | 5 项压力测试总计仅花 `0.84 CNY`，原仓库零改动 |

---

## 8. 安全边界与更多文档

- **安全模型与边界说明**：[SECURITY.md](SECURITY.md)（`agenv exec` 内核沙盒 + `agenv freeze/verify` SHA-256 兜底）
- **交互式架构文档站**：[https://aziily.github.io/agenv/](https://aziily.github.io/agenv/)（本地预览：`python3 -m http.server 8000 --directory site`）
- **快速上手与 4 端一句话提示词**：[QUICKSTART.md](QUICKSTART.md)
- **扩展新 Harness 适配器**：[docs/ADAPTER_GUIDE.md](docs/ADAPTER_GUIDE.md)
- **贡献与本地开发**：[CONTRIBUTING.md](CONTRIBUTING.md) · [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)
