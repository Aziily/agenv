"""Bubblewrap (bwrap) and sandbox execution wrapper with strict fail-closed isolation."""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Sequence
from pathlib import Path

from agenv.errors import SandboxError
from agenv.schema import SandboxMode

_FORBIDDEN_EXPOSE_PATHS: frozenset[Path] = frozenset({Path("/"), Path("/tmp")})


def _resolve_workspace_relative(workspace_dir: Path, raw_path: str | Path) -> Path:
    """Resolve a path relative to workspace_dir without dereferencing a final symlink."""
    candidate = Path(raw_path).expanduser()
    combined = candidate if candidate.is_absolute() else workspace_dir / candidate
    return Path(os.path.normpath(str(combined)))


def _is_same_or_parent(parent: Path, child: Path) -> bool:
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


def _dedup_sorted_by_depth(paths: Sequence[Path]) -> list[Path]:
    unique: list[Path] = []
    seen: set[Path] = set()
    for path in sorted(paths, key=lambda p: (len(p.parts), str(p))):
        if path not in seen:
            seen.add(path)
            unique.append(path)
    return unique


def _gpu_device_paths() -> list[Path]:
    devices: list[Path] = []
    dev_dir = Path("/dev")
    if dev_dir.is_dir():
        for entry in sorted(dev_dir.glob("nvidia*")):
            devices.append(entry)
        dri_dir = dev_dir / "dri"
        if dri_dir.exists():
            devices.append(dri_dir)
    return devices


def build_bwrap_command(
    command: list[str],
    *,
    workspace_dir: Path,
    readonly_paths: Sequence[str],
    hidden_paths: Sequence[str],
    extra_expose_paths: Sequence[str] = (),
    gpu_passthrough: bool = False,
    extra_rw_paths: Sequence[Path] = (),
) -> list[str]:
    """Construct a strict bubblewrap command with ro/hidden overlays and zero silent fallback."""
    if not command:
        raise SandboxError("Cannot build bwrap command: command is empty.")

    bwrap_bin = shutil.which("bwrap")
    if not bwrap_bin:
        raise SandboxError(
            "Required sandbox binary 'bwrap' (bubblewrap) not found on PATH. "
            "Refusing to silently degrade to unsandboxed execution."
        )

    ws = workspace_dir.expanduser().resolve()
    if not ws.is_dir():
        raise SandboxError(f"Sandbox workspace directory does not exist: {ws}")

    resolved_hidden = _dedup_sorted_by_depth(
        [_resolve_workspace_relative(ws, p) for p in hidden_paths if str(p).strip()]
    )
    resolved_readonly = _dedup_sorted_by_depth(
        [_resolve_workspace_relative(ws, p) for p in readonly_paths if str(p).strip()]
    )

    resolved_expose: list[Path] = []
    for raw_ep in extra_expose_paths:
        if not str(raw_ep).strip():
            continue
        ep = _resolve_workspace_relative(ws, raw_ep)
        ep_real = ep.resolve() if ep.exists() else ep
        if ep in _FORBIDDEN_EXPOSE_PATHS or ep_real in _FORBIDDEN_EXPOSE_PATHS:
            raise SandboxError(
                f"Refusing to expose {raw_ep!r} in bwrap sandbox: "
                "'/' and '/tmp' cannot be exposed directly."
            )
        for hp in resolved_hidden:
            if _is_same_or_parent(ep, hp) or _is_same_or_parent(ep_real, hp):
                raise SandboxError(
                    f"Refusing to expose {raw_ep!r} in bwrap sandbox: "
                    f"it is equal to or a parent of hidden path {hp}."
                )
        resolved_expose.append(ep)
    resolved_expose = _dedup_sorted_by_depth(resolved_expose)

    resolved_extra_rw: list[Path] = []
    for raw_rw in extra_rw_paths:
        rw = Path(raw_rw).expanduser().resolve()
        if rw in _FORBIDDEN_EXPOSE_PATHS:
            raise SandboxError(
                f"Refusing to bind {raw_rw!r} read-write in bwrap sandbox: "
                "'/' and '/tmp' cannot be bound read-write."
            )
        resolved_extra_rw.append(rw)
    resolved_extra_rw = _dedup_sorted_by_depth(resolved_extra_rw)

    bwrap_cmd: list[str] = [
        bwrap_bin,
        "--die-with-parent",
        "--ro-bind",
        "/",
        "/",
        "--dev",
        "/dev",
        "--proc",
        "/proc",
        "--tmpfs",
        "/tmp",
    ]

    if gpu_passthrough:
        # Never add --unshare-pid with CUDA/GPU passthrough (breaks CUDA driver IPC).
        for dev in _gpu_device_paths():
            bwrap_cmd.extend(["--dev-bind", str(dev), str(dev)])
    else:
        bwrap_cmd.append("--unshare-pid")

    # Bind workspace read-write AFTER --tmpfs /tmp so workspaces under /tmp remain visible
    # and writable while all other /tmp paths stay hidden.
    bwrap_cmd.extend(["--bind", str(ws), str(ws)])

    for rw_path in resolved_extra_rw:
        if rw_path.exists():
            bwrap_cmd.extend(["--bind", str(rw_path), str(rw_path)])

    for expose_path in resolved_expose:
        if expose_path.exists():
            bwrap_cmd.extend(["--ro-bind", str(expose_path), str(expose_path)])

    # Overlay read-only paths inside workspace (or elsewhere) after rw binds.
    for ro_path in resolved_readonly:
        if ro_path.exists() or ro_path.is_symlink():
            bwrap_cmd.extend(["--ro-bind", str(ro_path), str(ro_path)])

    # Overlay hidden paths LAST so they are invisible even inside rw or ro directories.
    for hidden_path in resolved_hidden:
        if hidden_path.is_dir() and not hidden_path.is_symlink():
            bwrap_cmd.extend(["--tmpfs", str(hidden_path)])
        elif hidden_path.is_file() or hidden_path.is_symlink():
            bwrap_cmd.extend(["--ro-bind", "/dev/null", str(hidden_path)])

    bwrap_cmd.extend(["--chdir", str(ws), "--", *command])
    return bwrap_cmd


