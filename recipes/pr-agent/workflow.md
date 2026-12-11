# PR-Agent Workflow Playbook (`review::codium-ai::pr-agent::main`)

Pull-request review, description, and code-improvement workflow (`Codium-ai/pr-agent`) supporting both remote PRs and **fully offline local git diffs** (`--stdin` / `--diff-file`) inside an isolated `git-worktree` + `bwrap` sandbox.

## Role Topology & Firewalls

| Phase | Role | Mode | Upstream Assets | Primary Output |
| --- | --- | --- | --- | --- |
| 1 | `reviewer` | `readonly = true` | `pr_reviewer_prompts.toml`, `pr_description_prompts.toml`, `pr-agent` CLI shim | `{run_dir}/review.md`, `{run_dir}/review.json` (summary, effort score, bugs/security/tests) |
| 2 | `improver` | `readonly = false` | `pr_add_docs.toml`, `pr_update_changelog_prompts.toml` | Scoped bug fixes, edge-case guards, docstrings, and changelog updates |

### Key Isolation & Fidelity Rules
- **Read-Only First Pass**: Phase 1 (`reviewer`) never edits repository files; it audits `git diff` (either directly or via `git diff HEAD~1...HEAD | pr-agent --stdin --output {run_dir}/review.md --json-output {run_dir}/review.json review`).
- **Scoped Remediation**: Phase 2 (`improver`) applies only approved suggestions strictly within the PR's scope and keeps the diff clean (`git diff --check`).

## Recommended Flexible Flow

```text
agenv prepare -> reviewer
  -> [if improvements approved: improver -> optional reviewer re-check]
  -> agenv verify (git diff --check) -> agenv finish --cleanup
```

1. **Phase 1 — `reviewer`**: Spawn `pr-agent::reviewer` on the target diff/branch. Collect the PR summary, effort estimate, and prioritized findings (`review.md` / `review.json`).
   - **Review-Only Exit**: If the user only requested a PR review or description, stop here and report findings without spawning `improver`.
2. **Phase 2 — `improver`**: Filter which suggestions to apply, then spawn `pr-agent::improver` inside the isolated worktree to implement fixes, missing edge-case guards, docstrings, or changelog entries and run affected tests.
   - **Re-Review Loop**: Re-invoke `pr-agent::reviewer` on the updated diff if substantial logic changed to confirm no regressions were introduced.
3. **Verify & Cleanup**: Run `agenv verify <run_id>` (`git diff --check`), inspect/export the verified patch, and call `agenv finish <run_id> --cleanup`.
