# Verifier Atomic Agent Playbook (`verify::local::verifier::main`)

A zero-dependency, single-role read-only verification agent designed to independently run tests, review diffs, and check contracts in a fresh context before promoting changes.

## Role Topology & Firewall

| Phase | Role | Mode | Isolation Firewall | Primary Output |
| --- | --- | --- | --- | --- |
| 1 | `verifier` | `readonly = true` | Cannot mutate workspace; fresh context avoids author bias | Structured `PASS`/`FAIL` verification report with evidence |

## Recommended Usage

```text
agent:build::local::coder::main -> agent:verify::local::verifier::main -> gate:verify
```

1. **Independent Audit**: Invoke `verifier` in strictly read-only mode after implementation or workflow composition.
2. **Promote or Iterate**: If `PASS`, run deterministic `agpkg verify` and promote; if `FAIL`, feed findings back to `build::local::coder::main` or `build::local::debugger::main`.
