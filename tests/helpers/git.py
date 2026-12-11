"""Shared isolated git subprocess helpers for tests."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path


def git_env() -> dict[str, str]:
    """Return a git environment isolated from host global/system gitconfig."""
    env = os.environ.copy()
    env.update(
        {
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_AUTHOR_NAME": "agenv test",
            "GIT_AUTHOR_EMAIL": "agenv-test@example.com",
            "GIT_COMMITTER_NAME": "agenv test",
            "GIT_COMMITTER_EMAIL": "agenv-test@example.com",
        }
    )
    return env


def git(
    repo_dir: Path,
    *args: str,
    check: bool = True,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run a git command inside `repo_dir` with isolated gitconfig."""
    return subprocess.run(
        ["git", *args],
        cwd=repo_dir,
        env=git_env() if env is None else env,
        capture_output=True,
        text=True,
        check=check,
    )


def init_git_repo(
    repo_dir: Path,
    files: dict[str, str] | None = None,
    *,
    message: str = "Initial commit",
) -> str:
    """Create a local git repo on branch `main`, commit `files`, and return its 40-char HEAD SHA."""
    repo_dir.mkdir(parents=True, exist_ok=True)
    env = git_env()
    git(repo_dir, "init", "-b", "main", env=env)
    git(repo_dir, "config", "user.name", "agenv test", env=env)
    git(repo_dir, "config", "user.email", "agenv-test@example.com", env=env)

    entries = files if files is not None else {"README.md": "# sample repo\n"}
    for rel_path, content in entries.items():
        target = repo_dir / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

    git(repo_dir, "add", "-A", env=env)
    git(repo_dir, "commit", "-m", message, env=env)
    return git(repo_dir, "rev-parse", "HEAD", env=env).stdout.strip()


def git_status_porcelain(repo_dir: Path) -> str:
    """Return stripped `git status --porcelain` output for `repo_dir`."""
    return git(repo_dir, "status", "--porcelain").stdout.strip()
