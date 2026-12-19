"""Isolated agent environment lifecycle manager under $AGPKG_HOME/envs/."""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import uuid
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from agpkg.errors import AgpkgError, MissingDependencyError, RecipeValidationError
from agpkg.paths import (
    ensure_agpkg_layout,
    get_agpkg_home,
    get_cache_dir,
    get_envs_dir,
    write_redacted_json,
    write_redacted_text,
)
from agpkg.redaction import redact_secrets
from agpkg.schema import EnvMetadata, Recipe, load_recipe, resolve_package_path
from agpkg.store import fetch_upstream
from agpkg.workspace import _rmtree_force

_SHIM_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
ENV_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,129}$")
_SHIM_MODE = (
    stat.S_IRWXU
    | stat.S_IRGRP
    | stat.S_IXGRP
    | stat.S_IROTH
    | stat.S_IXOTH
)


def check_system_bins(
    bins: Sequence[str],
    *,
    platform: str | None = None,  # noqa: ARG001
) -> None:
    """Strictly verify every required system binary exists on PATH.

    Raises MissingDependencyError listing all missing binaries; never silently degrades.
    """
    missing: list[str] = []
    seen: set[str] = set()
    for raw_name in bins:
        name = raw_name.strip()
        if not name or name in seen:
            continue
        seen.add(name)
        if shutil.which(name) is None:
            missing.append(name)
    if missing:
        raise MissingDependencyError(
            f"Missing required system binaries: {', '.join(missing)}"
        )


def _validate_env_name(name: str) -> str:
    cleaned = name.strip()
    if not ENV_NAME_RE.match(cleaned) or ".." in cleaned:
        raise AgpkgError(f"Invalid environment name: {name!r}")
    return cleaned


def _validate_shim_name(shim: str) -> str:
    cleaned = shim.strip()
    if not _SHIM_NAME_RE.match(cleaned) or cleaned in (".", ".."):
        raise RecipeValidationError(f"Invalid shim name: {shim!r}")
    return cleaned


def _escape_for_double_quotes(value: str) -> str:
    return (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("$", "\\$")
        .replace("`", "\\`")
    )


def _render_install_step(
    step: str,
    *,
    agpkg_home: Path,
    env_dir: Path,
    venv_dir: Path,
    shims_dir: Path,
    cache_dir: Path,
    store_dir: Path | None,
) -> str:
    """Substitute supported path placeholders safely with shell-context-aware quoting."""
    replacements = {
        "{agpkg_home}": str(agpkg_home),
        "{env_dir}": str(env_dir),
        "{venv_dir}": str(venv_dir),
        "{shims_dir}": str(shims_dir),
        "{cache_dir}": str(cache_dir),
        "{store_dir}": str(store_dir) if store_dir is not None else "",
    }
    if not any(ph in step for ph in replacements):
        return step

    out: list[str] = []
    in_single = False
    in_double = False
    escaped = False
    idx = 0
    length = len(step)

    while idx < length:
        matched = False
        if not escaped and step[idx] == "{":
            for placeholder, value in replacements.items():
                if step.startswith(placeholder, idx):
                    if in_single:
                        out.append(value.replace("'", "'\"'\"'"))
                    elif in_double:
                        out.append(_escape_for_double_quotes(value))
                    else:
                        out.append(shlex.quote(value) if value else "")
                    idx += len(placeholder)
                    matched = True
                    break
        if matched:
            continue

        ch = step[idx]
        out.append(ch)
        if escaped:
            escaped = False
        elif ch == "\\" and not in_single:
            escaped = True
        elif ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        idx += 1

    return "".join(out)


