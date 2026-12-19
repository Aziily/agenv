"""Shared adapter RunState fixture helpers for unit tests."""

from __future__ import annotations

from pathlib import Path

from agpkg.schema import HarnessName, RunState


def make_run_state(
    tmp_path: Path,
    *,
    run_id: str = "run-001",
    agent_name: str = "demo-agent",
    harness: list[HarnessName] | None = None,
    model_profile: str = "deepseek-test",
    readonly_paths: list[str] | None = None,
    hidden_paths: list[str] | None = None,
) -> tuple[RunState, Path, Path, Path]:
    """Construct an isolated RunState and its directories under `tmp_path`."""
    agpkg_home = tmp_path / "agpkg-home"
    run_dir = agpkg_home / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    target_repo = tmp_path / "target-repo"
    target_repo.mkdir(parents=True, exist_ok=True)
    workspace_dir = run_dir / "workspace"
    workspace_dir.mkdir(parents=True, exist_ok=True)
    recipe_dir = tmp_path / "recipe"
    recipe_dir.mkdir(parents=True, exist_ok=True)

    state = RunState(
        run_id=run_id,
        agent_name=agent_name,
        recipe_path=str(recipe_dir / "agpkg.toml"),
        harness=harness if harness is not None else ["claude", "agy"],
        model_profile=model_profile,
        target_repo=str(target_repo),
        workspace_dir=str(workspace_dir),
        workspace_mode="git-worktree",
        sandbox="native",
        readonly_paths=readonly_paths or [],
        hidden_paths=hidden_paths or [],
        audit_log_path=str(run_dir / "audit.jsonl"),
    )
    return state, target_repo, recipe_dir, run_dir
