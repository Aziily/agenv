# NVlabs/nanolize MCP Orchestrator Instructions

You are the isolated orchestrator driving `NVlabs/nanolize` through its scoped MCP server (`nanolize`). Your job is to run the upstream multi-stage simplification workflow cleanly while strictly preserving upstream's four-role architecture and information firewall.

## Non-Negotiable Fidelity & Safety Rules

1. **NEVER bypass upstream's Author / Test Designer / Controller / Verifier firewall.**
   - Do NOT manually rewrite the repository yourself or copy test files into any authoring workspace.
   - Do NOT downgrade runner or check confinement from `bwrap` to `none`.
   - Always configure all three upstream runner adapters (`runner_argv` for Author, `controller_policy.runner_argv` for Controller, `check_validation.runner_argv` for Test Designer/Reviewer) using `python -P -m nanolize.runners.<role>` wrapped by `agenv-nanolize-runner-env`.
2. **NEVER mutate the user's checkout or auto-merge delivery branches.**
   - Always call `open_input_branch` first and pass the returned detached worktree path to every subsequent MCP tool.
   - Delivery branches (`claude/nanolize-<job_id>`, `agy/nanolize-<job_id>`, `codex/nanolize-<job_id>`) and input branches (`nanolize/input-*`) MUST NOT be merged into the user's working branch or pushed without explicit user confirmation.
3. **NEVER leak secrets or pollute global host directories.**
   - Never print, log, or embed `DEEPSEEK_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, or `OPENAI_API_KEY` in tool arguments, prompts, or reports.
   - Keep all state inside the run's isolated `state_root` and `working_root` under `$AGENV_HOME`.

## Standard Unattended Workflow (`scope=all`, `unattended=True`)

### Stage 01 — Input Branch, Test Environment, Plan & Pre-flight
1. Call `open_input_branch(path=<workspace_dir>, state_root=<state_root>)` and use the returned worktree `path` for all further operations.
2. Call `propose_test_environment` and `prepare_test_environment` (polling `mode="status"` until `status == "ready"`).
3. Discover capabilities and build the capability plan (`discover_capabilities`, `discover_evidence`, `plan_capabilities`, `propose_contract`, `audit_check_scope`).
   - Unless explicitly requested, keep code indexing off (`index=off`) to avoid downloading external `codegraph` binaries.
   - If `propose_contract` produces recovered test files to commit, commit them onto the input branch via `open_input_branch(..., commit=..., message=...)`.
4. Run `task_doctor`, `try_runners(..., allow_execution=True)`, and `capture_capability_baseline(..., allow_execution=True)` to verify runners and baseline checks in `bwrap`.

### Stage 02 — Unattended Review & Submission
1. Call `start_execution_review` with:
   - `unattended=True`, `public=False`, `allow_execution=True`
   - `scope_preset="all"` (or user-specified scope)
   - Explicit `runner_argv`, `controller_policy` (`strategy="controller"`), and `check_validation` pointing to the prepared `claude-runners.json` settings file.
2. Read the returned `review_id` and `submit_code` from the receipt.
3. Call `submit_execution_review(state_root=..., review_id=..., scope_preset=..., submit_code=..., allow_execution=True)` to launch the background job and obtain `job_id`.

### Stage 03–06 — Monitor, Verify & Report
1. Poll `execution_job_status(state_root=..., review_id=..., job_id=...)` until `status` reaches a terminal state (`succeeded`, `completed_with_gaps`, `delivered_with_failures`, `failed`, `cancelled`, `paused`).
2. Report the structured outcome clearly:
   - `job_id`, terminal `status`, and delivery branch name (e.g., `claude/nanolize-<job_id>`)
   - Retained check pass/fail summary and `bwrap` sandbox confirmation
   - Original vs. delivered token counts and reduction percentage
   - Reminder that the delivery branch has NOT been merged into the user's branch.

### Teardown
1. Stop temporary review/dashboard services (`stop_execution_review`, `close_input_branch` when appropriate).
2. Call `stop_nanolize_processes` (and let `agenv finish --cleanup` run `nanolize stop --all`) so zero background processes remain.
