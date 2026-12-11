"""Bubblewrap (bwrap) and Docker sandbox execution wrappers with strict fail-closed isolation."""

from __future__ import annotations

import contextlib
import os
import pwd
import re
import shutil
import subprocess
from collections.abc import Sequence
from pathlib import Path

from agenv.errors import SandboxError
from agenv.paths import has_symlink_ancestor, is_same_or_parent
from agenv.schema import SandboxMode

_FORBIDDEN_EXPOSE_PATHS: frozenset[Path] = frozenset({Path("/"), Path("/tmp")})
_HOST_HIDDEN_DOTDIRS: tuple[str, ...] = (
    ".claude",
    ".gemini",
    ".codex",
    ".dsh",
    ".ssh",
    ".gnupg",
    ".aws",
    ".kube",
)
_SENSITIVE_HOST_DOTDIRS: tuple[str, ...] = (
    *_HOST_HIDDEN_DOTDIRS,
    ".config",
)
_FORBIDDEN_SECRET_FILENAMES: frozenset[str] = frozenset(
    {
        "runner-env.json",
        "agy_mcp_restore.json",
        "claude_mcp_restore.json",
        "codex_mcp_restore.json",
        "codex_mcp_previous_sections.toml",
    }
)
_DOCKER_SKIP_CONTAINER_ENV_KEYS: frozenset[str] = frozenset(
    {
        "PATH",
        "HOME",
        "VIRTUAL_ENV",
        "PYTHONPATH",
        "DOCKER_HOST",
        "DOCKER_CONFIG",
        "DOCKER_TLS_VERIFY",
        "DOCKER_CERT_PATH",
    }
)
_DOCKER_CLI_ENV_KEYS: tuple[str, ...] = (
    "DOCKER_HOST",
    "DOCKER_CONFIG",
    "DOCKER_TLS_VERIFY",
    "DOCKER_CERT_PATH",
)
_ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
DEFAULT_DOCKER_IMAGE = "python:3.12-slim"


def _resolve_workspace_relative(workspace_dir: Path, raw_path: str | Path) -> Path:
    """Resolve a path relative to workspace_dir without dereferencing a final symlink."""
    candidate = Path(raw_path).expanduser()
    combined = candidate if candidate.is_absolute() else workspace_dir / candidate
    return Path(os.path.normpath(str(combined)))


def _dedup_sorted_by_depth(paths: Sequence[Path]) -> list[Path]:
    unique: list[Path] = []
    seen: set[Path] = set()
    for path in sorted(paths, key=lambda p: (len(p.parts), str(p))):
        if path not in seen:
            seen.add(path)
            unique.append(path)
    return unique


def _safe_resolve(path: Path) -> Path:
    try:
        return path.resolve()
    except OSError:
        return Path(os.path.normpath(str(path)))


def _protected_home_dirs() -> list[Path]:
    """Return both $HOME and the real OS passwd home directory (deduplicated)."""
    homes: list[Path] = []
    with contextlib.suppress(OSError, RuntimeError):
        homes.append(Path.home().resolve())
    with contextlib.suppress(KeyError, OSError):
        pw_dir = pwd.getpwuid(os.getuid()).pw_dir
        if pw_dir:
            homes.append(Path(pw_dir).resolve())
    return _dedup_sorted_by_depth(homes)


def _is_gitdir_path_shape(path: Path) -> bool:
    """Return True iff path is a '.git' directory or sits inside a '.git/worktrees/<...>' tree."""
    if path.name == ".git":
        return True
    parts = path.parts
    for idx in range(len(parts) - 2):
        if parts[idx] == ".git" and parts[idx + 1] == "worktrees":
            return True
    return False


