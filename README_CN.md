<p align="center">
  <a href="https://aziily.github.io/agpkg/">
    <img src="docs/assets/agpkg-hero-banner.svg" alt="agpkg — 面向编程智能体的隔离运行环境" width="100%" />
  </a>
</p>

<p align="center">
  <a href="README.md">English</a> · <strong>简体中文</strong>
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-0F172A.svg?style=flat-square" alt="License: MIT" /></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/Python-3.11%2B-009B72.svg?style=flat-square" alt="Python 3.11+" /></a>
  <a href="SECURITY.md"><img src="https://img.shields.io/badge/Platforms-Linux%20%7C%20macOS-4F46E5.svg?style=flat-square" alt="Platforms: Linux | macOS" /></a>
  <a href="docs/benchmarks/BENCHMARKS.md"><img src="https://img.shields.io/badge/Benchmarks-270%20Live%20Runs-059669.svg?style=flat-square" alt="Benchmarks: 270 Live Runs" /></a>
  <a href="SECURITY.md"><img src="https://img.shields.io/badge/Host%20Dotfiles-0%20Edits-334155.svg?style=flat-square" alt="Host Dotfiles: 0 Edits" /></a>
</p>

<p align="center">
  <a href="https://aziily.github.io/agpkg/"><strong>在线文档</strong></a> ·
  <a href="https://aziily.github.io/agpkg/#launch-demo"><strong>38 秒演示</strong></a> ·
  <a href="#基准测试"><strong>270 轮基准测试</strong></a> ·
  <a href="#系统架构"><strong>系统架构</strong></a> ·
  <a href="#快速上手"><strong>快速上手</strong></a>
</p>

<p align="center">
  通过现有编程工具的原生子代理（<code>claude</code>、<code>codex</code>、<code>dsh</code>、<code>agy</code>），在独立环境与临时 Git 工作树中运行专业工作流；合入原仓库前，由宿主机独立完成 SHA-256 与测试校验。
</p>

---

## 38 秒实机演示

<p align="center">
  <a href="https://aziily.github.io/agpkg/#launch-demo">
    <img src="site/assets/agpkg-launch-poster.png" alt="观看 38 秒 1080p agpkg 演示：主会话 -> 独立环境与临时工作树沙盒 -> 宿主机 SHA-256 校验与补丁合入" width="92%" />
  </a>
</p>

<p align="center">
  <sub>点击上方封面图，前往 <a href="https://aziily.github.io/agpkg/#launch-demo">agpkg 在线文档站</a> 播放 <strong>38 秒 1080p 演示视频</strong>（本地副本：<a href="site/assets/agpkg-launch-demo.mp4"><code>site/assets/agpkg-launch-demo.mp4</code></a>）。</sub>
</p>

---

## 快速上手

**前置条件：** 已有 Git 仓库、Python 3.11+，以及至少一个已配置的编程工具（`claude`、`codex`、`dsh` 或 `agy`）。

### 安装

```bash
uv tool install git+https://github.com/Aziily/agpkg.git
agpkg doctor --json
```

以下 **命令行方式** 与 **复制一段提示词开始** 两种路径二选一即可（并非前后串联步骤）。

### 方式 A · 命令行运行（3 步）

```bash
# 1. 初始化当前仓库（仅写入项目级配置，不修改 ~/.claude、~/.codex、~/.dsh 或 ~/.gemini）
agpkg quickstart --target . --harness auto --json

# 2. 在独立临时 Git 工作树中运行工作流（命令结束会输出 run_id）
agpkg run deep-code-review --target . --task "审查鉴权逻辑"
```

查看上一步输出的 `run_id`（若代码无待修复缺陷，补丁为空则无需合入）：

```bash
# 3. 先检查已通过校验的补丁，再显式合入新分支
RUN_ID="<第 2 步输出的 run_id>"
agpkg apply "$RUN_ID" --check
agpkg apply "$RUN_ID" --branch feat/verified-change
```

