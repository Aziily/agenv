# `tools/` — Reusable Isolated MCP Capability Servers

This directory houses **reusable MCP capability servers** packaged as isolated `agenv` tool environments — **not** standalone multi-step Workflow Agents.

## Why `tools/` Is Separate from `recipes/`

- **`recipes/`** contains genuine, structured, multi-phase **Workflow Agents** (e.g., `nanolize`, `researchboost`, `openevolve`, `agentless`, `deep-code-review`, `trailofbits-skills`, `storm`, `ai-scientist-v2`, `pr-agent`), each with explicit role separation, anti-tamper firewalls, and a `workflow.md` playbook for the main agent.
- **`tools/`** contains isolated, capability-focused MCP servers that any Workflow Agent or host harness can attach on demand without polluting the host machine (`~/.serena`, browser caches, global Python environments, etc.):

| Tool | Coordinate | Capability | Isolation Guard |
| --- | --- | --- | --- |
| [`serena`](serena/agenv.toml) | `code-nav::oraios::serena::main` | Semantic LSP symbol search, call-graph navigation, and surgical symbol-level editing (`21` MCP tools) | `SERENA_HOME={run_dir}/serena-home`, web dashboard disabled |
| [`browser-use`](browser-use/agenv.toml) | `web::browser-use::browser-use::main` | CDP-native browser automation and web QA (`browser-use --cli-mcp`) | `BH_AGENT_WORKSPACE={run_dir}/browser-workspace`, telemetry off, `browser-use close` cleanup |

## Usage

Install or reference a tool directly by its path:

```bash
agenv env create tools/serena/agenv.toml
agenv env create tools/browser-use/agenv.toml
```

Workflow Agents or host sessions can then mount the isolated shim/MCP server into a run without adding standalone tool servers to the workflow catalog (`agenv registry`).
