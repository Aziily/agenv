# agenv

面向专业 AI 编程工作流的 Conda 式隔离环境与原生子代理运行时——在临时 Worktree 中运行开源专业 Agent 仓库，配宿主机 SHA-256 验签、零全局 dotfile 修改、平直主会话上下文。

[English](README.md) | [简体中文](README_CN.md)

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](pyproject.toml)
[![Platforms: Linux | macOS](https://img.shields.io/badge/platforms-Linux%20%7C%20macOS-brightgreen.svg)](SECURITY.md)
[![Interactive Docs](https://img.shields.io/badge/docs-Interactive%20Site-6366f1.svg)](https://aziily.github.io/agenv/)
[![Benchmarks: 188 Live Runs](https://img.shields.io/badge/benchmarks-188%20Live%20Runs-059669.svg)](docs/benchmarks/BENCHMARKS.md)
[![Roadmap](https://img.shields.io/badge/roadmap-v0.2.x-10b981.svg)](docs/ROADMAP.md)

---

## 架构总览与 38 秒演示

<p align="center">
  <img src="docs/assets/agenv-hero-flow.svg" alt="agenv 架构流程：Harness 接入隔离环境、临时 Worktree、OS 沙盒与 SHA-256 门禁、上游工作流及验签 Diff 回流" width="100%" />
</p>

<p align="center">
  <a href="https://aziily.github.io/agenv/#launch-demo">
    <img src="site/assets/agenv-launch-poster.png" alt="在文档站观看 38 秒 1080p agenv 演示视频" width="88%" />
  </a>
</p>

<p align="center">
  <a href="https://aziily.github.io/agenv/#launch-demo"><strong>▶ 观看 38 秒演示（1080p）</strong></a>
  &nbsp;·&nbsp;
  <a href="https://aziily.github.io/agenv/"><strong>文档站与工作流画布</strong></a>
  &nbsp;·&nbsp;
  <a href="docs/benchmarks/BENCHMARKS.md"><strong>188 轮实测数据</strong></a>
  &nbsp;·&nbsp;
  <a href="docs/ARCHITECTURE.md"><strong>架构指南</strong></a>
</p>

> 本地离线预览静态站点和 1080p 视频（`site/assets/agenv-launch-demo.mp4`）：`python3 -m http.server 8000 --directory site`。

---

## 最新动态与路线图

- **[2026-12-17]** 完成 **188 轮实测 + 3 项上游原生验真**（[`benchmark_results_20261217.json`](docs/benchmarks/benchmark_results_20261217.json)），补充同模型（`deepseek-flash`）真实三方对照（官方上游仓库 vs `agenv` 子代理 vs Direct Prompt），覆盖 `NVlabs/nanolize`（8/8 Table-1 仓，对比官方 51 工具插件峰值上下文 `-89.0%`、总 Token `-48.0%`）、`ResearchBoost-Agent`（6 任务 × 2 轮）与 `codelion/openevolve`（3 任务 × 3 轮）。
- **[2026-12-15]** 合入 4 项运行时开销优化（一步 `agenv prepare --freeze`、1,500 字符 `BOOT.md`、结构化 RO->RW 交接、配方级 `max_turns`），`Agentless` 中位耗时降 `-44.3%`（`156.2s -> 87.0s`），大仓总 Token 最高降 `-82.6%`。
- **[2026-12-14]** 上线 3 元语 `FLOW.md` 组合（`[agent]`、`[workflow]`、`[tool]` `loop`/`hook`/`gate::*`）与离线 Draw.io HTML 双向编译（`agenv flow render` / `decompile`）。
- **[2026-12-10]** 发布 `v0.1.0`：`$AGENV_HOME/envs/` 隔离环境、4 端原生适配器、11 个内置配方 + `serena` 工具包，以及 `agenv.project.toml` + `agenv.lock.json` 锁文件。

**路线图（`v0.2.x`）** *（完整列表见 [docs/ROADMAP.md](docs/ROADMAP.md)；`agenv` 聚焦专业能力型工作流，目前没有包装通用编程 Agent 的计划）*：
- [ ] **新 Harness 适配器**：`Cursor` 与 `OpenCode`
- [ ] **注册表与 PyPI `0.2.x`**：env 级 MCP 注册表（`tools/`）、`FLOW.md` 并行分支、GitHub Actions OIDC 签名发布

---

## 核心设计与 188 轮实测证据

直接在主编程会话里跑重型专业开源仓库（`NVlabs/nanolize`、`ResearchBoost-Agent`、`OpenEvolve`、`Agentless`、`trailofbits/skills`）通常会遇到三个具体问题：全仓读取与 50+ 工具插件撑爆上下文窗口、试错原地改脏大量文件（本次实测官方与 Direct 组累计改脏 `374` 个文件）、测试集或评测脚本缺少宿主机防篡改保护。

`agenv`（`pydantic` + `typer`，无守护进程，不自研 LLM 循环）把每个专业工具装进独立的 `$AGENV_HOME/envs/`，通过宿主原生子代理在临时 Worktree 里执行，并在 `git apply` 前由宿主机侧校验 SHA-256。以下 188 轮实测全部使用 `deepseek-flash`，同时如实给出**主会话峰值上下文**和**总 Token（主会话 + 子代理，输入 + 输出）**（[完整 JSON](docs/benchmarks/benchmark_results_20261217.json)）。

### Part 1 · 上下文隔离与诚实的 Token 开销

![Part 1：上下文隔离与诚实的 Token 账本](docs/benchmarks/figures/01_context_isolation.svg)

在 10 个真实 Python 开源仓库（`1.8k -> 128.5k` tokens，`70.7x` 规模跨度，覆盖 8/8 纯 Python `NVlabs/nanolize` Table-1 仓库）上：

- **主会话上下文保持平直**：Direct Prompt 在 `tqdm` 上飙升到 `184.6k`，在 `packaging` 上达到 `121.9k` 并改挂了测试（`9/10` 通过，`105` 脏文件）；在主会话直接加载官方 `nanolize` 51 工具插件会把主峰值推到中位 `133.4k`（`click` 最高 `239.1k`）。`agenv` 把主峰值压平在 **`13.8k` 中位**（`13.0k–25.5k`，相比 Direct **`-77.3%`**、相比官方插件 **`-89.0%`**，`tqdm` 上达 `-91.6%`），**`10/10` 全通过**，**`0` 脏文件**。
- **诚实的总 Token 账本（主会话 + 子代理）**：将 `nanolize` 的 51 个 MCP 工具隔离到子代理后，总 Token 比直接加载官方插件还少了 **`-48.0%`**（8 个 Table-1 仓中位 `1.43M` vs `2.75M`）。对比裸跑 Direct Prompt（无插件、原地修改），子代理因重新读文件会有额外总 Token 开销：10 仓中位 `1.24M` vs `0.56M`（Direct 在 `packaging` 失败），`ResearchBoost-Agent` 上为 `231k` vs 官方 `148k` / Direct `134k`。

### Part 2 · 上游一致性 — 公平三方对照（官方仓库 vs `agenv` 子代理 vs Direct）

![Part 2：deepseek-flash 同模型三方对照](docs/benchmarks/figures/02_upstream_3way.svg)

把上游专业仓库隔离进子代理，可以在不让重型插件 Schema 拖垮主会话的前提下复现上游效果。三组在相同任务、相同 `deepseek-flash` 模型下实测（数据来自 [`benchmark_results_20261217.json`](docs/benchmarks/benchmark_results_20261217.json) 的 `three_way_summary`）：

| 上游项目与测试范围 | 指标 | 官方上游仓库 | `agenv` 子代理 | Direct Prompt |
|---|---|---|---|---|
| **`NVlabs/nanolize`**<br/>8/8 Table-1 纯 Python 仓<br/>*（论文：`-47.1%` 中位 / `-46.5%` 均值）* | 压缩率（中位）/ 通过<br/>主会话峰值（中位 / 最大）<br/>总 Token（中位）<br/>脏文件 / 主会话 MCP 注入 | `-45.5%` · `8/8`<br/>`133.4k` / `239.1k`<br/>`2.75M`<br/>`86` 脏 · `51` MCP | **`-52.0%`** · **`8/8`**<br/>**`14.7k`** / **`25.5k`**<br/>**`1.43M`**（较官方 `-48.0%`）<br/>**`0`** 脏 · **`0`** MCP | `-45.7%` · `7/8` *（`packaging` 挂单测）*<br/>`80.2k` / `184.6k`<br/>`0.93M`<br/>`96` 脏 · `0` MCP |
| **`ResearchBoost-Agent`**<br/>6 任务 × 2 轮（真 `verify_rba_accept_gate`） | 跨任务中位加速比<br/>主会话峰值（中位）<br/>总 Token（中位）<br/>脏文件 / `formulation/` | **`574.6x`** *（原地运行）*<br/>`25.2k`<br/>`148k`<br/>`28` 脏 · 未剥离 | `328.5x` *（已剥离 `formulation/`）*<br/>**`17.1k`**<br/>`231k`<br/>**`0`** 脏 · 物理剥离 | `193.3x`<br/>`23.5k`<br/>`134k`<br/>`20` 脏 · 未剥离 |
| **`codelion/openevolve`**<br/>3 任务 × 3 轮（`openevolve-run`） | 中位得分 / 验签<br/>主会话峰值（中位）<br/>总 Token（中位）<br/>脏文件 / 中位耗时 | `38.1` · `3/3`* *（无门禁）*<br/>`4.5k`<br/>`26k`<br/>`6` 脏 · `42.9s` | **`50.5`** · `2/3` PASS* *（Fail-Closed）*<br/>**`0`**（引擎 `4.4k`）<br/>`31k`<br/>**`0`** 脏 · `53.6s` | **`82.1`** · `3/3`<br/>`40.0k`<br/>**`516k`**（`17x` Token）<br/>`3` 脏 · `145.9s` |

*权衡与边界说明：*
- **`nanolize` 在 macOS 上**：`bwrap` 依赖 Linux 内核 namespace；在没有 Linux 或 Docker daemon 的 macOS 上无法拉起官方 4 角色无交互 `bwrap` 执行器，因此官方组在主会话中直接加载 `.claude-plugin` 与 51 工具 MCP 运行（我们在 Linux Docker 中另跑了 6 轮 `bwrap`，全部 `0` 脏文件）。
- **`ResearchBoost-Agent`**：官方组原地运行，无 Worktree 隔离、未物理剥离 `formulation/`、无宿主机 SHA-256 校验；另官方构建夹具时的 CPU 并发负载略抬高了 `baseline_ms`，各任务绝对内核耗时（`final_ms`）详见 [docs/benchmarks/BENCHMARKS.md](docs/benchmarks/BENCHMARKS.md)。
- **`openevolve`**：在 `oe_knn_pairwise` 上，`deepseek-flash` 于官方 CLI 与 `agenv` 原生模式中均撞到 4,096 Token 输出上限（`rc=1`、`30.6k` Token）：官方 CLI 无 Fail-Closed 门禁，留下脏配置与 `openevolve_out/`（原基线分 `20.0`）；`agenv` 干净失败退出（`verify=FAIL`、`0` 脏文件）。Direct 交互式循环拿到最高分（`82.1`），但消耗了约 `17x` 的总 Token（`516k` vs `31k`）和 `2.7x` 耗时。

### Part 3 · 可组合工作流（`FLOW.md`）

![Part 3：多阶段 FLOW.md 组合流水线](docs/benchmarks/figures/03_flow_composition.svg)

`FLOW.md` 在**同一个临时 Worktree** 上用 3 个原语串联多个专业工作流：
- `[agent] <coord>` — 独立单角色子代理，自带 `.venv`、shims 与私有 `[[mcp]]`。
- `[workflow] <coord | ./sub.flow.md>` — 多阶段配方或嵌套子流。
- `[tool]` — `loop (max=N, until: ...)`、`hook (on: after_step|after_loop_iter, when: diff_lines >= N)` 以及零 LLM 的宿主机门禁 `gate::freeze` / `gate::verify` / `gate::checkpoint` / `gate::rollback`。

| 测试套件 | 对比组 | 联合目标达成 | 中位加速 | 中位精简 | 主会话峰值 | 总 Token | 脏文件 | 中位耗时 |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| **Part A · 紧凑包**（`6` 个 `~5k`-tok 包 × `4` 组） | `Speed Only` (RBA) | `0 / 6` | `127.8x` | `-6.1%` | `14.2k` | `121k` | `0` | `43.0s` |
| | `Shrink Only` (Nanolize) | `0 / 6` | `0.65x` | `-59.4%` | `14.4k` | `150k` | `0` | `68.1s` |
| | `Direct Combined`（原地） | `6 / 6` | **`153.0x`** | **`-65.7%`** | `25.5k` | **`74k`** | `42` | **`28.5s`** |
| | `agenv FLOW`（2 阶段） | `6 / 6` | `112.7x` | `-58.6%` | **`17.3k`** | `358k` | **`0`** | `135.3s` |
| **Part C · 真实服务**（`4` 个 `~24k`-tok、20 文件：`安全 -> 加速 -> 精简`） | `Direct Combined`（原地） | `4 / 4` | `54.1x` | `-82.7%` | `32.5k` | **`200k`** | `67` | **`35.6s`** |
| | **`agenv` 3 阶段 `FLOW.md`** | **`4 / 4`** | **`170.2x`**（快 `3.15x`） | **`-83.6%`** | **`18.7k`**（`-42.3%`） | `402k` | **`0`** | `104.1s` |

单一专业 Agent 无法同时满足耦合目标（`0/6`）。在 `~5k` Token 的小包上，单条 `Direct Combined` 提示词能塞进一个窗口且更快（但改脏 `42` 个文件）。当规模上升到 `~24k` Token、20 文件、3 个耦合约束时，通过检查点将安全修复、性能加速与代码精简拆成 3 个干净子代理，加速比超过 Direct `3.15x`（`170.2x` vs `54.1x`）、主峰值降 `-42.3%` 且 `0` 脏文件；代价是串行多阶段带来约 `2x` 总 Token（`402k` vs `200k`）与更长墙钟耗时（`104.1s` vs `35.6s`）。

### Part 4 · 隔离与子代理编排机制

![Part 4：环境隔离与子代理编排机制](docs/benchmarks/figures/04_isolation_and_orchestration.svg)

同一份声明式 `agenv.toml` 会按需编译为 Claude Code（`Agent`）、Codex CLI（`spawn_agent`）、DeepSeek Harness（`subagent`）和 Antigravity（`invoke_subagent`）的原生子代理，且不触碰 `~/.claude`、`~/.codex`、`~/.dsh` 或 `~/.gemini`（细节见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)）。

单次执行的底层链路如下：
1. **隔离环境仓库（`$AGENV_HOME/envs/` + `/store/`）**：通过 40 位 Git SHA（`upstream.lock`）锁定上游源码，创建独立 `.venv` 与 CLI shims，项目级 `[[mcp]]` 配置采用 `0600` 备份并在退出时无损恢复。
2. **临时工作树与历史封存**：切出独立 `git-worktree`（或 `ro-snapshot`），物理移除 `hidden_paths` 并封存 git 历史（`seal_workspace_for_hidden_paths`）阻断 `git show` 泄密，在宿主原生 OS 沙盒（macOS Seatbelt `6/6` 拦截 / Linux `bwrap` / Docker Cleanroom `0` 泄露）内运行。
3. **干净子代理与宿主机 SHA-256 门禁**：按角色只读属性分派 `agenv-runner-ro` / `agenv-runner` 并限制 `max_turns`；在零 API Key 白名单环境运行 `verify_command` 前，`agenv verify` 用 `os.O_NOFOLLOW` 复核全部冻结文件，任何 1 字节篡改直接退出码 `5`（`FAIL_TAMPERED`，对抗测试 `5/5` 全拦截）。
4. **检查点与 Fail-Closed 合入**：`FLOW.md` 每阶段落盘 git checkpoint，验签失败即回滚；`agenv apply` 仅对 `PASS` 结果执行 `git apply --check --binary` 后合入。

---

## 安装与快速上手

### 安装

```bash
pip install agenv                                  # 或: uv tool install agenv
# 源码安装:
# uv tool install git+https://github.com/Aziily/agenv.git

agenv doctor --json
agenv install nanolize --dry-run
agenv install serena --dry-run
```

### 3 步运行

```bash
# 1. 写入项目级 Bootloader（不改 ~/.claude、~/.codex、~/.dsh、~/.gemini）
agenv quickstart --target . --harness claude,agy,codex,dsh --json

# 2. 在临时 Worktree 中运行工作流或 FLOW.md
agenv run deep-code-review --target . --task "审计鉴权模块"
agenv flow run flows/dev-ship-loop.flow.md --target . --task "完成功能实现并验证"

# 3. 预览并合入已通过验签的补丁
agenv apply <run_id> --check
agenv apply <run_id> --branch feat/verified-change
```

### 一句话上手（Start in 1 Prompt）

直接贴给 Claude Code（`claude`）、Codex CLI（`codex`）、DeepSeek Harness（`dsh`）或 Antigravity（`agy`）：

```text
请在当前项目以零全局污染方式配置并运行 agenv（不要修改 ~/.claude、~/.codex、~/.dsh、~/.gemini）：先执行 `agenv quickstart --target . --harness auto --json`，查看 `agenv playbook agentless`，用 `agenv prepare agentless::localizer --target . --freeze --json` 一步准备并冻结测试，按剧本派发隔离的 `agenv-runner-ro` -> `agenv-runner`，最后执行 `agenv verify <run_id> --json` 与 `agenv finish <run_id> --cleanup --json`。
```

<details>
<summary>模型路由 Profile、真上游引擎、HTML 画布与谱系派生</summary>

```bash
# 无明文密钥的模型路由 Profile（只保存环境变量名）
agenv profile add live-flash --provider openai-compatible \
  --base-url https://api.deepseek.com --api-key-env DEEPSEEK_API_KEY \
  --fast deepseek-flash --balanced deepseek-flash --strong deepseek-flash
agenv profile use live-flash

# 驱动真上游引擎或渲染离线 Draw.io HTML 画布
agenv run openevolve --engine native --iterations 5 --target . --model-profile live-flash
agenv flow render flows/dev-ship-loop.flow.md -o dev-ship-loop.html

# 浏览注册表、创建配方或派生分支并检查漂移
agenv registry --json
agenv recipe new my-upstream --kind optimize --from-repo github:org/repo --install --json
agenv derive optimize::dagroup-pku::researchboost::main --branch my-domain --overlay-notes "自定义优化"
agenv lineage --json && agenv sync-check --strict --json
```

</details>

### 常用命令（全部支持 `--json`）

| 分组 | 命令 |
|---|---|
| **核心工作流** | `agenv install <pkg>` · `agenv uninstall <pkg>` · `agenv quickstart` · `agenv env` · `agenv run <ref>` · `agenv flow` · `agenv apply <run_id>` |
| **目录与谱系** | `agenv registry` · `agenv playbook <ref>` · `agenv roles <ref>` · `agenv recipe new/validate/add/list/rm` · `agenv derive` · `agenv lineage` · `agenv sync-check` · `agenv rebase` |
| **项目与配置** | `agenv project init` · `agenv sync [--frozen]` · `agenv profile add/list/use/check/rm` · `agenv init` · `agenv doctor` · `agenv status` |
| **底层原语与桥接** | `agenv prepare` · `agenv mount` · `agenv freeze` · `agenv exec` · `agenv verify` · `agenv inspect-run` · `agenv finish --cleanup` · `agenv bridge responses\|gemini` · `agenv wrap` |

---

## 目录结构、工程标准与贡献

```text
agenv/
├── src/agenv/          # Python 3.11+ 核心（adapters/、bridges/、flow/、runner、workspace、fidelity）
├── recipes/<name>/     # 声明式配方（agenv.toml、upstream.lock、install.sh、workflow.md、prompts/）
├── tools/<name>/       # env 级 MCP 工具包（tools/serena/）
├── flows/              # 可组合 .flow.md 流水线
├── docs/               # ARCHITECTURE.md、ROADMAP.md、ADAPTER_GUIDE.md、DEVELOPMENT.md、benchmarks/
├── site/               # 静态文档站与工作流画布
└── tests/              # 离线单测/集成测试 + 隔离 E2E 套件
```

Issue 与 PR 按 4 条轨道管理（见 [CONTRIBUTING.md](CONTRIBUTING.md) 与 [PR 模板](.github/PULL_REQUEST_TEMPLATE.md)）：

| 轨道 | Issue 模板 | Commit 前缀 | 门禁要求 |
|---|---|---|---|
| **`bug`** | [Bug Report](.github/ISSUE_TEMPLATE/bug_report.yml) | — | 脱敏 `agenv doctor --json`、OS/Harness 版本、最小复现、无密钥。 |
| **`fix`** | 关联 `[Bug]` | `fix(<scope>): ...` | 补充回归测试 + `ruff check .` + 离线 `pytest` 全绿。 |
| **`feat`** | [Feature Request](.github/ISSUE_TEMPLATE/feature_request.yml) | `feat(<scope>): ...` | 零全局 dotfile 修改、原生子代理优先、单测与文档同步。 |
| **`export`** | [Agent Export](.github/ISSUE_TEMPLATE/agent_export.yml) | `export(<agent>): ...` | 纯声明式包（`agenv.toml`、40 位 `upstream.lock`、`install.sh`、`workflow.md`、`prompts/`）、分角色 `max_turns`、`agenv recipe validate` + `agenv sync-check --strict`（不在 `src/agenv/integrations/` 加单仓胶水）。 |

```bash
# 离线开发自检（零 API 成本）
uv sync --dev
uv run ruff check .
uv run pytest -m "not live_llm and not docker_cleanroom" -q
```

---

## 内置包目录

11 个内置配方（`recipes/`）+ 1 个 env 级 MCP 工具包（`tools/serena`），上游仓库均锁定 40 位 Git SHA：

| 领域 | 规范坐标 | 上游 / 来源 | 说明 |
|---|---|---|---|
| `plan` | `plan::local::brainstorm::main` | 本地原子 `[agent]`（只读） | 隔离 Worktree 内只读架构规划。 |
| `build` | `build::local::coder::main` | 本地原子 `[agent]`（可写） | 最小改动实现，`tests/**` SHA-256 锁定。 |
| `build` | `build::local::debugger::main` | 本地原子 `[agent]`（可写） | 冻结测试下的根因定位与修复。 |
| `build` | `build::openautocoder::agentless::main` | `OpenAutoCoder/Agentless`（`5ce5888b`） | `localizer[RO] -> repairer[RW] -> validator[RO]`，10/10 真实 OSS Bug。 |
| `optimize` | `optimize::dagroup-pku::researchboost::main` | `DAGroup-PKU/ResearchBoost-Agent`（`f55512ba`） | 6 张 `SKILL.md` 卡 + `numerics/`，剥离 `formulation/`，`verify_rba_accept_gate`。 |
| `optimize` | `optimize::local::researchboost::asm-opt` | 派生分支（`researchboost::asm-opt`） | x86-64 AVX2+FMA（`34.9x`）与 Apple Silicon NEON（`12.6x`）特化与谱系检查。 |
| `optimize` | `optimize::nvlabs::nanolize::main` | `NVlabs/nanolize`（`7924214e`） | 隔离 CLI shim + 51 工具运行级 MCP + `0600` 凭证（中位 `-52.0%`，10/10 仓）。 |
| `optimize` | `optimize::codelion::openevolve::main` | `codelion/openevolve`（`a183518d`） | `--engine native` MAP-Elites + `evaluator.py` SHA-256 锁定。 |
| `verify` | `verify::local::verifier::main` | 本地原子 `[agent]`（只读） | 独立只读 Diff/测试验收与 `FLOW.md` `main_agent:` 裁判。 |
| `verify` | `verify::local::deep-code-review::main` | 本地 3 角色 `[workflow]` | `triage[RO] -> reviewer[RO] -> fixer[RW] -> reviewer[RO]`，冻结测试集。 |
| `verify` | `verify::trailofbits::trailofbits-skills::main` | `trailofbits/skills`（`c8b88217`） | 9 张安全 `SKILL.md` 卡跨端编译，`ro-snapshot` 只读审计（`F1 = 1.00`）。 |
| `tools` | `code-nav::oraios::serena::main`（`tools/serena`） | `oraios/serena`（`09b14b9b`） | 21 工具 LSP MCP 包，隔离 `SERENA_HOME` 并无损还原配置。 |

### 文档与协议

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) · [docs/ROADMAP.md](docs/ROADMAP.md) · [docs/benchmarks/BENCHMARKS.md](docs/benchmarks/BENCHMARKS.md) · [`benchmark_results_20261217.json`](docs/benchmarks/benchmark_results_20261217.json)
- [QUICKSTART.md](QUICKSTART.md) · [docs/ADAPTER_GUIDE.md](docs/ADAPTER_GUIDE.md) · [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)
- [CONTRIBUTING.md](CONTRIBUTING.md) · [SECURITY.md](SECURITY.md) · [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) · [CHANGELOG.md](CHANGELOG.md)
- 文档站：[https://aziily.github.io/agenv/](https://aziily.github.io/agenv/) · 协议：[MIT](LICENSE)