### 方式 B · 复制一段提示词开始（Start in 1 Prompt）

粘贴到 Claude Code（`claude`）、Codex CLI（`codex`）、DeepSeek Harness（`dsh`）或 Antigravity（`agy`），将 `<harness>` 替换为当前工具名称：

```text
请在当前项目中初始化并运行 agpkg，不要修改 ~/.claude、~/.codex、~/.dsh 或 ~/.gemini：

1. 执行 `agpkg quickstart --target . --harness auto --json` 并查看 `agpkg playbook agentless`。
2. 按当前工具（`claude`、`codex`、`dsh` 或 `agy`）准备首阶段工作树并冻结测试：
   `agpkg prepare agentless::localizer --target . --harness <harness> --freeze --json`
3. 使用各阶段返回的 `boot_doc_path` 并复用同一个 `run_id`，依次派发独立的 `agpkg-runner-ro` 与 `agpkg-runner` 子代理。
4. 在宿主机执行 `agpkg verify <run_id> --json` 并汇报校验结果。
5. 执行 `agpkg finish <run_id> --cleanup --json` 清理临时运行目录。
```

---

## 基准测试

全部 **270 轮实测**均在 `deepseek-flash` 上完成：包括 `257` 轮核心基准（[`benchmark_results_20261218.json`](docs/benchmarks/benchmark_results_20261218.json)），以及 `9` 轮 `NVlabs/nanolize` v1.1 `nano-coding` Skill 对照与 `4` 轮 `300s` 超时敏感性补充测试（[`benchmark_addendum_20261219.json`](docs/benchmarks/benchmark_addendum_20261219.json)、[完整报告](docs/benchmarks/BENCHMARKS.md)）。

### 1. 完整 8/8 Table-1 四方案对比与 `300s` 超时恢复

<p align="center">
  <img src="docs/benchmarks/figures/05_skill_vs_subagent.svg" alt="代码精简 52%、主会话峰值 14.7k、校验前 0 原仓改动 —— 8/8 Table-1 四方案对比与 300s 敏感性恢复" width="100%" />
</p>

在全部 8 个纯 Python `NVlabs/nanolize` Table-1 仓库（`tomli`、`python-dotenv`、`bidict`、`tqdm`、`requests`、`more-itertools`、`click`、`packaging`）上同模型对比：

| 执行方式 | 通过率 | 中位代码精简 | 主会话峰值 | 总 Token 消耗 | 校验前改动原仓 | 主会话 MCP |
|---|---:|---:|---:|---:|---:|---:|
| 官方 51-MCP 插件 | 8/8 | −45.48% | 133.4k | 2.75M | 8/8（86 文件） | 51 |
| `nano-coding` Skill（v1.1） | 8/8 | −22.12% | 84.7k | 1.55M | 7/8（82 文件） | 0 |
| 直接提示（Direct） | 7/8 | −45.70%¹ | 80.2k | **0.93M** | 8/8（96 文件） | 0 |
| **agpkg 隔离子代理** | **8/8** | **−51.96%** | **14.7k** | 1.43M | **0/8（0 文件）** | **0** |

¹ 按 7 个通过测试的 Direct 仓库统计中位数（含失败的 `packaging` 为 `−50.45%`，其 `pytest` 卡死 60 秒并留下 14 处原地损坏编辑）。计入 `tomli-w`（共 9 仓）后：`agpkg` `9/9`（`−51.48%`，`13.9k` 峰值，`0` 改动）对比 `nano-coding` Skill `9/9`（`−18.34%`，`81.8k` 峰值，`83` 个原仓改动）。

### 2. 平坦 `O(1)` 主会话上下文与零工具膨胀

<p align="center">
  <img src="docs/benchmarks/figures/01_context_isolation.svg" alt="10 仓库规模梯度下主会话峰值保持平坦 13.8k，并消除 83 项主会话工具注入膨胀" width="100%" />
</p>

