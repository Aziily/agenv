# `agenv` 通宵自主开发与验收报告（`OVERNIGHT_REPORT.md`）

> 执行模式：`/goal` + `/swarm` 分波次并行协作 + 独立 Verifier 逐关验收  
> 规范依据：`/home/antigravity/upload/SPEC.md`  
> 仓库路径：`/home/antigravity/agenv`  
> 宿主机状态：**零全局污染**（`~/.claude`、`~/.gemini/config`、`~/.gemini/antigravity-cli`、`~/.codex`、`~/.cache/nanolize`、`~/.agenv` 均未创建，`~/.bashrc` 未改动，`.env.local` 未入库）

---

## 一、总览与门禁结果汇总

| 阶段 / 门禁 | 目标内容 | Git Commit | 实跑验收结果 |
| --- | --- | --- | --- |
| **Milestone 0** | 隔离脚手架、独立 `claude-local`/`agy-local`、DeepSeek 双协议自检、脱敏工具 | `15bae55` | **PASS** — DeepSeek `/models`、OpenAI、Anthropic 均 200 OK；`bwrap` 只读/隐藏测试通过 |
| **Milestone 1** | `agenv.toml` Schema v1、`env` 引擎、隔离/沙盒/5 态生命周期、双端 Adapter（静态 + Bootloader）、Tier 0 `smoke-refactor` | `5501f5d` | **PASS** — 66/66 离线测试通过；Live DeepSeek `smoke-refactor` E2E 30.84s 通过 |
| **Milestone 2** | 高保真接入 `NVlabs/nanolize`（SHA `7924214e0b423096f5aa33aa61e98450fb0cdc4a`）、非 Shell Env Shim、MCP 探活、无交互 4 角色防火墙 E2E | `1a2b650` | **PASS** — 真实安装 + MCP stdio 51 工具探活通过；Live DeepSeek 无人值守 E2E 207.10s 通过（**2,603 → 1,351 tokens，-48.1%**，2/2 retained checks PASS） |
| **Milestone 3** | 高保真接入 `DAGroup-PKU/ResearchBoost-Agent`（SHA `f55512babed53dbe80f81c76eebcbf94b439b44a`）、CPU 4-Gate Frozen Judge + 负向安全测试 + `agenv wrap` 原型 | `1fd5a12` | **PASS** — 离线 4-Gate + 篡改/只读负向测试通过（22.47×）；Live DeepSeek `rba-optimizer` CPU E2E 通过（**21.61× 提速**，A-B-A + `N1` 3σ PASS，26 裁判文件逐字节无篡改）；`agenv wrap` 实测双上游仓库均 `smoke_validated: true` |
| **Wave 4 终审** | 全量静态检查、全量离线回归、全仓与 git 历史密钥扫描、零污染与孤儿进程核查 | 当前提交 | **PASS** — `ruff` 0 错误；**102/102** 离线回归通过；50 个跟踪文件 + 完整 git 历史 0 密钥泄露；0 残留后台进程 |

---

## 二、各 Milestone 核心交付清单

### Milestone 1：核心 CLI、隔离引擎与双端 Adapter
- **Schema 与基础层**：
  - `src/agenv/schema.py`：`agenv.toml` Schema v1（Pydantic v2 严格校验、远程 `upstream_repo` 强制 40 位 Commit SHA 锁定、角色去重、MCP 配置、`RunState`/`FreezeManifest`/`VerifyResult` 模型）。
  - `src/agenv/errors.py`、`src/agenv/paths.py`、`src/agenv/redaction.py`：分层异常码、`$AGENV_HOME` 路径隔离与全链路脱敏落盘（`write_redacted_json`/`write_redacted_text`/`SecretRedactingFilter`）。
- **环境与依赖引擎**：
  - `src/agenv/store.py` & `src/agenv/env_manager.py`：`agenv env create / list / inspect / rm`，在 `$AGENV_HOME/store/` 锁定 Git SHA，在 `$AGENV_HOME/envs/<name>/` 执行独立 `uv` / Node 安装并生成零密钥 `shims/`；缺失 `system_bins` 强制报错不静默降级。
