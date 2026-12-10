"""Workspace isolation helpers: git-worktree, ro-snapshot, dedicated-dir, and diff capture."""

from __future__ import annotations

import contextlib
import os
import shutil
import stat
import subprocess
from collections.abc import Callable
from pathlib import Path

from agenv.errors import AgenvError
from agenv.paths import validate_run_id, write_redacted_text
from agenv.redaction import redact_secrets
from agenv.schema import WorkspaceMode
from agenv.store import isolated_git_env


def _run_git(
    repo: Path,
    args: list[str],
    *,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        env=isolated_git_env(),
        capture_output=True,
        text=True,
        check=False,
    )
    if check and proc.returncode != 0:
        raw_detail = proc.stderr.strip() or proc.stdout.strip() or f"exit code {proc.returncode}"
        detail = redact_secrets(raw_detail)
        raise AgenvError(f"git {' '.join(args)} failed in {repo}: {detail}")
    return proc


def _is_git_repo(path: Path) -> bool:
    if not path.is_dir():
        return False
    proc = _run_git(path, ["rev-parse", "--is-inside-work-tree"], check=False)
    return proc.returncode == 0 and proc.stdout.strip() == "true"


def _handle_remove_readonly(
    func: Callable[..., object],
    path: str,
    _exc_info: object,
) -> None:
    with contextlib.suppress(OSError):
        parent = os.path.dirname(path)
        if parent and os.path.isdir(parent) and not os.path.islink(parent):
            os.chmod(parent, os.stat(parent).st_mode | stat.S_IRWXU)
        if not os.path.islink(path):
            os.chmod(path, stat.S_IRWXU)
        func(path)


def _rmtree_force(path: Path) -> None:
    if path.is_symlink():
        path.unlink()
        return
    if path.exists():
        # Ensure read-only directories (e.g. 0500) are traversable before rmtree walks them.
        for root, dirs, _files in os.walk(path, topdown=True, followlinks=False):
            root_path = Path(root)
            if not root_path.is_symlink():
                with contextlib.suppress(OSError):
                    os.chmod(root_path, os.stat(root_path).st_mode | stat.S_IRWXU)
            for d in dirs:
                d_path = root_path / d
                if not d_path.is_symlink():
                    with contextlib.suppress(OSError):
                        os.chmod(d_path, os.stat(d_path).st_mode | stat.S_IRWXU)
        shutil.rmtree(path, onerror=_handle_remove_readonly)


def prepare_workspace(
    target_repo: Path,
    run_dir: Path,
    mode: WorkspaceMode,
    run_id: str,
) -> tuple[Path, str | None]:
    """Prepare an isolated workspace for a run without mutating the target repo working tree."""
    validated_run_id = validate_run_id(run_id)
    resolved_target = target_repo.expanduser().resolve()
    resolved_run_dir = run_dir.expanduser().resolve()
    resolved_run_dir.mkdir(parents=True, exist_ok=True)
    workspace_dir = resolved_run_dir / "workspace"

    if workspace_dir.exists() or workspace_dir.is_symlink():
        raise AgenvError(f"Workspace directory already exists: {workspace_dir}")

    if mode == "git-worktree":
        if not _is_git_repo(resolved_target):
            raise AgenvError(
                f"Target path is not a git repository (required for git-worktree): "
                f"{resolved_target}"
            )
        head_check = _run_git(resolved_target, ["rev-parse", "--verify", "HEAD"], check=False)
        if head_check.returncode != 0:
            raise AgenvError(
                f"Target git repository has no HEAD commit (cannot create worktree): "
                f"{resolved_target}"
            )
        branch = f"agenv-run/{validated_run_id}"
        _run_git(
            resolved_target,
            ["worktree", "add", "-b", branch, str(workspace_dir), "HEAD"],
            check=True,
        )
        return workspace_dir.resolve(), branch

    if mode == "ro-snapshot":
        if not resolved_target.is_dir():
            raise AgenvError(f"Target repository directory does not exist: {resolved_target}")
        if workspace_dir.resolve().is_relative_to(resolved_target):
            raise AgenvError(
                f"Cannot create ro-snapshot workspace inside target_repo: "
                f"{workspace_dir} is inside {resolved_target}"
            )

        target_git_is_file = (resolved_target / ".git").is_file()

        def _ignore_git_temp(directory: str, names: list[str]) -> set[str]:
            ignored: set[str] = set()
            dir_path = Path(directory)
            if dir_path == resolved_target and target_git_is_file and ".git" in names:
                # Never copy a worktree .git pointer file that points back to the original repo.
                ignored.add(".git")
            is_inside_git = ".git" in dir_path.parts
            if is_inside_git:
                for name in names:
                    if name.endswith(".lock") or name in {"worktrees", "FETCH_HEAD", "ORIG_HEAD"}:
                        ignored.add(name)
            return ignored

        shutil.copytree(
            resolved_target,
            workspace_dir,
            symlinks=True,
            ignore_dangling_symlinks=True,
            ignore=_ignore_git_temp,
        )
        return workspace_dir.resolve(), None

    if mode == "dedicated-dir":
        workspace_dir.mkdir(parents=True, exist_ok=True)
        return workspace_dir.resolve(), None

    raise AgenvError(f"Unsupported workspace mode: {mode!r}")