覆盖 **6 个上游项目**的同条件对照（共 `93` 轮，每组 `31` 轮）：

| 工作区隔离与残留统计（每组 31 轮） | 官方上游 | agpkg | Direct |
|---|---:|---:|---:|
| 校验前改动原仓库次数 | 27/31 | **0/31** | 27/31 |
| 工具残留与失败编辑文件数 | 30 | **0** | 17 |
| 主会话注入 MCP / 技能项数 | 83 | **0** | 0 |

### 3. 六大上游全量对照与客观权衡

<p align="center">
  <img src="docs/benchmarks/figures/02_upstream_radar.svg" alt="6 维能力雷达与 6 个外部上游项目的公平三方对照" width="100%" />
</p>

| 上游项目 | 官方峰值 | agpkg 峰值 | Direct 峰值 | 任务结果（`agpkg` 对齐限时 -> `300s` 补充） |
|---|---:|---:|---:|---|
| `NVlabs/nanolize`（8 个 Table-1 仓） | 133.4k | **14.7k** | 80.2k | **−51.96%**（`8/8` 通过） |
| `ResearchBoost-Agent`（6 个内核） | 17.6k | **13.5k** | 15.6k | **473.4×** 几何平均加速（`6/6` 通过） |
| `codelion/openevolve`（3 项任务） | 4.6k | **0k**¹ | 20.6k | **70.91** 综合分 / **18.7×**（`3/3` 通过） |
| `OpenAutoCoder/Agentless`（6 个缺陷） | 22.1k | **16.7k** | 22.1k | `150s` 下 `5/6` -> `300s` 恢复 **6/6（100%）**（`48.9s`） |
| `trailofbits/skills`（4 个仓库） | 40.6k | **16.0k** | 16.3k | `150s` 下完成 `0.92`/全 4 仓 `0.57` -> `300s` **0.897 微平均 F1** |
| `oraios/serena`（4 项重构） | 37.9k | **20.4k** | 27.0k | `180s` 下 `3/4` -> `300s` 恢复 **4/4（100%，123 LSP）**（`63.4s`） |

¹ 采用上游原生执行引擎运行（引擎侧峰值 `5.1k`，主会话无增长）。

> **客观权衡：**
> - **总 Token 消耗**：在 8 个 Table-1 仓库上，`agpkg` 总 Token 较官方 51-MCP 插件减少 `48.0%`，较 v1.1 `nano-coding` Skill 减少 `7.5%`（在 `trailofbits` 上较官方减少 `37.3%`）；但对比无插件的直接提示（Direct），子代理因独立窗口重读上下文会在多项任务上消耗更多总 Token。
> - **限时上限与 `300s` 敏感性**：在对齐的 `150s`/`180s` 限时下，`agpkg` 出现 4 次超时且失败时拒绝合入（原仓 `0` 改动）。放宽至 `300s`（`max_turns=16`）重测后，全部 **4/4** 无超时恢复，且保持 `0` 残留与 `0` 校验前原仓改动。
> - **何时选用直接提示**：对于小规模、低风险改动，直接在主会话中修改依然更快、总消耗更低。

<details>
<summary>查看全部 9 仓明细、6 上游总 Token 消耗与平台说明</summary>

#### 全部 9 个仓库的逐仓精简幅度与主会话峰值

