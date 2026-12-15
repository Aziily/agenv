"""Deterministic fidelity guards: SHA-256 freeze manifests and independent verification."""

from __future__ import annotations

import hashlib
import os
import subprocess
from collections.abc import Sequence
from pathlib import Path

from agenv.errors import RecipeValidationError, TamperDetectedError
from agenv.paths import has_symlink_ancestor
from agenv.schema import FreezeManifest


def compute_sha256(path: Path) -> str:
    """Compute the lowercase SHA-256 hex digest of a regular file (never following symlinks)."""
    if path.is_symlink():
        raise OSError(f"Refusing to hash symlink: {path}")
    with path.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def _lexical_rel_posix(workspace_dir: Path, target: Path) -> str | None:
    norm = Path(os.path.normpath(str(target)))
    try:
        rel = norm.relative_to(workspace_dir)
    except ValueError:
        return None
    if not rel.parts or ".." in rel.parts:
        return None
    return rel.as_posix()


def _add_path_entries(
    workspace_dir: Path,
    target: Path,
    files_out: dict[str, Path],
    symlinks_out: set[str],
    visited_dirs: set[Path] | None = None,
) -> None:
    norm = Path(os.path.normpath(str(target)))
    is_workspace_root = norm == workspace_dir
    if not is_workspace_root:
        rel = _lexical_rel_posix(workspace_dir, target)
        if rel is None:
            return
        if rel in files_out or rel in symlinks_out:
            return

        if target.is_symlink() or has_symlink_ancestor(workspace_dir, workspace_dir / rel):
            symlinks_out.add(rel)
            return

        if target.is_file():
            if target.suffix in {".pyc", ".pyo"} or "__pycache__" in Path(rel).parts:
                return
            files_out[rel] = target
            return
    elif target.is_symlink():
        return

    if norm.is_dir():
        if visited_dirs is not None:
            if norm in visited_dirs:
                return
            visited_dirs.add(norm)
        for root, dirs, filenames in os.walk(norm, topdown=True, followlinks=False):
            root_path = Path(root)
            kept_dirs: list[str] = []
            for d_name in sorted(dirs):
                if is_workspace_root and root_path == workspace_dir and d_name == ".git":
                    continue
                d_path = root_path / d_name
                if d_path.is_symlink():
                    d_rel = _lexical_rel_posix(workspace_dir, d_path)
                    if d_rel is not None:
                        symlinks_out.add(d_rel)
                elif d_name == "__pycache__" or (
                    visited_dirs is not None and d_path in visited_dirs
                ):
                    continue
                else:
                    if visited_dirs is not None:
                        visited_dirs.add(d_path)
                    kept_dirs.append(d_name)
            dirs[:] = kept_dirs

            for f_name in sorted(filenames):
                if is_workspace_root and root_path == workspace_dir and f_name == ".git":
                    continue
                child = root_path / f_name
                c_rel = _lexical_rel_posix(workspace_dir, child)
                if c_rel is None or c_rel in files_out or c_rel in symlinks_out:
                    continue
                if child.is_symlink():
                    symlinks_out.add(c_rel)
                elif child.is_file():
                    if child.suffix in {".pyc", ".pyo"}:
                        continue
                    files_out[c_rel] = child


def _collect_protected_entries(
    workspace_dir: Path,
    globs: Sequence[str],
    protected_dirs: Sequence[str],
) -> tuple[dict[str, Path], set[str]]:
    ws = workspace_dir.expanduser().resolve()
    collected_files: dict[str, Path] = {}
    collected_symlinks: set[str] = set()
    visited_dirs: set[Path] = set()

    for raw_glob in globs:
        pattern = raw_glob.strip()
        if not pattern:
            continue
        if pattern.startswith("./"):
            pattern = pattern[2:]
        pat_path = Path(pattern)
        if pat_path.is_absolute() or ".." in pat_path.parts:
            raise RecipeValidationError(
                f"Protected glob must be workspace-relative without '..': {raw_glob!r}"
            )
        # Fast-path simple `<prefix>/**` recursive directory globs to avoid O(depth * N) walks.
        if pattern.endswith("/**"):
            prefix = pattern[:-3].rstrip("/")
            if prefix and not any(ch in prefix for ch in "*?["):
                direct_prefix = ws / prefix
                if direct_prefix.is_symlink() or direct_prefix.is_dir():
                    _add_path_entries(
                        ws, direct_prefix, collected_files, collected_symlinks, visited_dirs
                    )
                continue
        trimmed = pattern.rstrip("/")
        direct = ws / trimmed
        if direct.is_symlink() or direct.is_dir():
            _add_path_entries(ws, direct, collected_files, collected_symlinks, visited_dirs)
            continue
        for match in sorted(ws.glob(pattern)):
            _add_path_entries(ws, match, collected_files, collected_symlinks, visited_dirs)

    for raw_dir in protected_dirs:
        cleaned = raw_dir.strip()
        if not cleaned:
            continue
        candidate = Path(cleaned)
        if candidate.is_absolute() or ".." in candidate.parts:
            raise RecipeValidationError(
                f"Protected directory must be workspace-relative without '..': {raw_dir!r}"
            )
        target = ws / cleaned.rstrip("/")
        if target.exists() or target.is_symlink():
            _add_path_entries(ws, target, collected_files, collected_symlinks, visited_dirs)

    return dict(sorted(collected_files.items())), collected_symlinks