- **工作区、沙盒与 5 态生命周期引擎**：
  - `src/agenv/workspace.py`：`git-worktree`（独立分支 `agenv-run/<run_id>`，零污染用户工作树）、`ro-snapshot`、`dedicated-dir` 及 redacted diff 采集。
  - `src/agenv/sandbox.py`：Fail-closed `bwrap` 封装（`--ro-bind` 保护只读路径、`--tmpfs` 隐藏目录、`--ro-bind /dev/null` 隐藏文件、`/tmp` 下工作区仍可写而兄弟目录隔离、GPU 透传时禁用 `--unshare-pid`）。
  - `src/agenv/fidelity.py` & `src/agenv/runner.py`：5 态状态机（`PREPARED -> RUNNING -> VERIFYING -> COMPLETED|FAILED -> CLEANED`）、SHA-256 冻结与篡改/新增/缺失检测（`FAIL_TAMPERED`）、脱敏 `audit.jsonl`、孤儿 PID 回收与 `finish --cleanup` 零残留清理。
- **双端 Harness Adapters 与 Bootloader**：
  - `src/agenv/adapters/claude.py`：`ClaudeCodeAdapter`（`.claude/agents/agenv-<name>[-<role>].md`、`deepseek-test` 模型档位映射、`run_dir/mcp.json` 隔离）。
  - `src/agenv/adapters/agy.py`：`AntigravityAdapter`（`.agents/agents/agenv-<name>[-<role>]/agent.md`，严格仅输出官方合法工具名 `read_file`/`edit_file`/`write_file`/`run_command`/`send_message`，杜绝 `view_file` 挂起风险；`subagent: true`、`mainAgent: false`、`commandExecutionPolicy: sandbox`；支持安全合并与恢复 `.agents/mcp_config.json`）。
  - `src/agenv/bootloader.py`：`agenv init --bootloader`（<200 词极薄 `SKILL.md` + 统一 `agenv-runner` 原生子 Agent）与 `agenv prepare`（渲染脱敏 `BOOT.md`）。
- **Tier 0 标杆夹具**：`recipes/smoke-refactor/agenv.toml`、`tests/fixtures/smoke_repo.py`、`tests/e2e/test_smoke_refactor.py`。

### Milestone 2：高保真接入 `NVlabs/nanolize`
- **配方与提示**：`recipes/nanolize/agenv.toml`（锁定 SHA `7924214e0b423096f5aa33aa61e98450fb0cdc4a`，`integration_mode = "mcp_orchestrated"`，`nanolize serve` + 隔离 `XDG_CACHE_HOME`/`CODEX_HOME`，`cleanup_command = "nanolize stop --all"`）、`recipes/nanolize/prompts/orchestrator.md`。
- **集成层**（`src/agenv/integrations/nanolize.py`）：
  - **零上游补丁环境注入 Shim**（`install_runner_env_shim`）：在 `shims/agenv-nanolize-runner-env` 生成非 Shell Python 包装器，从 `0600` 权限且在 `bwrap` 内被隐藏的 `runner-env.json` 恢复被上游 `SYSTEM_ENV` 剥离的 `ANTHROPIC_*` / `DEEPSEEK_*` 变量，完全通过上游 `started_module`/`require_safe_start`/`codex_boundary` 防火墙校验且密钥不进 `argv`/日志。
  - **严格 Schema 生成器**（`prepare_nanolize_run_assets`）：生成符合 `_claude_session.py` 校验的 `claude-runners.json`（`model: "deepseek-flash"`、`sandbox: "bwrap"`、安全 `expose` 隔离虚拟环境且绝不暴露 `/tmp` 或隐藏目录祖先、附带 `controller-prompt-prefix.txt` 稳定 JSON 信封）。
  - **MCP stdio 探活、确定性报告验收与清理**：`probe_nanolize_mcp_stdio`、`verify_nanolize_job`（兼容上游版本化 `artifacts/verification-<N>.json` 与 `actual_size`）、`cleanup_nanolize_run`。
- **Toy Repo 与测试**：`tests/fixtures/nanolize_toy_repo.py`（~200 行 `ledgerkit`）、`tests/test_nanolize_integration.py`、`tests/e2e/test_nanolize.py`。

