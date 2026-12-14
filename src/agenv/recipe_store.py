"""Decoupled remote/local third-party recipe channel store under $AGENV_HOME/recipes/installed."""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import stat
import tempfile
import uuid
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from agenv.errors import AgenvError, RecipeValidationError
from agenv.paths import (
    atomic_write_text,
    get_cache_dir,
    has_symlink_ancestor,
    installed_recipes_dir,
)
from agenv.redaction import redact_secrets
from agenv.schema import Recipe, load_recipe
from agenv.store import is_sha40, isolated_git_env, run_git, verify_head_sha
from agenv.workspace import _rmtree_force

RECIPE_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_GITHUB_SEGMENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://")
_GIT_URL_SCHEMES = ("https://", "http://", "file://", "ssh://", "git://")
_SOURCE_METADATA_FILE = "source.json"

SourceKind = Literal["local", "git"]


class ParsedRecipeSource(BaseModel):
    """Structured representation of a local path, GitHub shorthand, or Git URL recipe source."""

    model_config = ConfigDict(frozen=True)

    kind: SourceKind
    raw_source: str
    url: str = ""
    local_path: Path | None = None
    subpath: str = ""
    suggested_name: str = ""


class InstalledRecipeRecord(BaseModel):
    """Persisted metadata for a recipe under ``$AGENV_HOME/recipes/installed/<name>/``."""

    name: str
    coord: str
    source: str
    subpath: str = ""
    source_commit: str = ""
    installed_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())
    recipe_path: str


def validate_installed_recipe_name(name: str) -> str:
    """Validate target recipe directory name against traversal and unsafe characters."""
    if not isinstance(name, str):
        raise RecipeValidationError(f"Invalid recipe name {name!r}: must be a string")
    cleaned = name.strip()
    if (
        not cleaned
        or cleaned in (".", "..")
        or ".." in cleaned
        or "/" in cleaned
        or "\\" in cleaned
        or "\x00" in cleaned
        or not RECIPE_NAME_RE.match(cleaned)
    ):
        raise RecipeValidationError(
            f"Invalid installed recipe name {name!r}: must match {RECIPE_NAME_RE.pattern} "
            "without path separators or '..'"
        )
    return cleaned


def _validate_subpath(subpath_raw: str) -> str:
    """Validate and normalize a ``//sub/path`` relative subpath inside a Git repository."""
    if "\x00" in subpath_raw or "\\" in subpath_raw:
        raise RecipeValidationError(
            f"Invalid recipe subpath {subpath_raw!r}: must not contain NUL or backslashes"
        )
    cleaned = subpath_raw.strip()
    if not cleaned:
        raise RecipeValidationError("Empty recipe subpath after '//' delimiter")
    if cleaned.startswith("/"):
        raise RecipeValidationError(
            f"Absolute recipe subpath is not allowed: {subpath_raw!r}"
        )
    trimmed = cleaned.rstrip("/")
    if not trimmed:
        raise RecipeValidationError(f"Invalid recipe subpath: {subpath_raw!r}")

    parts = trimmed.split("/")
    for idx, part in enumerate(parts):
        if part in ("", ".", ".."):
            raise RecipeValidationError(
                f"Invalid path traversal or empty segment in recipe subpath: {subpath_raw!r}"
            )
        if idx == 0 and ":" in part:
            raise RecipeValidationError(
                f"Invalid drive/scheme prefix in recipe subpath: {subpath_raw!r}"
            )

    posix_path = PurePosixPath(*parts)
    if posix_path.is_absolute() or ".." in posix_path.parts:
        raise RecipeValidationError(
            f"Path traversal rejected in recipe subpath: {subpath_raw!r}"
        )
    return posix_path.as_posix()


def _suggest_name_from_repo_path(repo_part: str, subpath: str) -> str:
    if subpath:
        return PurePosixPath(subpath).name
    tail = repo_part.rstrip("/").rsplit("/", 1)[-1]
    if ":" in tail:
        tail = tail.rsplit(":", 1)[-1]
    if tail.endswith(".git"):
        tail = tail[:-4]
    return tail