def _build_install_env(
    *,
    agpkg_home: Path,
    env_dir: Path,
    venv_dir: Path,
    shims_dir: Path,
    cache_dir: Path,
    store_dir: Path | None,
) -> dict[str, str]:
    """Build isolated subprocess environment for running recipe install_steps."""
    uv_cache_dir = cache_dir / "uv"
    npm_cache_dir = cache_dir / "npm"
    pip_cache_dir = cache_dir / "pip"
    uv_cache_dir.mkdir(parents=True, exist_ok=True)
    npm_cache_dir.mkdir(parents=True, exist_ok=True)
    pip_cache_dir.mkdir(parents=True, exist_ok=True)

    env = os.environ.copy()
    env["AGPKG_HOME"] = str(agpkg_home)
    env["AGPKG_ENV_DIR"] = str(env_dir)
    env["AGPKG_VENV_DIR"] = str(venv_dir)
    env["AGPKG_SHIMS_DIR"] = str(shims_dir)
    env["AGPKG_STORE_DIR"] = str(store_dir) if store_dir is not None else ""
    env["VIRTUAL_ENV"] = str(venv_dir)
    env["UV_CACHE_DIR"] = str(uv_cache_dir)
    env.setdefault("UV_HTTP_TIMEOUT", "180")
    env["XDG_CACHE_HOME"] = str(cache_dir)
    env["NPM_CONFIG_CACHE"] = str(npm_cache_dir)
    env["PIP_CACHE_DIR"] = str(pip_cache_dir)

    venv_bin = str(venv_dir / "bin")
    node_bin = str(env_dir / "node_modules" / ".bin")
    existing_path = env.get("PATH", "")
    path_parts = [venv_bin, node_bin]
    if existing_path:
        path_parts.append(existing_path)
    env["PATH"] = os.pathsep.join(path_parts)
    return env