def _is_safe_worktree_git_mount(
    path: Path,
    *,
    ws: Path,
    home_dirs: Sequence[Path],
    hidden_real_pairs: Sequence[tuple[Path, Path]],
    extra_rw_paths: Sequence[Path] = (),
) -> bool:
    """Validate that a resolved git-worktree metadata dir is safe to mount read-only."""
    if path.is_symlink() or not path.is_dir():
        return False
    if path in _FORBIDDEN_EXPOSE_PATHS or path in home_dirs:
        return False
    if not _is_gitdir_path_shape(path):
        return False
    # Require genuine git metadata markers so arbitrary dirs named '.git' are rejected.
    if not ((path / "HEAD").is_file() or (path / "objects").is_dir()):
        return False
    if is_same_or_parent(path, ws) or is_same_or_parent(ws, path):
        return False

    # Refuse any mount overlapping extra_rw_paths so a later rw bind cannot shadow ro-bind.
    for rw_path in extra_rw_paths:
        if is_same_or_parent(rw_path, path) or is_same_or_parent(path, rw_path):
            return False

    for home_dir in home_dirs:
        for dotdir in _SENSITIVE_HOST_DOTDIRS:
            sensitive = home_dir / dotdir
            sensitive_real = (
                _safe_resolve(sensitive)
                if (sensitive.exists() or sensitive.is_symlink())
                else sensitive
            )
            if (
                is_same_or_parent(sensitive, path)
                or is_same_or_parent(path, sensitive)
                or is_same_or_parent(sensitive_real, path)
                or is_same_or_parent(path, sensitive_real)
            ):
                return False

    for hp, hp_real in hidden_real_pairs:
        if (
            is_same_or_parent(path, hp)
            or is_same_or_parent(path, hp_real)
            or is_same_or_parent(hp, path)
            or is_same_or_parent(hp_real, path)
        ):
            return False

    return True


