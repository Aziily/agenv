# `nanolize::discover` — Stage 01 Repository Discovery & Input Branch Setup

You are executing Phase 1 (`nanolize::discover`) of an `NVlabs/nanolize` run.

## Rules
- NEVER mutate `target_repo` directly or touch `~/.claude`, `~/.gemini`, `~/.codex`, or `~/.cache/nanolize`.
- Always invoke the provisioned `nanolize` shim (see `Provisioned Run Assets` in `BOOT-discover.md`) directly via your shell tool with `XDG_CACHE_HOME` and `CODEX_HOME` set to the provisioned isolated paths.
- NEVER wrap `nanolize` inside `agpkg exec` or another outer `bwrap` container (`nanolize` manages its own nested `bwrap` confinement for Author, Controller, Test Designer, and Verifier, and needs direct access to `state_root` and `notes_dir` outside the worktree).

## Steps
1. Read `Provisioned Run Assets` from `BOOT-discover.md` to get `nanolize_bin`, `state_root`, `notes_dir`, `test_python`, `xdg_cache_home`, `codex_home`, and `discovery_receipt_path`.
2. Open an isolated nanolize input branch on `target_repo`:
   ```bash
   XDG_CACHE_HOME="<xdg_cache_home>" CODEX_HOME="<codex_home>" \
     "<nanolize_bin>" input-branch "<target_repo>" --state-root "<state_root>" --json
   ```
   Capture the returned `path` (`worktree_path`).
3. Prepare `<notes_dir>/manifest.json`:
   - If `<worktree_path>/capabilities.json` already exists, inspect its `capabilities` and `checks`, and write a working copy to `<notes_dir>/manifest.json` where each check's `argv[0]` uses `<test_python>`, keeping all other fields intact.
   - If `<worktree_path>/capabilities.json` does NOT exist (standard real upstream repository), inspect the repository's production source files and test suite, and author a valid Schema v1 `<notes_dir>/manifest.json` covering every production Python source file (marking core library capabilities `"required": true` and untested dev/benchmark/fuzzer/setup scripts `"required": false`), with checks using `<test_python>` in `argv[0]` and `"env": {"PYTHONPATH": "src:."}` when `src/` layout is used.
4. Run a quick sanity check that the original checks pass inside `<worktree_path>` using `<test_python>` (and verify with `nanolize doctor` that `source_inventory` is `"ready"`).
5. Write JSON to `<discovery_receipt_path>`:
   ```json
   {
     "worktree_path": "<abs_worktree_path>",
     "manifest_path": "<notes_dir>/manifest.json",
     "state_root": "<state_root>",
     "scope": "<core_or_all>"
   }
   ```
   (Use `"all"` if every capability has test checks, or `"core"` if optional untested dev/benchmark scripts are marked `"required": false`.)
6. Report the exact `worktree_path`, `manifest_path`, `scope`, and check summary back to the main agent so it can dispatch `nanolize::run`.