def _run_install_steps(
    steps: Sequence[str],
    *,
    agpkg_home: Path,
    env_dir: Path,
    venv_dir: Path,
    shims_dir: Path,
    cache_dir: Path,
    store_dir: Path | None,
) -> None:
    shell_bin = shutil.which("bash") or "/bin/sh"
    shell_flags = ["-euo", "pipefail", "-c"] if Path(shell_bin).name == "bash" else ["-e", "-c"]
    step_env = _build_install_env(
        agpkg_home=agpkg_home,
        env_dir=env_dir,
        venv_dir=venv_dir,
        shims_dir=shims_dir,
        cache_dir=cache_dir,
        store_dir=store_dir,
    )

    for idx, raw_step in enumerate(steps, start=1):
        rendered = _render_install_step(
            raw_step,
            agpkg_home=agpkg_home,
            env_dir=env_dir,
            venv_dir=venv_dir,
            shims_dir=shims_dir,
            cache_dir=cache_dir,
            store_dir=store_dir,
        )
        try:
            proc = subprocess.run(
                [shell_bin, *shell_flags, rendered],
                cwd=env_dir,
                env=step_env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=600.0,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise AgpkgError(
                f"Install step {idx} timed out after 600s ({redact_secrets(rendered)})"
            ) from exc
        if proc.returncode != 0:
            stderr = redact_secrets(proc.stderr.strip())
            stdout = redact_secrets(proc.stdout.strip())
            detail = stderr or stdout or f"exit status {proc.returncode}"
            raise AgpkgError(
                f"Install step {idx} failed ({redact_secrets(rendered)}): {detail}"
            )


def _render_shim_script(
    shim: str,
    *,
    agpkg_home: Path,
    env_dir: Path,
    venv_dir: Path,
    shims_dir: Path,
    cache_dir: Path,
    store_dir: Path | None,
) -> str:
    """Render an executable shim wrapper without embedding any secret values on disk."""
    q_home = shlex.quote(str(agpkg_home))
    q_env = shlex.quote(str(env_dir))
    q_store = shlex.quote(str(store_dir) if store_dir is not None else "")
    q_venv = shlex.quote(str(venv_dir))
    q_shims = shlex.quote(str(shims_dir))
    q_cache = shlex.quote(str(cache_dir))
    q_uv_cache = shlex.quote(str(cache_dir / "uv"))
    q_shim = shlex.quote(shim)

    return "\n".join(
        [
            "#!/usr/bin/env bash",
            "set -euo pipefail",
            "",
            f"export AGPKG_HOME={q_home}",
            f"export AGPKG_ENV_DIR={q_env}",
            f"export AGPKG_STORE_DIR={q_store}",
            f"export VIRTUAL_ENV={q_venv}",
            f"export XDG_CACHE_HOME={q_cache}",
            f"export UV_CACHE_DIR={q_uv_cache}",
            "",
            f"_agpkg_shims_dir={q_shims}",
            '_agpkg_shims_norm="${_agpkg_shims_dir%/}"',
            (
                '_agpkg_shims_real="$(cd -P -- "${_agpkg_shims_dir}" 2>/dev/null '
                '&& pwd -P || printf \'%s\' "${_agpkg_shims_norm}")"'
            ),
            '_agpkg_path=""',
            'if [ -d "${VIRTUAL_ENV}/bin" ]; then',
            '  _agpkg_path="${VIRTUAL_ENV}/bin"',
            "fi",
            'if [ -d "${AGPKG_ENV_DIR}/node_modules/.bin" ]; then',
            '  if [ -n "${_agpkg_path}" ]; then',
            '    _agpkg_path="${_agpkg_path}:${AGPKG_ENV_DIR}/node_modules/.bin"',
            "  else",
            '    _agpkg_path="${AGPKG_ENV_DIR}/node_modules/.bin"',
            "  fi",
            "fi",
            'if [ -n "${_agpkg_path}" ]; then',
            '  export PATH="${_agpkg_path}:${PATH:-}"',
            "fi",
            "unset _agpkg_path",
            "",
            (
                f'if [ -f "${{VIRTUAL_ENV}}/bin/"{q_shim} ] '
                f'&& [ -x "${{VIRTUAL_ENV}}/bin/"{q_shim} ]; then'
            ),
            f'  exec "${{VIRTUAL_ENV}}/bin/"{q_shim} "$@"',
            (
                f'elif [ -f "${{AGPKG_ENV_DIR}}/node_modules/.bin/"{q_shim} ] '
                f'&& [ -x "${{AGPKG_ENV_DIR}}/node_modules/.bin/"{q_shim} ]; then'
            ),
            f'  exec "${{AGPKG_ENV_DIR}}/node_modules/.bin/"{q_shim} "$@"',
            "fi",
            "",
            '_clean_path=""',
            "IFS=':' read -r -a _path_parts <<< \"${PATH:-}\"",
            'if [ "${#_path_parts[@]}" -gt 0 ]; then',
            'for _p in "${_path_parts[@]}"; do',
            '  [ -z "${_p}" ] && continue',
            '  _p_norm="${_p%/}"',
            '  [ -z "${_p_norm}" ] && _p_norm="/"',
            '  if [ "${_p_norm}" = "${_agpkg_shims_norm}" ]; then',
            "    continue",
            "  fi",
            f'  if [ "${{_p_norm}}/"{q_shim} -ef "$0" ]; then',
            "    continue",
            "  fi",
            '  if [ -d "${_p}" ]; then',
            (
                '    _p_real="$(cd -P -- "${_p}" 2>/dev/null '
                '&& pwd -P || printf \'%s\' "${_p_norm}")"'
            ),
            '    if [ "${_p_real}" = "${_agpkg_shims_real}" ]; then',
            "      continue",
            "    fi",
            "  fi",
            '  _clean_path="${_clean_path:+${_clean_path}:}${_p}"',
            "done",
            "fi",
            'export PATH="${_clean_path}"',
            "unset _clean_path _path_parts _p _p_norm _p_real",
            "unset _agpkg_shims_dir _agpkg_shims_norm _agpkg_shims_real",
            "",
            f'exec {q_shim} "$@"',
            "",
        ]
    )


def _create_shims(
    shims: Sequence[str],
    *,
    agpkg_home: Path,
    env_dir: Path,
    venv_dir: Path,
    shims_dir: Path,
    cache_dir: Path,
    store_dir: Path | None,
) -> list[str]:
    created: list[str] = []
    seen: set[str] = set()
    for raw_shim in shims:
        shim = _validate_shim_name(raw_shim)
        if shim in seen:
            continue
        seen.add(shim)
        script = _render_shim_script(
            shim,
            agpkg_home=agpkg_home,
            env_dir=env_dir,
            venv_dir=venv_dir,
            shims_dir=shims_dir,
            cache_dir=cache_dir,
            store_dir=store_dir,
        )
        shim_path = shims_dir / shim
        write_redacted_text(shim_path, script)
        shim_path.chmod(_SHIM_MODE)
        created.append(shim)
    return created


def env_name_for_recipe(recipe: Recipe) -> str:
    """Return the isolated environment directory name for a recipe.

    Mainline recipes use ``recipe.agent.name``; derivative branches namespace as
    ``<name>--<branch>`` so derivatives (e.g. ``researchboost--asm-opt``) never
    collide with their parent's ``.venv`` or shims.
    """
    branch = recipe.lineage.branch if recipe.lineage is not None else "main"
    if branch and branch != "main":
        return _validate_env_name(f"{recipe.agent.name}--{branch}")
    return _validate_env_name(recipe.agent.name)


def resolve_installed_env_paths(
    env_name: str,
    *,
    agpkg_home: Path | None = None,
) -> tuple[Path | None, Path | None]:
    """Return ``(store_dir, shims_dir)`` if ``env_name`` is installed under ``$AGPKG_HOME/envs``."""
    try:
        clean_name = _validate_env_name(env_name)
    except AgpkgError:
        return None, None
    env_meta_file = get_envs_dir(agpkg_home) / clean_name / "env.json"
    if not env_meta_file.is_file() or env_meta_file.is_symlink():
        return None, None
    try:
        meta = inspect_env(clean_name, agpkg_home=agpkg_home)
        store_dir = Path(meta.store_dir) if meta.store_dir else None
        shims_dir = Path(meta.shims_dir) if meta.shims_dir else None
        return store_dir, shims_dir
    except AgpkgError:
        try:
            raw = json.loads(env_meta_file.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return None, None
        if not isinstance(raw, dict):
            return None, None
        store_raw = raw.get("store_dir")
        shims_raw = raw.get("shims_dir")
        store_dir = Path(store_raw) if isinstance(store_raw, str) and store_raw.strip() else None
        shims_dir = Path(shims_raw) if isinstance(shims_raw, str) and shims_raw.strip() else None
        return store_dir, shims_dir


def resolve_recipe_env_paths(
    recipe: Recipe,
    *,
    agpkg_home: Path | None = None,
) -> tuple[Path | None, Path | None]:
    """Resolve ``(store_dir, shims_dir)`` for a recipe (derivative-aware with parent fallback)."""
    target_env_name = env_name_for_recipe(recipe)
    store_dir, shims_dir = resolve_installed_env_paths(target_env_name, agpkg_home=agpkg_home)
    if store_dir is None and shims_dir is None and target_env_name != recipe.agent.name:
        store_dir, shims_dir = resolve_installed_env_paths(
            recipe.agent.name,
            agpkg_home=agpkg_home,
        )
    return store_dir, shims_dir


def resolve_env_dir_for_run_state(
    state: Any,
    agpkg_home: Path | None = None,
    *,
    recipe: Recipe | None = None,
) -> Path:
    """Resolve the installed env dir for a RunState (derivative-aware with parent fallback)."""
    envs_dir = get_envs_dir(agpkg_home)
    if recipe is not None:
        derived_dir = envs_dir / env_name_for_recipe(recipe)
        if derived_dir.is_dir():
            return derived_dir
        return envs_dir / state.agent_name
    recipe_path_str = getattr(state, "recipe_path", "") or ""
    if recipe_path_str:
        rpath = Path(recipe_path_str)
        if rpath.is_file():
            try:
                loaded_recipe, _ = load_recipe(rpath)
                derived_name = env_name_for_recipe(loaded_recipe)
                derived_dir = envs_dir / derived_name
                if derived_dir.is_dir():
                    return derived_dir
            except Exception:
                pass
    return envs_dir / state.agent_name


def _create_env_from_recipe(
    recipe: Recipe,
    recipe_path: Path,
    *,
    agpkg_home: Path | None = None,
    force: bool = False,
) -> EnvMetadata:
    """Create an isolated environment from an already-loaded ``(Recipe, Path)`` pair."""
    check_system_bins(recipe.runtime.system_bins)

    # Validate shim names up front before doing filesystem work.
    for raw_shim in recipe.runtime.shims:
        _validate_shim_name(raw_shim)

    root = ensure_agpkg_layout(agpkg_home)
    cache_dir = get_cache_dir(root)
    envs_dir = get_envs_dir(root)
    env_name = env_name_for_recipe(recipe)
    env_dir = envs_dir / env_name

    if (env_dir.exists() or env_dir.is_symlink()) and not force:
        raise AgpkgError(
            f"Environment {env_name!r} already exists at {env_dir}. "
            "Use force=True to rebuild."
        )

    store_dir = fetch_upstream(recipe, agpkg_home=root)

    # Preserve any existing working environment in a sibling backup until rebuild succeeds
    # (building directly at env_dir keeps venv script shebangs accurate while allowing rollback).
    backup_dir: Path | None = None
    if (env_dir.exists() or env_dir.is_symlink()) and force:
        if env_dir.is_symlink():
            env_dir.unlink()
        else:
            backup_dir = envs_dir / f".{env_name}.bak-{uuid.uuid4().hex[:8]}"
            env_dir.rename(backup_dir)

    shims_dir = env_dir / "shims"
    venv_dir = env_dir / ".venv"

    try:
        shims_dir.mkdir(parents=True, exist_ok=True)
        _run_install_steps(
            recipe.runtime.install_steps,
            agpkg_home=root,
            env_dir=env_dir,
            venv_dir=venv_dir,
            shims_dir=shims_dir,
            cache_dir=cache_dir,
            store_dir=store_dir,
        )
        created_shims = _create_shims(
            recipe.runtime.shims,
            agpkg_home=root,
            env_dir=env_dir,
            venv_dir=venv_dir,
            shims_dir=shims_dir,
            cache_dir=cache_dir,
            store_dir=store_dir,
        )
        metadata = EnvMetadata(
            name=env_name,
            version=recipe.agent.version,
            recipe_path=str(recipe_path),
            upstream_repo=recipe.agent.upstream_repo,
            upstream_ref=recipe.agent.upstream_ref,
            store_dir=str(store_dir) if store_dir is not None else None,
            env_dir=str(env_dir),
            venv_dir=str(venv_dir) if venv_dir.is_dir() else None,
            shims_dir=str(shims_dir),
            shims=created_shims,
            mcp_servers=[spec.name for spec in recipe.mcp],
        )
        write_redacted_json(env_dir / "env.json", metadata.model_dump(mode="json"))
        if backup_dir is not None and backup_dir.exists():
            _rmtree_force(backup_dir)
        return metadata
    except BaseException:
        if env_dir.exists() or env_dir.is_symlink():
            _rmtree_force(env_dir)
        if backup_dir is not None and backup_dir.exists():
            backup_dir.rename(env_dir)
        raise


def create_env(
    recipe_ref: str | Path,
    *,
    agpkg_home: Path | None = None,
    force: bool = False,
    recipes_dir: Path | None = None,
) -> EnvMetadata:
    """Create an isolated environment from a recipe under $AGPKG_HOME/envs/<name>/."""
    recipe, recipe_path = load_recipe(
        recipe_ref,
        recipes_dir=recipes_dir,
        agpkg_home=agpkg_home,
    )
    return _create_env_from_recipe(
        recipe,
        recipe_path,
        agpkg_home=agpkg_home,
        force=force,
    )


def _load_env_metadata(meta_path: Path) -> EnvMetadata:
    try:
        raw = json.loads(meta_path.read_text(encoding="utf-8"))
        return EnvMetadata.model_validate(raw)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValidationError) as exc:
        raise AgpkgError(f"Failed to read environment metadata {meta_path}: {exc}") from exc


def list_envs(agpkg_home: Path | None = None) -> list[EnvMetadata]:
    """List all installed environments under $AGPKG_HOME/envs/ sorted by name."""
    envs_dir = get_envs_dir(agpkg_home)
    if not envs_dir.is_dir():
        return []

    envs: list[EnvMetadata] = []
    for entry in sorted(envs_dir.iterdir(), key=lambda p: p.name):
        if entry.is_symlink() or not entry.is_dir():
            continue
        meta_path = entry / "env.json"
        if not meta_path.is_symlink() and meta_path.is_file():
            envs.append(_load_env_metadata(meta_path))
    return sorted(envs, key=lambda item: item.name)


def inspect_env(name: str, agpkg_home: Path | None = None) -> EnvMetadata:
    """Return EnvMetadata for a named environment, raising AgpkgError if missing."""
    env_name = _validate_env_name(name)
    meta_path = get_envs_dir(agpkg_home) / env_name / "env.json"
    if not meta_path.is_file():
        raise AgpkgError(f"Environment not found: {env_name!r}")
    return _load_env_metadata(meta_path)


def remove_env(name: str, agpkg_home: Path | None = None) -> dict[str, object]:
    """Remove an installed environment directory under $AGPKG_HOME/envs/<name>/."""
    env_name = _validate_env_name(name)
    env_dir = get_envs_dir(agpkg_home) / env_name
    if not env_dir.exists() and not env_dir.is_symlink():
        raise AgpkgError(f"Environment not found: {env_name!r}")
    _rmtree_force(env_dir)
    return {
        "removed": True,
        "name": env_name,
        "env_dir": str(env_dir),
    }


def _is_remote_package_ref(ref: str) -> bool:
    cleaned = ref.strip()
    return cleaned.startswith(
        ("github:", "https://", "http://", "ssh://", "git://", "git@")
    )


def install_package(
    package_ref: str | Path,
    *,
    ref: str | None = None,
    force: bool = False,
    dry_run: bool = False,
    agpkg_home: Path | None = None,
    recipes_dir: Path | None = None,
) -> dict[str, Any]:
    """Conda-style one-command installer: resolve config + pinned upstream + isolated env.

    Accepts a curated recipe name (``nanolize``, ``researchboost``), env-scoped tool pack
    (``serena``), 4-level coordinate, local package directory / ``agpkg.toml``,
    or remote GitHub/Git source (``github:owner/repo[//subpath]``).
    """
    raw = str(package_ref).strip()
    if not raw:
        raise AgpkgError("Package reference must not be empty.")

    recipe_installed_from_remote = False
    if _is_remote_package_ref(raw):
        if dry_run:
            return {
                "ok": True,
                "dry_run": True,
                "remote_source": raw,
                "ref": ref,
                "action": "fetch_recipe_and_create_env",
                "agpkg_home": str(get_agpkg_home(agpkg_home)),
            }
        from agpkg.recipe_store import install_recipe, list_installed_recipes

        try:
            rec_res = install_recipe(
                raw,
                ref=ref,
                force=force,
                agpkg_home=agpkg_home,
            )
            toml_path = Path(str(rec_res.recipe_path)).resolve()
            recipe_installed_from_remote = True
        except RecipeValidationError as exc:
            if force or "already installed" not in str(exc).lower():
                raise
            existing = next(
                (
                    r
                    for r in list_installed_recipes(agpkg_home=agpkg_home)
                    if r.source == raw or Path(r.recipe_path).parent.name in raw
                ),
                None,
            )
            if existing is None:
                raise
            toml_path = Path(existing.recipe_path).resolve()
    else:
        toml_path = resolve_package_path(
            package_ref,
            recipes_dir=recipes_dir,
            agpkg_home=agpkg_home,
        )

    recipe, resolved_toml = load_recipe(
        toml_path,
        recipes_dir=recipes_dir,
        agpkg_home=agpkg_home,
    )
    env_name = env_name_for_recipe(recipe)
    env_dir = get_envs_dir(agpkg_home) / env_name
    already_installed = (env_dir / "env.json").is_file()
    upstream_lock_path = resolved_toml.parent / "upstream.lock"
    install_script_path = resolved_toml.parent / "install.sh"

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "name": env_name,
            "coord": recipe.canonical_coord(),
            "version": recipe.agent.version,
            "recipe_path": str(resolved_toml),
            "upstream_repo": recipe.agent.upstream_repo,
            "upstream_ref": recipe.agent.upstream_ref,
            "upstream_lock": str(upstream_lock_path) if upstream_lock_path.is_file() else None,
            "install_script": str(install_script_path) if install_script_path.is_file() else None,
            "env_dir": str(env_dir),
            "already_installed": already_installed,
            "shims": list(recipe.runtime.shims),
            "mcp_servers": [spec.name for spec in recipe.mcp],
            "install_steps": list(recipe.runtime.install_steps),
            "sandbox": recipe.isolation.sandbox,
        }

    if already_installed and not force:
        meta = inspect_env(env_name, agpkg_home=agpkg_home)
        return {
            "ok": True,
            "dry_run": False,
            "already_installed": True,
            "remote_recipe_installed": recipe_installed_from_remote,
            "coord": recipe.canonical_coord(),
            **meta.model_dump(mode="json"),
        }

    meta = _create_env_from_recipe(
        recipe,
        resolved_toml,
        agpkg_home=agpkg_home,
        force=force,
    )
    return {
        "ok": True,
        "dry_run": False,
        "already_installed": False,
        "remote_recipe_installed": recipe_installed_from_remote,
        "coord": recipe.canonical_coord(),
        **meta.model_dump(mode="json"),
    }
