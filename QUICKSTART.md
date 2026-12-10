# agenv Quickstart — Start in 1 Prompt / 一句话快速上手

> **Zero Global Pollution Guarantee:** `agenv` never edits `~/.claude`, `~/.gemini`, `~/.codex`, `~/.dsh`, or `~/.bashrc`. Every environment lives under `$AGENV_HOME` and every subagent runs in an isolated git worktree + `bwrap` sandbox.

---

## Start in 1 Prompt (Copy & Paste) / 复制这一句即可完成配置与调度

Paste this **single prompt** into **Claude Code**, **Antigravity (`agy`)**, **OpenAI Codex CLI (`codex`)**, or **DeepSeek Harness (`dsh`)** inside your project directory:

```text
Configure and start using `agenv` in this project (strictly project-local, zero global pollution — never modify ~/.claude, ~/.gemini, ~/.codex, ~/.dsh, or ~/.bashrc):
1. Verify `agenv` is installed (`agenv --help`); if missing, install it from the local agenv repo via `bash scripts/install.sh --editable <path-to-agenv> --init-target . --harness auto`.
2. Initialize project-local bootloader entrypoints: `agenv quickstart --target . --json` (or `agenv init --target . --harness claude,agy,codex,dsh --bootloader --json`).
3. List all specialized agents with `agenv registry --json` and inspect roles with `agenv roles <pkg> --json`.
4. Prepare an isolated run using either a 2-part role ref (`trailofbits-skills::auditor`) or a 4-level derivative coordinate (`optimize::local::researchboost::asm-opt@optimizer`):
   `agenv prepare <ref> --target . --json`
5. Dispatch a fresh `agenv-runner` subagent passing ONLY the returned `boot_doc_path`, run `agenv freeze <run_id> --json` between multi-phase roles, then certify with `agenv verify <run_id> --json` and clean up with `agenv finish <run_id> --cleanup --json`.
```

> **中文极简版（一句话直接贴给主 Agent）：**
> 请在当前项目目录中以零全局污染方式配置并使用 `agenv`（禁止修改 `~/.claude`、`~/.gemini`、`~/.codex`、`~/.dsh`、`~/.bashrc`）：先执行 `agenv quickstart --target . --json`（或 `agenv init --target . --harness claude,agy,codex,dsh --bootloader --json`）初始化项目级 bootloader；用 `agenv registry --json` 查看可用专家 Agent 目录；用 `agenv prepare <coord-or-pkg::role> --target . --json` 创建隔离运行合约，并仅将 `boot_doc_path` 交给全新的 `agenv-runner` 子 Agent 执行；多阶段任务阶段间执行 `agenv freeze <run_id> --json`，最后执行 `agenv verify <run_id> --json` 与 `agenv finish <run_id> --cleanup --json`。

---

## Optional 1-Line CLI Setup (No Network Needed for Local Checkout)

```bash
# Check prerequisites (uv, git, python3, bwrap) & detected harnesses
bash scripts/install.sh --check

# Preview without changing any files
bash scripts/install.sh --dry-run --init-target /path/to/your-repo --harness auto

# Install isolated CLI venv under $AGENV_HOME and initialize project-local bootloader
bash scripts/install.sh --editable /path/to/agenv --init-target /path/to/your-repo --harness auto
```

---

## Per-Harness 1-Prompt Snippets

### Claude Code (`claude`)
```text
Initialize agenv in this repo without touching ~/.claude: run `agenv init --target . --harness claude --bootloader --json`, list `agenv registry --json`, run `agenv prepare trailofbits-skills::auditor --target . --json`, spawn the native `Agent` subagent `agenv-runner` with ONLY `boot_doc_path`, then run `agenv verify <run_id> --json` and `agenv finish <run_id> --cleanup --json`.
```

### Antigravity (`agy`)
```text
Initialize agenv in this repo without touching ~/.gemini: run `agenv init --target . --harness agy --bootloader --json`, list `agenv registry --json`, run `agenv prepare trailofbits-skills::auditor --target . --json`, invoke `agenv-runner` via `invoke_subagent` with ONLY `boot_doc_path`, then run `agenv verify <run_id> --json` and `agenv finish <run_id> --cleanup --json`.
```

### OpenAI Codex CLI (`codex`)
```text
Initialize agenv in this repo without touching ~/.codex: run `agenv init --target . --harness codex --bootloader --json`, inspect `agenv registry --json`, run `agenv prepare trailofbits-skills::auditor --target . --json`, delegate to `.codex/agents/agenv-runner.toml` with ONLY `boot_doc_path`, then run `agenv verify <run_id> --json` and `agenv finish <run_id> --cleanup --json`.
```

### DeepSeek Harness (`dsh`)
```text
Initialize agenv in this repo without touching ~/.dsh: run `agenv init --target . --harness dsh --bootloader --json`, inspect `agenv registry --json`, run `agenv prepare trailofbits-skills::auditor --target . --json`, run `dsh headless --patch .dsh/agenv-runner.yml --permission-mode workspace-write --approval-policy never --add-dir "$(pwd)" --json "Read <boot_doc_path> and execute the contract."`, then verify and clean up with `agenv verify` and `agenv finish --cleanup`.
```

---

## 3-Minute Derivative Workflow (Python -> Assembly Example)

`agenv` addresses every agent with a canonical 4-level coordinate:

```text
<kind>::<source>::<agent_name>::<branch>[@<role>]
```

For example, `recipes/derivatives/researchboost--asm-opt/` adapts ResearchBoost's Python/PyTorch optimizer into an **x86-64/ARM64 C + inline assembly (`gcc`/`objdump`/SIMD)** optimizer while preserving 100% of ResearchBoost's Frozen Judge `bwrap` anti-tamper invariants:

```bash
# 1. Inspect the 14-recipe registry
agenv registry --json

# 2. Derive your own branch without duplicating upstream source
agenv derive optimize::dagroup-pku::researchboost::main \
  --branch avx512-asm \
  --overlay-notes "Target x86-64 AVX-512 FMA kernels with gcc/objdump inspection" \
  --json

# 3. Inspect parent -> child lineage & drift status
agenv lineage --json

# 4. Detect derivatives needing rebase when a parent recipe updates its pinned SHA
agenv sync-check --json

# 5. Dispatch a derivative role directly by 4-level coordinate
agenv prepare optimize::local::researchboost::asm-opt@optimizer --target /path/to/repo --json
```

---

## API Key Hygiene

Provide LLM credentials via environment variables (e.g., `export DEEPSEEK_API_KEY=...`, `export ANTHROPIC_API_KEY=...`, `export OPENAI_API_KEY=...`) or an untracked `.env.local`. Never commit secrets into recipes, `agenv.toml`, or prompts; `agenv` only forwards variables explicitly listed in `[runtime].env_passthrough` into sandboxed subprocesses.
