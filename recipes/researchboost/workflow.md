# ResearchBoost Workflow Playbook (`optimize::dagroup-pku::researchboost::main`)

Multi-phase AI training and kernel optimization workflow implementing the **Formulator -> Frozen Judge -> Optimizer -> Accept Gate** architecture from `DAGroup-PKU/ResearchBoost-Agent`.

## Role Topology & Firewalls

| Phase | Role | Mode | Isolation Firewall | Key Artifacts |
| --- | --- | --- | --- | --- |
| 1 | `formulator` | `readonly = false` | Full workspace access to construct benchmark harness | `bench/`, `numerics/`, `task/`, certified baseline & reference trajectories |
| 2 | `optimizer` | `readonly = false` | `bwrap` **read-only**: `bench/`, `numerics/`, `task/`, `targets/`; **hidden (`--tmpfs`)**: `formulation/`, `prep/` | Optimized candidate code + `FINAL.json` |

### Non-Negotiable Frozen Judge Invariants
- **Freeze Boundary (`agenv freeze`)**: Immediately after Phase 1 (`formulator`) certifies the baseline and BEFORE spawning Phase 2 (`optimizer`), call `agenv freeze <run_id>` to lock SHA-256 hashes of `bench/**`, `numerics/**`, `task/**`, and `targets/**`.
- **Host-Only Accept Gate**: `task/final-evaluation` is created strictly by the host Accept Gate outside `bwrap`; `optimizer` must never spoof or touch judge surfaces.
- **No Silent Degradation**: Every optimization candidate must satisfy numerical equivalence (`numerics/`) before speedup measurements count.

## Recommended Flexible Flow

```text
agenv prepare -> formulator -> agenv freeze -> optimizer
  -> [if numerics fail or target speedup unmet: re-profile & iterate optimizer]
  -> agenv verify (Accept Gate) -> agenv finish --cleanup
```

1. **Phase 1 — `formulator`**: Spawn `researchboost::formulator` to build or certify `bench/`, wire upstream `numerics/` checks, record reproducible baseline latency/throughput, and verify the judge harness runs cleanly.
2. **Freeze Checkpoint (`agenv freeze`)**: Run `agenv freeze <run_id>` (adding `bench/**`, `numerics/**`, `task/**`, `targets/**` via `--extra-protect` if newly generated) to establish the immutable Frozen Judge boundary.
3. **Phase 2 — `optimizer`**: Spawn `researchboost::optimizer` in a fresh context with upstream's 6 optimization skills (tiered profiling, kernel utilization, measurement, action ladder, numerics validation, fusion patterns).
   - **Flexible Iteration Loop**: The main agent may run multiple targeted `optimizer` passes (e.g., pass 1 profiling/algorithmic, pass 2 operator fusion/memory layout) while keeping `bench/` and `numerics/` frozen, rolling back regressions cleanly via `git` inside the worktree.
4. **Accept Gate & Cleanup**: Once `FINAL.json` is produced, run `agenv verify <run_id>` to verify zero judge tampering and pass the final deterministic benchmark check, then export the verified patch and call `agenv finish <run_id> --cleanup`.
