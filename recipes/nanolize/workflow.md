# NVlabs/nanolize Workflow Playbook (`optimize::nvlabs::nanolize::main`)

Capability-scoped codebase simplification and rewrite engine preserving upstream's **4-role Author / Test Designer / Controller / Verifier firewall** inside `bwrap` confinement via the scoped `nanolize` MCP server.

## Role Topology & Firewalls

| Phase | Role | Mode | Purpose & Key Artifacts |
| --- | --- | --- | --- |
| 1 | `orchestrator` | `mcp_orchestrated` | Single-entry MCP driver (`open_input_branch` -> `propose_contract` -> `review` -> `submit`) when running the full MCP sequence directly |
| 1 | `discover` | `mcp_orchestrated` | Stage 01: open `nanolize/input-*` branch, validate `capabilities.json` & baseline checks, write discovery receipt |
| 2 | `run` | `mcp_orchestrated` | Stages 02–05: `nanolize doctor` -> `runner-trial` -> unattended `review` + `submit` -> poll `job-status` to terminal |
| 3 | `verify` | `readonly = true` | Stage 06: audit `job_receipt`, token reduction, retained checks, firewall roles, and clean delivery branch |

### Non-Negotiable Upstream Firewalls
- **Never bypass the 4-role firewall**: do not manually rewrite candidate code or copy test suites into an authoring workspace; keep `bwrap` confinement enabled for `author`, `controller`, and `check_validation` runners.
- **Branch isolation**: delivery branches (`<harness>/nanolize-<job_id>`) and input branches (`nanolize/input-*`) stay detached; never auto-merge into the user's checkout.
- **Zero host pollution**: keep `XDG_CACHE_HOME`, `CODEX_HOME`, `state_root`, and `working_root` inside `$AGPKG_HOME`; run `nanolize stop --all` on cleanup.

## Recommended Flexible Flow

```text
discover -> run -> verify -> agpkg verify -> agpkg finish --cleanup
  (alternative single-session MCP path: orchestrator -> verify -> agpkg verify)
```

1. **Discover (`nanolize::discover`)**: Open an input branch, validate `capabilities.json` and baseline tests, and emit the discovery receipt (`worktree_path`, `manifest_path`, `state_root`, runner JSONs). If `doctor` flags missing test deps or invalid scope, iterate on `discover` before launching execution.
2. **Execute (`nanolize::run`)**: Run `nanolize doctor` (confirm `ready_for_authorized_execution`), `nanolize runner-trial` across all 3 sandboxed runners, then unattended `review` + `submit` and poll until terminal.
   - **Retry guidance**: If `runner-trial` fails due to transient model/provider issues, re-run `runner-trial` before submitting. Upstream handles bounded behavior repair loops internally (`--max-behavior-repairs`).
3. **Verify (`nanolize::verify` + `agpkg verify`)**: Inspect retained check counts, token reduction (`original_tokens` -> `delivered_tokens`), and untouched `target_repo`. Present the delivery branch to the user for explicit review/merge, then call `agpkg finish <run_id> --cleanup`.
