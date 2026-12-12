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


_HARNESS_WATCHED_ENTRIES: tuple[str, ...] = (
    "config.toml",
    "settings.json",
    "mcp.json",
    "mcp_config.json",
    "agents",
    "skills",
)


def _snapshot_single_path(
    path: Path,
) -> tuple[bool, dict[str, tuple[bool, int | None]] | int | None]:
    """Snapshot a file (mtime_ns) or existing harness directory (agenv-relevant surface).

    For pre-existing live desktop harness directories (e.g. ~/.codex with background
    SQLite WAL updates from ChatGPT/Codex desktop), snapshotting config/agents/skills
    and any *agenv* entries detects all real agenv pollution without flaking on
    unrelated desktop SQLite WAL churn.
    """
    if not path.exists():
        return (False, None)
    if path.is_file() or path.is_symlink():
        return (True, path.stat().st_mtime_ns)
    surface: dict[str, tuple[bool, int | None]] = {}
    for rel in _HARNESS_WATCHED_ENTRIES:
        child = path / rel
        if not child.exists():
            surface[rel] = (False, None)
        elif child.is_dir():
            sub_names = sorted(p.name for p in child.iterdir())
            surface[rel] = (True, hash(tuple(sub_names)))
            for sub in child.iterdir():
                if "agenv" in sub.name.lower():
                    surface[f"{rel}/{sub.name}"] = (True, sub.stat().st_mtime_ns)
        else:
            surface[rel] = (True, child.stat().st_mtime_ns)
    for entry in path.iterdir():
        if "agenv" in entry.name.lower():
            surface[entry.name] = (True, entry.stat().st_mtime_ns)
    return (True, surface)


def snapshot_host_paths(
    extra: list[Path] | None = None,
) -> dict[Path, tuple[bool, dict[str, tuple[bool, int | None]] | int | None]]:
    """Record existence and agenv-relevant state of host global harness paths before a test runs."""
    home = Path.home()
    watched = [
        home / ".claude",
        home / ".gemini" / "config",
        home / ".gemini" / "antigravity-cli",
        home / ".codex",
        home / ".dsh",
        *(extra or []),
    ]
    return {path: _snapshot_single_path(path) for path in watched}


def assert_host_paths_untouched(
    before: dict[Path, tuple[bool, dict[str, tuple[bool, int | None]] | int | None]],
) -> None:
    """Verify none of the snapshotted host global harness paths were created, deleted, or edited."""
    for path, (existed_before, state_before) in before.items():
        existed_after, state_after = _snapshot_single_path(path)
        if not existed_before:
            assert not existed_after, f"Host global path was created during test: {path}"
        else:
            assert existed_after, f"Pre-existing host global path disappeared: {path}"
            assert state_after == state_before, (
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
