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
   - 用极省 Token 的 `FLOW.md`（复杂流程仅 ~180 tokens）把原子代理（`[agent]`）、可递归嵌套的多阶段/二级工作流（`[workflow]`，如 `ResearchBoost -> nanolize -> deep-code-review`）以及统一收口的控制与护栏工具（`[tool] loop`/`while`、`[tool] hook`、`[tool] gate::freeze|verify|checkpoint|rollback`、`[tool] mcp::*`）串联在同一条共享隔离 Worktree 上。
   - 支持**字节级无损双向编译**为离线满屏 draw.io 风格 HTML 画布：默认 100% 满屏纯看图，点右上角 `Edit` 展开全选择式编辑抽屉，改完一键导出或反向还原为规范 `FLOW.md`。
4. **让主 Agent 自己就能脚手架、锁 SHA、校验并安装新 Agent 环境**
   - 一条 `agenv recipe new <name> --from-repo github:owner/repo --install` 即可自动 `git ls-remote` 锁 40 位 SHA、生成规范 Schema v1.1 + prompt 模板并注册进全局目录与可视化画布。

---

## 2. 快速上手（30 秒跑通）

```bash
# 1. 隔离安装与环境体检（绝不修改任何宿主机全局配置文件）
uv tool install /path/to/agenv
bash scripts/install.sh --check && agenv doctor --json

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
        FlowMD["FLOW.md 极简源文件<br/>([agent] · [workflow] · [tool]: loop / hook / gate / mcp)"]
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
| **`[agent]`** | `[agent] plan::local::brainstorm::main` | `[agent] plan::brainstorm` · `@role` | 最小隔离原子执行单元（支持指定多角色中的单个 `@role`，如 `[agent] verify::local::deep-code-review::main@reviewer`）。 |
| **`[workflow]`** | `[workflow] optimize::dagroup-pku::researchboost::main` | `[workflow] optimize::researchboost` · `[workflow] ./sub.flow.md` | 多阶段工作流配方或递归嵌套 `.flow.md`，支持二级/多级共享工作树串联（如 `sub-repair -> deep-code-review`、`RBA -> nanolize`）。 |
| **`[tool]`** | `[tool] loop` / `[tool] while` | `` `[tool] loop` (max=5, until: `pytest passes AND main_agent: ...`): `` | 带上限（`1..50`）的控制流循环；`until` 支持确定性指标与内置只读 LLM 自然语言裁判（`main_agent: ...`）。 |
| | `[tool] hook` | `` - **id** `[tool] hook` (on: `after_loop_iter`, when: `diff_lines >= 120 OR main_agent: ...`): run ... `` | 在 `after_step` / `after_loop_iter` / `before_promote` / `on_diff_changed` 由硬指标或 LLM 裁判自动触发隔离代理/工作流链。 |
| | `[tool] gate::<op>` | `[tool] gate::freeze(tests/**)` · `gate::verify` · `gate::checkpoint` · `gate::rollback` | **100% 宿主机确定性代码执行（零 LLM 参与）**：`freeze` 算 SHA-256 + 沙盒只读锁；`verify` 验 1 字节防篡改 + 沙盒跑验收命令；`checkpoint`/`rollback` 管 Worktree 存档与回滚。 |
| | `[tool] mcp::<name>` | `[tool] mcp::serena` · `[tool] mcp::browser-use` | 可选的运行级隔离外部 MCP 能力工具（挂载自 [`tools/`](tools/README.md)，见下方说明）。 |

> **纯原生子代理优先（为什么还保留 `[[mcp]]`？）：** `agenv` 自身的控制面、环境管理和子代理编排 **100% 基于各 Harness 原生子代理 + CLI，不需要任何 MCP 即可完整使用**。可选的 `[[mcp]]` 仅用于隔离那些**上游工具本身就是 MCP 服务**的外部能力（如 `nanolize` 内置 51 个代码分析 MCP 工具、`serena` LSP、`browser-use` CDP），在 `claude`/`codex`/`agy`/`dsh` 4 端严格限定在本次 `run_dir`/`harness_home` 内生效，绝不修改宿主机全局配置。

*（解析器 100% 向后兼容旧版 `[gate]`、裸 `loop`/`while` 与旧版 `## Hooks`，执行 `agenv flow format` 自动归一化。）*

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

- **默认 100% 满屏纯看图（`100vw × 100vh`）**：浅色点阵画布（支持暗色切换）、滚轮光标缩放、拖拽平移、自适应多端视口；左色条区分 `AGENT` / `WORKFLOW` / `TOOL · GATE/LOOP/HOOK/MCP`，右侧独立域胶囊。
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

## 6. 4 端 Harness 支持与完整工具清单

| 能力分组 | 核心命令（均支持 `--json`） | 作用说明 |
|---|---|---|
| **初始化与体检** | `agenv quickstart` · `agenv init` · `agenv doctor` · `agenv status` | 零全局污染写入 4 端项目级 Bootloader、内核探测 Linux `bwrap` / macOS Seatbelt / Docker、一屏总览项目状态。 |
| **隔离环境与锁** | `agenv env create/list/inspect/rm/activate/deactivate/export` · `agenv project init` · `agenv sync [--frozen]` | 管理 `$AGENV_HOME/envs/` 隔离环境与 shims（派生分支独立命名防冲突），生成全树 SHA-256 锁文件 `agenv.lock.json`。 |
| **模型路由与桥** | `agenv profile add/list/use/check/rm` · `agenv bridge responses` · `agenv bridge gemini` | 安全模型配置（只存环境变量名），内置 `codex`/`agy` 本地回环协议桥（`agenv run` 默认自动托管）。 |
| **发现与谱系** | `agenv registry` · `agenv playbook <ref>` · `agenv roles <ref>` · `agenv derive` · `agenv lineage` · `agenv sync-check` · `agenv rebase` | 发现 5 域配方、读取剧本、从上游派生领域分支并检测上游 SHA 漂移。 |
| **主 Agent 自建** | `agenv recipe new <name> [--from-repo <url>] [--readonly] [--install]` · `agenv recipe validate <dir>` · `agenv recipe add/list/rm` | 自动 `git ls-remote` 锁 40 位 SHA、生成规范 Schema v1.1 + prompt 模板、静检并注册（`recipe rm` 同时支持短名与 4 级坐标）。 |
| **可组合 Flow** | `agenv flow validate/format/render/decompile/compile/run` | 校验/规范化 `FLOW.md`、双向编译满屏 HTML 画布、编译 4 端主 Agent 编排协议、运行共享 Worktree 接力链。 |
| **执行与补丁合入** | `agenv run <ref> [--engine playbook\|native]` · `agenv apply <run_id> [--check] [--branch <name>]` · `agenv prepare` · `agenv freeze` · `agenv exec` · `agenv verify` · `agenv inspect-run` · `agenv finish --cleanup` | 一键跑 Playbook DAG / 真上游引擎、仅对通过 `verify PASS` 的运行安全合入补丁（`agenv apply`），或细粒度编排每个沙盒阶段。 |

---

## 7. 真机实测与极限压力验收汇总

详尽实测日志见 [docs/benchmarks/MACOS_LIVE_AB_REPORT.md](docs/benchmarks/MACOS_LIVE_AB_REPORT.md)（macOS ARM64 原生 Seatbelt + Docker Linux `bwrap`，真实 DeepSeek `deepseek-flash` API）：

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