def _resolve_worktree_git_ro_binds(
    ws: Path,
    *,
    home_dirs: Sequence[Path],
    hidden_real_pairs: Sequence[tuple[Path, Path]],
    extra_rw_paths: Sequence[Path] = (),
    allowed_git_root: Path | None = None,
) -> list[Path]:
    """Return validated read-only git metadata directories for a git-worktree workspace.

    When ``<ws>/.git`` is a regular file containing ``gitdir: <path>``, resolves the
    worktree gitdir and (if ``commondir`` exists) the common ``.git`` directory so git
    read commands (``git status``, ``git diff``, ``git log``) work inside ``bwrap``/Docker
    even when the target repo lives under ``/tmp``.

    Enforces:
    - When ``allowed_git_root`` is provided, every resolved gitdir/commondir MUST be equal
      to or a child of ``allowed_git_root.resolve(strict=True)``.
    - No leaf or intermediate symlink ancestors (via ``has_symlink_ancestor``).
    - No overlap with sensitive host dotdirs (both ``$HOME`` and real OS passwd home),
      hidden paths, workspace, or ``extra_rw_paths``.
    """
    pinned_git_root: Path | None = None
    if allowed_git_root is not None:
        allowed_abs = Path(os.path.abspath(str(allowed_git_root.expanduser())))
        if has_symlink_ancestor(Path("/"), allowed_abs):
            return []
        try:
            pinned_git_root = allowed_abs.resolve(strict=True)
        except OSError:
            return []
        if not pinned_git_root.is_dir():
            return []

    dot_git = ws / ".git"
    if dot_git.is_symlink() or not dot_git.is_file():
        return []

    try:
        lines = dot_git.read_text(encoding="utf-8", errors="strict").splitlines()
    except (OSError, UnicodeDecodeError):
        return []
    first_line = lines[0].strip() if lines else ""
    if not first_line.startswith("gitdir:"):
        return []
    raw_gitdir = first_line[len("gitdir:") :].strip()
    if not raw_gitdir or "\x00" in raw_gitdir:
        return []

    gitdir_raw = Path(raw_gitdir)
    gitdir_candidate = gitdir_raw if gitdir_raw.is_absolute() else ws / gitdir_raw
    gitdir_norm = Path(os.path.normpath(str(gitdir_candidate)))
    if has_symlink_ancestor(Path("/"), gitdir_norm):
        return []
    try:
        gitdir_real = gitdir_candidate.resolve(strict=True)
    except OSError:
        return []
    if gitdir_real != gitdir_norm:
        return []

    if pinned_git_root is not None and (
        not is_same_or_parent(pinned_git_root, gitdir_real)
        or has_symlink_ancestor(pinned_git_root, gitdir_norm)
    ):
        return []

    if not _is_safe_worktree_git_mount(
        gitdir_real,
        ws=ws,
        home_dirs=home_dirs,
        hidden_real_pairs=hidden_real_pairs,
        extra_rw_paths=extra_rw_paths,
    ):
        return []

    common_real: Path | None = None
    commondir_file = gitdir_real / "commondir"
    if commondir_file.is_symlink():
        return []
    if commondir_file.exists():
        if not commondir_file.is_file():
            return []
        try:
            common_lines = commondir_file.read_text(
                encoding="utf-8", errors="strict"
            ).splitlines()
        except (OSError, UnicodeDecodeError):
            return []
        raw_common = common_lines[0].strip() if common_lines else ""
        if not raw_common or "\x00" in raw_common:
            return []
        common_raw = Path(raw_common)
        common_candidate = (
            common_raw if common_raw.is_absolute() else gitdir_real / common_raw
        )
        common_norm = Path(os.path.normpath(str(common_candidate)))
        if has_symlink_ancestor(Path("/"), common_norm):
            return []
        try:
            resolved_common = common_candidate.resolve(strict=True)
        except OSError:
            return []
        if resolved_common != common_norm:
            return []
        if pinned_git_root is not None and (
            not is_same_or_parent(pinned_git_root, resolved_common)
            or has_symlink_ancestor(pinned_git_root, common_norm)
        ):
            return []
        if not _is_safe_worktree_git_mount(
            resolved_common,
            ws=ws,
            home_dirs=home_dirs,
            hidden_real_pairs=hidden_real_pairs,
            extra_rw_paths=extra_rw_paths,
        ):
            return []
        common_real = resolved_common

    mounts: list[Path] = []
    if common_real is not None:
        mounts.append(common_real)
        if not is_same_or_parent(common_real, gitdir_real):
            mounts.append(gitdir_real)
    else:
        mounts.append(gitdir_real)
    return _dedup_sorted_by_depth(mounts)


def _gpu_device_paths() -> list[Path]:
    devices: list[Path] = []
    dev_dir = Path("/dev")
    if dev_dir.is_dir():
        for entry in sorted(dev_dir.glob("nvidia*")):
            devices.append(entry)
        for extra in ("dri", "kfd"):
            extra_dev = dev_dir / extra
            if extra_dev.exists():
                devices.append(extra_dev)
    return devices


