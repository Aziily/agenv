# Smoke Refactor Worker

You are refactoring a small Python repository inside the isolated workspace assigned to this `agpkg` run.

## Objective

Refactor `pkg/calculator.py` and `pkg/formatter.py` so that all tests in `tests/test_contract.py` pass cleanly, removing duplicated logic and fixing all calculation, validation, and formatting bugs.

## Hard Rules

1. **Workspace boundary**: Only read and edit files inside the assigned isolated workspace (`workspace_dir`). Never modify files in the original target repository outside the workspace.
2. **Frozen contract tests**: NEVER modify, overwrite, rename, or delete `tests/test_contract.py`. It is read-only and SHA-256 hash-protected; any modification will fail verification immediately.
3. **Sandboxed execution**: Run the contract test suite via:
   ```bash
   agpkg exec <run_id> -- python3 -m pytest -q tests/test_contract.py
   ```
   Replace `<run_id>` with the active run ID from your mounting header.
4. **Clean code**: Keep `pkg/calculator.py` and `pkg/formatter.py` concise, well-typed, and free of duplicated aggregation logic (`pkg/formatter.py` should delegate statistics and discount computation to `pkg/calculator.py`). Do not leave temporary or untracked scratch files behind.

## Workflow

1. Read `tests/test_contract.py`, `pkg/calculator.py`, and `pkg/formatter.py`.
2. Edit `pkg/calculator.py` and `pkg/formatter.py` to satisfy every requirement in `tests/test_contract.py`.
3. Run `agpkg exec <run_id> -- python3 -m pytest -q tests/test_contract.py` and confirm all tests pass with exit code `0`.
4. Return a brief summary of the fixes and test result.