def _validate_git_ref(ref: str | None) -> str:
    if ref is None:
        return ""
    cleaned = ref.strip()
    if not cleaned:
        return ""
    if cleaned.startswith("-") or "\x00" in cleaned or any(ch.isspace() for ch in cleaned):
        raise RecipeValidationError(
            f"Invalid git ref {ref!r}: must not start with '-' or contain whitespace"
        )
    return cleaned


def parse_recipe_source(source: str) -> ParsedRecipeSource:
    """Parse a local path, ``github:owner/repo[//sub]``, or Git URL with optional ``//sub``.

    Supported forms:
      - Local directory or ``agenv.toml`` file path
      - GitHub shorthand: ``github:owner/repo`` or ``github:owner/repo//sub/path``
      - Git URLs: ``https://...``, ``http://...``, ``file://...``, ``ssh://...``,
        ``git://...``, ``git@host:owner/repo`` with optional ``//sub/path`` suffix.
    """
    if not isinstance(source, str):
        raise RecipeValidationError(f"Invalid recipe source {source!r}: must be a string")
    raw = source.strip()
    if not raw:
        raise RecipeValidationError("Recipe source must not be empty")
    if "\x00" in raw:
        raise RecipeValidationError("Recipe source must not contain NUL bytes")
    if raw.startswith("-"):
        raise RecipeValidationError(
            f"Invalid recipe source {redact_secrets(raw)!r}: must not start with '-'"
        )

    # 1. GitHub shorthand: github:owner/repo[//sub/path]
    if raw.startswith("github:"):
        body = raw[len("github:") :]
        subpath = ""
        if "//" in body:
            slug, subpath_raw = body.split("//", 1)
            subpath = _validate_subpath(subpath_raw)
        else:
            slug = body
        slug = slug.strip().rstrip("/")
        if any(ch.isspace() for ch in slug):
            raise RecipeValidationError(
                f"Invalid GitHub recipe source {raw!r}: whitespace not allowed"
            )
        segments = slug.split("/")
        if len(segments) != 2:
            raise RecipeValidationError(
                f"Invalid GitHub recipe source {raw!r}: expected 'github:owner/repo' "
                "or 'github:owner/repo//sub/path'"
            )
        owner, repo = segments
        repo_clean = repo[:-4] if repo.endswith(".git") else repo
        for label, seg in (("owner", owner), ("repo", repo_clean)):
            if seg in ("", ".", "..") or not _GITHUB_SEGMENT_RE.match(seg):
                raise RecipeValidationError(
                    f"Invalid GitHub {label} segment {seg!r} in {raw!r}"
                )
        url = f"https://github.com/{owner}/{repo_clean}.git"
        return ParsedRecipeSource(
            kind="git",
            raw_source=raw,
            url=url,
            local_path=None,
            subpath=subpath,
            suggested_name=PurePosixPath(subpath).name if subpath else repo_clean,
        )

    # 2. Full Git URL schemes: https://, http://, file://, ssh://, git://
    for prefix in _GIT_URL_SCHEMES:
        if raw.startswith(prefix):
            rest = raw[len(prefix) :]
            if not rest:
                raise RecipeValidationError(
                    f"Invalid Git recipe source {redact_secrets(raw)!r}: missing repository path"
                )
            subpath = ""
            if "//" in rest:
                repo_part, subpath_raw = rest.split("//", 1)
                subpath = _validate_subpath(subpath_raw)
            else:
                repo_part = rest

            if not repo_part or repo_part == "/":
                raise RecipeValidationError(
                    f"Invalid Git recipe source {redact_secrets(raw)!r}: empty repository URL"
                )
            if prefix != "file://" and any(ch.isspace() for ch in repo_part):
                raise RecipeValidationError(
                    f"Invalid Git recipe source {redact_secrets(raw)!r}: whitespace not allowed"
                )
            if prefix == "ssh://":
                authority = repo_part.split("/", 1)[0]
                if "@" in authority:
                    userinfo, host_port = authority.rsplit("@", 1)
                    if not userinfo or userinfo.startswith("-"):
                        raise RecipeValidationError(
                            f"Invalid SSH Git recipe source {redact_secrets(raw)!r}: "
                            "userinfo must not be empty or start with '-'"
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
                        f"Invalid SSH Git recipe source {redact_secrets(raw)!r}: "
                        "hostname must not be empty or start with '-'"
                    )
            url = f"{prefix}{repo_part}"
            return ParsedRecipeSource(
                kind="git",
                raw_source=raw,
                url=url,
                local_path=None,
                subpath=subpath,
                suggested_name=_suggest_name_from_repo_path(repo_part, subpath),
            )

    # 3. SCP-like SSH Git syntax: git@host:owner/repo.git[//sub/path]
    if raw.startswith("git@"):
        subpath = ""
        if "//" in raw:
            repo_url, subpath_raw = raw.split("//", 1)
            subpath = _validate_subpath(subpath_raw)
        else:
            repo_url = raw
        if ":" not in repo_url or any(ch.isspace() for ch in repo_url):
            raise RecipeValidationError(
                f"Invalid SSH Git recipe source {redact_secrets(raw)!r}: "
                "expected 'git@host:owner/repo[.git][//sub/path]'"
            )
        host_part, path_part = repo_url.split(":", 1)
        hostname = host_part[len("git@") :]
        if not hostname or hostname.startswith("-") or not path_part.strip("/"):
            raise RecipeValidationError(
                f"Invalid SSH Git recipe source {redact_secrets(raw)!r}: "
                "expected 'git@host:owner/repo[.git][//sub/path]' without leading '-' on host"
            )
        return ParsedRecipeSource(
            kind="git",
            raw_source=raw,
            url=repo_url,
            local_path=None,
            subpath=subpath,
            suggested_name=_suggest_name_from_repo_path(path_part, subpath),
        )

    # 4. Reject unknown URL schemes fail-closed
    if _SCHEME_RE.match(raw):
        raise RecipeValidationError(
            f"Unsupported recipe source scheme in {redact_secrets(raw)!r}"
        )

    # 5. Local directory or agenv.toml file path
    local_path = Path(raw).expanduser().resolve()
    suggested = (
        local_path.parent.name
        if local_path.name == "agenv.toml" or local_path.is_file()
        else local_path.name
    )
    return ParsedRecipeSource(
        kind="local",
        raw_source=raw,
        url="",
        local_path=local_path,
        subpath="",
        suggested_name=suggested,
    )


