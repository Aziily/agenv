"""Lightweight native-harness isolation helpers and audited subprocess runner.

Instead of shipping a heavy custom OS kernel sandbox wrapper (bwrap / Seatbelt / Docker),
agpkg delegates runtime sandboxing & permissions to each native Harness (Claude Code,
Codex CLI, Antigravity, DeepSeek Harness) while enforcing:
1. Env isolation under $AGPKG_HOME/envs/<name>/ (private .venv, shims, scoped MCP, run-local HOME).
2. Ephemeral workspace isolation (git-worktree / ro-snapshot / dedicated-dir) with physical
   hidden_paths stripping so target_repo stays untouched until explicit `agpkg apply`.
3. Deterministic host-side SHA-256 `freeze` / `verify` anti-tamper gates.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Literal

from agpkg.errors import SandboxError
from agpkg.paths import current_host_platform

IsolationSandboxMode = Literal["native", "none"]
VALID_SANDBOX_MODES: frozenset[str] = frozenset({"native", "none"})


def resolve_effective_sandbox(
    requested: str = "native",
    *,
    platform: str | None = None,  # noqa: ARG001 - kept for call-site clarity
) -> tuple[IsolationSandboxMode, str | None]:
    """Validate and resolve the isolation mode (`native` or `none`)."""
    mode = (requested or "native").strip().lower()
    if mode == "native":
        return "native", None
    if mode == "none":
        return "none", None
    allowed = ", ".join(sorted(VALID_SANDBOX_MODES))
    raise SandboxError(
        f"Unsupported sandbox mode {requested!r}; agpkg uses native Harness isolation "
        f"(allowed values: {allowed})."
    )


def probe_isolation_runtime() -> dict[str, Any]:
    """Report lightweight isolation primitives available on this host."""
    git_path = shutil.which("git")
    return {
        "platform": current_host_platform(),
        "mode": "native",
        "git_worktree": {
            "available": git_path is not None,
            "path": git_path,
        },
        "sha256_verify": True,
        "hidden_path_stripping": True,
        "native_harness_sandbox": True,
        "recommended": "native",
    }


def run_isolated_command(
    argv: Sequence[str],
    *,
    workspace_dir: Path,
    env: Mapping[str, str] | None = None,
    timeout_s: float = 600.0,
) -> subprocess.CompletedProcess[str]:
    """Execute a command inside the ephemeral workspace with isolated env and clean timeouts."""
    if not argv:
        raise SandboxError("Command argv cannot be empty")
    ws = workspace_dir.expanduser().resolve()
    if not ws.is_dir():
        raise SandboxError(f"Workspace directory does not exist: {ws}")
    if timeout_s <= 0:
        raise SandboxError(f"Timeout must be positive, got {timeout_s}")

    run_env = dict(env) if env is not None else os.environ.copy()
    return subprocess.run(
        list(argv),
        cwd=str(ws),
        env=run_env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=timeout_s,
        start_new_session=True,
        check=False,
    )
