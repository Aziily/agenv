# Brainstorm Atomic Agent Playbook (`plan::local::brainstorm::main`)

A zero-dependency, single-role read-only planning agent designed to explore architectural options and emit a concrete execution plan before any code changes begin.

## Role Topology & Firewall

| Phase | Role | Mode | Isolation Firewall | Primary Output |
| --- | --- | --- | --- | --- |
| 1 | `brainstorm` | `readonly = true` | Cannot mutate workspace; isolated parent context | Structured architectural options, trade-offs, and file-level implementation plan |

## Recommended Usage

```text
agent:plan::local::brainstorm::main -> gate:freeze(tests/**) -> agent:build::local::coder::main
```

1. **Inspect & Plan**: Invoke `brainstorm` in read-only mode on the target task and repository context.
2. **Hand Off**: Pass the recommended option and ordered file-level plan to downstream implementation (`build::local::coder::main`) or composition flows (`flows/dev-ship-loop.flow.md`).
