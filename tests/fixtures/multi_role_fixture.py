"""Shared two-role (`reviewer` + `fixer`) recipe fixture for native multi-subagent E2E tests."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from agenv.schema import Recipe, load_recipe


def build_multi_role_fixture(
    recipe_dir: Path,
    *,
    harness: Literal["codex", "dsh"] = "codex",
) -> tuple[Recipe, Path]:
    """Create a 2-role review-and-fix recipe (readonly `reviewer` + writable `fixer`)."""
    prompts_dir = recipe_dir / "prompts"
    prompts_dir.mkdir(parents=True, exist_ok=True)

    if harness == "dsh":
        reviewer_prompt = (
            "You are the strict read-only code reviewer subagent.\n"
            "Read ONLY `tests/test_contract.py`, `pkg/calculator.py`, and `pkg/formatter.py` "
            "using the file `read` tool (do NOT run shell commands or `agenv exec`, and do NOT "
            "modify any files).\n"
            "Immediately return a concise bulleted list of every bug and exact minimal fix."
        )
        fixer_prompt = (
            "You are the implementation fixer subagent.\n"
            "Directly edit `pkg/calculator.py` and `pkg/formatter.py` in the current working "
            "directory so `python3 -m pytest -q tests/test_contract.py` passes completely.\n"
            "NEVER modify `tests/test_contract.py`.\n"
            "Run `python3 -m pytest -q tests/test_contract.py` directly via bash (do NOT call "
            "`agenv exec`), confirm all tests pass, and reply in 2 sentences."
        )
        reviewer_desc = "Strict read-only code reviewer that diagnoses bugs without edits."
        fixer_desc = "Writable code fixer that patches source files and verifies pytest."
    else:
        reviewer_prompt = (
            "You are the strict read-only code reviewer subagent (shell_tool disabled).\n"
            "Analyze the Python files and contract tests supplied in your prompt.\n"
            "Immediately return a concise bulleted list of every bug and exact minimal fix."
        )
        fixer_prompt = (
            "You are the implementation fixer subagent.\n"
            "Directly edit `pkg/calculator.py` and `pkg/formatter.py` in the current working "
            "directory so `python3 -m pytest -q tests/test_contract.py` passes completely.\n"
            "NEVER modify `tests/test_contract.py`.\n"
            "Run `python3 -m pytest -q tests/test_contract.py` directly (do NOT invoke "
            "`agenv exec`), confirm all tests pass, and reply concisely in 2 sentences."
        )
        reviewer_desc = "Strict read-only code reviewer (shell_tool disabled)."
        fixer_desc = "Writable code fixer that edits source files and runs pytest."

    (prompts_dir / "reviewer.md").write_text(reviewer_prompt, encoding="utf-8")
    (prompts_dir / "fixer.md").write_text(fixer_prompt, encoding="utf-8")

    recipe_path = recipe_dir / "agenv.toml"
    recipe_path.write_text(
        f"""\
schema_version = "1.0"

[agent]
name = "multi-role-demo"
version = "0.1.0"
description = "Two-role review-and-fix workflow (readonly reviewer + writable fixer)."
upstream_repo = ""
upstream_ref = ""
integration_mode = "multi_phase_subagent"

[runtime]
python = ">=3.11"
system_bins = ["git"]
install_steps = []
shims = []
env_passthrough = ["DEEPSEEK_API_KEY"]

[isolation]
workspace_mode = "git-worktree"
sandbox = "bwrap"
readonly_paths = ["tests/test_contract.py"]
hidden_paths = []
gpu_passthrough = false

[fidelity]
hash_protected_globs = ["tests/test_contract.py"]
verify_command = "python3 -m pytest -q tests/test_contract.py"
cleanup_command = ""
preserve_roles = true

[harness]
capabilities = ["file_read", "file_write", "search", "shell_exec"]
isolate_parent_context = true
model_tier = "balanced"
max_turns = 16

[[roles]]
id = "reviewer"
description = "{reviewer_desc}"
prompt_source = "local://prompts/reviewer.md"
readonly = true
allowed_tools = ["file_read", "search"]
model_tier = "fast"
phase = 1

[[roles]]
id = "fixer"
description = "{fixer_desc}"
prompt_source = "local://prompts/fixer.md"
readonly = false
allowed_tools = ["file_read", "file_write", "search", "shell_exec"]
model_tier = "balanced"
phase = 2
""",
        encoding="utf-8",
    )
    recipe, resolved_path = load_recipe(recipe_path)
    return recipe, resolved_path
