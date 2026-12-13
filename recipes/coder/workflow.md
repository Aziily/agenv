# Coder Atomic Agent Playbook (`build::local::coder::main`)

A zero-dependency, single-role implementation agent designed to apply clean, minimal production changes inside an isolated `git-worktree` + `bwrap` sandbox with `tests/**` frozen.

## Role Topology & Firewall

| Phase | Role | Mode | Isolation Firewall | Primary Output |
| --- | --- | --- | --- | --- |
| 1 | `coder` | `readonly = false` | `tests/` read-only in `bwrap` + `tests/**` SHA-256 protected | Minimal production patch + `agenv exec` test output |

## Recommended Usage

```text
agenv prepare -> agenv freeze -> coder -> agenv verify -> agenv finish --cleanup
```

1. **Freeze Tests**: Lock `tests/**` before `coder` makes any edits.
2. **Implement**: Provide the approved plan or task spec to `coder`, which edits production files and runs `agenv exec <run_id> --role coder -- pytest -q`.
3. **Verify or Debug**: On test failures, hand off to `debug::local::debugger::main`; once passing, run `verify::local::verifier::main` and `agenv verify`.