### Milestone 3：高保真接入 `DAGroup-PKU/ResearchBoost-Agent` 与 `agenv wrap`
- **配方与集成层**：
  - `recipes/researchboost/agenv.toml`（锁定 SHA `f55512babed53dbe80f81c76eebcbf94b439b44a`，`integration_mode = "multi_phase_subagent"`，Phase 1 `formulator` → Phase 2 `optimizer`，引用 `upstream://goal/templates/FORMULATOR_BRIEF.md`、`upstream://tasks/dmd2/GOAL.md` 与 6 张核心 `upstream://skills/*/SKILL.md`，独立 `uv` 环境安装 CPU PyTorch + numpy）。
  - `src/agenv/integrations/researchboost.py`：`copy_upstream_numerics`（原样复制上游 `numerics/`）、`compute_rba_judge_manifest`/`verify_rba_judge_manifest`、`freeze_rba_phase1`（生成 `judge.sha256` 并隐藏 `formulation/`、`prep/`）、`verify_rba_accept_gate`（严格复刻上游 `judge.sh` + `accept.py`：前检 `judge.sha256` → 宿主机创建瞬态 `task/final-evaluation` → `bwrap` 内执行 `bench.py check --final` → `finally` 删除标记 → 后检 `judge.sha256` → 校验 `PASS`/`final=True`/`speedup >= min_speedup`）、以及可选长跑 `build_clawo_goal_command`（注入 `OPENCLAW_SERVE_TTL_MINUTES=100000`）。
- **CPU 4-Gate 夹具与安全/性能 E2E**：
  - `tests/fixtures/rba_cpu_fixture.py`：确定性 3 层 MLP CPU 训练夹具 + 真实上游 `numerics.Adapter` 子类 `MLPAdapter` + 完整实现 `docs/judge.md` 当前 4-Gate（Gate 0 结构/加载器哈希 → Gate 1 A-B-A 提速 → Gate 2 确定性逐位 `numerics record/compare` → Gate 3 `numerics traj-compare --sigma-k 3`）的 `bench/bench.py`。
  - `tests/e2e/test_researchboost_cpu.py`：覆盖 `bwrap` 只读拒绝（`Read-only file system`）、`formulation/` 隐藏、无标记拒跑 `--final`、1 字节篡改与新增文件触发 `FAIL_TAMPERED`，以及 DeepSeek 真机 CPU 优化 Live E2E。
- **`agenv wrap` 原型**：
  - `src/agenv/wrap.py` & `src/agenv/cli.py`（`agenv wrap <repo_url_or_path>`）：自动探测仓库语言/入口/MCP/Skill Cards/多阶段裁判特征、锁定 40 位 SHA、生成并验证 Schema v1 `agenv.toml` + `prompts/worker.md` + `WRAP_ANALYSIS.md`，并执行 `ClaudeCodeAdapter` + `AntigravityAdapter` 干渲染冒烟验证（`tests/test_wrap.py` 9/9 通过）。

---

## 三、真实命令与验收指标摘录

### 1. 全量离线回归与静态检查（Wave 4 终审实跑）
- `uv run ruff check .` → **`All checks passed!`**
- `uv run pytest -m "not live_llm" -v` → **`102 passed, 3 deselected in 208.00s (0:03:28)`**
- `uv run agenv doctor --json` → **`"ok": true`**（`bwrap_sandbox.ok: true`，所有 `global_pollution_guard` 标志均为 `false`）
- 密钥与污染扫描：**50 个 git 跟踪文件 + 完整 git 历史 0 密钥泄露**，`.env.local` 未入库，**0 个残留 `nanolize`/`clawo`/`bwrap` 进程**。

### 2. 三大 DeepSeek Live E2E 实测结果（均使用 `deepseek-flash` + 隔离 `CLAUDE_CONFIG_DIR`）
1. **Tier 0 `smoke-refactor`**（`tests/e2e/test_smoke_refactor.py -m live_llm`）：
   - **PASS**（30.84s），`claude-local` 驱动 `agenv-smoke-refactor-worker` 完成重构，`tests/test_contract.py` 零改动，`agenv verify` 返回 `PASS`，`finish --cleanup` 零残留。
2. **Tier 1 `NVlabs/nanolize`**（`tests/e2e/test_nanolize.py -m live_llm`）：
   - **PASS**（207.10s，Job `eea44dd05dec471287d5ef974f038a2c`）。
   - 上游三角色防火墙（`claude_author`、`claude_controller`、`claude_role`）全部在 `bwrap` 中通过 `agenv-nanolize-runner-env` 实跑完成；**2/2 retained checks 全部通过**（`original-core`、`original-report`）。
   - 真实 Token 精简：**2,603 → 1,351 tokens（-48.1%）**，源码行数 218 → 139 行；交付落在独立分支 `claude/nanolize-eea44dd05dec471287d5ef974f038a2c`，原 `main` 分支零改动；`runner-env.json` 销毁且 3,845 个运行产物文件 0 密钥泄露。
