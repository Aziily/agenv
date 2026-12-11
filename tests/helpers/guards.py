"""Shared secret-leak, host-pollution, and tree-hashing guard helpers for tests."""

from __future__ import annotations

import hashlib
from pathlib import Path

_BINARY_SKIP_SUFFIXES: frozenset[str] = frozenset({".pt", ".pyc", ".so", ".whl", ".tar", ".gz"})


def assert_no_secret_in_tree(
    root: Path,
    secret: str,
    *,
    skip_venv: bool = False,
    check_runner_env_removed: bool = True,
) -> None:
    """Assert `secret` never appears in any file under `root` and no `runner-env.json` lingers."""
    if not secret or not root.exists():
        return
    needle = secret.encode("utf-8")
    for path in root.rglob("*"):
        if path.is_symlink() or not path.is_file():
            continue
        if skip_venv and (".venv" in path.parts or ".git" in path.parts):
            continue
        if check_runner_env_removed and path.name == "runner-env.json":
            raise AssertionError(f"runner-env.json was not cleaned up: {path}")
        if skip_venv and path.suffix in _BINARY_SKIP_SUFFIXES:
            continue
        try:
            raw = path.read_bytes()
        except OSError:
            continue
        assert needle not in raw, f"Secret leaked into {path}"


def snapshot_host_paths(
    extra: list[Path] | None = None,
) -> dict[Path, tuple[bool, float | None]]:
    """Record existence and mtime of host global harness paths before a test runs."""
    home = Path.home()
    watched = [
        home / ".claude",
        home / ".gemini" / "config",
        home / ".codex",
        home / ".dsh",
        *(extra or []),
    ]
    snap: dict[Path, tuple[bool, float | None]] = {}
    for path in watched:
        if path.exists():
            snap[path] = (True, path.stat().st_mtime)
        else:
            snap[path] = (False, None)
    return snap


def assert_host_paths_untouched(before: dict[Path, tuple[bool, float | None]]) -> None:
    """Verify none of the snapshotted host global harness paths were created, deleted, or edited."""
    for path, (existed_before, mtime_before) in before.items():
        if not existed_before:
            assert not path.exists(), f"Host global path was created during test: {path}"
        else:
            assert path.exists(), f"Pre-existing host global path disappeared: {path}"
            assert path.stat().st_mtime == mtime_before, (
                f"Pre-existing host global path was modified during test: {path}"
            )


def snapshot_host_guards() -> dict[str, bool]:
    """Snapshot existence booleans for global host directories (`~/.claude`, `~/.codex`, etc.)."""
    home = Path.home()
    return {
        ".claude": (home / ".claude").exists(),
        ".gemini/config": (home / ".gemini" / "config").exists(),
        ".codex": (home / ".codex").exists(),
        ".dsh": (home / ".dsh").exists(),
        ".agenv": (home / ".agenv").exists(),
    }


def sha256_tree(
    root: Path,
    *,
    ignore_parts: tuple[str, ...] = (".git", "__pycache__"),
) -> dict[str, str]:
    """Hash every regular file under `root` (excluding `ignore_parts`)."""
    ignored = set(ignore_parts)
    digests: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if ignored.intersection(rel.parts):
            continue
        if path.is_file() and not path.is_symlink():
            digests[rel.as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return digests
