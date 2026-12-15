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

_HASH_CHUNK_SIZE = 65536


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
) -> None:
    norm = Path(os.path.normpath(str(target)))
    is_workspace_root = norm == workspace_dir
    if not is_workspace_root:
        rel = _lexical_rel_posix(workspace_dir, target)
        if rel is None:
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
                elif d_name == "__pycache__":
                    continue
                else:
                    kept_dirs.append(d_name)
            dirs[:] = kept_dirs

            for f_name in sorted(filenames):
                if is_workspace_root and root_path == workspace_dir and f_name == ".git":
                    continue
                child = root_path / f_name
                c_rel = _lexical_rel_posix(workspace_dir, child)
                if c_rel is None:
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
        trimmed = pattern.rstrip("/")
        direct = ws / trimmed
        if direct.is_symlink():
            _add_path_entries(ws, direct, collected_files, collected_symlinks)
            continue
        if direct.is_dir():
            _add_path_entries(ws, direct, collected_files, collected_symlinks)
            continue
        for match in sorted(ws.glob(pattern)):
            _add_path_entries(ws, match, collected_files, collected_symlinks)

    for raw_dir in protected_dirs:
        cleaned = raw_dir.strip()
        if not cleaned:
            continue
        candidate = Path(cleaned)
        target = candidate if candidate.is_absolute() else ws / cleaned.rstrip("/")
        if target.exists() or target.is_symlink():
            _add_path_entries(ws, target, collected_files, collected_symlinks)

    return dict(sorted(collected_files.items())), collected_symlinks


def build_freeze_manifest(
    workspace_dir: Path,
    globs: Sequence[str],
    protected_dirs: Sequence[str] = (),
) -> FreezeManifest:
    """Build a SHA-256 manifest covering all files matching globs and inside protected_dirs."""
    ws = workspace_dir.expanduser().resolve()
    protected_files, symlinks = _collect_protected_entries(ws, globs, protected_dirs)
    if symlinks:
        preview = ", ".join(sorted(symlinks)[:10])
        raise TamperDetectedError(
            "Refusing to freeze protected paths containing symlinks "
            f"(symlinks cannot be frozen inside protected directories): {preview}"
        )
    hashes = {rel: compute_sha256(abs_path) for rel, abs_path in protected_files.items()}
    return FreezeManifest(
        globs=list(globs),
        protected_dirs=list(protected_dirs),
        files=hashes,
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

    for rel_path in sorted(current_files):
        if rel_path not in manifest.files:
            unexpected_files.append(rel_path)

    for rel_path in sorted(current_symlinks):
        if rel_path not in manifest.files and rel_path not in unexpected_files:
            unexpected_files.append(rel_path)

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