def cleanup_workspace(
    target_repo: Path,
    workspace_dir: Path,
    mode: WorkspaceMode,
    worktree_branch: str | None,
) -> None:
    """Clean up a temporary run workspace and any isolated git worktree/branch."""
    resolved_target = target_repo.expanduser().resolve()
    resolved_workspace = workspace_dir.expanduser().resolve()

    if mode == "git-worktree":
        target_is_git = _is_git_repo(resolved_target)
        if target_is_git and resolved_workspace.exists():
            _run_git(
                resolved_target,
                ["worktree", "remove", "--force", str(resolved_workspace)],
                check=False,
            )
        if resolved_workspace.exists():
            _rmtree_force(resolved_workspace)
        if target_is_git:
            _run_git(resolved_target, ["worktree", "prune"], check=False)
            if worktree_branch:
                current_branch_proc = _run_git(
                    resolved_target,
                    ["rev-parse", "--abbrev-ref", "HEAD"],
                    check=False,
                )
                current_branch = current_branch_proc.stdout.strip()
                if current_branch != worktree_branch:
                    branch_exists = _run_git(
                        resolved_target,
                        ["show-ref", "--verify", "--quiet", f"refs/heads/{worktree_branch}"],
                        check=False,
                    )
                    if branch_exists.returncode == 0:
                        _run_git(
                            resolved_target,
                            ["branch", "-D", worktree_branch],
                            check=False,
                        )
        return

    if mode in ("ro-snapshot", "dedicated-dir"):
        _rmtree_force(resolved_workspace)
        return

    raise AgenvError(f"Unsupported workspace mode: {mode!r}")


def capture_git_diff(workspace_dir: Path, diff_path: Path) -> Path | None:
    """Capture redacted git diff HEAD plus untracked file summary to diff_path."""
    resolved_ws = workspace_dir.expanduser().resolve()
    if not _is_git_repo(resolved_ws):
        return None

    diff_proc = _run_git(resolved_ws, ["diff", "HEAD"], check=False)
    untracked_proc = _run_git(
        resolved_ws,
        ["ls-files", "--others", "--exclude-standard"],
        check=False,
    )

    parts: list[str] = []
    if diff_proc.stdout:
        parts.append(diff_proc.stdout.rstrip("\n"))

    untracked_lines = [line for line in untracked_proc.stdout.splitlines() if line.strip()]
    if untracked_lines:
        summary = "\n".join(f"#   {line}" for line in untracked_lines)
        parts.append(f"# Untracked files:\n{summary}")

    content = ("\n\n".join(parts) + "\n") if parts else ""
    resolved_diff = diff_path.expanduser().resolve()
    write_redacted_text(resolved_diff, content)
    return resolved_diff
