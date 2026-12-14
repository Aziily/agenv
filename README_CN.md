# agenv（中文总览）

**面向主 Agent 的「Conda 级硬隔离环境 + 三大一级同格元语（`[agent]` · `[workflow]` · `[tool]`）+ 双向 `FLOW.md` ↔ 满屏 draw.io 动态画布」框架，原生支持 Claude Code、Antigravity、Codex CLI 与 DeepSeek Harness。**

[English](README.md) | [简体中文](README_CN.md)

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](pyproject.toml)
[![Platforms: Linux | macOS](https://img.shields.io/badge/platforms-Linux%20%7C%20macOS-brightgreen.svg)](SECURITY.md)
[![Interactive Docs](https://img.shields.io/badge/docs-Interactive%20Site-6366f1.svg)](https://aziily.github.io/agenv/)

---

## 1. 核心定位：我们解决什么问题，和现有框架有什么区别？

当前 AI Agent 生态割裂在三个互不打通的阵营：

| 阵营 | 代表项目 | 优势 | 局限（与 `agenv` 的根本区别） |
|---|---|---|---|
| **应用编排 SDK** | LangGraph、CrewAI Flows、OpenAI Agents SDK | 适合写独立后端 AI 应用 | 你得自己写一套新 App——**不是给日常主 Agent（Claude Code / Agy / Codex / DSH）随手插拔的工具**，也没有 OS 内核沙盒与上游仓库依赖隔离。 |
| **Markdown / 提示词 DSL** | OpenProse (`.prose.md`)、GitHub `gh-aw`、BMAD、Superpowers | 人类可读、声明式或流程化提示词 | 本质依赖提示词“软约束”（或绑定云端 CI）——**缺乏 Conda 级运行环境隔离、缺乏按角色 OS 沙盒防火墙、缺乏 SHA-256 防篡改终检、无法直接驱动真实上游算法引擎，也没有双向可视化 HTML 画布**。 |
| **重型多代理工厂** | Gastown / Gas City | 后台常驻 20–30 个并发 Worker | 太重且接管一切——不是以你的主 Agent 为中心、按需零污染调用的轻量插件工具。 |

**`agenv` 仅依赖 `pydantic` + `typer`（无常驻守护进程、不造新语言宗教），把三层能力合为一体：**
1. **Layer 0 — 硬隔离与防篡改内核**：上游仓库锁死 40 位 Git SHA、独立 `.venv` 与 Shims、临时 `git-worktree` 工作区、Linux `bwrap` / macOS 原生 Seatbelt / Docker 失败即关闭沙盒、SHA-256 防篡改 `freeze` / `verify`——**宿主机全局目录（`~/.claude` / `~/.codex` / `~/.dsh` / `~/.gemini` / `~/.agenv`）零污染、主 Agent 上下文零污染**。
2. **Layer 1 — 5 域标准库 + 主 Agent 自建能力**：内置 **15/15 活体实测通过** 的原子代理与工作流配方，收敛为 5 个正交域（`plan` / `build` / `optimize` / `verify` / `research`）；提供 `agenv recipe new / validate / add / derive`，**让主 Agent 自己就能一键脚手架、自动锁 SHA、校验并安装全新隔离环境**。
3. **Layer 2 — 三大同格元语代数 + 双向 `FLOW.md` ↔ 交互画布**：用极省 Token 的紧凑 Markdown（整条复杂流仅 ~180 tokens）把同格的 **`[agent]`**（原子代理）、**`[workflow]`**（可递归嵌套的多阶段/二级工作流，如 `ResearchBoost -> nanolize`）与 **`[tool]`**（统一归并全部控制原语与硬护栏：`[tool] loop`/`while`、`[tool] hook`、`[tool] gate::*`、`[tool] mcp::*`）像乐高一样拼装，并支持**字节级无损双向编译**为离线满屏 draw.io 风格画布。

---

## 2. 整体框架与运行逻辑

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

    subgraph L1["Layer 1 — 5 域标准库、自建工具与多阶段编排器"]
        Catalog["15 个实测配方标准库<br/>plan · build · optimize · verify · research"]
        Author["主 Agent 自建闭环<br/>recipe new · validate · add · derive"]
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

### 四种运行模式（按需选择控制粒度）

1. **模式一：主 Agent 插件模式（最贴合日常对话）**
   - `agenv quickstart` / `agenv init` 在项目内写入极简主 Agent 技能（`<200` 词）与只读/可写两个薄引导子代理（`agenv-runner-ro` / `agenv-runner`）；
   - 主 Agent 始终保持对话清爽，需要专项能力时直接调起隔离 Subagent 执行 `prepare → freeze → exec → verify → finish --cleanup`，只拿精炼摘要与已验证补丁回流。
2. **模式二：一键多阶段 Playbook DAG（`agenv run <workflow>`）**
   - 省略角色时，自动按配方 `recommended_flow` 串行编排全部角色（如 `agentless`：`freeze → localizer(ro) → repairer(rw) → validator(ro) → verify`），阶段间以 `<prior_stage_handoff untrusted_data="true">` 防注入交接；
   - 当 `codex` / `agy` 对接远程 Chat Completions（如 DeepSeek）时，`--auto-bridge` 自动托管启停本地临时回环桥（`ResponsesToChatBridge` / `GeminiToChatBridge`），真实 API Key 仅驻留桥进程内存，绝不进入子进程环境。
3. **模式三：真上游算法引擎模式（`agenv run <workflow> --engine native`）**
   - 跳过纯提示词模拟，直接在 `agenv` OS 沙盒 + SHA-256 冻结护栏内运行真实上游引擎：
     - `openevolve`：`openevolve-run` MAP-Elites 演化循环（`evaluator.py` 强制只读冻结）
     - `storm`：`knowledge_storm.STORMWikiRunner` 两阶段闭环（Phase 1 调研 → SHA-256 冻结证据/大纲 → Phase 2 写作，强制隔离 `$HOME/.storm_local_cache`）
4. **模式四：可组合多工作流运行时（`agenv flow run <file.flow.md>`）**
   - 在**同一条共享隔离 `git-worktree` 接力链**上执行任意嵌套的 `[agent]`、`[workflow]`（含二级工作流串联与嵌套 `.flow.md`）与 `[tool]`（`loop`、`hook`、`gate::*`）：
     - 每一步/每个子工作流完成后自动打本地 git checkpoint；
     - 任一步失败、`[tool] gate::verify` 不通过或显式调用 `[tool] gate::rollback` 时自动精确回滚；
     - `loop.until` 与 `hook.when` 均基于真实 `git diff --numstat`（`diff_lines`、`files_changed`）+ `every_n_iters` + `tests_failed` + 内置只读 LLM 裁判（`verify::local::verifier::main` 执行 `main_agent:` 自然语言条款）；
     - 结束输出干净的 `diff.patch` 并自动清理工作区，**原仓库零改动**。

---

## 3. 三大一级同格元语（`[agent]` · `[workflow]` · `[tool]`）与双轴正交语法

用**方括号一级前缀 `[agent]` / `[workflow]` / `[tool]` 表示执行形态**，用**双冒号 `::` 表示 4 级溯源分类坐标（`<域>::<来源>::<名称>::<分支>[@<角色>]`）**，所有控制流原语与硬安检门均统一收口到与 `[agent]`、`[workflow]` 完全同格的 **`[tool]`** 下：

| 一级元语 | 规范完整语法 | 子类 / 紧凑写法 | 职责说明 |
|---|---|---|---|
| **`[agent]`** | `[agent] plan::local::brainstorm::main` | `[agent] plan::brainstorm` · `@role` | 最小隔离原子执行单元（支持指定多角色中的单个 `@role`，如 `[agent] verify::local::deep-code-review::main@reviewer`）。 |
| **`[workflow]`** | `[workflow] optimize::dagroup-pku::researchboost::main` | `[workflow] optimize::researchboost` · `[workflow] ./sub.flow.md` | 多阶段工作流配方或递归嵌套 `.flow.md`，支持二级/多级共享工作树串联（如 `sub-repair -> deep-code-review`、`RBA -> nanolize`）。 |
| **`[tool]`** | `[tool] loop` / `[tool] while` | `` `[tool] loop` (max=5, until: `pytest passes AND main_agent: ...`): `` | 带上限（`1..50`）的控制流循环；`until` 支持确定性指标与内置只读 LLM 自然语言裁判（`main_agent: ...`）。 |
| | `[tool] hook` | `` - **id** `[tool] hook` (on: `after_loop_iter`, when: `diff_lines >= 120 OR main_agent: ...`): run ... `` | 在 `after_step` / `after_loop_iter` / `before_promote` / `on_diff_changed` 节点由硬指标或自然语言裁判自动触发隔离代理/工作流链。 |
| | `[tool] gate::<op>` | `[tool] gate::freeze(tests/**)` · `gate::verify` · `gate::checkpoint` · `gate::rollback` | **100% 宿主机确定性代码执行（零 LLM 参与）**：`freeze` 算 SHA-256 + 沙盒只读锁；`verify` 验 1 字节防篡改 + 沙盒跑验收命令；`checkpoint`/`rollback` 管 Worktree 存档与回滚。 |
| | `[tool] mcp::<name>` | `[tool] mcp::serena` · `[tool] mcp::browser-use` | 挂载自 [`tools/`](tools/README.md) 的可复用 MCP 工具服务。 |

*（解析器 100% 向后兼容旧版 `[gate]`、裸 `loop`/`while` 与旧版 `## Hooks` 写法，执行 `agenv flow format` 自动归一化。）*

### 示例 `FLOW.md`（[flows/dev-ship-loop.flow.md](flows/dev-ship-loop.flow.md)，主 Agent 仅需 ~180 tokens）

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

### 双向无损编译：`FLOW.md` ↔ 满屏 draw.io 风格离线画布

```bash
# 正向编译：Markdown -> 零 CDN 离线满屏交互 HTML 画布
agenv flow render flows/dev-ship-loop.flow.md -o dev-ship-loop.html

# 反向还原：编辑后的 HTML -> 规范 FLOW.md（字节级 0 差异无损往返）
agenv flow decompile dev-ship-loop.html -o flows/dev-ship-loop.flow.md --canonical
```

- **默认 100% 满屏纯看图（`100vw × 100vh`）**：清爽浅色点阵画布（支持暗色一键切换），滚轮光标缩放、拖拽平移、多端窗口自适应居中；卡片左色条清晰区分三大元语（`AGENT` / `WORKFLOW` / `TOOL · GATE` / `TOOL · LOOP` / `TOOL · HOOK` / `TOOL · MCP`），右侧独立彩色域胶囊，零文字截断 `...`。
- **编辑默认关闭、点击 `Edit` 右侧滑出全选择式抽屉**：内嵌只读目录 `#agenv-flow-catalog`，顶部三选一 `Agent | Workflow | Tool`，选域/选配方/自动联动选 `@role`/选 Gate·MCP·Loop·Hook 预设与条件预设——**只需改 ID 时才打字，无需手敲 `::`**，内置触发沙盘推演与一键复制/下载 `.flow.md` / `.html`。

---

## 4. 提供给主 Agent 与开发者的完整工具清单

所有命令均原生支持 `--json` 机器可读输出，主 Agent 可直接通过 shell 调用：

| 能力分组 | 核心命令 | 作用说明 |
|---|---|---|
| **初始化与体检** | `agenv quickstart` · `agenv init` · `agenv doctor` · `agenv status` | 零全局污染写入 4 端项目级 Bootloader、内核探测 Linux `bwrap` / macOS Seatbelt / Docker、一屏总览项目状态。 |
| **Conda 式环境与锁** | `agenv env create/list/inspect/rm/activate/deactivate/export` · `agenv project init` · `agenv sync [--frozen]` | 管理 `$AGENV_HOME/envs/` 隔离环境与 shims，生成全树 SHA-256 锁文件 `agenv.lock.json` 防漂移。 |
| **模型路由与自动桥** | `agenv profile add/list/use/check/rm` · `agenv bridge responses` · `agenv bridge gemini` | 安全模型配置（只存环境变量名，拒绝明文 Key），内置 `codex`/`agy` 本地回环协议桥（`agenv run` 默认自动托管）。 |
| **目录发现与谱系派生** | `agenv registry` · `agenv playbook <ref>` · `agenv roles <ref>` · `agenv derive` · `agenv lineage` · `agenv sync-check` · `agenv rebase` | 发现 5 域配方、读取剧本、从上游派生领域分支（如 `asm-opt`）并检测上游漂移。 |
| **主 Agent 自建新环境** | `agenv recipe new <name> [--from-repo <url>] [--readonly] [--install]` · `agenv recipe validate <dir>` · `agenv recipe add/list/rm` | **让主 Agent 自己封装新 Agent / 外部仓库**：自动 `git ls-remote` 锁 40 位 SHA、生成规范 Schema v1.1 + prompt 模板、装前静态校验、注册后自动进入画布下拉目录。 |
| **可组合 Flow 工具链** | `agenv flow validate/format/render/decompile/compile/run` | 校验/规范化 `FLOW.md`、双向编译满屏 HTML 画布、编译 4 端主 Agent 编排协议、运行共享 Worktree 接力链。 |
| **单次/细粒度控制面** | `agenv run <ref> [--engine playbook\|native]` · `agenv prepare` · `agenv freeze` · `agenv exec` · `agenv verify` · `agenv inspect-run` · `agenv finish --cleanup` | 一键跑 Playbook DAG / 真上游引擎，或由主 Agent 细粒度编排每个阶段与沙盒命令。 |

---

## 5. 五大精简标准域与 15/15 实测内置配方

全部内置配方收敛为 **5 个正交域**（`plan` / `build` / `optimize` / `verify` / `research`），自定义域仍完全兼容：

| 标准域 | # | 规范 4 级坐标 | 形态 | 核心角色与实测能力 |
|---|---|---|---|---|
| **`plan`** | 1 | `plan::local::brainstorm::main` | 原子 Agent（只读） | 输出结构化技术选型与可执行修复计划（零代码改动）。 |
| **`build`** | 2 | `build::local::coder::main` | 原子 Agent（可写） | 极简实现变更，`tests/**` 只读且 SHA-256 锁定。 |
| | 3 | `build::local::debugger::main` | 原子 Agent（可写） | 根因定位与精准修 Bug，锁定测试防作弊。 |
| | 4 | `build::openautocoder::agentless::main` | 多阶段工作流 | `localizer(只读) -> repairer -> validator(只读)`（5 题 SWE 套件 5/5 全通）。 |
| | 5 | `build::local::smoke-refactor::main` | 原子 Agent（可写） | 4/4 Harness 全通离线冒烟基准。 |
| **`optimize`** | 6 | `optimize::dagroup-pku::researchboost::main` | 多阶段工作流 | `formulator -> freeze -> optimizer`（CPU MLP `13.6x–38.4x`，4-Gate `N1`，0 篡改）。 |
| | 7 | `optimize::local::researchboost::asm-opt` | 领域派生流 | x86-64 AVX2+FMA（`34.9x`）与 Apple Silicon ARM64 NEON `fmla`（`12.6x`）。 |
| | 8 | `optimize::nvlabs::nanolize::main` | MCP 工作流 | 4 角色防火墙代码精简（`-51.7%` ~ `-58.6%` tokens，3/3 checks）。 |
| | 9 | `optimize::codelion::openevolve::main` | 混合 / `--engine native` | 真上游 `openevolve-run` MAP-Elites，冻结 `evaluator.py`（`20.79s`, `score=23,598.82`）。 |
| **`verify`** | 10 | `verify::local::verifier::main` | 原子 Agent（只读） | 独立只读测试、Diff 边界与防篡改验收。 |
| | 11 | `verify::local::deep-code-review::main` | 多阶段工作流 | `triage(只读) -> reviewer(只读) -> fixer -> reviewer(只读)`（4/4 Harness 真机全通）。 |
| | 12 | `verify::codium-ai::pr-agent::main` | 混合工作流 | `reviewer(只读) -> improver` 自动化 PR 审查与修复。 |
| | 13 | `verify::trailofbits::trailofbits-skills::main` | 安全审计（只读） | `ro-snapshot` + 9 张 Trail of Bits 上游安全技能卡。 |
| **`research`** | 14 | `research::stanford-oval::storm::main` | 多阶段 / `--engine native` | 真上游 `STORMWikiRunner`（Phase 1 → 冻结证据 → Phase 2，14 引用，0 `~/.storm_local_cache`）。 |
| | 15 | `research::sakanaai::ai-scientist-v2::main` | 多阶段工作流 | 4 阶段科研流水线（`ideator -> experimenter -> writer -> reviewer(只读)`）。 |

---

## 6. 4/4 主流 Harness 支持与真机实测对齐汇总

详尽实测日志见 [docs/benchmarks/MACOS_LIVE_AB_REPORT.md](docs/benchmarks/MACOS_LIVE_AB_REPORT.md)（macOS ARM64 原生 Seatbelt + Docker Linux `bwrap`，真实 DeepSeek `deepseek-flash` API）：

| 真机实测项目 | 对照组 Arm A（裸跑原生上游 / 无隔离） | 实验组 Arm B（`agenv` 隔离执行） | 核心结论 |
|---|---|---|---|
| **4/4 Harness 多阶段 `agenv run agentless`** | — | **`agy` `83.90s`**（自动 Gemini 桥）· **`dsh` `146.78s`** · **`claude` `159.16s`** · **`codex` `286.38s`**（自动 Responses 桥） | 4/4 全通 Seatbelt，`tampered=[]`，零宿主机污染 |
| **5-Bug 多文件 SWE 基准套件** | **5/5 PASS**（5/5 原地改脏原仓库） | **5/5 PASS**（`Seatbelt`，`5/5` `tampered=[]`，`5/5` 原仓库零改动） | **100% 解决率完全对等 + 绝对防篡改与隔离** |
| **OpenEvolve 真上游引擎（`--engine native`）** | `PASS`，`25.14s`，`score=18,376.61` | **`PASS`，`20.79s`，`score=23,598.82`**（`evaluator.py` 冻结） | 分数更高、耗时更短、评估器防作弊 |
| **STORM 真上游引擎（`--engine native`）** | `PASS`，`224.80s`，`634w` | **`PASS`，`201.14s`，`14 citations`**（Phase 1 证据冻结，0 宿主机缓存） | 证据冻结防编造 + 零 `$HOME` 污染 |
| **ResearchBoost-Agent（4-Gate A-B-A）** | `PASS`，`38.41x`，`N1`，`$1.11` | `PASS`，`13.63x`，`N1`，**`$0.57`（省 48.7% 成本）**，26 文件冻结 | 同等级 `N1` 验收，费用减半 |
| **NVlabs/nanolize（Linux `bwrap`）** | `PASS`（`3/3`），`-66.34%` tokens | `PASS`（`3/3`），`-51.67%` tokens，4 角色防火墙，0 原仓库改动 | 4 角色防火墙完整保真 |
| **可组合 `agenv flow run` 全元语真机实跑** | — | **`PASS`（`72.18s`）**：`brainstorm` → `gate::freeze` → `[tool] loop(coder)` → 真实 `git diff` `[tool] hook`（`verifier`）→ `gate::verify` | 6 个自动 Checkpoint，原仓库 0 改动 |
| **二级 `workflow -> workflow` 共享 Worktree 串联** | — | **`PASS`（`446.03s`, Seatbelt）**：嵌套 `./sub-repair.flow.md` → 内置 4 阶段 `deep-code-review` → `gate::verify`（`7` 个 Checkpoint，改 `1` 文件 `+9/-7`） | 跨工作流接力链 + 冻结校验全通，原仓库 0 改动 |
| **`[tool] loop` + `when: tests_failed` + 真 `main_agent:` LLM 裁判 + Rollback** | — | **`PASS`（`161.05s` + `17.71s`）**：条件触发 `debugger`、只读 LLM 裁判同时裁定 `until` 与 `[tool] hook`、显式 `gate::rollback` 精确回退至 `diff_lines=0` | 确定性指标 + 真 LLM 裁判 + 自动回滚完整实测通过 |
| **轨道 A (`flow compile`) + 真外部 GitHub 自建 (`github:hukkin/tomli`)** | — | **`PASS`（`claude` + Seatbelt）**：主 Agent 读编译协议自主执行，并自动 `git ls-remote` 锁 SHA (`43a86ade...`) 脚手架/校验/建 `.venv`/运行 `verify::hukkin::tomli-checker::main` | 主 Agent 全自主编排与自建外部环境实测打通（5 项压力测试总计仅花 `0.84 CNY`） |
| **主 Agent 自建新 Agent Env 真机实测** | — | **`PASS`（`50s`, 6/6 步）**：读 `SKILL.md` → `recipe new` → 写 prompt → `validate` → `add` → `registry` → Seatbelt 运行 | 精准抓出 2/2 漏洞并自动脱敏，0 改源码 |

---

## 7. 快速上手

```bash
# 1. 安装与环境自检（零全局配置污染）
uv tool install /path/to/agenv
bash scripts/install.sh --check && agenv doctor --json

# 2. 为当前项目初始化 4 端主 Agent 引导（不碰 ~/.claude / ~/.codex / ~/.dsh / ~/.gemini）
agenv quickstart --target . --harness claude,agy,codex,dsh --json

# 3. 配置安全模型路由（仅存环境变量名，不落盘明文 Key）
agenv profile add live-flash --provider openai-compatible \
  --base-url https://api.deepseek.com --api-key-env DEEPSEEK_API_KEY \
  --fast deepseek-flash --balanced deepseek-flash --strong deepseek-flash
agenv profile use live-flash

# 4. 运行单角色 / 多阶段 DAG / 真上游引擎 / 可组合 Flow
agenv run deep-code-review --target . --task "审计鉴权模块"
agenv run openevolve --engine native --iterations 5 --target . --model-profile deepseek-test
agenv run storm --engine native --task "QuasarKV Architecture" --target . --model-profile deepseek-test
agenv flow render flows/dev-ship-loop.flow.md -o dev-ship-loop.html
agenv flow run flows/dev-ship-loop.flow.md --target . --task "完成功能实现并验证"

# 5. 一键自建或封装新外部仓库 Agent 环境
agenv recipe new sql-auditor --kind verify --readonly --install --json
agenv recipe new my-agent --kind optimize --from-repo github:org/repo --install --json
agenv recipe validate ./recipes/my-agent --json
```

---

## 8. 安全边界与更多文档

- **安全模型与边界说明**：[SECURITY.md](SECURITY.md)（`agenv exec` 内核沙盒 + `agenv freeze/verify` SHA-256 兜底）
- **交互式架构文档站**：[https://aziily.github.io/agenv/](https://aziily.github.io/agenv/)（本地预览：`python3 -m http.server 8000 --directory site`）
- **快速上手与 4 端一句话提示词**：[QUICKSTART.md](QUICKSTART.md)
- **扩展新 Harness 适配器**：[docs/ADAPTER_GUIDE.md](docs/ADAPTER_GUIDE.md)
- **贡献与本地开发**：[CONTRIBUTING.md](CONTRIBUTING.md) · [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)
