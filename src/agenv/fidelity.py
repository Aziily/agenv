"""Deterministic fidelity guards: SHA-256 freeze manifests and independent verification."""

from __future__ import annotations

import hashlib
import os
import subprocess
from collections.abc import Sequence
from pathlib import Path

from agenv.schema import FreezeManifest

_HASH_CHUNK_SIZE = 65536


def compute_sha256(path: Path) -> str:
    """Compute the lowercase SHA-256 hex digest of a file."""
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(_HASH_CHUNK_SIZE)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _add_path_files(workspace_dir: Path, target: Path, out: dict[str, Path]) -> None:
    if target.is_file():
        try:
            rel = target.resolve().relative_to(workspace_dir).as_posix()
        except ValueError:
            return
        out[rel] = target.resolve()
        return

    if target.is_dir():
        for child in sorted(target.rglob("*")):
            if child.is_file():
                try:
                    rel = child.resolve().relative_to(workspace_dir).as_posix()
                except ValueError:
                    continue
                out[rel] = child.resolve()


def _collect_protected_files(
    workspace_dir: Path,
    globs: Sequence[str],
    protected_dirs: Sequence[str],
) -> dict[str, Path]:
    ws = workspace_dir.expanduser().resolve()
    collected: dict[str, Path] = {}

    for raw_glob in globs:
        pattern = raw_glob.strip()
        if not pattern:
            continue
        if pattern.startswith("./"):
            pattern = pattern[2:]
        trimmed = pattern.rstrip("/")
        direct = ws / trimmed
        if direct.is_dir():
            _add_path_files(ws, direct, collected)
            continue
        for match in sorted(ws.glob(pattern)):
            _add_path_files(ws, match, collected)

    for raw_dir in protected_dirs:
        cleaned = raw_dir.strip()
        if not cleaned:
            continue
        candidate = Path(cleaned)
        target = candidate if candidate.is_absolute() else ws / cleaned.rstrip("/")
        if target.exists():
            _add_path_files(ws, target, collected)

    return dict(sorted(collected.items()))


def build_freeze_manifest(
    workspace_dir: Path,
    globs: Sequence[str],
    protected_dirs: Sequence[str] = (),
) -> FreezeManifest:
    """Build a SHA-256 manifest covering all files matching globs and inside protected_dirs."""
    ws = workspace_dir.expanduser().resolve()
    protected_files = _collect_protected_files(ws, globs, protected_dirs)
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
    """Verify protected files against a FreezeManifest.

    Returns (ok, tampered_files, missing_files, unexpected_files).
    """
    ws = workspace_dir.expanduser().resolve()
    current_files = _collect_protected_files(ws, manifest.globs, manifest.protected_dirs)

    tampered_files: list[str] = []
    missing_files: list[str] = []
    unexpected_files: list[str] = []

    for rel_path in sorted(manifest.files):
        expected_hash = manifest.files[rel_path]
        abs_path = ws / rel_path
        if not abs_path.is_file():
            missing_files.append(rel_path)
            continue
        actual_hash = compute_sha256(abs_path)
        if actual_hash != expected_hash:
            tampered_files.append(rel_path)

    for rel_path in sorted(current_files):
        if rel_path not in manifest.files:
            unexpected_files.append(rel_path)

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
