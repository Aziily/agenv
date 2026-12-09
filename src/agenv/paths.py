"""Isolated path resolution and secret-safe persistence helpers for agenv."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from agenv.redaction import redact_secrets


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


def get_cache_dir(agenv_home: Path | None = None) -> Path:
    return get_agenv_home(agenv_home) / "cache"


def ensure_agenv_layout(agenv_home: Path | None = None) -> Path:
    """Ensure store/, envs/, runs/, cache/ exist under AGENV_HOME."""
    root = get_agenv_home(agenv_home)
    for sub in ("store", "envs", "runs", "cache"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    return root


def sanitize_json_value(value: Any) -> Any:
    """Recursively redact secrets in any JSON-serializable structure."""
    if isinstance(value, str):
        return redact_secrets(value)
    if isinstance(value, list):
        return [sanitize_json_value(item) for item in value]
    if isinstance(value, dict):
        return {str(k): sanitize_json_value(v) for k, v in value.items()}
    return value


def write_redacted_json(path: Path, data: Any) -> None:
    """Atomically write JSON after applying secret redaction."""
    path.parent.mkdir(parents=True, exist_ok=True)
    sanitized = sanitize_json_value(data)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(
        json.dumps(sanitized, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    tmp_path.replace(path)


def write_redacted_text(path: Path, content: str) -> None:
    """Write text file after applying secret redaction."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(redact_secrets(content), encoding="utf-8")