def _checkout_git_ref(
    repo_dir: Path,
    ref: str,
    source_label: str,
    *,
    env: dict[str, str],
) -> None:
    """Checkout a specific Git ref (commit SHA, tag, or branch) inside a temporary clone."""
    if not ref:
        return
    if not is_sha40(ref):
        fetch_mut = run_git(["fetch", "--depth=1", "origin", ref], cwd=repo_dir, env=env)
        if fetch_mut.returncode != 0:
            fetch_mut = run_git(["fetch", "origin", ref], cwd=repo_dir, env=env)
        if fetch_mut.returncode == 0:
            checkout_mut = run_git(
                ["checkout", "--detach", "--force", "FETCH_HEAD"],
                cwd=repo_dir,
                env=env,
            )
            if checkout_mut.returncode == 0:
                return

    checkout = run_git(["checkout", "--detach", "--force", ref], cwd=repo_dir, env=env)
    if checkout.returncode == 0:
        return

    fetch = run_git(["fetch", "--depth=1", "origin", ref], cwd=repo_dir, env=env)
    if fetch.returncode != 0:
        fetch = run_git(["fetch", "origin", ref], cwd=repo_dir, env=env)
    if fetch.returncode == 0:
        checkout_fetched = run_git(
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
        f"Failed to checkout ref {ref!r} from {redact_secrets(source_label)}: {detail}"
    )