def _resolve_and_validate_sandbox_paths(
    *,
    workspace_dir: Path,
    readonly_paths: Sequence[str],
    hidden_paths: Sequence[str],
    extra_expose_paths: Sequence[str],
    extra_rw_paths: Sequence[Path],
    sandbox_label: str,
) -> tuple[Path, list[Path], list[Path], list[Path], list[Path]]:
    """Validate and resolve workspace, readonly, hidden, expose, and extra-rw paths."""
    ws = workspace_dir.expanduser().resolve()
    if not ws.is_dir():
        raise SandboxError(f"Sandbox workspace directory does not exist: {ws}")

    hidden_candidates: list[Path] = [
        _resolve_workspace_relative(ws, p) for p in hidden_paths if str(p).strip()
    ]
    # Always hide sibling run-scoped secret/restore backup files if present
    # (never expose plaintext user secrets or runner credentials inside bwrap/docker).
    for secret_filename in sorted(_FORBIDDEN_SECRET_FILENAMES):
        sibling_secret = ws.parent / secret_filename
        if sibling_secret.exists() or sibling_secret.is_symlink():
            hidden_candidates.append(sibling_secret)

    resolved_hidden = _dedup_sorted_by_depth(hidden_candidates)
    hidden_real_pairs: list[tuple[Path, Path]] = [
        (hp, _safe_resolve(hp)) for hp in resolved_hidden
    ]
    resolved_readonly = _dedup_sorted_by_depth(
        [_resolve_workspace_relative(ws, p) for p in readonly_paths if str(p).strip()]
    )

    resolved_expose: list[Path] = []
    for raw_ep in extra_expose_paths:
        if not str(raw_ep).strip():
            continue
        ep = _resolve_workspace_relative(ws, raw_ep)
        ep_real = _safe_resolve(ep) if (ep.exists() or ep.is_symlink()) else ep
        if ep in _FORBIDDEN_EXPOSE_PATHS or ep_real in _FORBIDDEN_EXPOSE_PATHS:
            raise SandboxError(
                f"Refusing to expose {raw_ep!r} in {sandbox_label} sandbox: "
                "'/' and '/tmp' cannot be exposed directly."
            )
        if (
            ep.name in _FORBIDDEN_SECRET_FILENAMES
            or ep_real.name in _FORBIDDEN_SECRET_FILENAMES
        ):
            raise SandboxError(
                f"Refusing to expose secret file {raw_ep!r} in {sandbox_label} sandbox."
            )
        for hp, hp_real in hidden_real_pairs:
            if (
                is_same_or_parent(ep, hp)
                or is_same_or_parent(ep_real, hp)
                or is_same_or_parent(ep, hp_real)
                or is_same_or_parent(ep_real, hp_real)
            ):
                raise SandboxError(
                    f"Refusing to expose {raw_ep!r} in {sandbox_label} sandbox: "
                    f"it is equal to or a parent of hidden path {hp}."
                )
        if is_same_or_parent(ep, ws) or is_same_or_parent(ep_real, ws):
            raise SandboxError(
                f"Refusing to expose {raw_ep!r} in {sandbox_label} sandbox: "
                f"it is equal to or a parent of workspace {ws}."
            )
        resolved_expose.append(ep)
    resolved_expose = _dedup_sorted_by_depth(resolved_expose)

    resolved_extra_rw: list[Path] = []
    for raw_rw in extra_rw_paths:
        rw = Path(raw_rw).expanduser().resolve()
        if rw in _FORBIDDEN_EXPOSE_PATHS:
            raise SandboxError(
                f"Refusing to bind {raw_rw!r} read-write in {sandbox_label} sandbox: "
                "'/' and '/tmp' cannot be bound read-write."
            )
        if rw.name in _FORBIDDEN_SECRET_FILENAMES:
            raise SandboxError(
                f"Refusing to bind secret file {raw_rw!r} read-write in {sandbox_label} sandbox."
            )
        for hp, hp_real in hidden_real_pairs:
            if is_same_or_parent(rw, hp) or is_same_or_parent(rw, hp_real):
                raise SandboxError(
                    f"Refusing to bind {raw_rw!r} read-write in {sandbox_label} sandbox: "
                    f"it is equal to or a parent of hidden path {hp}."
                )
        resolved_extra_rw.append(rw)
    resolved_extra_rw = _dedup_sorted_by_depth(resolved_extra_rw)

    return ws, resolved_readonly, resolved_hidden, resolved_expose, resolved_extra_rw


def _validate_docker_mount_path(path: Path) -> str:
    raw = str(path)
    if ":" in raw or "\n" in raw or "\x00" in raw:
        raise SandboxError(
            f"Refusing to mount unsafe path {raw!r} in docker sandbox: "
            "path contains ':', newline, or NUL."
        )
    return raw