| 仓库（`cl100k`） | `agpkg` 精简 | `agpkg` 峰值 | Skill v1.1 精简 | Skill v1.1 峰值 | 官方 51-MCP | 直接提示 |
|---|---:|---:|---:|---:|---:|---:|
| `tomli-w`（`1.8k`） | **−27.2%** | **13.6k** | −15.9% | 27.2k | — | −19.9% |
| `tomli`（`7.9k`） | **−41.8%** | **13.7k** | −25.9% | 78.9k | −40.3% | +0.2% |
| `python-dotenv`（`8.2k`） | **−38.2%** | **13.0k** | −9.9% | 87.6k | −35.0% | −22.2% |
| `bidict`（`21.4k`） | **−51.5%** | **25.5k** | −47.7% | 145.3k | −50.7% | −45.7% |
| `tqdm`（`38.5k`） | −32.4% | **15.5k** | −18.3% | 153.7k | −30.9% | **−33.5%** |
| `requests`（`49.3k`） | **−90.6%** | **13.8k** | −5.4% | 95.5k | 0.0% | −84.7% |
| `more-itertools`（`60.2k`） | **−65.0%** | **18.4k** | 0.0% | 81.8k | −59.0% | −64.2% |
| `click`（`99.2k`） | −52.4% | **16.6k** | −42.8% | 37.5k | **−61.2%** | −55.2% |
| `packaging`（`128.6k`） | **−77.7%** | **13.9k** | −31.1%¹ | 40.1k¹ | −65.0% | 失败（`rc=1`） |

¹ 在 `packaging` 上，`nano-coding` Skill v1.1 自发在原仓库拉起了 7 个无隔离内置子代理（总消耗 `5.19M` Token，`20` 处校验前原仓改动）。

#### 6 个上游的总 Token 消耗（中位数，主会话 + 子代理）

| 上游项目 | 官方上游 | agpkg | Direct |
|---|---:|---:|---:|
| `NVlabs/nanolize`（8 个 Table-1 仓） | 2.75M | 1.43M | **0.93M** |
| `ResearchBoost-Agent`（6 个内核） | 77.3k | 123.7k | **55.5k** |
| `codelion/openevolve`（3 项任务） | **94.5k** | 115.4k | 140.1k |
| `OpenAutoCoder/Agentless`（6 个缺陷） | 151.8k | 298.3k | **100.0k** |
| `trailofbits/skills`（4 个仓库） | 314.9k | 197.5k | **51.9k** |
| `oraios/serena`（4 项重构） | 255.0k | 281.2k | **110.7k** |

- **macOS 与 Linux `bwrap` 差异**：`bwrap` 依赖 Linux 命名空间，macOS 官方组直连 `nanolize` 51 工具 `.claude-plugin`，另在 Linux Docker 中完成 6 轮 `bwrap` 洁净室验证（均 `0` 残留）。
- **`openevolve` `max_tokens` 修复**：评测中发现了 `src/agpkg/integrations/openevolve.py` 硬编码 `max_tokens: 4096` 导致推理截断的缺陷，已修复为默认 `16384`（可通过 `AGPKG_OPENEVOLVE_MAX_TOKENS` 覆盖；8 轮测试以 `32768` 运行，`0` 截断）。

</details>

---

## 使用 `FLOW.md` 组合多阶段工作流

在**同一个临时工作树**上，用三种组合原语（`[agent]`、`[workflow]` 与确定性 `[tool]` 门禁 `loop`、`hook`、`gate::freeze`、`gate::verify`、`gate::checkpoint`、`gate::rollback`）串联多个专业代理：

<p align="center">
  <img src="docs/benchmarks/figures/03_flow_composition.svg" alt="FLOW.md 帕累托前沿：在多模块耦合目标上生成代码加速 3.15 倍、主会话峰值降低 42.3%、校验前零改动" width="100%" />
</p>

```bash
agpkg flow run flows/dev-ship-loop.flow.md --target . --task "完成功能实现并验证"
agpkg flow render flows/dev-ship-loop.flow.md -o dev-ship-loop.html
```

| 负载规模 | 执行方式 | 产出代码加速 | 主会话峰值 | 校验前改动 |
|---|---|---:|---:|---:|
| 紧凑包（`6` 个 `~5k` Token 包） | Direct 联合提示 | **153.0×** | 25.5k | 42（6/6） |
| 紧凑包（`6` 个 `~5k` Token 包） | `agpkg` 两阶段 `FLOW` | 112.7× | **17.3k** | **0**（0/6） |
| 多模块服务（`4` 个 `~24k` Token、20 文件） | Direct 联合提示 | 54.1× | 32.5k | 67（4/4） |
| 多模块服务（`4` 个 `~24k` Token、20 文件） | **`agpkg` 三阶段 `FLOW`** | **170.2×**（为直接提示的 `3.15` 倍） | **18.7k** | **0**（0/4） |

