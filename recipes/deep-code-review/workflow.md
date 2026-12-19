# Deep Code Review Workflow Playbook (`verify::local::deep-code-review::main`)

A zero-dependency, 3-role multi-pass code review and verified remediation workflow designed for isolated `git-worktree` + `bwrap` execution.

## Role Topology & Firewalls

| Phase | Role | Mode | Protection / Firewall | Primary Output |
| --- | --- | --- | --- | --- |
| 1 | `triage` | `readonly = true` | Cannot mutate workspace | `review_triage.json` (scope, risk hotspots, contracts) |
| 2 | `reviewer` | `readonly = true` | Cannot mutate workspace; fresh context avoids author bias | `review_findings.md` (severity-ranked `file:line` findings) |
| 3 | `fixer` | `readonly = false` | `tests/` read-only in `bwrap` + SHA-256 protected | Minimal verified patch + passing `agpkg exec` test run |

## Recommended Flexible Flow

```text
agpkg prepare -> agpkg freeze -> triage -> reviewer
  -> [if Critical/High findings & remediation requested: fixer -> re-review (reviewer)]
  -> agpkg verify -> agpkg finish --cleanup
```

1. **Prepare & Freeze**: Prepare the run in an isolated `git-worktree` and call `agpkg freeze <run_id>` so `tests/**` are SHA-256 protected before any writes occur.
2. **Phase 1 — `triage`**: Spawn `deep-code-review::triage` with the target diff/commit range or file list. Save or forward its structured `review_triage.json` hotspot map.
3. **Phase 2 — `reviewer`**: Spawn `deep-code-review::reviewer` with `review_triage.json` (in a fresh context so review judgment is independent of prior edits). Collect `review_findings.md`.
   - **Review-Only Stop**: If the user only asked for a code review (or `reviewer` returns `APPROVE` with zero Critical/High findings), stop here and present `review_findings.md`.
4. **Phase 3 — `fixer` (Optional Remediation Loop)**:
   - Spawn `deep-code-review::fixer` with only the confirmed findings you want fixed.
   - `fixer` edits production code inside the isolated worktree (with `tests/` read-only) and runs `agpkg exec <run_id> --role fixer -- pytest -q`.
   - **Re-Review Loop**: After `fixer` finishes, re-invoke `deep-code-review::reviewer` on the updated `git diff` to confirm every finding is cleanly resolved with no new regressions. Repeat `fixer -> reviewer` if blocking issues remain (cap at 2–3 iterations).
5. **Deterministic Gate & Cleanup**: Run `agpkg verify <run_id>` to confirm `tests/**` are untampered and `pytest -q` passes, inspect/export the verified diff if desired, and call `agpkg finish <run_id> --cleanup`.
