"""Bubblewrap (bwrap), macOS Seatbelt (sandbox-exec), and Docker sandbox wrappers."""

from __future__ import annotations

import contextlib
import os
import pwd
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from agenv.errors import SandboxError
from agenv.paths import has_symlink_ancestor, is_same_or_parent
from agenv.schema import SandboxMode
from agenv.workspace import _rmtree_force

DEFAULT_SEATBELT_BIN = "/usr/bin/sandbox-exec"
VALID_SANDBOX_MODES: frozenset[str] = frozenset(
    {"bwrap", "seatbelt", "docker", "auto", "none"}
)
_FORBIDDEN_EXPOSE_PATHS: frozenset[Path] = frozenset(
    {
        Path("/"),
        Path("/tmp"),
        Path("/private/tmp"),
        Path("/var/tmp"),
        Path("/private/var/tmp"),
        Path("/var/folders"),
        Path("/private/var/folders"),
        Path("/Users"),
        Path("/home"),
    }
)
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
_SEATBELT_EXTRA_SENSITIVE_HOME_PATHS: tuple[str, ...] = (
    "Library/Keychains",
    ".netrc",
    ".git-credentials",
    ".npmrc",
    ".pypirc",
    ".docker",
)
_EXTRA_SENSITIVE_HOME_CONFIG_SUBPATHS: tuple[str, ...] = (
    ".config/gh",
    ".config/gcloud",
    ".config/git",
)
_SEATBELT_DENIED_MACH_SERVICES: tuple[str, ...] = (
    "com.apple.SecurityServer",
    "com.apple.securityd.xpc",
    "com.apple.pasteboard.1",
    "com.apple.coreservices.launchservicesd",
    "com.apple.lsd.mapdb",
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


def _normalize_macos_os_root_symlink(path: Path) -> Path:
    """Resolve only macOS top-level OS symlinks (/tmp, /var, /etc -> /private/*)."""
    parts = path.parts
    if len(parts) >= 2 and parts[0] == "/" and parts[1] in ("tmp", "var", "etc"):
        top = Path("/") / parts[1]
        if top.is_symlink():
            try:
                resolved_top = top.resolve(strict=True)
            except OSError:
                return path
            if str(resolved_top) == f"/private/{parts[1]}":
                return resolved_top.joinpath(*parts[2:])
    return path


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
        allowed_abs = _normalize_macos_os_root_symlink(
            Path(os.path.abspath(str(allowed_git_root.expanduser())))
        )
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

    def _validate_git_meta_dir(raw_path: str, *, base_dir: Path) -> Path | None:
        candidate_raw = Path(raw_path)
        candidate = candidate_raw if candidate_raw.is_absolute() else base_dir / candidate_raw
        norm = _normalize_macos_os_root_symlink(Path(os.path.normpath(str(candidate))))
        if has_symlink_ancestor(Path("/"), norm):
            return None
        try:
            real = candidate.resolve(strict=True)
        except OSError:
            return None
        if real != norm:
            return None
        if pinned_git_root is not None and (
            not is_same_or_parent(pinned_git_root, real)
            or has_symlink_ancestor(pinned_git_root, norm)
        ):
            return None
        if not _is_safe_worktree_git_mount(
            real,
            ws=ws,
            home_dirs=home_dirs,
            hidden_real_pairs=hidden_real_pairs,
            extra_rw_paths=extra_rw_paths,
        ):
            return None
        return real

    gitdir_real = _validate_git_meta_dir(raw_gitdir, base_dir=ws)
    if gitdir_real is None:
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
        common_real = _validate_git_meta_dir(raw_common, base_dir=gitdir_real)
        if common_real is None:
            return []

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
        for dirname in (
            *_HOST_HIDDEN_DOTDIRS,
            *_SEATBELT_EXTRA_SENSITIVE_HOME_PATHS,
            *_EXTRA_SENSITIVE_HOME_CONFIG_SUBPATHS,
        ):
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

    # Hide sibling run-scoped secret files (e.g. runner-env.json / *_mcp_restore.json) in
    # ws.parent and any sibling $AGENV_HOME/runs/<other_run>/ directories.
    run_secret_dirs: list[Path] = [ws.parent]
    runs_container = ws.parent.parent
    if runs_container.name == "runs" and runs_container.is_dir():
        with contextlib.suppress(OSError):
            for sibling in sorted(runs_container.iterdir()):
                if sibling.is_dir() and not sibling.is_symlink() and sibling != ws.parent:
                    run_secret_dirs.append(sibling)
    for secret_dir in run_secret_dirs:
        for secret_name in sorted(_FORBIDDEN_SECRET_FILENAMES):
            sec_path = secret_dir / secret_name
            if not sec_path.is_file() or sec_path.is_symlink():
                continue
            if sec_path in hidden_host_targets or any(
                is_same_or_parent(sec_path, t) or is_same_or_parent(t, sec_path)
                for t in protected_mount_targets
            ):
                continue
            bwrap_cmd.extend(["--ro-bind", "/dev/null", str(sec_path)])
            hidden_host_targets.add(sec_path)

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
    # Also mirror workspace-relative hidden_paths onto target_repo (from allowed_git_root)
    # so sandboxed processes cannot read <target_repo>/<hidden_path> through `--ro-bind / /`.
    resolved_hidden_with_mirrors: list[Path] = list(resolved_hidden)
    resolved_allowed_git_root = (
        allowed_git_root.expanduser().resolve() if allowed_git_root is not None else None
    )
    if resolved_allowed_git_root is not None and resolved_allowed_git_root.name == ".git":
        target_repo_root = resolved_allowed_git_root.parent
        for raw_hp in hidden_paths:
            hp_str = str(raw_hp).strip()
            if not hp_str:
                continue
            hp_candidate = Path(hp_str).expanduser()
            if hp_candidate.is_absolute():
                continue
            mirrored = Path(os.path.normpath(str(target_repo_root / hp_candidate)))
            if is_same_or_parent(target_repo_root, mirrored) and mirrored != target_repo_root:
                resolved_hidden_with_mirrors.append(mirrored)

    # Handle symlinks safely: never pass a symlink-to-dir to `--ro-bind /dev/null` (ENOTDIR)
    # and never pass a dangling symlink to bwrap.
    mounted_hidden: set[Path] = set()
    mounted_hidden_dirs: list[Path] = []
    for hidden_path in resolved_hidden_with_mirrors:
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

    # Precompute effective hidden and readonly targets so Docker never receives duplicate
    # mount points (e.g. `readonly_paths=["."]` for readonly roles, or overlapping
    # readonly_paths and hidden_paths), while preserving hidden > readonly > rw precedence.
    mounted_roots = [ws, *resolved_extra_rw, *resolved_expose, *worktree_git_ro_mounts]
    hidden_dirs: list[Path] = []
    hidden_files: list[Path] = []
    hidden_targets: set[Path] = set()
    for hidden_path in resolved_hidden:
        target = _safe_resolve(hidden_path) if hidden_path.is_symlink() else hidden_path
        if (
            not hidden_path.exists()
            or target in hidden_targets
            or any(is_same_or_parent(hd, target) for hd in hidden_dirs)
        ):
            continue
        if not any(
            is_same_or_parent(root, hidden_path) or is_same_or_parent(root, target)
            for root in mounted_roots
        ):
            continue
        if target.is_dir():
            hidden_dirs.append(target)
            hidden_targets.add(target)
        elif target.is_file():
            hidden_files.append(target)
            hidden_targets.add(target)

    resolved_ro_targets: list[Path] = []
    seen_ro_targets: set[Path] = set()
    for ro_path in resolved_readonly:
        target = _safe_resolve(ro_path) if ro_path.is_symlink() else ro_path
        if ro_path.exists() and target not in seen_ro_targets:
            resolved_ro_targets.append(target)
            seen_ro_targets.add(target)

    used_mount_targets: set[Path] = {Path("/tmp")}

    # Expose extra read-only paths and validated git-worktree metadata dirs BEFORE workspace.
    for expose_path in (*resolved_expose, *worktree_git_ro_mounts):
        if (
            expose_path.exists()
            and expose_path not in used_mount_targets
            and expose_path not in hidden_targets
        ):
            ep_str = _validate_docker_mount_path(expose_path)
            docker_cmd.extend(["-v", f"{ep_str}:{ep_str}:ro"])
            used_mount_targets.add(expose_path)

    # Mount workspace (:ro when covered by readonly_paths such as readonly roles, else :rw)
    # and set container working directory.
    ws_is_readonly = any(is_same_or_parent(ro, ws) for ro in resolved_ro_targets)
    ws_mount_mode = "ro" if ws_is_readonly else "rw"
    docker_cmd.extend(["-v", f"{ws_str}:{ws_str}:{ws_mount_mode}", "-w", ws_str])
    used_mount_targets.add(ws)

    for rw_path in resolved_extra_rw:
        if (
            rw_path.exists()
            and rw_path not in used_mount_targets
            and rw_path not in hidden_targets
        ):
            rw_str = _validate_docker_mount_path(rw_path)
            rw_mode = (
                "ro"
                if any(is_same_or_parent(ro, rw_path) for ro in resolved_ro_targets)
                else "rw"
            )
            docker_cmd.extend(["-v", f"{rw_str}:{rw_str}:{rw_mode}"])
            used_mount_targets.add(rw_path)

    # Overlay <ws>/.git read-only when it is a regular worktree pointer file, then readonly_paths.
    ws_dot_git = ws / ".git"
    if (
        not ws_dot_git.is_symlink()
        and ws_dot_git.is_file()
        and ws_dot_git not in used_mount_targets
        and ws_dot_git not in hidden_targets
        and not any(is_same_or_parent(hd, ws_dot_git) for hd in hidden_dirs)
    ):
        dot_git_str = _validate_docker_mount_path(ws_dot_git)
        docker_cmd.extend(["-v", f"{dot_git_str}:{dot_git_str}:ro"])
        used_mount_targets.add(ws_dot_git)

    for ro_target in resolved_ro_targets:
        if (
            ro_target in used_mount_targets
            or ro_target in hidden_targets
            or any(is_same_or_parent(hd, ro_target) for hd in hidden_dirs)
        ):
            continue
        ro_str = _validate_docker_mount_path(ro_target)
        docker_cmd.extend(["-v", f"{ro_str}:{ro_str}:ro"])
        used_mount_targets.add(ro_target)

    # Overlay hidden paths LAST for targets within mounted roots (host paths outside
    # mounted volumes are already isolated by the container mount namespace).
    for hidden_dir in hidden_dirs:
        if hidden_dir not in used_mount_targets:
            target_str = _validate_docker_mount_path(hidden_dir)
            docker_cmd.extend(["--tmpfs", target_str])
            used_mount_targets.add(hidden_dir)
    for hidden_file in hidden_files:
        if hidden_file not in used_mount_targets:
            target_str = _validate_docker_mount_path(hidden_file)
            docker_cmd.extend(["-v", f"/dev/null:{target_str}:ro"])
            used_mount_targets.add(hidden_file)

    docker_cmd.extend([image_clean, *command])
    return docker_cmd


def _ensure_docker_ready(
    docker_bin: str,
    image: str,
    *,
    skip_daemon_check: bool = False,
) -> None:
    """Fail closed if the Docker daemon is unreachable or the sandbox image is absent locally."""
    if not skip_daemon_check:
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


def _escape_sbpl_string(value: str) -> str:
    """Escape a path string for macOS Seatbelt Policy Language (SBPL) string literals."""
    if "\x00" in value or "\n" in value or "\r" in value:
        raise SandboxError(
            f"Refusing to encode unsafe path {value!r} in Seatbelt profile: "
            "path contains NUL or newline."
        )
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _sbpl_literal(path: Path | str) -> str:
    return f'(literal "{_escape_sbpl_string(str(path))}")'


def _sbpl_subpath(path: Path | str) -> str:
    return f'(subpath "{_escape_sbpl_string(str(path))}")'


def _sbpl_rule_for_path(path: Path) -> str:
    if not path.is_symlink() and path.is_file():
        return _sbpl_literal(path)
    return _sbpl_subpath(path)


def _append_sbpl_deny_rules(filters: list[str], path: Path) -> None:
    """Append SBPL deny rules for ``path`` and its canonical target (handling symlink ancestors)."""
    primary = _sbpl_literal(path) if path.is_symlink() else _sbpl_rule_for_path(path)
    if primary not in filters:
        filters.append(primary)
    resolved = _safe_resolve(path)
    if resolved != path:
        resolved_rule = _sbpl_rule_for_path(resolved)
        if resolved_rule not in filters:
            filters.append(resolved_rule)


def _dedup_strs(items: Sequence[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _find_seatbelt_bin(
    which_fn: Callable[[str], str | None] | None = None,
) -> str | None:
    """Locate macOS sandbox-exec binary (/usr/bin/sandbox-exec or via PATH)."""
    lookup = which_fn if which_fn is not None else shutil.which
    return lookup(DEFAULT_SEATBELT_BIN) or lookup("sandbox-exec")


def _is_docker_daemon_ready(docker_bin: str) -> bool:
    """Return True iff the Docker CLI can talk to a live Docker daemon."""
    try:
        proc = subprocess.run(
            [docker_bin, "info", "--format", "{{.ServerVersion}}"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=5.0,
            check=False,
        )
        return proc.returncode == 0 and bool(proc.stdout.strip())
    except (subprocess.TimeoutExpired, OSError):
        return False


def build_seatbelt_profile(
    *,
    workspace_dir: Path,
    readonly_paths: Sequence[str] = (),
    hidden_paths: Sequence[str] = (),
    extra_expose_paths: Sequence[str] = (),
    extra_rw_paths: Sequence[Path] = (),
    allowed_git_root: Path | None = None,
    temp_dir: Path | None = None,
) -> str:
    """Generate an audited macOS Seatbelt SBPL ((version 1)) isolation profile.

    SBPL uses last-match-wins semantics:
      1. Allow default reads & process/mach/sysctl essentials, then deny all file-write*.
      2. Allow file-write* strictly inside workspace_dir, /dev/null, validated
         extra_rw_paths, and (when provided) an isolated per-invocation scratch temp_dir.
         Global /tmp and /private/tmp are NEVER blanket-allowed for writes so sandboxed
         processes cannot escape to host /tmp or tamper with run metadata stored under /tmp.
      3. Explicitly deny file-write* on <ws>/.git, pinned worktree git roots,
         extra_expose_paths, and every readonly_paths entry.
      4. Explicitly deny BOTH file-read* and file-write* on every hidden_paths entry,
         every existing sibling secret/restore file in ws.parent, and every sensitive
         host dotdir across both $HOME and real OS passwd home.
    """
    ws, resolved_readonly, resolved_hidden, resolved_expose, resolved_extra_rw = (
        _resolve_and_validate_sandbox_paths(
            workspace_dir=workspace_dir,
            readonly_paths=readonly_paths,
            hidden_paths=hidden_paths,
            extra_expose_paths=extra_expose_paths,
            extra_rw_paths=extra_rw_paths,
            sandbox_label="seatbelt",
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

    allow_write_filters: list[str] = [
        _sbpl_subpath(ws),
        _sbpl_literal("/dev/null"),
        _sbpl_literal("/dev/stdout"),
        _sbpl_literal("/dev/stderr"),
        _sbpl_subpath("/dev/fd"),
    ]
    if temp_dir is not None:
        td = Path(temp_dir).expanduser().resolve()
        if td in _FORBIDDEN_EXPOSE_PATHS:
            raise SandboxError(
                f"Refusing to bind {temp_dir!r} as Seatbelt scratch temp_dir: "
                "system root and shared temp directories cannot be bound read-write."
            )
        for hp, hp_real in hidden_real_pairs:
            if is_same_or_parent(td, hp) or is_same_or_parent(td, hp_real):
                raise SandboxError(
                    f"Refusing to bind {temp_dir!r} as Seatbelt scratch temp_dir: "
                    f"it is equal to or a parent of hidden path {hp}."
                )
        allow_write_filters.append(_sbpl_subpath(td))
    for rw_path in resolved_extra_rw:
        allow_write_filters.append(_sbpl_rule_for_path(rw_path))
    allow_write_filters = _dedup_strs(allow_write_filters)

    # Prevent renaming/unlinking writable ancestor directories inside workspace that contain
    # nested readonly_paths or hidden_paths (otherwise `mv tests tests2` could evade literal/subpath
    # path guards while sibling file creation inside `tests/` remains allowed).
    deny_ancestor_unlink_filters: list[str] = []
    for protected_path in (*resolved_readonly, *resolved_hidden):
        for candidate_path in (protected_path, _safe_resolve(protected_path)):
            if not is_same_or_parent(ws, candidate_path) or candidate_path == ws:
                continue
            cur = candidate_path.parent
            while cur != ws and is_same_or_parent(ws, cur):
                rule = _sbpl_literal(cur)
                if rule not in deny_ancestor_unlink_filters:
                    deny_ancestor_unlink_filters.append(rule)
                cur = cur.parent
    deny_ancestor_unlink_filters = _dedup_strs(deny_ancestor_unlink_filters)

    deny_write_filters: list[str] = []
    ws_dot_git = ws / ".git"
    if not ws_dot_git.is_symlink() and ws_dot_git.is_file():
        deny_write_filters.append(_sbpl_literal(ws_dot_git))

    git_ro_dirs: list[Path] = list(worktree_git_ro_mounts)
    resolved_allowed_git_root: Path | None = None
    if allowed_git_root is not None:
        resolved_allowed_git_root = _safe_resolve(allowed_git_root.expanduser())
        git_ro_dirs.append(resolved_allowed_git_root)
    for git_dir in _dedup_sorted_by_depth(git_ro_dirs):
        deny_write_filters.append(_sbpl_subpath(git_dir))

    for ep in resolved_expose:
        _append_sbpl_deny_rules(deny_write_filters, ep)

    for ro_path in resolved_readonly:
        _append_sbpl_deny_rules(deny_write_filters, ro_path)
    deny_write_filters = _dedup_strs(deny_write_filters)

    protected_mount_targets = [
        ws,
        *resolved_extra_rw,
        *resolved_expose,
        *worktree_git_ro_mounts,
    ]
    deny_rw_filters: list[str] = []
    allow_hidden_dir_stat_filters: list[str] = []
    for hidden_path in resolved_hidden:
        _append_sbpl_deny_rules(deny_rw_filters, hidden_path)
        if (
            is_same_or_parent(ws, hidden_path)
            and hidden_path != ws
            and not hidden_path.is_symlink()
            and hidden_path.is_dir()
        ):
            stat_rule = _sbpl_literal(hidden_path)
            if stat_rule not in allow_hidden_dir_stat_filters:
                allow_hidden_dir_stat_filters.append(stat_rule)

    # Mirror workspace-relative hidden_paths onto target_repo (derived from allowed_git_root) so a
    # sandboxed process reading <ws>/.git cannot bypass hidden_paths via <target_repo>/<hidden>.
    if resolved_allowed_git_root is not None and resolved_allowed_git_root.name == ".git":
        target_repo_root = resolved_allowed_git_root.parent
        for raw_hp in hidden_paths:
            hp_str = str(raw_hp).strip()
            if not hp_str:
                continue
            hp_candidate = Path(hp_str).expanduser()
            if hp_candidate.is_absolute():
                continue
            mirrored_hidden = Path(os.path.normpath(str(target_repo_root / hp_candidate)))
            if is_same_or_parent(target_repo_root, mirrored_hidden) and (
                mirrored_hidden != target_repo_root
            ):
                _append_sbpl_deny_rules(deny_rw_filters, mirrored_hidden)

    # Unconditionally deny sibling run-scoped secret/restore files in ws.parent and sibling
    # $AGENV_HOME/runs/<other_run>/ directories (closing concurrent-run TOCTOU windows).
    sbpl_secret_dirs: list[Path] = [ws.parent]
    sbpl_runs_root = ws.parent.parent
    if sbpl_runs_root.name == "runs" and sbpl_runs_root.is_dir():
        with contextlib.suppress(OSError):
            for sibling in sorted(sbpl_runs_root.iterdir()):
                if sibling.is_dir() and not sibling.is_symlink() and sibling != ws.parent:
                    sbpl_secret_dirs.append(sibling)
    for sec_dir in sbpl_secret_dirs:
        for secret_filename in sorted(_FORBIDDEN_SECRET_FILENAMES):
            sibling_secret = sec_dir / secret_filename
            if not any(
                is_same_or_parent(sibling_secret, t) or is_same_or_parent(t, sibling_secret)
                for t in protected_mount_targets
            ):
                rule = _sbpl_literal(sibling_secret)
                if rule not in deny_rw_filters:
                    deny_rw_filters.append(rule)

    for home_dir in home_dirs:
        for dirname in (
            *_HOST_HIDDEN_DOTDIRS,
            *_SEATBELT_EXTRA_SENSITIVE_HOME_PATHS,
            *_EXTRA_SENSITIVE_HOME_CONFIG_SUBPATHS,
        ):
            host_cfg = home_dir / dirname
            target_cfg = _safe_resolve(host_cfg)
            if any(
                is_same_or_parent(host_cfg, t)
                or is_same_or_parent(t, host_cfg)
                or is_same_or_parent(target_cfg, t)
                or is_same_or_parent(t, target_cfg)
                for t in protected_mount_targets
            ):
                continue
            _append_sbpl_deny_rules(deny_rw_filters, host_cfg)
    deny_rw_filters = _dedup_strs(deny_rw_filters)

    lines: list[str] = [
        "(version 1)",
        ";; agenv macOS Seatbelt (sandbox-exec) fail-closed isolation policy",
        "(allow default)",
        "",
        ";; Isolate signals to processes inside this sandbox only (protect parent/harness/bridges)",
        "(deny signal)",
        "(allow signal (target same-sandbox))",
        "",
        ";; Block high-risk macOS IPC (Keychain, clipboard, LaunchServices escape)",
        "(deny mach-lookup",
        *[f'    (global-name "{svc}")' for svc in _SEATBELT_DENIED_MACH_SERVICES],
        ")",
        "",
        ";; Block hardlink creation (prevents mutating read-only/host inodes via writable links)",
        "(deny file-link)",
        "",
        ";; Deny all filesystem writes by default outside explicit allowlist",
        "(deny file-write*)",
        "",
        ";; Allow writes strictly inside workspace, /dev std streams, extra_rw_paths & scratch dir",
        "(allow file-write*",
        *[f"    {rule}" for rule in allow_write_filters],
        ")",
    ]
    if deny_ancestor_unlink_filters:
        lines.extend(
            [
                "",
                ";; Prevent renaming/unlinking ancestors of nested readonly/hidden paths",
                "(deny file-write-unlink",
                *[f"    {rule}" for rule in deny_ancestor_unlink_filters],
                ")",
            ]
        )
    if deny_write_filters:
        lines.extend(
            [
                "",
                ";; Explicit read-only denials (readonly_paths, worktree .git, allowed_git_root)",
                "(deny file-write*",
                *[f"    {rule}" for rule in deny_write_filters],
                ")",
            ]
        )
    if deny_rw_filters:
        lines.extend(
            [
                "",
                ";; Explicit hidden denials (hidden_paths, sibling secrets, host dotdirs)",
                "(deny file-read* file-write*",
                *[f"    {rule}" for rule in deny_rw_filters],
                ")",
            ]
        )
    if allow_hidden_dir_stat_filters:
        lines.extend(
            [
                "",
                ";; Allow stat() only on workspace hidden dir mountpoint (matches bwrap --tmpfs;",
                ";; directory listing, child reads/stat, writes, and renames remain denied)",
                "(allow file-read-metadata",
                *[f"    {rule}" for rule in allow_hidden_dir_stat_filters],
                ")",
            ]
        )
    lines.append("")
    return "\n".join(lines)


def build_seatbelt_command(
    command: list[str],
    *,
    profile_path: Path,
    sandbox_exec_bin: str | None = None,
    which_fn: Callable[[str], str | None] | None = None,
) -> list[str]:
    """Construct a fail-closed macOS sandbox-exec command for a generated SBPL profile."""
    if not command:
        raise SandboxError("Cannot build Seatbelt command: command is empty.")

    resolved_bin = sandbox_exec_bin or _find_seatbelt_bin(which_fn)
    if not resolved_bin:
        raise SandboxError(
            "Required macOS Seatbelt binary '/usr/bin/sandbox-exec' not found. "
            "Refusing to silently degrade to unsandboxed execution."
        )

    return [resolved_bin, "-f", str(Path(profile_path)), "--", *command]


def resolve_effective_sandbox(
    requested: str,
    *,
    platform: str | None = None,
    which_fn: Callable[[str], str | None] | None = None,
    docker_ready_fn: Callable[[], bool] | None = None,
) -> tuple[SandboxMode, str | None]:
    """Resolve a requested sandbox mode for the current (or specified) OS platform.

    Never silently degrades to ``"none"``: fails closed with ``SandboxError`` when no
    compatible isolation backend is available.
    """
    mode = requested.strip()
    if mode not in VALID_SANDBOX_MODES:
        raise SandboxError(f"Unsupported sandbox mode: {requested!r}")

    if mode == "none":
        return "none", None
    if mode == "docker":
        return "docker", None

    plat = (platform if platform is not None else sys.platform).strip().lower()
    lookup = which_fn if which_fn is not None else shutil.which

    def _docker_available() -> bool:
        if docker_ready_fn is not None:
            return bool(docker_ready_fn())
        docker_bin = lookup("docker")
        return bool(docker_bin and _is_docker_daemon_ready(docker_bin))

    if plat.startswith("linux"):
        if mode == "bwrap":
            return "bwrap", None
        if mode == "seatbelt":
            raise SandboxError("Seatbelt sandbox is macOS-only (cannot run on linux).")
        # mode == "auto"
        if lookup("bwrap"):
            return "bwrap", "auto-resolved to Linux bwrap"
        if _docker_available():
            return "docker", "auto-resolved to docker (bwrap unavailable)"
        raise SandboxError(
            "No sandbox backend available on linux (tried bwrap, docker). "
            "Refusing to silently degrade to unsandboxed execution."
        )

    if plat.startswith("darwin"):
        if mode == "seatbelt":
            return "seatbelt", None
        # mode in ("auto", "bwrap"): map portable/Linux bwrap recipes cleanly on macOS.
        if _find_seatbelt_bin(lookup):
            note = (
                "mapped Linux bwrap recipe to macOS seatbelt"
                if mode == "bwrap"
                else "auto-resolved to macOS seatbelt"
            )
            return "seatbelt", note
        if _docker_available():
            note = (
                "mapped Linux bwrap recipe to macOS docker"
                if mode == "bwrap"
                else "auto-resolved to macOS docker"
            )
            return "docker", note
        raise SandboxError(
            "No sandbox backend available on macOS (tried seatbelt, docker). "
            "Refusing to silently degrade to unsandboxed execution."
        )

    if mode == "seatbelt":
        raise SandboxError(f"Seatbelt sandbox is macOS-only (cannot run on {plat}).")
    if mode == "bwrap":
        raise SandboxError(f"Bubblewrap (bwrap) sandbox is Linux-only (cannot run on {plat}).")
    if _docker_available():
        return "docker", f"auto-resolved to docker on {plat}"
    raise SandboxError(
        f"No sandbox backend available on {plat} (tried docker). "
        "Refusing to silently degrade to unsandboxed execution."
    )


def probe_sandbox_backends(
    platform: str | None = None,
    *,
    which_fn: Callable[[str], str | None] | None = None,
    docker_ready_fn: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """Probe available sandbox backends and recommended backend for doctor/diagnostics."""
    plat = (platform if platform is not None else sys.platform).strip().lower()
    lookup = which_fn if which_fn is not None else shutil.which

    bwrap_path = lookup("bwrap")
    seatbelt_path = _find_seatbelt_bin(lookup)
    docker_path = lookup("docker")
    if docker_ready_fn is not None:
        docker_ready = bool(docker_ready_fn())
    else:
        docker_ready = bool(docker_path and _is_docker_daemon_ready(docker_path))

    recommended: str | None
    try:
        recommended, _ = resolve_effective_sandbox(
            "auto",
            platform=plat,
            which_fn=lookup,
            docker_ready_fn=lambda: docker_ready,
        )
    except SandboxError:
        recommended = None

    return {
        "platform": plat,
        "bwrap": {
            "available": bool(bwrap_path) and plat.startswith("linux"),
            "supported_on_platform": plat.startswith("linux"),
            "path": bwrap_path,
        },
        "seatbelt": {
            "available": bool(seatbelt_path) and plat.startswith("darwin"),
            "supported_on_platform": plat.startswith("darwin"),
            "path": seatbelt_path,
        },
        "docker": {
            "available": docker_ready,
            "supported_on_platform": True,
            "path": docker_path,
            "daemon_ready": docker_ready,
        },
        "recommended": recommended,
    }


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

    effective_sandbox, _ = resolve_effective_sandbox(sandbox)
    subprocess_env: dict[str, str] | None = dict(env) if env is not None else None
    seatbelt_profile_path: Path | None = None
    seatbelt_tmp_dir: Path | None = None

    try:
        if effective_sandbox == "bwrap":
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
        elif effective_sandbox == "seatbelt":
            seatbelt_tmp_dir = Path(tempfile.mkdtemp(prefix="agenv-seatbelt-tmp-")).resolve()
            os.chmod(seatbelt_tmp_dir, 0o700)
            seatbelt_cache_dir = seatbelt_tmp_dir / "cache"
            seatbelt_cache_dir.mkdir(mode=0o700, exist_ok=True)
            if subprocess_env is None:
                subprocess_env = dict(os.environ)
            subprocess_env["TMPDIR"] = str(seatbelt_tmp_dir)
            subprocess_env["TEMP"] = str(seatbelt_tmp_dir)
            subprocess_env["TMP"] = str(seatbelt_tmp_dir)
            # Route tool caches into the writable per-invocation scratch dir unless the caller
            # already pointed XDG_CACHE_HOME inside workspace_dir or extra_rw_paths.
            existing_xdg = subprocess_env.get("XDG_CACHE_HOME", "").strip()
            rw_roots = [ws, *(Path(p).expanduser().resolve() for p in extra_rw_paths)]
            if not existing_xdg or not any(
                is_same_or_parent(root, _safe_resolve(Path(existing_xdg).expanduser()))
                for root in rw_roots
            ):
                subprocess_env["XDG_CACHE_HOME"] = str(seatbelt_cache_dir)
            profile_text = build_seatbelt_profile(
                workspace_dir=ws,
                readonly_paths=readonly_paths,
                hidden_paths=hidden_paths,
                extra_expose_paths=extra_expose_paths,
                extra_rw_paths=extra_rw_paths,
                allowed_git_root=allowed_git_root,
                temp_dir=seatbelt_tmp_dir,
            )
            fd, tmp_name = tempfile.mkstemp(prefix="agenv-seatbelt-", suffix=".sb")
            seatbelt_profile_path = Path(tmp_name)
            fd_owned = True
            try:
                os.chmod(seatbelt_profile_path, 0o600)
                fh = os.fdopen(fd, "w", encoding="utf-8")
                fd_owned = False
                with fh:
                    fh.write(profile_text)
            except BaseException:
                if fd_owned:
                    with contextlib.suppress(OSError):
                        os.close(fd)
                raise
            exec_cmd = build_seatbelt_command(command, profile_path=seatbelt_profile_path)
        elif effective_sandbox == "none":
            exec_cmd = list(command)
        elif effective_sandbox == "docker":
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
            _ensure_docker_ready(
                exec_cmd[0],
                docker_image.strip(),
                skip_daemon_check=(sandbox == "auto"),
            )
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
            raise SandboxError(f"Unsupported sandbox mode: {effective_sandbox!r}")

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
    finally:
        if seatbelt_profile_path is not None:
            with contextlib.suppress(OSError):
                seatbelt_profile_path.unlink()
        if seatbelt_tmp_dir is not None:
            with contextlib.suppress(OSError):
                _rmtree_force(seatbelt_tmp_dir)

    if effective_sandbox == "docker" and proc.returncode == 125:
        detail = (proc.stderr or proc.stdout).strip()
        raise SandboxError(
            f"Docker sandbox failed to launch container (exit 125): {detail}"
        )
    if (
        effective_sandbox == "seatbelt"
        and proc.returncode in (65, 71)
        and "sandbox-exec:" in (proc.stderr or "")
    ):
        detail = (proc.stderr or proc.stdout).strip()
        raise SandboxError(
            f"macOS Seatbelt sandbox failed to apply profile (exit {proc.returncode}): {detail}"
        )

    return proc
