# Trail of Bits Security Audit Workflow Playbook (`security::trailofbits::trailofbits-skills::main`)

A strictly **read-only**, 3-stage Security Audit Workflow built on Trail of Bits' upstream `SKILL.md` methodology cards (`ro-snapshot` + `bwrap`) that separates attack-surface discovery and vulnerability hunting from adversarial false-positive elimination.

## Role Topology & Firewalls

| Phase | Role | Mode | Upstream Skills Mounted | Primary Output |
| --- | --- | --- | --- | --- |
| 1 | `auditor` | `readonly = true` (`ro-snapshot`) | `entry-point-analyzer`, `audit-context-building`, `function-analyzer`, `sharp-edges`, `differential-review`, `variant-analysis` | Attack-surface map + evidence-backed candidate findings |
| 2 | `triage` | `readonly = true` (`ro-snapshot`) | `fp-check`, `post-patch-validation`, `supply-chain-risk-auditor` | Filtered `CONFIRMED` / `NEEDS_CONTEXT` / `FALSE_POSITIVE` report + remediation plan |

### Non-Negotiable Read-Only Firewall
- **Zero Repo Mutation**: Runs on an immutable `ro-snapshot` workspace; neither `auditor` nor `triage` may modify target files.
- **Independent False-Positive Challenge**: Phase 2 (`triage`) runs in a fresh context so it actively challenges Phase 1's claims via `fp-check` instead of rubber-stamping them.

## Recommended 3-Stage Security Audit Flow

```text
agenv prepare (ro-snapshot)
  -> Stage 1: Recon & Attack-Surface Mapping (auditor)
  -> Stage 2: Multi-Skill Deep Audit & Variant Hunt (auditor)
  -> Stage 3: Triage, FP-Check & Verification (triage)
  -> [optional: loop back to auditor for variant-analysis on newly confirmed root causes]
  -> agenv finish --cleanup
```

1. **Stage 1 — Recon (`trailofbits-skills::auditor`)**: Map all untrusted entry points, trust boundaries, auth/privilege checks, and security invariants using `entry-point-analyzer` and `audit-context-building`. (For small repos, Stages 1 and 2 can run in one `auditor` pass; for large repos, run Recon first and fan out Stage 2 by subsystem.)
2. **Stage 2 — Multi-Skill Deep Audit (`trailofbits-skills::auditor`)**: Apply `sharp-edges`, `differential-review` (for recent commits/PRs), and `variant-analysis` to enumerate candidate vulnerabilities with exact `file:line`, attacker-controlled dataflow, exploit preconditions, and severity.
3. **Stage 3 — Triage & Verification (`trailofbits-skills::triage`)**: Spawn `trailofbits-skills::triage` with the candidate findings. It challenges reachability and sanitizers (`fp-check`), inspects supply-chain risks (`supply-chain-risk-auditor`), or validates candidate fixes (`post-patch-validation`), outputting only verified, actionable findings.
   - **Variant Loop**: For any `CONFIRMED` Critical/High bug class, optionally re-run `auditor` scoped strictly to `variant-analysis` across sibling modules, then re-triage.
4. **Cleanup**: Confirm zero target mutations and call `agenv finish <run_id> --cleanup`.