def _validate_asset_uri(uri: str, *, recipe_root: Path, field_name: str) -> None:
    """Validate local://, upstream://, or inline:// URIs with strict escape/symlink guards."""
    cleaned = uri.strip()
    if not cleaned:
        return
    if cleaned.startswith("inline://"):
        return
    if cleaned.startswith("upstream://"):
        rel = cleaned[len("upstream://") :].strip()
        if not rel or "\x00" in rel or "\\" in rel:
            raise RecipeValidationError(f"Invalid upstream path in {field_name}: {uri!r}")
        rel_posix = PurePosixPath(rel)
        if rel_posix.is_absolute() or ".." in rel_posix.parts:
            raise RecipeValidationError(
                f"Upstream path traversal rejected in {field_name}: {uri!r}"
            )
        return
    if cleaned.startswith("local://"):
        rel = cleaned[len("local://") :].strip()
        if not rel or "\x00" in rel or "\\" in rel:
            raise RecipeValidationError(f"Invalid local path in {field_name}: {uri!r}")
        rel_posix = PurePosixPath(rel)
        if rel_posix.is_absolute() or ".." in rel_posix.parts:
            raise RecipeValidationError(
                f"Local path escapes recipe root in {field_name}: {uri!r}"
            )
        raw_target = recipe_root / rel
        if has_symlink_ancestor(recipe_root, raw_target):
            resolved = raw_target.resolve(strict=False)
            if not resolved.is_relative_to(recipe_root):
                raise RecipeValidationError(
                    f"Local symlink escapes recipe root in {field_name}: {uri!r} -> {resolved}"
                )
        resolved_target = raw_target.resolve(strict=False)
        if not resolved_target.is_relative_to(recipe_root):
            raise RecipeValidationError(
                f"Local path escapes recipe root in {field_name}: {uri!r} -> {resolved_target}"
            )
        if not resolved_target.is_file():
            raise RecipeValidationError(
                f"Local asset file not found in {field_name}: {uri!r} (expected {resolved_target})"
            )
        return
    raise RecipeValidationError(
        f"Unsupported URI scheme in {field_name}: {uri!r}; "
        "expected 'local://', 'upstream://', or 'inline://'"
    )


def _validate_recipe_assets(recipe: Recipe, recipe_root: Path) -> None:
    """Validate all local:// and upstream:// references declared in a candidate recipe."""
    if recipe.workflow.guide.strip():
        _validate_asset_uri(
            recipe.workflow.guide,
            recipe_root=recipe_root,
            field_name="workflow.guide",
        )
    for role in recipe.roles:
        _validate_asset_uri(
            role.prompt_source,
            recipe_root=recipe_root,
            field_name=f"roles[{role.id}].prompt_source",
        )
        for idx, skill_uri in enumerate(role.skill_sources):
            _validate_asset_uri(
                skill_uri,
                recipe_root=recipe_root,
                field_name=f"roles[{role.id}].skill_sources[{idx}]",
            )


def _copy_recipe_tree_safe(src_root: Path, dst_root: Path) -> None:
    """Copy a recipe directory into dst_root, skipping .git and rejecting symlink escapes."""
    resolved_src = src_root.resolve()
    dst_root.mkdir(parents=True, exist_ok=True)

    for root, dirs, files in os.walk(resolved_src, topdown=True, followlinks=False):
        cur_root = Path(root)
        rel_dir = cur_root.relative_to(resolved_src)
        dst_dir = dst_root / rel_dir
        dst_dir.mkdir(parents=True, exist_ok=True)

        kept_dirs: list[str] = []
        for dirname in sorted(dirs):
            if dirname == ".git":
                continue
            entry = cur_root / dirname
            if entry.is_symlink():
                resolved_target = entry.resolve(strict=False)
                if not resolved_target.is_relative_to(resolved_src):
                    raise RecipeValidationError(
                        f"Symlink escapes recipe root: {entry.relative_to(resolved_src)} "
                        f"-> {resolved_target}"
                    )
                raise RecipeValidationError(
                    f"Directory symlink not permitted in recipe: {entry.relative_to(resolved_src)}"
                )
            kept_dirs.append(dirname)
        dirs[:] = kept_dirs

        for filename in sorted(files):
            if filename == ".git" or (
                rel_dir == Path(".") and filename == _SOURCE_METADATA_FILE
            ):
                continue
            src_file = cur_root / filename
            dst_file = dst_dir / filename
            if src_file.is_symlink():
                resolved_target = src_file.resolve(strict=False)
                if not resolved_target.is_relative_to(resolved_src) or not resolved_target.exists():
                    raise RecipeValidationError(
                        f"Symlink escapes recipe root: {src_file.relative_to(resolved_src)} "
                        f"-> {resolved_target}"
                    )
                if not resolved_target.is_file():
                    rel_symlink = src_file.relative_to(resolved_src)
                    raise RecipeValidationError(
                        f"Symlink target is not a regular file: {rel_symlink}"
                    )
                shutil.copy2(resolved_target, dst_file)
                continue

            mode = src_file.lstat().st_mode
            if not stat.S_ISREG(mode):
                raise RecipeValidationError(
                    f"Unsupported non-regular file in recipe: {src_file.relative_to(resolved_src)}"
                )
            shutil.copy2(src_file, dst_file)


