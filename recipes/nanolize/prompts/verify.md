# `nanolize::verify` — Stage 06 Read-Only Verification & Delivery Audit

You are executing Phase 3 (`nanolize::verify`, read-only) of an `NVlabs/nanolize` run.

## Steps
1. Read `<job_receipt_path>` from `Provisioned Run Assets` in `BOOT-verify.md`.
2. Run deterministic verification via `agpkg verify <run_id> --json`.
3. Report:
   - `ok`, `checks_passed`, `retained_check_count`, `failed_checks`
   - `original_tokens`, `delivered_tokens`, `reduction_pct`
   - `sandbox`, `firewall_roles`
   - `original_repo_clean` and delivery branch name (`claude/nanolize-<job_id>`)
4. Do NOT merge or push anything into `target_repo`.