def run_in_sandbox(
    command: list[str],
    *,
    workspace_dir: Path,
    sandbox: SandboxMode = "bwrap",
    readonly_paths: Sequence[str] = (),
    hidden_paths: Sequence[str] = (),
    extra_expose_paths: Sequence[str] = (),
    gpu_passthrough: bool = False,
    extra_rw_paths: Sequence[Path] = (),
    env: dict[str, str] | None = None,
    timeout_s: float = 180.0,
) -> subprocess.CompletedProcess[str]:
    """Execute a command inside the configured sandbox mode (fail-closed on errors)."""
    if not command:
        raise SandboxError("Cannot execute empty command in sandbox.")

    ws = workspace_dir.expanduser().resolve()
    if not ws.is_dir():
        raise SandboxError(f"Sandbox workspace directory does not exist: {ws}")

    if sandbox == "bwrap":
        exec_cmd = build_bwrap_command(
            command,
            workspace_dir=ws,
            readonly_paths=readonly_paths,
            hidden_paths=hidden_paths,
            extra_expose_paths=extra_expose_paths,
            gpu_passthrough=gpu_passthrough,
            extra_rw_paths=extra_rw_paths,
        )
    elif sandbox == "none":
        exec_cmd = list(command)
    elif sandbox == "docker":
        raise SandboxError(
            "Docker sandbox mode is not supported in agenv v0.1. "
            "Use 'bwrap' for isolation or explicitly configure 'none'."
        )
    else:
        raise SandboxError(f"Unsupported sandbox mode: {sandbox!r}")

    try:
        return subprocess.run(
            exec_cmd,
            cwd=str(ws),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise SandboxError(f"Sandboxed command timed out after {timeout_s}s.") from exc
    except OSError as exc:
        raise SandboxError(f"Failed to execute sandboxed command: {exc}") from exc