def build_bwrap_command(
    command: list[str],
    *,
    workspace_dir: Path,
    readonly_paths: Sequence[str],
    hidden_paths: Sequence[str],
    extra_expose_paths: Sequence[str] = (),
    gpu_passthrough: bool = False,
    extra_rw_paths: Sequence[Path] = (),
    allowed_git_root: Path | None = None,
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

    ws, resolved_readonly, resolved_hidden, resolved_expose, resolved_extra_rw = (
        _resolve_and_validate_sandbox_paths(
            workspace_dir=workspace_dir,
            readonly_paths=readonly_paths,
            hidden_paths=hidden_paths,
            extra_expose_paths=extra_expose_paths,
            extra_rw_paths=extra_rw_paths,
            sandbox_label="bwrap",
        )
    )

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

    # Hide host harness & credential dotdirs (~/.claude, ~/.gemini, ~/.codex, ~/.dsh, ~/.ssh,
    # ~/.gnupg, ~/.aws, ~/.kube) across BOTH $HOME and real OS passwd home so overriding $HOME
    # never leaks real user secrets.
    home_dirs = _protected_home_dirs()
    hidden_real_pairs = [(hp, _safe_resolve(hp)) for hp in resolved_hidden]
    worktree_git_ro_mounts = _resolve_worktree_git_ro_binds(
        ws,
        home_dirs=home_dirs,
        hidden_real_pairs=hidden_real_pairs,
        extra_rw_paths=resolved_extra_rw,
        allowed_git_root=allowed_git_root,
    )
    protected_mount_targets = [
        ws,
        *resolved_extra_rw,
        *resolved_expose,
        *worktree_git_ro_mounts,
    ]
    hidden_host_targets: set[Path] = set()
    for home_dir in home_dirs:
        for dirname in _HOST_HIDDEN_DOTDIRS:
            host_cfg = home_dir / dirname
            if not (host_cfg.exists() or host_cfg.is_symlink()):
                continue
            target_cfg = _safe_resolve(host_cfg) if host_cfg.is_symlink() else host_cfg
            if not target_cfg.exists() or target_cfg in hidden_host_targets:
                continue
            if any(
                is_same_or_parent(host_cfg, t)
                or is_same_or_parent(t, host_cfg)
                or is_same_or_parent(target_cfg, t)
                or is_same_or_parent(t, target_cfg)
                for t in protected_mount_targets
            ):
                continue
            if target_cfg.is_dir():
                bwrap_cmd.extend(["--tmpfs", str(target_cfg)])
                hidden_host_targets.add(target_cfg)
            elif target_cfg.is_file():
                bwrap_cmd.extend(["--ro-bind", "/dev/null", str(target_cfg)])
                hidden_host_targets.add(target_cfg)

    # Expose extra read-only paths and validated git-worktree .git metadata dirs read-only
    # AFTER --tmpfs /tmp and BEFORE binding workspace read-write so ws is never downgraded
    # to read-only while target_repo/.git stays strictly read-only.
    seen_ro_expose: set[Path] = set()
    for expose_path in (*resolved_expose, *worktree_git_ro_mounts):
        if expose_path not in seen_ro_expose and expose_path.exists():
            bwrap_cmd.extend(["--ro-bind", str(expose_path), str(expose_path)])
            seen_ro_expose.add(expose_path)

    # Bind workspace read-write AFTER --tmpfs /tmp so workspaces under /tmp remain visible
    # and writable while all other /tmp paths stay hidden.
    bwrap_cmd.extend(["--bind", str(ws), str(ws)])

    for rw_path in resolved_extra_rw:
        if rw_path.exists():
            bwrap_cmd.extend(["--bind", str(rw_path), str(rw_path)])

    # Overlay read-only paths inside workspace (or elsewhere) after rw binds.
    # Also pin <ws>/.git read-only when it is a regular worktree pointer file so sandboxed
    # processes cannot overwrite it to hijack subsequent `agenv exec` invocations.
    mounted_ro_overlays: set[Path] = set()
    ws_dot_git = ws / ".git"
    if not ws_dot_git.is_symlink() and ws_dot_git.is_file():
        bwrap_cmd.extend(["--ro-bind", str(ws_dot_git), str(ws_dot_git)])
        mounted_ro_overlays.add(ws_dot_git)

    # Skip dangling symlinks (bwrap --ro-bind fails on unresolved targets).
    for ro_path in resolved_readonly:
        if ro_path.is_symlink():
            if ro_path.exists():
                target_real = _safe_resolve(ro_path)
                if target_real not in mounted_ro_overlays:
                    bwrap_cmd.extend(["--ro-bind", str(target_real), str(target_real)])
                    mounted_ro_overlays.add(target_real)
        elif ro_path.exists() and ro_path not in mounted_ro_overlays:
            bwrap_cmd.extend(["--ro-bind", str(ro_path), str(ro_path)])
            mounted_ro_overlays.add(ro_path)

    # Overlay hidden paths LAST so they are invisible even inside rw or ro directories.
    # Handle symlinks safely: never pass a symlink-to-dir to `--ro-bind /dev/null` (ENOTDIR)
    # and never pass a dangling symlink to bwrap.
    mounted_hidden: set[Path] = set()
    mounted_hidden_dirs: list[Path] = []
    for hidden_path in resolved_hidden:
        if hidden_path.is_symlink():
            if not hidden_path.exists():
                continue
            target = _safe_resolve(hidden_path)
        else:
            target = hidden_path
        if target in mounted_hidden or any(
            is_same_or_parent(hd, target) for hd in mounted_hidden_dirs
        ):
            continue
        if target.is_dir():
            bwrap_cmd.extend(["--tmpfs", str(target)])
            mounted_hidden.add(target)
            mounted_hidden_dirs.append(target)
        elif target.is_file():
            bwrap_cmd.extend(["--ro-bind", "/dev/null", str(target)])
            mounted_hidden.add(target)

    bwrap_cmd.extend(["--chdir", str(ws), "--", *command])
    return bwrap_cmd


def build_docker_command(
    command: list[str],
    *,
    workspace_dir: Path,
    readonly_paths: Sequence[str],
    hidden_paths: Sequence[str],
    extra_expose_paths: Sequence[str] = (),
    gpu_passthrough: bool = False,
    extra_rw_paths: Sequence[Path] = (),
    image: str = DEFAULT_DOCKER_IMAGE,
    allowed_git_root: Path | None = None,
) -> list[str]:
    """Construct a strict fail-closed Docker sandbox command with ro/hidden overlays."""
    if not command:
        raise SandboxError("Cannot build Docker command: command is empty.")

    image_clean = image.strip()
    if (
        not image_clean
        or image_clean.startswith("-")
        or any(ch.isspace() for ch in image_clean)
    ):
        raise SandboxError(f"Invalid Docker sandbox image name: {image!r}")

    docker_bin = shutil.which("docker")
    if not docker_bin:
        raise SandboxError(
            "Required Docker sandbox binary 'docker' not found on PATH. "
            "Refusing to silently degrade to unsandboxed execution."
        )

    ws, resolved_readonly, resolved_hidden, resolved_expose, resolved_extra_rw = (
        _resolve_and_validate_sandbox_paths(
            workspace_dir=workspace_dir,
            readonly_paths=readonly_paths,
            hidden_paths=hidden_paths,
            extra_expose_paths=extra_expose_paths,
            extra_rw_paths=extra_rw_paths,
            sandbox_label="docker",
        )
    )

    home_dirs = _protected_home_dirs()
    hidden_real_pairs = [(hp, _safe_resolve(hp)) for hp in resolved_hidden]
    worktree_git_ro_mounts = _resolve_worktree_git_ro_binds(
        ws,
        home_dirs=home_dirs,
        hidden_real_pairs=hidden_real_pairs,
        extra_rw_paths=resolved_extra_rw,
        allowed_git_root=allowed_git_root,
    )

    ws_str = _validate_docker_mount_path(ws)
    docker_cmd: list[str] = [
        docker_bin,
        "run",
        "--rm",
        "--init",
        "--read-only",
        "--tmpfs",
        "/tmp",
    ]
    if hasattr(os, "getuid") and hasattr(os, "getgid"):
        docker_cmd.extend(["--user", f"{os.getuid()}:{os.getgid()}"])

    if gpu_passthrough:
        docker_cmd.extend(["--gpus", "all"])

    # Expose extra read-only paths and validated git-worktree metadata dirs BEFORE workspace rw.
    seen_ro_expose: set[Path] = set()
    for expose_path in (*resolved_expose, *worktree_git_ro_mounts):
        if expose_path not in seen_ro_expose and expose_path.exists():
            ep_str = _validate_docker_mount_path(expose_path)
            docker_cmd.extend(["-v", f"{ep_str}:{ep_str}:ro"])
            seen_ro_expose.add(expose_path)

    # Mount workspace read-write and set container working directory.
    docker_cmd.extend(["-v", f"{ws_str}:{ws_str}:rw", "-w", ws_str])

    for rw_path in resolved_extra_rw:
        if rw_path.exists():
            rw_str = _validate_docker_mount_path(rw_path)
            docker_cmd.extend(["-v", f"{rw_str}:{rw_str}:rw"])

    # Overlay <ws>/.git read-only when it is a regular worktree pointer file, then readonly_paths.
    mounted_ro_overlays: set[Path] = set()
    ws_dot_git = ws / ".git"
    if not ws_dot_git.is_symlink() and ws_dot_git.is_file():
        dot_git_str = _validate_docker_mount_path(ws_dot_git)
        docker_cmd.extend(["-v", f"{dot_git_str}:{dot_git_str}:ro"])
        mounted_ro_overlays.add(ws_dot_git)

    for ro_path in resolved_readonly:
        if ro_path.is_symlink():
            if ro_path.exists():
                target_real = _safe_resolve(ro_path)
                if target_real not in mounted_ro_overlays:
                    ro_str = _validate_docker_mount_path(target_real)
                    docker_cmd.extend(["-v", f"{ro_str}:{ro_str}:ro"])
                    mounted_ro_overlays.add(target_real)
        elif ro_path.exists() and ro_path not in mounted_ro_overlays:
            ro_str = _validate_docker_mount_path(ro_path)
            docker_cmd.extend(["-v", f"{ro_str}:{ro_str}:ro"])
            mounted_ro_overlays.add(ro_path)

    # Overlay hidden paths LAST for targets within mounted roots (host paths outside
    # mounted volumes are already isolated by the container mount namespace).
    mounted_roots = [ws, *resolved_extra_rw, *resolved_expose, *worktree_git_ro_mounts]
    mounted_hidden: set[Path] = set()
    mounted_hidden_dirs: list[Path] = []
    for hidden_path in resolved_hidden:
        target = _safe_resolve(hidden_path) if hidden_path.is_symlink() else hidden_path
        if (
            not hidden_path.exists()
            or target in mounted_hidden
            or any(is_same_or_parent(hd, target) for hd in mounted_hidden_dirs)
        ):
            continue
        if not any(
            is_same_or_parent(root, hidden_path) or is_same_or_parent(root, target)
            for root in mounted_roots
        ):
            continue
        target_str = _validate_docker_mount_path(target)
        if target.is_dir():
            docker_cmd.extend(["--tmpfs", target_str])
            mounted_hidden.add(target)
            mounted_hidden_dirs.append(target)
        elif target.is_file():
            docker_cmd.extend(["-v", f"/dev/null:{target_str}:ro"])
            mounted_hidden.add(target)

    docker_cmd.extend([image_clean, *command])
    return docker_cmd


def _ensure_docker_ready(docker_bin: str, image: str) -> None:
    """Fail closed if the Docker daemon is unreachable or the sandbox image is absent locally."""
    try:
        daemon_probe = subprocess.run(
            [docker_bin, "info", "--format", "{{.ServerVersion}}"],
            capture_output=True,
            text=True,
            timeout=10.0,
            check=False,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        raise SandboxError(
            "Docker daemon is not reachable (refusing to silently degrade to unsandboxed "
            f"execution): {exc}"
        ) from exc

    if daemon_probe.returncode != 0:
        detail = (daemon_probe.stderr or daemon_probe.stdout).strip()
        raise SandboxError(
            "Docker daemon is not reachable (refusing to silently degrade to unsandboxed "
            f"execution): {detail}"
        )

    try:
        image_probe = subprocess.run(
            [docker_bin, "image", "inspect", image],
            capture_output=True,
            text=True,
            timeout=10.0,
            check=False,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        raise SandboxError(
            f"Docker sandbox failed to inspect local image {image!r}: {exc}"
        ) from exc

    if image_probe.returncode != 0:
        raise SandboxError(
            f"Docker sandbox image {image!r} is not available locally. "
            f"Pull it first (e.g. `docker pull {image}`) before running; "
            "refusing to silently degrade to unsandboxed execution."
        )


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
    docker_image: str = DEFAULT_DOCKER_IMAGE,
    allowed_git_root: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    """Execute a command inside the configured sandbox mode (fail-closed on errors)."""
    if not command:
        raise SandboxError("Cannot execute empty command in sandbox.")

    ws = workspace_dir.expanduser().resolve()
    if not ws.is_dir():
        raise SandboxError(f"Sandbox workspace directory does not exist: {ws}")

    subprocess_env: dict[str, str] | None = dict(env) if env is not None else None

    if sandbox == "bwrap":
        exec_cmd = build_bwrap_command(
            command,
            workspace_dir=ws,
            readonly_paths=readonly_paths,
            hidden_paths=hidden_paths,
            extra_expose_paths=extra_expose_paths,
            gpu_passthrough=gpu_passthrough,
            extra_rw_paths=extra_rw_paths,
            allowed_git_root=allowed_git_root,
        )
    elif sandbox == "none":
        exec_cmd = list(command)
    elif sandbox == "docker":
        exec_cmd = build_docker_command(
            command,
            workspace_dir=ws,
            readonly_paths=readonly_paths,
            hidden_paths=hidden_paths,
            extra_expose_paths=extra_expose_paths,
            gpu_passthrough=gpu_passthrough,
            extra_rw_paths=extra_rw_paths,
            image=docker_image,
            allowed_git_root=allowed_git_root,
        )
        _ensure_docker_ready(exec_cmd[0], docker_image.strip())
        if env:
            # Pass only env var names via `-e KEY` so secret values never appear in argv.
            # Skip host-specific path vars and Docker CLI connection vars.
            image_idx = len(exec_cmd) - len(command) - 1
            env_flags: list[str] = []
            for key in sorted(env):
                if key in _DOCKER_SKIP_CONTAINER_ENV_KEYS:
                    continue
                if _ENV_KEY_RE.match(key):
                    env_flags.extend(["-e", key])
            exec_cmd = [*exec_cmd[:image_idx], *env_flags, *exec_cmd[image_idx:]]
        if subprocess_env is not None:
            for key in _DOCKER_CLI_ENV_KEYS:
                host_val = os.environ.get(key)
                if host_val is not None:
                    subprocess_env.setdefault(key, host_val)
    else:
        raise SandboxError(f"Unsupported sandbox mode: {sandbox!r}")

    try:
        proc = subprocess.run(
            exec_cmd,
            cwd=str(ws),
            env=subprocess_env,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise SandboxError(f"Sandboxed command timed out after {timeout_s}s.") from exc
    except OSError as exc:
        raise SandboxError(f"Failed to execute sandboxed command: {exc}") from exc

    if sandbox == "docker" and proc.returncode == 125:
        detail = (proc.stderr or proc.stdout).strip()
        raise SandboxError(
            f"Docker sandbox failed to launch container (exit 125): {detail}"
        )

    return proc