def build_freeze_manifest(
    workspace_dir: Path,
    globs: Sequence[str],
    protected_dirs: Sequence[str] = (),
) -> FreezeManifest:
    """Build a SHA-256 manifest covering all files matching globs and inside protected_dirs."""
    ws = workspace_dir.expanduser().resolve()
    protected_files, symlinks = _collect_protected_entries(ws, globs, protected_dirs)
    frozen_symlinks: dict[str, str] = {}
    unsafe_symlinks: list[str] = []
    for rel in sorted(symlinks):
        link_path = ws / rel
        if not link_path.is_symlink() or has_symlink_ancestor(ws, link_path.parent):
            unsafe_symlinks.append(rel)
            continue
        try:
            raw_target = os.readlink(link_path)
            if Path(raw_target).is_absolute() or not link_path.exists():
                unsafe_symlinks.append(rel)
                continue
            resolved_target = link_path.resolve()
            if not resolved_target.is_relative_to(ws):
                unsafe_symlinks.append(rel)
                continue
        except OSError:
            unsafe_symlinks.append(rel)
            continue
        frozen_symlinks[rel] = raw_target

    if unsafe_symlinks:
        preview = ", ".join(unsafe_symlinks[:10])
        raise TamperDetectedError(
            "Refusing to freeze protected paths containing unsafe symlinks "
            f"(absolute, dangling, or escaping workspace): {preview}"
        )
    hashes = {rel: compute_sha256(abs_path) for rel, abs_path in protected_files.items()}
    return FreezeManifest(
        globs=list(globs),
        protected_dirs=list(protected_dirs),
        files=hashes,
        symlinks=frozen_symlinks,
    )


def verify_freeze_manifest(
    workspace_dir: Path,
    manifest: FreezeManifest,
) -> tuple[bool, list[str], list[str], list[str]]:
    """Verify protected files against a FreezeManifest without following symlinks.

    Returns (ok, tampered_files, missing_files, unexpected_files).
    """
    ws = workspace_dir.expanduser().resolve()
    current_files, current_symlinks = _collect_protected_entries(
        ws, manifest.globs, manifest.protected_dirs
    )

    tampered_files: list[str] = []
    missing_files: list[str] = []
    unexpected_files: list[str] = []

    for rel_path in sorted(manifest.files):
        expected_hash = manifest.files[rel_path]
        abs_path = ws / rel_path
        if rel_path in current_symlinks or abs_path.is_symlink():
            tampered_files.append(rel_path)
            continue
        if rel_path not in current_files and has_symlink_ancestor(ws, abs_path):
            tampered_files.append(rel_path)
            continue
        if not abs_path.is_file():
            missing_files.append(rel_path)
            continue
        actual_hash = compute_sha256(abs_path)
        if actual_hash != expected_hash:
            tampered_files.append(rel_path)

    for rel_path, expected_target in sorted(manifest.symlinks.items()):
        abs_path = ws / rel_path
        if not abs_path.is_symlink() and not abs_path.exists():
            missing_files.append(rel_path)
            continue
        if not abs_path.is_symlink() or has_symlink_ancestor(ws, abs_path.parent):
            tampered_files.append(rel_path)
            continue
        try:
            actual_target = os.readlink(abs_path)
            if (
                actual_target != expected_target
                or not abs_path.exists()
                or not abs_path.resolve().is_relative_to(ws)
            ):
                tampered_files.append(rel_path)
        except OSError:
            tampered_files.append(rel_path)

    unexpected_set: set[str] = set()
    for rel_path in sorted(current_files):
        if rel_path not in manifest.files and rel_path not in manifest.symlinks:
            unexpected_files.append(rel_path)
            unexpected_set.add(rel_path)

    for rel_path in sorted(current_symlinks):
        if (
            rel_path not in manifest.files
            and rel_path not in manifest.symlinks
            and rel_path not in unexpected_set
        ):
            unexpected_files.append(rel_path)
            unexpected_set.add(rel_path)

    unexpected_files.sort()
    ok = not (tampered_files or missing_files or unexpected_files)
    return ok, tampered_files, missing_files, unexpected_files


def run_verify_command(
    command: str,
    workspace_dir: Path,
    env: dict[str, str] | None = None,
    timeout_s: float = 180.0,
) -> subprocess.CompletedProcess[str]:
    """Run an independent verification command in workspace_dir outside any subagent."""
    ws = workspace_dir.expanduser().resolve()
    run_env = os.environ.copy() if env is None else dict(env)
    run_env.setdefault("PYTHONDONTWRITEBYTECODE", "1")
    return subprocess.run(
        ["/bin/sh", "-c", command],
        cwd=str(ws),
        env=run_env,
        capture_output=True,
        text=True,
        timeout=timeout_s,
        check=False,
    )
