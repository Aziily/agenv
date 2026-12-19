# Prior Art & Ecosystem Positioning

The 2025–2026 coding-agent ecosystem has matured rapidly across three distinct layers: **package/skill managers**, **Git worktree & subagent managers**, and **declarative agent workflow DSLs**.

`agpkg` overlaps partially with tools in each layer—and intentionally does *not* try to replace all of them. This document maps where real overlap exists, what specific 4-part architectural intersection is unique to `agpkg`, and when you should choose another tool instead.

---

## Landscape Comparison Matrix

| Tool / Ecosystem | Primary Plane | Cross-Harness Compilation | Private `.venv` & Run-Scoped MCP Restore | Detached Worktree + Hidden-Path / `.git` Seal | Host-Side Zero-Key SHA-256 Verify Gate | Checkpointed Multi-Stage Local Flow (No Custom Loop) |
|---|---|---:|---:|---:|---:|---:|
| **`microsoft/apm`** *(Agent Package Manager)* | Install plane (`apm.yml`, `apm.lock.yaml`, enterprise `apm-policy.yml`) | Yes *(Copilot, Claude, Cursor, Codex, etc.)* | No *(installs configs/MCP defs into repo/user scope)* | No | No *(install-time hash/audit, not runtime test freeze)* | No |
| **`skills.sh`** *(Vercel `npx skills`)* | Skill registry & CLI (`SKILL.md`, `skills-lock.json`) | Yes *(multi-agent `SKILL.md`)* | No *(runs in-session)* | No | No | No |
| **`obra/superpowers`** | Coding methodology & Claude plugin (TDD, specs, subagents) | Claude-centric | No | Partial *(uses Claude worktrees/subagents)* | No *(prompt/hook discipline)* | No |
| **`NVlabs/nanolize` v1.1 `nano-coding` Skill** | Always-on concise coding `SKILL.md` *(plus standalone `nanolize` bwrap tool)* | Multi-harness `SKILL.md` | No *(Skill runs in-session; full `nanolize` is single-domain)* | No *(Skill edits host in-place)* | No *(Skill only; full `nanolize` has domain firewall)* | No |
| **`smithery.ai` / `mcp-get` / Claude Plugin Marketplace** | MCP & plugin discovery / installation | Varies | No *(global or project MCP config; stays loaded in main session)* | No | No | No |
| **Claude Code native `--worktree` / `isolation: "worktree"`** | Single-harness subagent worktree | Claude Code only | No | Partial *(worktree isolation, shares `.git` history & global env)* | No | No |
| **`workmux` / `ccmanager` / `git-worktree-runner` / `clash` / `Conductor` / OpenCode worktrees** | Parallel human-supervised worktree sessions & conflict detection | Multi-CLI / GUI | No *(project env replication, not specialist package store)* | Partial *(branch worktrees; no stripped hidden paths / git seal)* | No | No |
| **`OpenProse` (`.prose.md`)** | Declarative Markdown contracts for durable AI sessions (`Reactor`) | Multi-agent | No | No | No | Partial *(own contract/runtime engine)* |
| **GitHub Agentic Workflows (`gh-aw`)** | Markdown → `.lock.yml` GitHub Actions CI automations | CI runners *(Copilot/Claude/Codex)* | CI container | GitHub Actions runner *(cloud CI, not local dev harness)* | Partial *(RO perms + safe outputs in CI)* | CI workflow only |
| **Block `Goose` YAML Recipes** | Portable YAML workflows + MCP + subrecipes | Goose runtime only | No | No | No | Partial *(requires Goose's own LLM loop)* |
| **LangGraph / CrewAI / OpenAI & Claude Agent SDKs** | Programmatic agent application frameworks | Custom app code | Manual | Manual | Manual | No *(requires writing & running your own LLM loop)* |
| **`agpkg`** | **Isolated specialist runtime + cross-harness subagent & flow runner** | **Yes** *(`claude`, `codex`, `dsh`, `agy`)* | **Yes** *(`$AGPKG_HOME` 40-char SHA, private `.venv`, 0600 MCP restore)* | **Yes** *(detached worktree / `ro-snapshot`, stripped `hidden_paths`, sealed `.git`)* | **Yes** *(`O_NOFOLLOW` SHA-256 freeze, `EXIT 5` tamper block, 0 API keys)* | **Yes** *(`FLOW.md` `[agent]`/`[workflow]`/`[tool]` checkpoints & rollback on existing harness)* |

---

## Where Real Overlap Exists (Honestly Stated)

1. **Declarative agent package manifests & lockfiles (`microsoft/apm`, `skills.sh`)**:
   - Like `microsoft/apm` (`apm.yml` + `apm.lock.yaml`) and `skills.sh` (`skills-lock.json`), `agpkg` pins external agent capabilities to exact Git commits and distributes them across multiple coding harnesses.
   - **Key difference**: `apm` and `skills.sh` operate on the **install plane**—they write prompts, skills, and MCP entries into your workspace or user config so your main session loads them. `agpkg` operates on the **isolated execution plane**: specialist dependencies (heavy Python packages like PyTorch/NumPy/Pyright, 21–51 MCP tool schemas, upstream CLI shims) live inside `$AGPKG_HOME` private `.venv`s, mount only for the duration of a subagent run, and leave `0` global dotfile edits and `0` main-session MCP bloat.
2. **Git worktree isolation for subagents (Claude Code `isolation: "worktree"`, `workmux`, `ccmanager`, `git-worktree-runner`, `clash`, `Conductor`)**:
   - Claude Code's native `isolation: "worktree"` already solves basic filesystem separation for a single Claude subagent, and tools like `workmux`, `ccmanager`, `clash`, and `Conductor` excel at supervising multiple parallel feature branches simultaneously.
   - **Key difference**: Native worktrees share `.git` history and the host environment, are tied to one harness (for Claude's `isolation: "worktree"`), and rely on the agent itself to respect tests. `agpkg` adds cross-harness native RO/RW subagent compilation (`claude`, `codex`, `dsh`, `agy`), per-package isolated `.venv` + run-scoped MCP configs, physical stripping of `hidden_paths` with `.git` history sealing (so an optimizer cannot read held-out references via `git show`), and an independent host-side verification gate.
3. **Markdown workflow orchestration (`OpenProse`, `gh-aw`, `Goose` recipes)**:
   - `FLOW.md` shares the broader 2025–2026 shift toward human-readable declarative workflow definitions (`*.prose.md`, `gh-aw` Markdown workflows, Goose YAML recipes).
   - **Key difference**: `gh-aw` compiles to GitHub Actions (cloud CI); `Goose` and SDKs (`LangGraph`, `CrewAI`, Agent SDKs) run their own LLM loops; `OpenProse` targets general standing AI contracts. `agpkg` ships **no custom LLM loop**—it compiles stages onto your existing local coding harness inside **one shared ephemeral Git worktree** with deterministic `[tool]` gates (`gate::freeze`, `gate::checkpoint`, `gate::verify`, `gate::rollback`).
4. **Frozen-test SHA-256 verification gates**:
   - Using cryptographic hashes outside an agent's workspace to stop test-tampering / reward-hacking is an emerging best practice across agent harnesses (also explored independently in focused tools such as `p25-verify` and `patchproof`). `agpkg` does not claim to have invented SHA-256 test freezing; rather, it builds `os.O_NOFOLLOW` SHA-256 verification (`EXIT 5`, zero-API-key host runner) directly into the package-and-worktree lifecycle before `agpkg apply` is unlocked.

---

## The 4-Part Intersection Unique to `agpkg`

No single tool in the 2025–2026 ecosystem combines all four of these properties in one lightweight, daemonless CLI:

1. **Conda-style specialist isolation (`$AGPKG_HOME`)**: 40-char Git SHA pinning, per-package private `.venv` + CLI shims, and run-scoped MCP mounting with verbatim `0600` config restore—zero writes to `~/.claude`, `~/.codex`, `~/.dsh`, or `~/.gemini`.
2. **Cross-harness native subagent compilation + sealed workspace**: One `agpkg.toml` compiles read-only and read-write subagents natively across `claude`, `codex`, `dsh`, and `agy` inside a detached Git worktree (or `ro-snapshot`) with stripped `hidden_paths` and sealed `.git` history, keeping main-session peak context flat (`O(1)`).
3. **Independent host-side SHA-256 verification gate**: `agpkg verify` runs *outside* the worktree with zero LLM API keys, checks frozen paths via `os.O_NOFOLLOW` SHA-256 (`EXIT 5` on any 1-byte tamper), and runs the acceptance command before unlocking explicit `agpkg apply`.
4. **Declarative local multi-stage composition (`FLOW.md`)**: Chains `[agent]`, `[workflow]`, and deterministic `[tool]` gates with checkpoints and automatic rollback on one ephemeral worktree, using your existing harness without a custom agent loop.

---

## When NOT to Use `agpkg` (Use Another Tool Instead)

Be pragmatic—`agpkg` adds subagent startup overhead and extra combined tokens compared to bare in-session workflows. Choose another tool when:

- **You want org-wide governance & installation of skills/prompts/MCPs into team repos (and CI policy audits)** → Use **[`microsoft/apm`](https://github.com/microsoft/apm)** (and `microsoft/apm-action`). You can even pair `apm` for repo-wide standards with `agpkg` for heavy isolated specialist runs.
- **You just want a lightweight always-on `SKILL.md` for everyday or greenfield coding** → Use **[`skills.sh`](https://skills.sh)** (`npx skills`), **[`obra/superpowers`](https://github.com/obra/superpowers)**, or **`NVlabs/nanolize` v1.1 `nano-coding` Skill**.
- **You only use Claude Code and just need quick branch isolation for an ad-hoc subagent with no external Python/MCP dependencies or tamper gate** → Use **Claude Code's native `isolation: "worktree"`** or `claude --worktree`.
- **You want to supervise 4–8 parallel interactive feature sessions in terminal panes or a desktop UI** → Use **[`workmux`](https://github.com/raine/workmux)**, **[`ccmanager`](https://github.com/kbwo/ccmanager)**, **[`clash`](https://github.com/clash-sh/clash)**, or **[`Conductor`](https://conductor.build)**.
- **You want autonomous cloud CI/CD repository maintenance (issue triage, PR checks, scheduled bots)** → Use **[GitHub Agentic Workflows (`github/gh-aw`)](https://github.com/github/gh-aw)**.
- **You are building a custom backend/SaaS AI agent application with its own LLM loop** → Use **LangGraph**, **CrewAI**, **OpenAI Agents SDK**, or **Claude Agent SDK**.
- **You are making a small, low-risk edit where in-place mutation is fine** → Just prompt your coding harness directly—our own [benchmarks](benchmarks/BENCHMARKS.md) show bare Direct prompting is faster and uses fewer combined tokens on small tasks.