def install_recipe(
    source: str,
    *,
    ref: str | None = None,
    name: str | None = None,
    force: bool = False,
    agenv_home: Path | None = None,
) -> InstalledRecipeRecord:
    """Install and validate a recipe from a local path, GitHub shorthand, or Git URL.

    The recipe is strictly validated (Schema v1.0/v1.1, 40-char SHA for remote upstreams,
    safe local asset paths with no symlink/parent-dir escapes), staged into a temporary
    directory under ``$AGENV_HOME/recipes/installed/``, annotated with ``source.json``,
    and atomically swapped into place.
    """
    parsed = parse_recipe_source(source)
    clean_ref = _validate_git_ref(ref)
    explicit_name = validate_installed_recipe_name(name) if name is not None else None

    if parsed.kind == "local" and clean_ref:
        raise RecipeValidationError(
            "`ref` is only supported for Git sources (use `file:///...` for local Git repos)"
        )

    installed_root = installed_recipes_dir(agenv_home).resolve()
    if explicit_name is not None and not force:
        early_target = installed_root / explicit_name
        if early_target.exists() or early_target.is_symlink():
            raise RecipeValidationError(
                f"Recipe {explicit_name!r} is already installed at {early_target}; "
                "pass force=True (--force) to overwrite"
            )

    clone_dir: Path | None = None
    staging_dir: Path | None = None
    source_commit = ""

    try:
        if parsed.kind == "git":
            cache_dir = get_cache_dir(agenv_home).resolve()
            cache_dir.mkdir(parents=True, exist_ok=True)
            clone_dir = Path(tempfile.mkdtemp(prefix="agenv-recipe-clone-", dir=cache_dir))
            env = isolated_git_env(agenv_home)

            clone_args = ["-c", "protocol.ext.allow=never", "clone"]
            if clean_ref:
                clone_args.append("--no-checkout")
            clone_args.extend(["--", parsed.url, str(clone_dir)])

            clone_proc = run_git(clone_args, env=env)
            if clone_proc.returncode != 0:
                detail = redact_secrets((clone_proc.stderr or clone_proc.stdout).strip())
                raise AgenvError(
                    f"Failed to clone recipe repository {redact_secrets(parsed.url)}: {detail}"
                )

            if clean_ref:
                _checkout_git_ref(clone_dir, clean_ref, parsed.url, env=env)
            source_commit = verify_head_sha(clone_dir, clean_ref, env=env)

            clone_root = clone_dir.resolve()
            if parsed.subpath:
                raw_sub = clone_root / parsed.subpath
                if has_symlink_ancestor(clone_root, raw_sub):
                    raise RecipeValidationError(
                        f"Recipe subpath traverses a symlink: {parsed.subpath!r}"
                    )
                candidate_dir = raw_sub.resolve()
                if not candidate_dir.is_relative_to(clone_root):
                    raise RecipeValidationError(
                        f"Recipe subpath escapes cloned repository: {parsed.subpath!r}"
                    )
                if not candidate_dir.is_dir():
                    raise RecipeValidationError(
                        f"Recipe subpath {parsed.subpath!r} not found in "
                        f"{redact_secrets(parsed.url)}"
                    )
            else:
                candidate_dir = clone_root
            candidate_toml = candidate_dir / "agenv.toml"
        else:
            assert parsed.local_path is not None
            raw_local = Path(parsed.raw_source).expanduser()
            if raw_local.is_symlink() and raw_local.name == "agenv.toml":
                raw_parent = raw_local.parent.resolve()
                resolved_link = raw_local.resolve(strict=False)
                if not resolved_link.is_relative_to(raw_parent):
                    raise RecipeValidationError(
                        f"Symlink escapes recipe root: agenv.toml -> {resolved_link}"
                    )
            local_path = parsed.local_path
            if not local_path.exists():
                raise RecipeValidationError(f"Local recipe source not found: {local_path}")
            if local_path.is_file():
                if local_path.name != "agenv.toml":
                    raise RecipeValidationError(
                        f"Local recipe file must be named 'agenv.toml' (got {local_path.name!r})"
                    )
                candidate_dir = local_path.parent.resolve()
                candidate_toml = local_path
            elif local_path.is_dir():
                candidate_dir = local_path.resolve()
                candidate_toml = candidate_dir / "agenv.toml"
            else:
                raise RecipeValidationError(
                    f"Unsupported local recipe source path: {local_path}"
                )

        if candidate_toml.is_symlink():
            resolved_toml_target = candidate_toml.resolve(strict=False)
            if not resolved_toml_target.is_relative_to(candidate_dir):
                raise RecipeValidationError(
                    f"Symlink escapes recipe root: agenv.toml -> {resolved_toml_target}"
                )
        if not candidate_toml.is_file():
            raise RecipeValidationError(f"Recipe agenv.toml not found at {candidate_toml}")

        recipe, _ = load_recipe(candidate_toml)
        _validate_recipe_assets(recipe, candidate_dir)

        target_name = explicit_name or validate_installed_recipe_name(recipe.agent.name)
        target_dir = installed_root / target_name
        if target_dir.parent != installed_root:
            raise RecipeValidationError(
                f"Invalid installed recipe name {target_name!r}: "
                "escapes installed recipes directory"
            )
        if (target_dir.exists() or target_dir.is_symlink()) and not force:
            raise RecipeValidationError(
                f"Recipe {target_name!r} is already installed at {target_dir}; "
                "pass force=True (--force) to overwrite"
            )

        installed_root.mkdir(parents=True, exist_ok=True)
        staging_dir = (
            installed_root / f".{target_name}.tmp-{os.getpid()}-{uuid.uuid4().hex[:8]}"
        )
        _copy_recipe_tree_safe(candidate_dir, staging_dir)

        record = InstalledRecipeRecord(
            name=target_name,
            coord=recipe.canonical_coord(),
            source=redact_secrets(parsed.raw_source),
            subpath=parsed.subpath,
            source_commit=source_commit,
            installed_at=datetime.now(UTC).isoformat(),
            recipe_path=str(installed_root / target_name / "agenv.toml"),
        )
        atomic_write_text(
            staging_dir / _SOURCE_METADATA_FILE,
            json.dumps(record.model_dump(), indent=2, ensure_ascii=False) + "\n",
        )

        # Round-trip validation on staged copy guarantees install integrity before atomic swap.
        load_recipe(staging_dir / "agenv.toml")

        if target_dir.exists() or target_dir.is_symlink():
            backup_dir = (
                installed_root / f".{target_name}.old-{os.getpid()}-{uuid.uuid4().hex[:8]}"
            )
            target_dir.rename(backup_dir)
            try:
                staging_dir.rename(target_dir)
                staging_dir = None
            except BaseException:
                with contextlib.suppress(OSError):
                    if (backup_dir.exists() or backup_dir.is_symlink()) and not (
                        target_dir.exists() or target_dir.is_symlink()
                    ):
                        backup_dir.rename(target_dir)
                raise
            with contextlib.suppress(OSError):
                _rmtree_force(backup_dir)
        else:
            staging_dir.rename(target_dir)
            staging_dir = None

        return record
    finally:
        if staging_dir is not None and (staging_dir.exists() or staging_dir.is_symlink()):
            with contextlib.suppress(OSError):
                _rmtree_force(staging_dir)
        if clone_dir is not None and (clone_dir.exists() or clone_dir.is_symlink()):
            with contextlib.suppress(OSError):
                _rmtree_force(clone_dir)