单一专业代理无法同时满足耦合约束（`0/6`）。在包含安全修复、加速与精简三项约束的多模块服务上，带检查点的三阶段流水线生成代码的加速比为直接提示的 `3.15` 倍（`170.2×` vs `54.1×`）、主会话峰值降低 `42.3%` 且校验前 `0` 原仓改动；代价是串行多阶段耗时更长（`104.1s` vs `35.6s`）且总 Token 约为直接提示的 `2` 倍（`402k` vs `200k`）。

<details>
<summary>FLOW.md 完整 Token、代码精简与墙钟耗时明细</summary>

| 负载规模 | 执行方式 | 联合目标 | 代码精简 | 总 Token | 墙钟耗时 |
|---|---|---:|---:|---:|---:|
| 紧凑包（`6` 个 `~5k` Token） | Direct 联合提示 | 6/6 | **−65.7%** | **74k** | **28.5s** |
| 紧凑包（`6` 个 `~5k` Token） | `agpkg` 两阶段 `FLOW` | 6/6 | −58.6% | 358k | 135.3s |
| 多模块服务（`4` 个 `~24k` Token） | Direct 联合提示 | 4/4 | −82.7% | **200k** | **35.6s** |
| 多模块服务（`4` 个 `~24k` Token） | `agpkg` 三阶段 `FLOW` | 4/4 | **−83.6%** | 402k | 104.1s |

</details>

---

## 系统架构

<p align="center">
  <img src="docs/benchmarks/figures/04_architecture_blueprint.svg" alt="agpkg 工程架构蓝图：环境隔离、4 端适配器、临时工作树沙盒与宿主机 SHA-256 校验门禁" width="100%" />
</p>

1. **独立安装。** 每个专业工作流安装在 `$AGPKG_HOME` 下，通过 40 位 Git 提交哈希（`upstream.lock`）锁定上游版本，拥有独立 `.venv`、CLI 入口与运行级 MCP 工具配置，退出时自动还原。
2. **隔离运行。** 原生子代理在独立的临时 Git 工作树或只读快照中执行，按只读/可写角色划分权限，并物理移除 `hidden_paths` 且封存 `.git` 历史，避免源码读取和工具定义挤占主会话上下文。
3. **宿主机独立校验。** `agpkg verify` 在工作树之外、无任何 LLM API 密钥的环境中运行，先用 `os.O_NOFOLLOW` 核对冻结文件的 SHA-256 哈希（任意 1 字节修改即退出码 `5`），再执行测试套件，全部通过后才开放 `agpkg apply`。

无需后台守护进程，也不自研 LLM 循环（基于 `pydantic` 与 `typer`）。操作系统级沙盒约束（macOS Seatbelt / Linux `bwrap`）因工具与平台而异，完整安全边界说明见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) 与 [SECURITY.md](SECURITY.md)。

---

## 内置包目录

包含 11 个内置配方（`recipes/`）与 1 个环境级 MCP 工具包（`tools/serena`）：

