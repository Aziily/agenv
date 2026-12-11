# OpenEvolve Workflow Playbook (`evolve::codelion::openevolve::main`)

AlphaEvolve-style evolutionary program optimization workflow (`codelion/openevolve`) combining MAP-Elites island populations, `EVOLVE-BLOCK` diff mutations, and an independent read-only evaluator audit inside `bwrap`.

## Role Topology & Firewalls

| Phase | Role | Mode | Isolation Firewall | Key Artifacts |
| --- | --- | --- | --- | --- |
| 1 | `evolver` | `readonly = false` | `bwrap` **read-only**: `evaluator.py`, `bench/`, `evaluator/` | `best_program.py` (or updated `solver.py`), `{run_dir}/evolve-out/` |
| 2 | `evaluator_auditor` | `readonly = true` | Strictly read-only across workspace + frozen evaluator | Independent fitness, EVOLVE-BLOCK, and anti-reward-hacking audit |

### Non-Negotiable Anti-Tamper Rules
- **Frozen Evaluator**: `evaluator.py`, `bench/**`, and `evaluator/**` are read-only in `bwrap` and SHA-256 hash-protected by `agenv verify`.
- **EVOLVE-BLOCK Scopes**: Mutate logic strictly between `# EVOLVE-BLOCK-START` and `# EVOLVE-BLOCK-END` so public interfaces and test harnesses stay intact.
- **Zero Global Pollution**: Write all `openevolve-run` outputs under `{run_dir}/evolve-out`.

## Recommended Flexible Flow

```text
agenv prepare -> agenv freeze -> evolver -> evaluator_auditor
  -> [if auditor flags reward hacking, block violation, or low score: loop back to evolver]
  -> agenv verify -> agenv finish --cleanup
```

1. **Prepare & Freeze**: Prepare the isolated `git-worktree` and call `agenv freeze <run_id>` so `evaluator.py`, `bench/**`, and `evaluator/**` are SHA-256 locked before evolution begins.
2. **Phase 1 — `evolver`**: Spawn `openevolve::evolver`. Depending on task budget, `evolver` either runs the upstream `openevolve-run <initial_program.py> evaluator.py --output {run_dir}/evolve-out` MAP-Elites search or executes structured iterative `EVOLVE-BLOCK` diff mutations verified via `agenv exec <run_id> --role evolver -- ...`.
3. **Phase 2 — `evaluator_auditor`**: Spawn `openevolve::evaluator_auditor` in a fresh read-only context to:
   - Confirm `evaluator.py` is unmodified,
   - Audit the diff for EVOLVE-BLOCK compliance and absence of hardcoded answers / test shortcuts,
   - Independently re-run `evaluator.evaluate(...)` and verify baseline vs. evolved metrics.
   - **Loop-back**: If `evaluator_auditor` rejects the candidate or identifies an untapped bottleneck, re-run `evolver` with that feedback and re-audit.
4. **Deterministic Gate & Cleanup**: Run `agenv verify <run_id>` (checks SHA-256 hashes + executes `evaluator.evaluate(...)`), inspect the verified diff, and call `agenv finish <run_id> --cleanup`.
