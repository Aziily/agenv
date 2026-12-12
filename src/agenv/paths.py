"""Isolated path resolution and secret-safe persistence helpers for agenv."""

from __future__ import annotations

import contextlib
import json
import os
import re
import sys
import uuid
from pathlib import Path
from typing import Any

from agenv.errors import RunStateError
from agenv.redaction import redact_secrets

RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def validate_run_id(run_id: str) -> str:
    """Validate run_id to prevent path traversal outside $AGENV_HOME/runs/."""
    if not isinstance(run_id, str):
        raise RunStateError(f"Invalid run_id {run_id!r}: must be a string")
    if (
        not run_id
        or run_id in (".", "..")
        or "/" in run_id
        or "\\" in run_id
        or "\x00" in run_id
        or ".." in run_id
        or not RUN_ID_RE.match(run_id)
    ):
        raise RunStateError(
            f"Invalid run_id {run_id!r}: must match {RUN_ID_RE.pattern} without path separators"
        )
    return run_id


def get_agenv_home(override: Path | None = None) -> Path:
    """Resolve AGENV_HOME without touching ~/.claude, ~/.gemini, or ~/.config."""
    if override is not None:
        return override.expanduser().resolve()
    env_val = os.environ.get("AGENV_HOME", "").strip()
    if env_val:
        return Path(env_val).expanduser().resolve()
    return (Path.home() / ".agenv").resolve()


def get_store_dir(agenv_home: Path | None = None) -> Path:
    return get_agenv_home(agenv_home) / "store"


def get_envs_dir(agenv_home: Path | None = None) -> Path:
    return get_agenv_home(agenv_home) / "envs"


def get_runs_dir(agenv_home: Path | None = None) -> Path:
    return get_agenv_home(agenv_home) / "runs"


def run_dir_for(run_id: str, agenv_home: Path | None = None) -> Path:
    """Resolve a validated run directory strictly inside $AGENV_HOME/runs/."""
    cleaned = validate_run_id(run_id)
    runs_root = get_runs_dir(agenv_home).resolve()
    target = (runs_root / cleaned).resolve()
    if target.parent != runs_root:
        raise RunStateError(f"Invalid run_id {run_id!r}: escapes runs directory")
    return target


def get_cache_dir(agenv_home: Path | None = None) -> Path:
    return get_agenv_home(agenv_home) / "cache"


def installed_recipes_dir(agenv_home: Path | None = None) -> Path:
    """Return the user-installed remote/third-party recipes directory under $AGENV_HOME."""
    return get_agenv_home(agenv_home) / "recipes" / "installed"


def ensure_agenv_layout(agenv_home: Path | None = None) -> Path:
    """Ensure store/, envs/, runs/, cache/ exist under AGENV_HOME."""
    root = get_agenv_home(agenv_home)
    for sub in ("store", "envs", "runs", "cache"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    return root


def sanitize_json_value(value: Any) -> Any:
    """Recursively redact secrets in any JSON-serializable structure (including dict keys)."""
    if isinstance(value, str):
        return redact_secrets(value)
    if isinstance(value, list):
        return [sanitize_json_value(item) for item in value]
    if isinstance(value, tuple):
        return [sanitize_json_value(item) for item in value]
    if isinstance(value, dict):
        return {redact_secrets(str(k)): sanitize_json_value(v) for k, v in value.items()}
    return value


def atomic_write_text(path: Path, text: str) -> None:
    """Atomically write UTF-8 text via a same-directory temp file and replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.parent / f".{path.name}.tmp-{os.getpid()}-{uuid.uuid4().hex[:8]}"
    try:
        tmp_path.write_text(text, encoding="utf-8")
        tmp_path.replace(path)
    except Exception:
        if tmp_path.exists() or tmp_path.is_symlink():
            with contextlib.suppress(OSError):
                tmp_path.unlink()
        raise


def is_same_or_parent(parent: Path, child: Path) -> bool:
    """Return True if child equals parent or is strictly inside parent."""
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


def has_symlink_ancestor(base: Path, target: Path) -> bool:
    """Return True if target or any intermediate component under base is a symlink."""
    try:
        rel = target.relative_to(base)
    except ValueError:
        return True
    current = base
    for part in rel.parts:
        current = current / part
        if current.is_symlink():
            return True
    return False


def write_redacted_json(path: Path, data: Any) -> None:
    """Atomically write JSON after applying secret redaction."""
    sanitized = sanitize_json_value(data)
    payload = json.dumps(sanitized, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
    atomic_write_text(path, payload)


def current_host_platform() -> str:
    """Return normalized host platform identifier ('darwin', 'linux', or sys.platform.lower())."""
    if sys.platform.startswith("darwin"):
        return "darwin"
    if sys.platform.startswith("linux"):
        return "linux"
    return sys.platform.lower()


def write_redacted_text(path: Path, content: str) -> None:
    """Atomically write text file after applying secret redaction."""
    atomic_write_text(path, redact_secrets(content))
