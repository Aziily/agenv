# `tools/` — Reusable Env-Scoped Tool Packs (Isolated MCP Capabilities)

This directory packages **reusable external capability servers** as isolated `agenv` environments that attach directly to an `[agent]`'s isolated `env` — **not** standalone workflows and **not** global host plugins.

## Mental Model: Tools Belong Inside an Agent's `env`

- **`agenv`'s control plane is 100% native Harness subagents + CLI** (no MCP server is required to run `agenv`).
- An **`[agent]`'s `env`** owns everything that specialist needs to execute: its isolated `.venv`, CLI `shims`, and any **env-scoped external capability servers** (`[[mcp]]`, e.g., `nanolize serve`, `serena` LSP, `browser-use` CDP).
- Keeping these servers scoped to `$AGENV_HOME/envs/<name>/` and per-run `run_dir` / `harness_home` ensures **zero host dotfile pollution** (`~/.claude`, `~/.codex`, `~/.dsh`, `~/.gemini`, `~/.serena` remain untouched) and **zero Main-Agent context bloat**.
- By contrast, Flow-level **`[tool]`** primitives are reserved for **control flow & deterministic host guardrails** (`loop`/`while`, `hook`, `gate::freeze|verify|checkpoint|rollback`).

## Bundled Env-Scoped Tool Packs

| Tool Pack | Coordinate | Capability | Isolation Guard |
|---|---|---|---|
| [`serena`](serena/agenv.toml) | `code-nav::oraios::serena::main` | Semantic LSP symbol search, call-graph navigation, and surgical symbol-level editing (`21` MCP tools) | `SERENA_HOME={run_dir}/serena-home`, web dashboard disabled |
| [`browser-use`](browser-use/agenv.toml) | `web::browser-use::browser-use::main` | CDP-native browser automation and web QA (`browser-use --cli-mcp`) | `BH_AGENT_WORKSPACE={run_dir}/browser-workspace`, telemetry off, `browser-use close` cleanup |

## Usage

Install into `$AGENV_HOME/envs/` and inspect the recorded `shims` + `mcp_servers`:

```bash
agenv env create tools/serena/agenv.toml
agenv env create tools/browser-use/agenv.toml
agenv env inspect serena --json
```

Declare them in a project manifest (`agenv.project.toml`) or attach `[[mcp]]` inside an agent recipe so they load strictly inside the isolated run directory and never touch host global configs.