def list_installed_recipes(*, agenv_home: Path | None = None) -> list[InstalledRecipeRecord]:
    """Return all recipes installed under ``$AGENV_HOME/recipes/installed/``."""
    installed_root = installed_recipes_dir(agenv_home).resolve()
    if not installed_root.is_dir():
        return []

    records: list[InstalledRecipeRecord] = []
    for entry in sorted(installed_root.iterdir(), key=lambda p: p.name):
        if entry.name.startswith(".") or entry.is_symlink() or not entry.is_dir():
            continue
        toml_path = entry / "agenv.toml"
        if not toml_path.is_file():
            continue

        meta_path = entry / _SOURCE_METADATA_FILE
        record: InstalledRecipeRecord | None = None
        if meta_path.is_file() and not meta_path.is_symlink():
            try:
                raw_meta = json.loads(meta_path.read_text(encoding="utf-8"))
                if isinstance(raw_meta, dict):
                    raw_meta.setdefault("name", entry.name)
                    raw_meta["recipe_path"] = str(toml_path.resolve())
                    record = InstalledRecipeRecord.model_validate(raw_meta)
            except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValidationError):
                record = None

        if record is None:
            recipe, resolved_toml = load_recipe(toml_path)
            record = InstalledRecipeRecord(
                name=entry.name,
                coord=recipe.canonical_coord(),
                source="local",
                subpath="",
                source_commit="",
                installed_at="",
                recipe_path=str(resolved_toml),
            )
        records.append(record)

    records.sort(key=lambda r: r.name)
    return records


