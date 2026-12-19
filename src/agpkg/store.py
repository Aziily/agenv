"""SHA-pinned upstream source cache under $AGPKG_HOME/store/."""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import subprocess
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Any

from agpkg.errors import AgpkgError, MissingDependencyError, RecipeValidationError
from agpkg.paths import ensure_agpkg_layout, get_cache_dir, get_store_dir
from agpkg.redaction import redact_secrets
from agpkg.schema import REMOTE_REPO_PREFIXES, SHA40_RE, Recipe

_SAFE_REF_RE = re.compile(r"[^A-Za-z0-9._-]+")
_REMOTE_PREFIXES = (*REMOTE_REPO_PREFIXES, "file://")


def is_sha40(ref: str) -> bool:
    """Return True if ref is a full 40-character hexadecimal Git commit SHA."""
    return bool(SHA40_RE.match(ref.strip()))


def _ref_slug(upstream_ref: str) -> str:
    ref = upstream_ref.strip()
    if not ref:
        return "head"
    if is_sha40(ref):
        return ref[:12].lower()
    cleaned = _SAFE_REF_RE.sub("_", ref).strip("._-")
    return (cleaned[:12] or "head").lower()


def store_dir_for(recipe: Recipe, agpkg_home: Path | None = None) -> Path:
    """Compute the deterministic cache directory for a recipe's upstream source."""
    return get_store_dir(agpkg_home) / f"{recipe.agent.name}-{_ref_slug(recipe.agent.upstream_ref)}"


def isolated_git_env(agpkg_home: Path | None = None) -> dict[str, str]:
    """Build a git subprocess environment that never touches ~/.gitconfig or host config."""
    cache_dir = get_cache_dir(agpkg_home)
    xdg_config = cache_dir / "xdg-config"
    env = os.environ.copy()
    env.update(
        {
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_TERMINAL_PROMPT": "0",
            "XDG_CONFIG_HOME": str(xdg_config),
            "XDG_CACHE_HOME": str(cache_dir),
        }
    )
    return env


@lru_cache(maxsize=8)
def _resolve_git_bin(path_env: str) -> str | None:
    return shutil.which("git", path=path_env or None)


