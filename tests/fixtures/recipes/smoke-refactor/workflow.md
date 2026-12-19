# Smoke Refactor Workflow Playbook (`build::local::smoke-refactor::main`)

Tier 0 fast, zero-dependency offline smoke workflow used to verify end-to-end `agpkg` isolation (`git-worktree` + `bwrap` read-only contract protection + hidden secrets + deterministic `agpkg verify`).

## Role Topology & Firewalls

| Phase | Role | Mode | Isolation Firewall | Primary Output |
| --- | --- | --- | --- | --- |
| 1 | `worker` | `readonly = false` | `bwrap` **read-only**: `tests/test_contract.py`; **hidden**: `.agpkg_secret_notes`; SHA-256 protected `tests/test_contract.py` | Cleanly refactored `pkg/calculator.py` & `pkg/formatter.py` passing contract tests |

### Non-Negotiable Smoke Invariants
- **Frozen Contract**: `tests/test_contract.py` is read-only inside `bwrap` and SHA-256 verified by `agpkg verify`.
- **Hidden Context**: `.agpkg_secret_notes` is masked via `--tmpfs` inside `bwrap` to validate secret-hiding guarantees.
- **Untouched Target Repo**: All edits stay inside the ephemeral `git-worktree` until explicitly exported.

## Recommended Flexible Flow

```text
agpkg prepare -> agpkg freeze -> worker
  -> [if pytest fails: inspect failure output and retry worker]
  -> agpkg verify -> agpkg finish --cleanup
```

1. **Prepare & Freeze**: Prepare the isolated `git-worktree` and call `agpkg freeze <run_id>` to lock `tests/test_contract.py`.
2. **Phase 1 — `worker`**: Spawn `smoke-refactor::worker` to read `tests/test_contract.py`, deduplicate/fix `pkg/calculator.py` and `pkg/formatter.py`, and run `agpkg exec <run_id> -- python3 -m pytest -q tests/test_contract.py`.
3. **Deterministic Gate & Cleanup**: Run `agpkg verify <run_id>` (asserts `tampered_files == []` and `pytest -q tests/test_contract.py` exit `0`), then call `agpkg finish <run_id> --cleanup`.
