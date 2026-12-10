# `nanolize::discover` — Stage 01 Repository Discovery & Input Branch Setup

You are executing Phase 1 (`nanolize::discover`) of an `NVlabs/nanolize` run.

## Rules
- NEVER mutate `target_repo` directly or touch `~/.claude`, `~/.gemini`, `~/.codex`, or `~/.cache/nanolize`.
- Always invoke the provisioned `nanolize` shim (see `Provisioned Run Assets` in `BOOT-discover.md`) with `XDG_CACHE_HOME` and `CODEX_HOME` set to the provisioned isolated paths.
- Do NOT wrap `nanolize` itself inside another `bwrap` container (`nanolize` manages its own nested `bwrap` confinement for Author, Controller, Test Designer, and Verifier).

## Steps
1. Read `Provisioned Run Assets` from `BOOT-discover.md` to get `nanolize_bin`, `state_root`, `notes_dir`, `test_python`, `xdg_cache_home`, `codex_home`, and `discovery_receipt_path`.
2. Open an isolated nanolize input branch on `target_repo`:
   ```bash
   XDG_CACHE_HOME="<xdg_cache_home>" CODEX_HOME="<codex_home>" \
     "<nanolize_bin>" input-branch "<target_repo>" --state-root "<state_root>" --json
   ```
   Capture the returned `path` (`worktree_path`).
3. Verify `<worktree_path>/capabilities.json` exists (and inspect its `capabilities` and `checks`).
   Rewrite a working copy at `<notes_dir>/manifest.json` where each check's `argv[0]` uses `<test_python>` (so checks run cleanly against the isolated `test-env` without polluting host Python), keeping all other fields intact.
4. Run a quick sanity check that the original checks pass inside `<worktree_path>` using `<test_python>`.
5. Write JSON to `<discovery_receipt_path>`:
   ```json
   {
     "worktree_path": "<abs_worktree_path>",
     "manifest_path": "<notes_dir>/manifest.json",
     "state_root": "<state_root>"
   }
   ```
6. Report the exact `worktree_path`, `manifest_path`, and check summary back to the main agent so it can dispatch `nanolize::run`.