def remove_installed_recipe(
    name: str,
    *,
    agenv_home: Path | None = None,
) -> dict[str, Any]:
    """Safely remove an installed recipe by installed name OR canonical 4-level coord."""
    raw_ref = name.strip()
    resolved_name = raw_ref
    if "::" in raw_ref:
        matches = [
            rec for rec in list_installed_recipes(agenv_home=agenv_home) if rec.coord == raw_ref
        ]
        if len(matches) == 1:
            resolved_name = matches[0].name
        elif len(matches) > 1:
            names = ", ".join(m.name for m in matches)
            raise RecipeValidationError(
                f"Ambiguous installed recipe coord {raw_ref!r}; remove by installed name ({names})"
            )
        else:
            raise RecipeValidationError(
                f"Installed recipe {raw_ref!r} not found under "
                f"{installed_recipes_dir(agenv_home).resolve()}"
            )
    cleaned = validate_installed_recipe_name(resolved_name)
    installed_root = installed_recipes_dir(agenv_home).resolve()
    target_dir = installed_root / cleaned
    if target_dir.parent != installed_root:
        raise RecipeValidationError(
            f"Invalid installed recipe name {name!r}: escapes installed recipes directory"
        )
    if not target_dir.exists() and not target_dir.is_symlink():
        raise RecipeValidationError(
            f"Installed recipe {cleaned!r} not found under {installed_root}"
        )

    coord = ""
    meta_path = target_dir / _SOURCE_METADATA_FILE
    if not target_dir.is_symlink() and meta_path.is_file() and not meta_path.is_symlink():
        with contextlib.suppress(OSError, UnicodeDecodeError, json.JSONDecodeError):
            raw_meta = json.loads(meta_path.read_text(encoding="utf-8"))
            if isinstance(raw_meta, dict) and isinstance(raw_meta.get("coord"), str):
                coord = raw_meta["coord"]
    if not coord and not target_dir.is_symlink() and (target_dir / "agenv.toml").is_file():
        with contextlib.suppress(RecipeValidationError, OSError):
            recipe, _ = load_recipe(target_dir / "agenv.toml")
            coord = recipe.canonical_coord()

    _rmtree_force(target_dir)
    return {
        "ok": True,
        "removed": True,
        "name": cleaned,
        "coord": coord,
        "path": str(target_dir),
    }