| 包名 | 用途 |
|---|---|
| `brainstorm` | 只读架构规划与方案拆解 |
| `coder` | 在冻结 `tests/**` 保护下完成限定范围编码 |
| `debugger` | 根因定位与最小化缺陷修复 |
| `agentless` | 三阶段缺陷定位、修复与回归验证（`OpenAutoCoder/Agentless`） |
| `researchboost` | 迭代式数值计算与内核性能优化（`DAGroup-PKU/ResearchBoost-Agent`） |
| `researchboost::asm-opt` | 面向 x86-64 AVX2+FMA 与 Apple Silicon NEON 的派生优化分支 |
| `nanolize` | 在保持功能与测试通过前提下压缩代码体积（`NVlabs/nanolize`） |
| `openevolve` | 基于 MAP-Elites 的演化式代码优化（`codelion/openevolve`） |
| `verifier` | 独立只读补丁与测试验收代理，兼任 `FLOW.md` 裁判 |
| `deep-code-review` | 分阶段变更分诊、深度审查与定向修复 |
| `trailofbits-skills` | 只读安全审计工作流（`trailofbits/skills`，9 张技能卡） |
| `serena` | 环境隔离的 21 工具 Pyright LSP MCP 包（`oraios/serena`） |

<details>
<summary>完整规范坐标与上游版本锁定</summary>

| 包名与规范坐标 | 上游 / 来源 | 隔离方式与说明 |
|---|---|---|
| `brainstorm`（`plan`）<br/>`plan::local::brainstorm::main` | 本地原子 `[agent]`（只读） | 临时工作树内只读架构规划。 |
| `coder`（`build`）<br/>`build::local::coder::main` | 本地原子 `[agent]`（可写） | 限定范围编码，`tests/**` 启用 SHA-256 冻结。 |
| `debugger`（`build`）<br/>`build::local::debugger::main` | 本地原子 `[agent]`（可写） | 冻结测试集下的根因定位与修复。 |
| `agentless`（`build`）<br/>`build::openautocoder::agentless::main` | `OpenAutoCoder/Agentless`（`5ce5888b`） | `localizer[RO] -> repairer[RW] -> validator[RO]`。 |
| `researchboost`（`optimize`）<br/>`optimize::dagroup-pku::researchboost::main` | `DAGroup-PKU/ResearchBoost-Agent`（`f55512ba`） | 6 张 `SKILL.md` 卡 + `numerics/`，剥离 `formulation/`。 |
| `researchboost::asm-opt`（`optimize`）<br/>`optimize::local::researchboost::asm-opt` | 派生分支（`researchboost::main`） | x86-64 AVX2+FMA 与 Apple Silicon NEON 叠加层及谱系检查。 |
| `nanolize`（`optimize`）<br/>`optimize::nvlabs::nanolize::main` | `NVlabs/nanolize`（`7924214e`） | 独立 CLI 入口 + 51 工具运行级 MCP + `0600` 凭证保护。 |
| `openevolve`（`optimize`）<br/>`optimize::codelion::openevolve::main` | `codelion/openevolve`（`a183518d`） | `--engine native` MAP-Elites，冻结 `evaluator.py` 哈希。 |
| `verifier`（`verify`）<br/>`verify::local::verifier::main` | 本地原子 `[agent]`（只读） | 独立只读 Diff/测试验收与 `FLOW.md` 裁判。 |
| `deep-code-review`（`verify`）<br/>`verify::local::deep-code-review::main` | 本地三角色 `[workflow]` | `triage[RO] -> reviewer[RO] -> fixer[RW] -> reviewer[RO]`。 |
| `trailofbits-skills`（`verify`）<br/>`verify::trailofbits::trailofbits-skills::main` | `trailofbits/skills`（`c8b88217`） | 9 张安全 `SKILL.md` 卡在 `ro-snapshot` 上跨 4 端运行。 |
| `serena`（`tools/serena`）<br/>`code-nav::oraios::serena::main` | `oraios/serena`（`09b14b9b`） | 21 工具 LSP MCP 包，隔离 `SERENA_HOME` 并无损还原配置。 |

</details>

---

## CLI 参考

大多数命令行子命令支持 `--json` 输出。

<details>
<summary>按任务分组的命令清单与进阶用法</summary>

