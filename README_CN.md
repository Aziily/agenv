# agpkg

面向专业 AI 编程工作流的 Conda 式隔离环境与原生子代理运行时——在临时 Worktree 中运行开源专业 Agent 仓库，配宿主机 SHA-256 验签、零全局 dotfile 修改、平直主会话上下文。

[English](README.md) | [简体中文](README_CN.md)

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](pyproject.toml)
[![Platforms: Linux | macOS](https://img.shields.io/badge/platforms-Linux%20%7C%20macOS-brightgreen.svg)](SECURITY.md)
[![Interactive Docs](https://img.shields.io/badge/docs-Interactive%20Site-6366f1.svg)](https://aziily.github.io/agpkg/)
[![Benchmarks: 257 Live Runs](https://img.shields.io/badge/benchmarks-257%20Live%20Runs-059669.svg)](docs/benchmarks/BENCHMARKS.md)
[![Roadmap](https://img.shields.io/badge/roadmap-v0.2.x-10b981.svg)](docs/ROADMAP.md)

---

## 架构总览与 38 秒演示

<p align="center">
  <img src="docs/assets/agpkg-overview.svg" alt="agpkg 总览：Host Session（O(1) 上下文 · 0 MCP）-> Env + Sandbox（Worktree · Seatbelt/bwrap）-> Verified Patch（SHA-256 · 0 残留）" width="100%" />
</p>

<p align="center">
  <a href="https://aziily.github.io/agpkg/#launch-demo">
    <img src="site/assets/agpkg-launch-poster.png" alt="在文档站观看 38 秒 1080p agpkg 演示视频" width="88%" />
  </a>
</p>

<p align="center">
  <a href="https://aziily.github.io/agpkg/#launch-demo"><strong>▶ 观看 38 秒演示（1080p）</strong></a>
  &nbsp;·&nbsp;
  <a href="https://aziily.github.io/agpkg/"><strong>文档站与工作流画布</strong></a>
  &nbsp;·&nbsp;
  <a href="docs/benchmarks/BENCHMARKS.md"><strong>257 轮实测数据</strong></a>
  &nbsp;·&nbsp;
  <a href="docs/ARCHITECTURE.md"><strong>架构指南</strong></a>
</p>

> 本地离线预览静态站点和 1080p 视频（`site/assets/agpkg-launch-demo.mp4`）：`python3 -m http.server 8000 --directory site`。

---

## 最新动态与路线图

- **[2026-12-19]** 新增与上游 **`NVlabs/nanolize` v1.1 `nano-coding` Skill**（`a642134`，`nano-skill/nano-coding/SKILL.md`）的同模型实测对照（`deepseek-flash`，5 个仓 `1.8k -> 128.6k` tokens，[`nanolize_v1_1_skill_comparison_20261218.json`](docs/benchmarks/nanolize_v1_1_skill_comparison_20261218.json)）：`agpkg` 隔离子代理工作流取得中位 **`-38.19%` vs `-18.34%`**（精简深 `2.08x`）、主峰值低 **`6.3x`**（`13.9k` vs `87.6k`）、总 Token 反省 **`-35.5%`**（`1.61M` vs `2.50M`）且验签前原仓改动 **`0` vs `56` 文件**（均 `5/5` 通过）。同步重构 [文档站](https://aziily.github.io/agpkg/) 与 38s 1080p 演示视频为默认亮色、多端适配的产品介绍页。
- **[2026-12-18]** 完成 **257 轮实测 + 3 项上游原生验真**（[`benchmark_results_20261218.json`](docs/benchmarks/benchmark_results_20261218.json)），将同模型（`deepseek-flash`）公平三方对照（官方上游 vs `agpkg` 子代理 vs Direct Prompt，93 轮 / 每组 31 轮）扩展至**全部 6 个外部上游**（`NVlabs/nanolize`、`ResearchBoost-Agent`、`codelion/openevolve`、`OpenAutoCoder/Agentless`、`trailofbits/skills`、`oraios/serena`），采用 100 次空闲 CPU 串行内核计时，并拆清卫生指标（工具残留与失败编辑 `0` vs `30`/`17`、主会话 MCP/插件注入 `0` vs `83`、验签前原仓改动 `0/31` vs `27/31`）。同时修复了评测中暴露的 `src/agpkg/integrations/openevolve.py` `max_tokens` 硬编码（`4096 -> 16384`，支持 `AGPKG_OPENEVOLVE_MAX_TOKENS` 覆盖）。
- **[2026-12-15]** 合入 4 项运行时开销优化（一步 `agpkg prepare --freeze`、1,500 字符 `BOOT.md`、结构化 RO->RW 交接、配方级 `max_turns`），`Agentless` 中位耗时降 `-44.3%`（`156.2s -> 87.0s`），大仓总 Token 最高降 `-82.6%`。
- **[2026-12-14]** 上线 3 元语 `FLOW.md` 组合（`[agent]`、`[workflow]`、`[tool]` `loop`/`hook`/`gate::*`）与离线 Draw.io HTML 双向编译（`agpkg flow render` / `decompile`）。
- **[2026-12-10]** 发布 `v0.1.0`：`$AGPKG_HOME/envs/` 隔离环境、4 端原生适配器、11 个内置配方 + `serena` 工具包，以及 `agpkg.project.toml` + `agpkg.lock.json` 锁文件。

**路线图（`v0.2.x`）** *（完整列表见 [docs/ROADMAP.md](docs/ROADMAP.md)；`agpkg` 聚焦专业能力型工作流，目前没有包装通用编程 Agent 的计划）*：
- [ ] **新 Harness 适配器**：`Cursor` 与 `OpenCode`
- [ ] **注册表与 PyPI `0.2.x`**：env 级 MCP 注册表（`tools/`）、`FLOW.md` 并行分支、GitHub Actions OIDC 签名发布

---

## 核心设计与 257 轮实测证据

直接在主编程会话里跑重型专业开源仓库（`NVlabs/nanolize`、`ResearchBoost-Agent`、`OpenEvolve`、`Agentless`、`trailofbits/skills`、`oraios/serena`）会遇到三个具体问题：全仓读取与 21–51 工具的 MCP/插件把上下文撑爆（官方组累计向主会话注入 `83` 个 MCP/插件项）、失败修改与工具缓存留下仓库残留（6 上游矩阵中官方组 `30` 处、Direct 组 `17` 处工具残留与失败编辑）、且 `27/31` 的官方与 Direct 运行在独立验签前就直接改动了原仓库。

`agpkg`（`pydantic` + `typer`，无守护进程，不自研 LLM 循环）把每个专业工具装进独立的 `$AGPKG_HOME/envs/`，通过宿主原生子代理在临时 Worktree 里执行，并在 `git apply` 前由宿主机侧校验 SHA-256。以下 257 轮实测全部使用 `deepseek-flash`，同时如实给出**主会话峰值上下文**、**总 Token（主会话 + 子代理）**、**工具残留与失败编辑**、**主会话 MCP/插件注入**及**验签前原仓改动**（[完整 JSON](docs/benchmarks/benchmark_results_20261218.json)）。

### Part 1 · 上下文隔离与诚实的 Token 开销

![Part 1：上下文隔离与诚实的 Token 账本](docs/benchmarks/figures/01_context_isolation.svg)

在 10 个真实 Python 开源仓库（`1.8k -> 128.5k` tokens，`70.7x` 规模跨度，覆盖 8/8 纯 Python `NVlabs/nanolize` Table-1 仓库）上：

- **主会话上下文保持平直**：Direct Prompt 在 `tqdm` 上飙升到 `184.6k`，并在 `packaging` 上失败（`9/10` 通过）：在 `packaging`（`128.5k` tokens）上，`Direct` 在 `121.9k` 上下文跑满 22 轮后以 `rc=1` 退出，导致 `pytest` 卡死 60s（`0` 通过、原地留下 `14` 处损坏编辑），而 `agpkg` 在 `13.8k` 上下文下仅用 `11.8s` 跑通全部 `5,495` 条测试（`0` 原仓改动）。在主会话直接加载官方 `nanolize` 51 工具插件会把主峰值推到中位 `133.4k`（`click` 最高 `239.1k`）。`agpkg` 把主峰值压平在 **`13.8k` 中位**（`13.0k–25.5k`，相比 Direct **`-77.3%`**、相比官方插件 **`-89.0%`**，`tqdm` 上达 `-91.6%`），**`10/10` 全通过**，**`0` 残留与失败编辑**（`0/10` 验签前原仓改动）。
- **诚实的总 Token 账本（主会话 + 子代理）**：把重型插件/技能包隔离到子代理后，总 Token 比官方插件更省——`nanolize` 8 个 Table-1 仓中位降 **`-48.0%`**（`1.43M` vs `2.75M`），`trailofbits/skills` 降 **`-37.3%`**（`197.5k` vs `314.9k`）。对比裸跑 Direct Prompt（无插件、原地修改），子代理因开启全新窗口重新读文件会有额外总 Token 开销：10 仓中位 `1.24M` vs `0.56M`（Direct 在 `packaging` 失败），`ResearchBoost-Agent` `123.7k` vs `55.5k`，`Agentless` `298.3k` vs `100.0k`。

### Part 2 · 上游一致性 — 公平三方对照（全部 6 个外部上游）

![Part 2：六维能力雷达与全部 6 个外部上游 deepseek-flash 同模型三方对照](docs/benchmarks/figures/02_upstream_radar.svg)

我们在同一模型（`deepseek-flash`）下对全部 6 个集成的外部上游完成三方实测（官方上游 vs `agpkg` 子代理 vs Direct Prompt，共 `93` 轮公平三方对照 = 每组 `31` 轮；数据来自 [`benchmark_results_20261218.json`](docs/benchmarks/benchmark_results_20261218.json) 的 `six_upstream_three_way_summary`）。`ResearchBoost-Agent` 与 `OpenEvolve` 均使用**10 次预热 + 100 次空闲 CPU 串行内核计时**，共享统一固定 `baseline_ms`：

| 上游项目与范围 | 质量指标（`官方 / agpkg / Direct`） | 主会话峰值（`官方 / agpkg / Direct`） | 总 Token（`官方 / agpkg / Direct`） | 残留与注入（`官方 / agpkg / Direct`） | 验签前原仓改动 |
|---|---|---|---|---|---|
| **`NVlabs/nanolize`**<br/>8 个 Table-1 仓 *（论文 `-47.1%`）* | `-45.5%` / **`-52.0%`** / `-45.7%`（`7/8`） | `133.4k` / **`14.7k`** / `80.2k` | `2.75M` / **`1.43M`**（`-48%`） / `0.93M` | `1 · 51 MCP` / **`0 · 0`** / `14 · 0` | `8/8` / **`0/8`** / `8/8` |
| **`ResearchBoost-Agent`**<br/>6 核，10w+100r 空闲计时，`max_turns=16` | `372.2x`（`344.5x` 几何） / **`473.4x`**（`394.7x` 几何） / `532.0x`（`400.0x` 几何） | `17.6k` / **`13.5k`** / `15.6k` | `77.3k` / `123.7k` / `55.5k` | `3 · 0` / **`0 · 0`** / `2 · 0` | `6/6` / **`0/6`** / `6/6` |
| **`codelion/openevolve`**<br/>3 任务，8 轮，`max_tokens=32768`，10w+100r | `70.59 (18.40x)` / **`70.91 (18.73x)`** / `36.11 (2.00x)` | `4.6k` / **`0`** *（引擎 5.1k）* / `20.6k` | `94.5k` / `115.4k` / `140.1k` | `6 · 0` / **`0 · 0`** / `1 · 0` | `3/3` / **`0/3`** / `3/3` |
| **`OpenAutoCoder/Agentless`**<br/>6 个真实 OSS Bug，150s 上限 | `6/6` / `5/6 (1 TO, 0 改动)` / `6/6` | `22.1k` / **`16.7k`** / `22.1k` | `151.8k` / `298.3k` / `100.0k` | `0 · 0` / **`0 · 0`** / `0 · 0` | `6/6` / **`0/6`** / `6/6` |
| **`trailofbits/skills`**<br/>4 仓 14 漏洞，150s 上限 | `0.93 F1 (3 TO, 仅 Claude)` / **`0.92` 完成（`0.57` 全量，2 TO，4 端）** / `0.97 (1 诱饵误报)` | `40.6k` / **`16.0k`** / `16.3k` | `314.9k` / **`197.5k`**（`-37%`） / `51.9k` | `0 · 11 技能` / **`0 · 0`** / `0 · 0` | `0/4` / **`0/4`** / `0/4` |
| **`oraios/serena`**<br/>4 项语义重构，21 工具 LSP MCP，180s | `4/4 (110 LSP)` / `3/4 (118 LSP, 1 TO)` / `4/4 (0 LSP)` | `37.9k` / **`20.4k`** / `27.0k` | `255.0k` / `281.2k` / `110.7k` | `20 · 21 MCP` / **`0 · 0`** / `0 · 0` | `4/4` / **`0/4`** / `4/4` |
| **6 上游汇总** *（每组 31 轮）* | 完成任务效果持平；超时 Fail-Closed | **全 6 项平直 `0–20.4k`** | **对比重型插件降 `-48%` / `-37%`** | **`0 · 0` vs 官方 `30 · 83` / Direct `17 · 0`** | **`0/31` vs 官方与 Direct `27/31`** |

*权衡与边界说明：*
- **严格墙钟上限下的超时（Timeout）**：多阶段子代理交接会增加协调与启动开销，在对齐的 `150s`/`180s` 上限下出现部分超时：`Agentless` 1/6（`jinja_66587ce9`）、`trailofbits/skills` 2/4（`repo2_docfetch`、`repo4_devrunner`；官方组超时 3/4 但超时前已输出部分内联结果）、`serena` 1/4（`serena_03_return_type_refactor`）以及 `ResearchBoost` 3/6（超时前已写入更优内核，正确性仍 `6/6`）。由于 `agpkg` 严格 Fail-Closed，超时任务均留下 **`0` 原仓改动与 `0` 残留**。
- **对比裸跑 Direct 的总 Token 开销**：隔离子代理比官方重型插件更省总 Token（`nanolize` `-48.0%`、`trailofbits/skills` `-37.3%`），但对比无插件、原地修改的 Direct Prompt 总 Token 更高（`Agentless` `298.3k` vs `100.0k`、`ResearchBoost` `123.7k` vs `55.5k`、`serena` `281.2k` vs `110.7k`）。
- **`nanolize` v1.1 `nano-coding` Skill vs `agpkg` 子代理工作流（5 仓 `1.8k–128.6k` tok，`deepseek-flash`）**：上游 `NVlabs/nanolize` v1.1（`a642134`）新增了零 MCP 注入的 `nano-coding/SKILL.md`，消除 51 工具 MCP 膨胀且 `5/5` 通过。但在存量仓库精简场景下，Skill 仍在主会话内读源码（主峰值中位 `87.6k`、最高 `153.7k`）并在验签前直接修改原仓（`5/5` 仓共 `56` 文件；在 `packaging` 上还自发拉起 7 个无隔离内置子代理耗掉 `5.19M` Token 仅缩 `-31.1%`）。`agpkg` 隔离子代理工作流在 5/5 仓全部胜出：中位精简 **`-38.19%` vs `-18.34%`**（`2.08x`）、主峰值 **`13.9k` vs `87.6k`**（低 `6.3x`；4 仓四方重合集低 `7.9x`）、总 Token **`1.61M` vs `2.50M`**（降 `-35.5%`）、验签前原仓改动 **`0` vs `56`**（[逐仓明细](docs/benchmarks/BENCHMARKS.md#skill-vs-isolated-subagent-nvlabsnanolize-v11-nano-coding)）。`nano-coding` 适合作为日常新建代码的零配置常驻 Skill；存量多文件仓库的隔离重构更适合 `agpkg` 子代理工作流。
- **macOS `bwrap` 限制与 `openevolve` `max_tokens` 修复**：`bwrap` 依赖 Linux 内核 namespace，无 Linux/Docker 的 macOS 无法拉起 `nanolize` 官方 4 角色 `bwrap` 执行器（因此官方组直连 51 工具 `.claude-plugin`，另在 Linux Docker 跑了 6 轮 `bwrap` 均为 `0` 残留）。此外，实测暴露了 `src/agpkg/integrations/openevolve.py` 硬编码 `max_tokens: 4096` 导致 `deepseek-flash` 推理截断的真 Bug，现已修复为默认 `16384` 并支持 `AGPKG_OPENEVOLVE_MAX_TOKENS` 覆盖（本轮 8 轮公平测试以 `32768` 运行，`0` 次截断警告）。

### Part 3 · 可组合工作流（`FLOW.md`）

![Part 3：多阶段 FLOW.md 组合流水线](docs/benchmarks/figures/03_flow_composition.svg)

`FLOW.md` 在**同一个临时 Worktree** 上用 3 个原语串联多个专业工作流：
- `[agent] <coord>` — 独立单角色子代理，自带 `.venv`、shims 与私有 `[[mcp]]`。
- `[workflow] <coord | ./sub.flow.md>` — 多阶段配方或嵌套子流。
- `[tool]` — `loop (max=N, until: ...)`、`hook (on: after_step|after_loop_iter, when: diff_lines >= N)` 以及零 LLM 的宿主机门禁 `gate::freeze` / `gate::verify` / `gate::checkpoint` / `gate::rollback`。

| 测试套件 | 对比组 | 联合目标达成 | 中位加速 | 中位精简 | 主会话峰值 | 总 Token | 验签前原仓改动文件 | 中位耗时 |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| **Part A · 紧凑包**（`6` 个 `~5k`-tok 包 × `4` 组） | `Speed Only` (RBA) | `0 / 6` | `127.8x` | `-6.1%` | `14.2k` | `121k` | `0` | `43.0s` |
| | `Shrink Only` (Nanolize) | `0 / 6` | `0.65x` | `-59.4%` | `14.4k` | `150k` | `0` | `68.1s` |
| | `Direct Combined`（原地） | `6 / 6` | **`153.0x`** | **`-65.7%`** | `25.5k` | **`74k`** | `42`（`6/6` 改动） | **`28.5s`** |
| | `agpkg FLOW`（2 阶段） | `6 / 6` | `112.7x` | `-58.6%` | **`17.3k`** | `358k` | **`0`**（`0/6` 改动） | `135.3s` |
| **Part C · 真实服务**（`4` 个 `~24k`-tok、20 文件：`安全 -> 加速 -> 精简`） | `Direct Combined`（原地） | `4 / 4` | `54.1x` | `-82.7%` | `32.5k` | **`200k`** | `67`（`4/4` 改动） | **`35.6s`** |
| | **`agpkg` 3 阶段 `FLOW.md`** | **`4 / 4`** | **`170.2x`**（快 `3.15x`） | **`-83.6%`** | **`18.7k`**（`-42.3%`） | `402k` | **`0`**（`0/4` 改动） | `104.1s` |

单一专业 Agent 无法同时满足耦合目标（`0/6`）。在 `~5k` Token 的小包上，单条 `Direct Combined` 提示词能塞进一个窗口且更快（但在验签前原地改动了 `42` 个原仓文件）。当规模上升到 `~24k` Token、20 文件、3 个耦合约束时，通过检查点将安全修复、性能加速与代码精简拆成 3 个干净子代理，加速比超过 Direct `3.15x`（`170.2x` vs `54.1x`）、主峰值降 `-42.3%` 且 `0` 验签前原仓改动；代价是串行多阶段带来约 `2x` 总 Token（`402k` vs `200k`）与更长墙钟耗时（`104.1s` vs `35.6s`）。

### Part 4 · 隔离与子代理编排机制

![Part 4：agpkg 系统架构蓝图（Host Process、$AGPKG_HOME、OS 沙盒、宿主机 SHA-256 门禁与 FLOW.md 状态机）](docs/benchmarks/figures/04_architecture_blueprint.svg)

同一份声明式 `agpkg.toml` 会按需编译为 Claude Code（`Agent`）、Codex CLI（`spawn_agent`）、DeepSeek Harness（`subagent`）和 Antigravity（`invoke_subagent`）的原生子代理，且不触碰 `~/.claude`、`~/.codex`、`~/.dsh` 或 `~/.gemini`，全部 4 端实测均实现 `0` 残留与失败编辑、`0` 验签前原仓改动与 `0` 全局 dotfile 写入（细节见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)）。

单次执行的底层链路如下：
1. **隔离环境仓库（`$AGPKG_HOME/envs/` + `/store/`）**：通过 40 位 Git SHA（`upstream.lock`）锁定上游源码，创建独立 `.venv` 与 CLI shims，项目级 `[[mcp]]` 配置采用 `0600` 备份并在退出时无损恢复。
2. **临时工作树与历史封存**：切出独立 `git-worktree`（或 `ro-snapshot`），物理移除 `hidden_paths` 并封存 git 历史（`seal_workspace_for_hidden_paths`）阻断 `git show` 泄密，在宿主原生 OS 沙盒（macOS Seatbelt `6/6` 拦截 / Linux `bwrap` / Docker Cleanroom `0` 泄露）内运行。
3. **干净子代理与宿主机 SHA-256 门禁**：按角色只读属性分派 `agpkg-runner-ro` / `agpkg-runner` 并限制 `max_turns`；在零 API Key 白名单环境运行 `verify_command` 前，`agpkg verify` 用 `os.O_NOFOLLOW` 复核全部冻结文件，任何 1 字节篡改直接退出码 `5`（`FAIL_TAMPERED`，对抗测试 `5/5` 全拦截）。
4. **检查点与 Fail-Closed 合入**：`FLOW.md` 每阶段落盘 git checkpoint，验签失败即回滚；`agpkg apply` 仅对 `PASS` 结果执行 `git apply --check --binary` 后合入。

---

## 安装与快速上手

### 安装

```bash
pip install agpkg                                  # 或: uv tool install agpkg
# 源码安装:
# uv tool install git+https://github.com/Aziily/agpkg.git

agpkg doctor --json
agpkg install nanolize --dry-run
agpkg install serena --dry-run
```

### 3 步运行

```bash
# 1. 写入项目级 Bootloader（不改 ~/.claude、~/.codex、~/.dsh、~/.gemini）
agpkg quickstart --target . --harness claude,agy,codex,dsh --json

# 2. 在临时 Worktree 中运行工作流或 FLOW.md
agpkg run deep-code-review --target . --task "审计鉴权模块"
agpkg flow run flows/dev-ship-loop.flow.md --target . --task "完成功能实现并验证"

# 3. 预览并合入已通过验签的补丁
agpkg apply <run_id> --check
agpkg apply <run_id> --branch feat/verified-change
```

### 一句话上手（Start in 1 Prompt）

直接贴给 Claude Code（`claude`）、Codex CLI（`codex`）、DeepSeek Harness（`dsh`）或 Antigravity（`agy`）：

```text
请在当前项目以零全局污染方式配置并运行 agpkg（不要修改 ~/.claude、~/.codex、~/.dsh、~/.gemini）：先执行 `agpkg quickstart --target . --harness auto --json`，查看 `agpkg playbook agentless`，用 `agpkg prepare agentless::localizer --target . --freeze --json` 一步准备并冻结测试，按剧本派发隔离的 `agpkg-runner-ro` -> `agpkg-runner`，最后执行 `agpkg verify <run_id> --json` 与 `agpkg finish <run_id> --cleanup --json`。
```

<details>
<summary>模型路由 Profile、真上游引擎、HTML 画布与谱系派生</summary>

```bash
# 无明文密钥的模型路由 Profile（只保存环境变量名）
agpkg profile add live-flash --provider openai-compatible \
  --base-url https://api.deepseek.com --api-key-env DEEPSEEK_API_KEY \
  --fast deepseek-flash --balanced deepseek-flash --strong deepseek-flash
agpkg profile use live-flash

# 驱动真上游引擎或渲染离线 Draw.io HTML 画布
agpkg run openevolve --engine native --iterations 5 --target . --model-profile live-flash
agpkg flow render flows/dev-ship-loop.flow.md -o dev-ship-loop.html

# 浏览注册表、创建配方或派生分支并检查漂移
agpkg registry --json
agpkg recipe new my-upstream --kind optimize --from-repo github:org/repo --install --json
agpkg derive optimize::dagroup-pku::researchboost::main --branch my-domain --overlay-notes "自定义优化"
agpkg lineage --json && agpkg sync-check --strict --json
```

</details>

### 常用命令（全部支持 `--json`）

| 分组 | 命令 |
|---|---|
| **核心工作流** | `agpkg install <pkg>` · `agpkg uninstall <pkg>` · `agpkg quickstart` · `agpkg env` · `agpkg run <ref>` · `agpkg flow` · `agpkg apply <run_id>` |
| **目录与谱系** | `agpkg registry` · `agpkg playbook <ref>` · `agpkg roles <ref>` · `agpkg recipe new/validate/add/list/rm` · `agpkg derive` · `agpkg lineage` · `agpkg sync-check` · `agpkg rebase` |
| **项目与配置** | `agpkg project init` · `agpkg sync [--frozen]` · `agpkg profile add/list/use/check/rm` · `agpkg init` · `agpkg doctor` · `agpkg status` |
| **底层原语与桥接** | `agpkg prepare` · `agpkg mount` · `agpkg freeze` · `agpkg exec` · `agpkg verify` · `agpkg inspect-run` · `agpkg finish --cleanup` · `agpkg bridge responses\|gemini` · `agpkg wrap` |

---

## 目录结构、工程标准与贡献

```text
agpkg/
├── src/agpkg/          # Python 3.11+ 核心（adapters/、bridges/、flow/、runner、workspace、fidelity）
├── recipes/<name>/     # 声明式配方（agpkg.toml、upstream.lock、install.sh、workflow.md、prompts/）
├── tools/<name>/       # env 级 MCP 工具包（tools/serena/）
├── flows/              # 可组合 .flow.md 流水线
├── docs/               # ARCHITECTURE.md、ROADMAP.md、ADAPTER_GUIDE.md、DEVELOPMENT.md、benchmarks/
├── site/               # 静态文档站与工作流画布
└── tests/              # 离线单测/集成测试 + 隔离 E2E 套件
```

Issue 与 PR 按 4 条轨道管理（见 [CONTRIBUTING.md](CONTRIBUTING.md) 与 [PR 模板](.github/PULL_REQUEST_TEMPLATE.md)）：

| 轨道 | Issue 模板 | Commit 前缀 | 门禁要求 |
|---|---|---|---|
| **`bug`** | [Bug Report](.github/ISSUE_TEMPLATE/bug_report.yml) | — | 脱敏 `agpkg doctor --json`、OS/Harness 版本、最小复现、无密钥。 |
| **`fix`** | 关联 `[Bug]` | `fix(<scope>): ...` | 补充回归测试 + `ruff check .` + 离线 `pytest` 全绿。 |
| **`feat`** | [Feature Request](.github/ISSUE_TEMPLATE/feature_request.yml) | `feat(<scope>): ...` | 零全局 dotfile 修改、原生子代理优先、单测与文档同步。 |
| **`export`** | [Agent Export](.github/ISSUE_TEMPLATE/agent_export.yml) | `export(<agent>): ...` | 纯声明式包（`agpkg.toml`、40 位 `upstream.lock`、`install.sh`、`workflow.md`、`prompts/`）、分角色 `max_turns`、`agpkg recipe validate` + `agpkg sync-check --strict`（不在 `src/agpkg/integrations/` 加单仓胶水）。 |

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

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) · [docs/ROADMAP.md](docs/ROADMAP.md) · [docs/benchmarks/BENCHMARKS.md](docs/benchmarks/BENCHMARKS.md) · [`benchmark_results_20261218.json`](docs/benchmarks/benchmark_results_20261218.json)
- [QUICKSTART.md](QUICKSTART.md) · [docs/ADAPTER_GUIDE.md](docs/ADAPTER_GUIDE.md) · [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)
- [CONTRIBUTING.md](CONTRIBUTING.md) · [SECURITY.md](SECURITY.md) · [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) · [CHANGELOG.md](CHANGELOG.md)
- 文档站：[https://aziily.github.io/agpkg/](https://aziily.github.io/agpkg/) · 协议：[MIT](LICENSE)
