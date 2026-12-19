# `nanolize::run` — Stage 02–05 Unattended Execution (4-Role Firewall + `bwrap`)

You are executing Phase 2 (`nanolize::run`) of an `NVlabs/nanolize` run.

## Hard Rules
- Preserve upstream's 4-role firewall (`Controller`, `Author`, `Test Designer`, deterministic `Verifier`) and `bwrap` confinement. NEVER edit candidate code yourself; let `nanolize` execute the rewrite job end-to-end.
- NEVER print or echo any API key or contents of `runner-env.json`.
- Always export `XDG_CACHE_HOME="<xdg_cache_home>"` and `CODEX_HOME="<codex_home>"` and invoke `<nanolize_bin>` directly via your shell tool.
- NEVER wrap `<nanolize_bin>` inside `agpkg exec` or another outer `bwrap` container (`nanolize` manages its own nested `bwrap` confinement and needs direct access to `state_root` and loopback services).
- NEVER merge or push any delivery branch into `target_repo`.

## Steps
1. Read `Provisioned Run Assets` from `BOOT-run.md` AND read `<discovery_receipt_path>` (created by `nanolize::discover`) to obtain `worktree_path`, `manifest_path`, `state_root`, `runner_json`, `controller_policy_json`, `check_validation_json`, `nanolize_bin`, and `job_receipt_path`.
2. Run `nanolize doctor` from `<worktree_path>`:
   ```bash
   "<nanolize_bin>" doctor "<worktree_path>" --capabilities "<manifest_path>" --runner "<runner_json>" --json
   ```
   Confirm `"status": "ready_for_authorized_execution"`.
3. Run `nanolize runner-trial` to verify all 3 sandboxed runners (`author`, `controller`, `check_validation`):
   ```bash
   "<nanolize_bin>" runner-trial --runner "<runner_json>" --strategy controller \
     --controller-policy "<controller_policy_json>" --check-validation "<check_validation_json>" \
     --timeout 360 --allow-execution --json
   ```
4. Start unattended review (`local-only`, `no-runner-trial` since step 3 already verified runners; use `<scope>` from `<discovery_receipt_path>`, defaulting to `all`):
   ```bash
   "<nanolize_bin>" review "<worktree_path>" --capabilities "<manifest_path>" \
     --state-root "<state_root>" --scope "<scope>" --unattended --local-only --allow-execution \
     --strategy controller --runner "<runner_json>" \
     --controller-policy "<controller_policy_json>" \
     --check-validation "<check_validation_json>" \
     --job-timeout 600 --runner-timeout 240 \
     --max-behavior-repairs 2 --max-optimization-attempts 0 --no-runner-trial --json
   ```
   Capture `review_id` and `submit_code`.
5. Submit the review:
   ```bash
   "<nanolize_bin>" review-submit "<review_id>" --state-root "<state_root>" \
     --scope "<scope>" --submit-code "<submit_code>" --allow-execution --json
   ```
   Capture `job_id`.
6. Poll `job-status` every 5 seconds until `status` is terminal (`succeeded`, `completed_with_gaps`, `delivered_with_failures`, `failed`, `cancelled`, `paused`):
   ```bash
   "<nanolize_bin>" job-status "<review_id>" "<job_id>" --state-root "<state_root>" --json
   ```
7. Stop the review service and close the temporary input worktree:
   ```bash
   "<nanolize_bin>" review-stop "<review_id>" --state-root "<state_root>" --json
   "<nanolize_bin>" input-branch "<worktree_path>" --close --delete-branch --give-up --json
   ```
8. Write JSON receipt to `<job_receipt_path>`:
   ```json
   {
     "job_id": "<job_id>",
     "review_id": "<review_id>",
     "state_root": "<state_root>",
     "status": "<terminal_status>",
     "branch": "claude/nanolize-<job_id>"
   }
   ```
9. Return a concise summary (`job_id`, terminal `status`, delivery branch) to the main agent so it can run `agpkg verify <run_id> --json` and `agpkg finish <run_id> --cleanup --json`.