| 使用场景 | 常用命令 |
|---|---|
| 安装与检查环境 | `agpkg install <pkg> [--dry-run]` · `agpkg uninstall <pkg>` · `agpkg env` · `agpkg doctor` · `agpkg status` |
| 初始化与运行工作流 | `agpkg quickstart` · `agpkg run <ref>` · `agpkg apply <run_id> [--check\|--branch]` |
| 编排与可视化流水线 | `agpkg flow run <file>` · `agpkg flow render <file> -o out.html` · `agpkg flow decompile` |
| 浏览目录与派生配方 | `agpkg registry` · `agpkg playbook <ref>` · `agpkg roles <ref>` · `agpkg recipe new/validate/list/rm` · `agpkg derive` · `agpkg lineage` · `agpkg sync-check` · `agpkg rebase` |
| 管理项目与模型配置 | `agpkg project init` · `agpkg sync [--frozen]` · `agpkg profile add/list/use/check/rm` · `agpkg init` |
| 底层原语与协议桥接 | `agpkg prepare` · `agpkg mount` · `agpkg freeze` · `agpkg exec` · `agpkg verify` · `agpkg inspect-run` · `agpkg finish --cleanup` · `agpkg bridge responses\|gemini` · `agpkg wrap` |

```bash
# 预检包安装与浏览注册表
agpkg install nanolize --dry-run
agpkg install serena --dry-run
agpkg registry --json

# 无明文密钥的模型路由 Profile（只保存环境变量名）
agpkg profile add live-flash --provider openai-compatible \
  --base-url https://api.deepseek.com --api-key-env DEEPSEEK_API_KEY \
  --fast deepseek-flash --balanced deepseek-flash --strong deepseek-flash
agpkg profile use live-flash

# 调用上游原生执行引擎与谱系派生检查
agpkg run openevolve --engine native --iterations 5 --target . --model-profile live-flash
agpkg derive optimize::dagroup-pku::researchboost::main --branch my-domain --overlay-notes "自定义优化"
agpkg lineage --json && agpkg sync-check --strict --json
```

</details>

---

## 贡献与本地开发

```bash
uv sync --dev
uv run ruff check .
uv run pytest -m "not live_llm and not docker_cleanroom" -q
```

本地预览静态文档站与 1080p 演示视频（`site/assets/agpkg-launch-demo.mp4`）：`python3 -m http.server 8000 --directory site`。

Issue 与 PR 按 `bug`、`fix`、`feat`、`export` 四条轨道管理，详见 [CONTRIBUTING.md](CONTRIBUTING.md)、[docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) 与 [docs/ROADMAP.md](docs/ROADMAP.md)（`v0.2.x` 规划：`Cursor` 与 `OpenCode` 适配器、环境级 MCP 注册表、OIDC 签名 PyPI 发布）。

### 近期更新

- **2026-12-19** — 补齐 `NVlabs/nanolize` v1.1 `nano-coding` Skill 全部 8/8 Table-1 仓库对照与 4/4 `300s` 超时敏感性验证（[补充数据](docs/benchmarks/benchmark_addendum_20261219.json)），上线全新亮色视觉图表并重构 [在线文档](https://aziily.github.io/agpkg/)。
- **2026-12-18** — 发布全部 6 个上游的 257 轮基准测试（[报告](docs/benchmarks/BENCHMARKS.md)），修复 `openevolve` `max_tokens` 截断缺陷。
- **2026-12-14** — 上线 `FLOW.md` 组合流水线与离线 Draw.io HTML 双向渲染。完整记录见 [CHANGELOG.md](CHANGELOG.md)。

---

## 文档与协议

- [QUICKSTART.md](QUICKSTART.md) · [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) · [docs/ADAPTER_GUIDE.md](docs/ADAPTER_GUIDE.md) · [docs/ROADMAP.md](docs/ROADMAP.md) · [docs/benchmarks/BENCHMARKS.md](docs/benchmarks/BENCHMARKS.md)
- [CONTRIBUTING.md](CONTRIBUTING.md) · [SECURITY.md](SECURITY.md) · [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) · [CHANGELOG.md](CHANGELOG.md)
- 协议：[MIT](LICENSE)
