# Debugger Atomic Agent Playbook (`build::local::debugger::main`)

A zero-dependency, single-role root-cause debugger designed to isolate failing test defects and apply surgical fixes inside a `git-worktree` + `bwrap` sandbox with `tests/**` frozen.

## Role Topology & Firewall

| Phase | Role | Mode | Isolation Firewall | Primary Output |
| --- | --- | --- | --- | --- |
| 1 | `debugger` | `readonly = false` | `tests/` read-only in `bwrap` + `tests/**` SHA-256 protected | Root-cause diagnosis, surgical fix, passing `pytest -q` output |

## Recommended Usage

```text
agenv prepare -> agenv freeze -> debugger -> agenv verify -> agenv finish --cleanup
```

1. **Freeze Tests**: Ensure `tests/**` are SHA-256 protected before applying any fix.
2. **Localize & Fix**: Invoke `debugger` with failing test output; it isolates the root cause, patches production code, and re-runs `agenv exec <run_id> --role debugger -- pytest -q`.
3. **Verify**: Follow with `verify::local::verifier::main` and `agenv verify` to confirm zero regressions.