def run_git(
    args: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str],
    timeout: float | None = 300.0,
) -> subprocess.CompletedProcess[str]:
    git_bin = _resolve_git_bin(env.get("PATH", os.environ.get("PATH", "")))
    if not git_bin:
        raise MissingDependencyError("Missing required system binary: git")
    try:
        return subprocess.run(
            [git_bin, *args],
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        subcmd = args[0] if args else "git"
        raise AgpkgError(f"git {subcmd} timed out after {timeout}s") from exc


def verify_head_sha(
    repo_dir: Path,
    expected_ref: str,
    *,
    env: dict[str, str],
) -> str:
    """Verify git rev-parse HEAD matches expected_ref when expected_ref is a 40-char SHA."""
    proc = run_git(["rev-parse", "HEAD"], cwd=repo_dir, env=env)
    if proc.returncode != 0:
        detail = redact_secrets((proc.stderr or proc.stdout).strip())
        raise RecipeValidationError(f"Failed to resolve HEAD in {repo_dir}: {detail}")

    head_sha = proc.stdout.strip()
    ref = expected_ref.strip()
    if is_sha40(ref) and head_sha.lower() != ref.lower():
        raise RecipeValidationError(
            f"Upstream commit SHA mismatch in {repo_dir}: "
            f"expected {ref.lower()}, got {head_sha.lower()}"
        )
    return head_sha


def _validate_upstream_ref(upstream_ref: str) -> str:
    ref = upstream_ref.strip()
    if not ref:
        return ""
    if ref.startswith("-") or "\x00" in ref or any(ch.isspace() for ch in ref):
        raise RecipeValidationError(
            f"Invalid upstream_ref {upstream_ref!r}: must not start with '-' or contain whitespace"
        )
    return ref


def validate_ssh_git_remote(url: str, *, label: str = "upstream_repo") -> None:
    """Reject option-injecting SSH userinfo or hostnames in ``ssh://`` or ``git@`` URLs."""
    if url.startswith("ssh://"):
        authority = url[len("ssh://") :].split("/", 1)[0]
        if "@" in authority:
            userinfo, host_port = authority.rsplit("@", 1)
            if not userinfo or userinfo.startswith("-"):
                raise RecipeValidationError(
                    f"Invalid {label} {redact_secrets(url)!r}: unsafe SSH userinfo"
                )
        else:
            host_port = authority
        hostname = (
            host_port.split("]", 1)[0] + "]"
            if host_port.startswith("[")
            else host_port.split(":", 1)[0]
        )
        if not hostname or hostname.startswith("-"):
            raise RecipeValidationError(
                f"Invalid {label} {redact_secrets(url)!r}: unsafe SSH hostname"
            )
    elif url.startswith("git@") and ":" in url:
        hostname = url.split(":", 1)[0][len("git@") :]
        if not hostname or hostname.startswith("-"):
            raise RecipeValidationError(
                f"Invalid {label} {redact_secrets(url)!r}: unsafe SSH hostname"
            )


def checkout_git_ref(
    repo_dir: Path,
    upstream_ref: str,
    source_label: str,
    *,
    env: dict[str, str],
    git_runner: Any = None,
) -> None:
    """Checkout exact Git ref (fetching explicitly if needed or for mutable refs)."""
    ref = _validate_upstream_ref(upstream_ref)
    if not ref:
        return
    runner = run_git if git_runner is None else git_runner

    # For mutable (non-SHA) refs, fetch from origin first so cached clones do not stay stale.
    if not is_sha40(ref):
        fetch_mut = runner(["fetch", "--depth=1", "origin", ref], cwd=repo_dir, env=env)
        if fetch_mut.returncode != 0:
            fetch_mut = runner(["fetch", "origin", ref], cwd=repo_dir, env=env)
        if fetch_mut.returncode == 0:
            checkout_mut = runner(
                ["checkout", "--detach", "--force", "FETCH_HEAD"],
                cwd=repo_dir,
                env=env,
            )
            if checkout_mut.returncode == 0:
                return

    checkout = runner(["checkout", "--detach", "--force", ref], cwd=repo_dir, env=env)
    if checkout.returncode == 0:
        return

    fetch = runner(["fetch", "--depth=1", "origin", ref], cwd=repo_dir, env=env)
    if fetch.returncode != 0:
        fetch = runner(["fetch", "origin", ref], cwd=repo_dir, env=env)
    if fetch.returncode == 0:
        checkout_fetched = runner(
            ["checkout", "--detach", "--force", "FETCH_HEAD"],
            cwd=repo_dir,
            env=env,
        )
        if checkout_fetched.returncode == 0:
            return
        detail = redact_secrets((checkout_fetched.stderr or checkout_fetched.stdout).strip())
    else:
        detail = redact_secrets(
            (checkout.stderr or fetch.stderr or checkout.stdout or fetch.stdout).strip()
        )

    raise RecipeValidationError(
        f"Failed to checkout upstream_ref {ref!r} from "
        f"{redact_secrets(source_label)}: {detail}"
    )


def fetch_upstream(recipe: Recipe, agpkg_home: Path | None = None) -> Path | None:
    """Clone or reuse a SHA-verified upstream repo in $AGPKG_HOME/store/<name>-<ref12>/.

    Returns None when recipe.agent.upstream_repo is empty.
    Never modifies ~/.gitconfig or other host directories.
    """
    upstream_repo = recipe.agent.upstream_repo.strip()
    if not upstream_repo:
        return None
    if upstream_repo.startswith("-") or "\x00" in upstream_repo or "::" in upstream_repo:
        raise RecipeValidationError(
            f"Invalid upstream_repo {redact_secrets(upstream_repo)!r}: unsafe git remote syntax"
        )
    validate_ssh_git_remote(upstream_repo, label="upstream_repo")

    upstream_ref = _validate_upstream_ref(recipe.agent.upstream_ref)
    ensure_agpkg_layout(agpkg_home)
    store_root = get_store_dir(agpkg_home)
    target_dir = store_dir_for(recipe, agpkg_home=agpkg_home)
    env = isolated_git_env(agpkg_home)

    # Reuse existing cached checkout for SHA-pinned refs without needing the upstream source.
    if target_dir.is_dir() and (target_dir / ".git").exists():
        if not upstream_ref:
            return target_dir
        if is_sha40(upstream_ref):
            verify_head_sha(target_dir, upstream_ref, env=env)
            return target_dir

    if upstream_repo.startswith(_REMOTE_PREFIXES):
        clone_source = upstream_repo
    else:
        local_path = Path(upstream_repo).expanduser().resolve()
        if not local_path.exists():
            raise AgpkgError(f"Local upstream repository does not exist: {local_path}")
        clone_source = str(local_path)

    # Refresh existing non-SHA cached checkout (branch/tag).
    if target_dir.is_dir() and (target_dir / ".git").exists():
        checkout_git_ref(target_dir, upstream_ref, clone_source, env=env)
        verify_head_sha(target_dir, upstream_ref, env=env)
        return target_dir

    staging_dir = store_root / f".{target_dir.name}.tmp-{uuid.uuid4().hex[:8]}"
    try:
        clone_args = ["-c", "protocol.ext.allow=never", "clone"]
        if upstream_ref:
            clone_args.append("--no-checkout")
        clone_args.extend(["--", clone_source, str(staging_dir)])

        clone_proc = run_git(clone_args, env=env)
        if clone_proc.returncode != 0:
            detail = redact_secrets((clone_proc.stderr or clone_proc.stdout).strip())
            raise AgpkgError(
                f"Failed to clone upstream repository {redact_secrets(clone_source)}: {detail}"
            )

        if upstream_ref:
            checkout_git_ref(staging_dir, upstream_ref, clone_source, env=env)

        verify_head_sha(staging_dir, upstream_ref, env=env)

        if target_dir.exists() or target_dir.is_symlink():
            from agpkg.workspace import _rmtree_force

            _rmtree_force(target_dir)
        staging_dir.rename(target_dir)
        return target_dir
    except BaseException:
        if staging_dir.exists() or staging_dir.is_symlink():
            from agpkg.workspace import _rmtree_force

            with contextlib.suppress(OSError):
                _rmtree_force(staging_dir)
        raise
