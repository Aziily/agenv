# Agentless Workflow Playbook (`repair::openautocoder::agentless::main`)

Structured 3-phase SWE fault-repair pipeline (`OpenAutoCoder/Agentless`) enforcing strict separation between **hierarchical read-only Localization**, **minimal scoped Repair**, and **independent read-only Validation & Reranking**.

## Role Topology & Firewalls

| Phase | Role | Mode | Isolation Firewall | Key Artifacts |
| --- | --- | --- | --- | --- |
| 1 | `localizer` | `readonly = true` | Cannot edit any file; narrows Repo -> Files -> Symbols -> Lines | Structured localization handoff (`files`, `symbols`, `line_ranges`, `root_cause`) |
| 2 | `repairer` | `readonly = false` | `tests/` read-only in `bwrap` + `tests/**/*.py` SHA-256 frozen | Minimal SEARCH/REPLACE patch strictly at localized spans |
| 3 | `validator` | `readonly = true` | `src/` read-only; runs reproduction & regression checks without mutating tracked files | Pass/fail verdict, reproduction proof, rerank decision |

### Non-Negotiable Pipeline Firewalls
- **No Premature Editing**: Phase 1 (`localizer`) must never patch code — separating fault localization from patching prevents tunnel vision and speculative edits.
- **Frozen Tests**: Existing `tests/**/*.py` are read-only in Phase 2 (`repairer`) and SHA-256 checked by `agenv verify`. Never weaken tests to make a patch pass.
- **Independent Validation**: Phase 3 (`validator`) inspects `git diff` and executes `pytest -q` + ephemeral reproduction checks in a fresh read-only context.

## Recommended Flexible Flow

```text
agenv prepare -> agenv freeze -> localizer -> repairer -> validator
  -> [if validator fails: route back to repairer (patch flaw) or localizer (wrong root cause)]
  -> agenv verify -> agenv finish --cleanup
```

1. **Prepare & Freeze**: Prepare an isolated `git-worktree` and call `agenv freeze <run_id>` to lock `tests/**/*.py`.
2. **Phase 1 — `localizer`**: Spawn `agentless::localizer` with the issue description / failing trace. It executes the 3-step narrowing funnel (suspect files -> classes/functions -> exact line ranges & root cause).
3. **Phase 2 — `repairer`**: Spawn `agentless::repairer` with the localization handoff to apply a minimal, idiomatic fix strictly at the localized spans.
4. **Phase 3 — `validator`**: Spawn `agentless::validator` to inspect `git diff`, run `pytest -q` via `agenv exec`, and execute an ephemeral reproduction check for the reported bug.
   - **Adaptive Retry**: If validation fails because the fix was incomplete, send `validator`'s failure trace back to `repairer`. If the root cause itself was mislocalized, re-run `localizer` with the new evidence before patching again (cap at 2–3 cycles).
5. **Deterministic Gate & Cleanup**: Run `agenv verify <run_id>` (`tests/**/*.py` SHA-256 + `pytest -q`), export the verified patch if ready, and call `agenv finish <run_id> --cleanup`.