3. **Tier 2 `DAGroup-PKU/ResearchBoost-Agent`**（`tests/e2e/test_researchboost_cpu.py -m live_llm`）：
   - **PASS**（367.87s，Run `researchboost-20261209153147-c5d396e9`）。
   - DeepSeek 驱动 `agenv-researchboost-optimizer` 在 `bwrap` 中执行全部 9 条 `agenv exec` 命令（含 `bench.py profile`、数值自检、开关化向量化改造、`bench.py time`、`bench.py check`、`WORK_LOG.md` & `FINAL.json` 更新）。
   - 独立确定性终检（`verify_rba_accept_gate` / `bench.py check --final` A-B-A）：**`21.61×` 提速**（`ref_a=37.65ms`、`cand=1.76ms`、`ref_b=38.45ms`、`spread=2.08%`），Gate 3 统计等价 **`PASS`（`N1`，1-seed `3σ` 内，误差 `4.8e-6`–`1.1e-5` σ）**，26 个裁判文件（`bench/` 11、`numerics/` 9、`task/` 6）逐字节哈希完全一致，16,757 个运行文件 0 密钥泄露。

---

## 四、实测遇到的真实工程坑与解决方案

1. **`agy` MCP 恢复清单 CLI 路径错位（Gate 1 独立 Verifier 提前捕获）**：`AntigravityAdapter.mount` 将恢复清单字典存于 `mcp_restore_manifests[config_path]`，早期 `cli.py` 误遍历了字典键而非值。已修复为保存恢复清单字典并严格在 `finish --cleanup` 时恢复原用户 `.agents/mcp_config.json`。
2. **`NVlabs/nanolize` 强白名单剥离 `ANTHROPIC_*` / `DEEPSEEK_*`**：上游 `execution.py:SYSTEM_ENV` 与 `effort_runner.py:_ENVIRONMENT` 会剥离所有非系统环境变量。通过零上游补丁的非 Shell Python Shim（`agenv-nanolize-runner-env`）+ `bwrap` 内隐藏的 `0600` `runner-env.json` 彻底解决，同时不破坏上游 `started_module`/`codex_boundary` 校验。
3. **`nanolize` `controller` 试跑 JSON 信封差异**：Codex 原生支持 `--output-schema`，而 Claude Code 侧 `claude_controller` 依赖文本提示与 `AGAIN=240s` 重试。通过官方 `controller.prompt_prefix` 注入一行 JSON 结构提醒并将 `runner-trial --timeout` 设为 `360` 稳定解决。
4. **`nanolize` 校验产物与包结构对齐**：上游实际产出版本化 `artifacts/verification-<N>.json`（`actual_size.comparison_tokens`），且示例项目采用根目录平铺包结构（`allowed_roots: ["."]`）。已将 `verify_nanolize_job` 与 `ledgerkit` 夹具完全对齐上游真实格式。
5. **`ResearchBoost-Agent` `rba-optimizer` 轮次预算**：DeepSeek 在首次 14 轮预算下主动完成了 `bench.py profile` 并自写数值验证脚本，但尚未进入编辑与 `bench.py check` 阶段；将测试 `--max-turns` 调整为 26（recipe 默认 30）后一次跑通并达成 21.61× 提速与 4-Gate `PASS`。

---

## 五、建议的下一步动作

1. **真机 GPU 验证 `ResearchBoost-Agent`**：在带 NVIDIA GPU 的 Linux 节点上将 `recipes/researchboost/agenv.toml` 的 `gpu_passthrough = true` 并在独立 venv 中切换 CUDA 版 PyTorch，复用现有 `verify_rba_accept_gate` 跑真实 GPU 训练任务。
2. **可选长跑模式实测 `clawo goal`**：在需要数小时跨限额续跑的场景下，通过 `build_clawo_goal_command` 结合独立 npm prefix 安装 `@enderfga/claw-orchestrator` 验证 `clawo serve` + `clawo goal` 托管链路。
3. **CLI 快捷集成命令**：可将 `integrations/nanolize.py` 与 `integrations/researchboost.py` 中的 `verify_nanolize_job` / `freeze_rba_phase1` / `verify_rba_accept_gate` 进一步挂入 `agenv verify` 自动分发（按 recipe `agent.name` 或 `integration_mode` 自动调用对应高保真校验器）。
4. **发布与推送**：当前所有 4 个 Milestone 已在本地 `master` 分支清晰分层提交（尚未 `git push`），可按需关联远端 GitHub 仓库并推送。
