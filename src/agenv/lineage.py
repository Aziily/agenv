"""4-level coordinate registry, recipe derivation, lineage graph, and drift detection."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from agenv._toml import toml_value
from agenv.adapters.base import resolve_prompt_source
from agenv.errors import RecipeValidationError
from agenv.paths import (
    atomic_write_text,
    current_host_platform,
    get_agenv_home,
    get_envs_dir,
    installed_recipes_dir,
)
from agenv.schema import (
    NAME_RE,
    AgentMeta,
    LineageSpec,
    Recipe,
    RecipeTier,
    RoleSpec,
    _iter_recipe_toml_paths,
    _read_recipe_coord_tuple,
    get_recipe_search_roots,
    load_recipe,
    parse_agent_coord,
)

DriftStatus = Literal["root", "in_sync", "drifted", "orphaned"]


class RegistryEntry(BaseModel):
    """Canonical metadata row for a recipe discovered across recipe search roots."""

    coord: str
    kind: str
    source: str
    agent_name: str
    branch: str
    tier: RecipeTier = "experimental"
    version: str
    description: str
    integration_mode: str
    upstream_repo: str = ""
    upstream_ref: str = ""
    parent: str = ""
    parent_upstream_ref: str = ""
    overlay_notes: str = ""
    roles: list[str] = Field(default_factory=list)
    platforms: list[str] = Field(default_factory=lambda: ["linux", "darwin"])
    requires_linux_bwrap_internal: bool = False
    platform_notes: str = ""
    platform_supported: bool = True
    is_derivative: bool = False
    recipe_path: str


class DriftEntry(BaseModel):
    """Drift assessment comparing a derivative's recorded parent_upstream_ref vs parent HEAD."""

    coord: str
    parent: str
    parent_coord: str | None = None
    parent_recipe_path: str | None = None
    status: DriftStatus
    recorded_parent_upstream_ref: str = ""
    current_parent_upstream_ref: str = ""
    needs_rebase: bool = False
    recipe_path: str
    reason: str = ""


class LineageNode(BaseModel):
    """Node in the parent -> child recipe lineage tree."""

    coord: str
    agent_name: str
    branch: str
    upstream_ref: str = ""
    parent: str = ""
    drift_status: DriftStatus
    needs_rebase: bool = False
    recipe_path: str
    children: list[LineageNode] = Field(default_factory=list)


LineageNode.model_rebuild()


class LineageTree(BaseModel):
    """Structured parent -> child ancestry graph and drift summary."""

    focus_coord: str | None = None
    roots: list[LineageNode] = Field(default_factory=list)
    nodes: dict[str, LineageNode] = Field(default_factory=dict)
    edges: list[tuple[str, str]] = Field(default_factory=list)
    drifted_coords: list[str] = Field(default_factory=list)
    in_sync_coords: list[str] = Field(default_factory=list)
    root_coords: list[str] = Field(default_factory=list)
    orphaned_coords: list[str] = Field(default_factory=list)


class DeriveResult(BaseModel):
    """Structured output returned by derive_recipe."""

    coord: str
    parent_coord: str
    agent_name: str
    branch: str
    recipe_dir: str
    recipe_path: str
    overlay_prompt_path: str
    parent_upstream_ref: str = ""


def _is_writable_dir(path: Path) -> bool:
    """Return True if path is an existing writable directory (including derivatives/ if present)."""
    try:
        if not path.is_dir():
            return False
        if not os.access(path, os.W_OK | os.X_OK) or (path.stat().st_mode & 0o222) == 0:
            return False
        derivs = path / "derivatives"
        if not derivs.exists():
            return True
        return (
            derivs.is_dir()
            and os.access(derivs, os.W_OK | os.X_OK)
            and (derivs.stat().st_mode & 0o222) != 0
        )
    except OSError:
        return False


def _emit_section(lines: list[str], header: str, fields: list[tuple[str, Any]]) -> None:
    lines.extend(["", header])
    for key, val in fields:
        if val is not None:
            lines.append(f"{key} = {toml_value(val, wrap_long_lists=True, strict=True)}")


def render_recipe_toml(recipe: Recipe) -> str:
    """Serialize a validated Recipe (Schema v1.0 / v1.1) into clean round-trip-valid TOML."""
    lines: list[str] = [
        f"schema_version = {toml_value(recipe.schema_version, wrap_long_lists=True, strict=True)}"
    ]
    _emit_section(
        lines,
        "[agent]",
        [
            ("name", recipe.agent.name),
            ("version", recipe.agent.version),
            ("description", recipe.agent.description),
            ("upstream_repo", recipe.agent.upstream_repo),
            ("upstream_ref", recipe.agent.upstream_ref),
            ("integration_mode", recipe.agent.integration_mode),
        ],
    )
    has_non_default_lineage = (
        recipe.schema_version == "1.1"
        or recipe.lineage != LineageSpec()
    )
    if has_non_default_lineage:
        _emit_section(
            lines,
            "[lineage]",
            [
                ("kind", recipe.lineage.kind),
                ("source", recipe.lineage.source),
                ("branch", recipe.lineage.branch),
                ("tier", recipe.lineage.tier),
                ("parent", recipe.lineage.parent),
                ("parent_upstream_ref", recipe.lineage.parent_upstream_ref),
                ("overlay_notes", recipe.lineage.overlay_notes),
            ],
        )
    if recipe.workflow.guide or recipe.workflow.recommended_flow or recipe.workflow.notes:
        _emit_section(
            lines,
            "[workflow]",
            [
                ("guide", recipe.workflow.guide or None),
                ("recommended_flow", recipe.workflow.recommended_flow or None),
                ("notes", recipe.workflow.notes or None),
            ],
        )
    runtime_fields: list[tuple[str, Any]] = [
        ("python", recipe.runtime.python),
        ("node", recipe.runtime.node),
        ("system_bins", recipe.runtime.system_bins),
        ("install_steps", recipe.runtime.install_steps),
        ("shims", recipe.runtime.shims),
        ("env_passthrough", recipe.runtime.env_passthrough),
    ]
    if list(recipe.runtime.platforms) != ["linux", "darwin"]:
        runtime_fields.append(("platforms", list(recipe.runtime.platforms)))
    if recipe.runtime.requires_linux_bwrap_internal:
        runtime_fields.append(
            ("requires_linux_bwrap_internal", recipe.runtime.requires_linux_bwrap_internal)
        )
    if recipe.runtime.platform_notes:
        runtime_fields.append(("platform_notes", recipe.runtime.platform_notes))
    _emit_section(lines, "[runtime]", runtime_fields)
    _emit_section(
        lines,
        "[isolation]",
        [
            ("workspace_mode", recipe.isolation.workspace_mode),
            ("sandbox", recipe.isolation.sandbox),
            ("readonly_paths", recipe.isolation.readonly_paths),
            ("hidden_paths", recipe.isolation.hidden_paths),
            ("extra_expose_paths", recipe.isolation.extra_expose_paths or None),
            ("gpu_passthrough", recipe.isolation.gpu_passthrough),
        ],
    )
    _emit_section(
        lines,
        "[fidelity]",
        [
            ("hash_protected_globs", recipe.fidelity.hash_protected_globs),
            ("verify_command", recipe.fidelity.verify_command),
            ("cleanup_command", recipe.fidelity.cleanup_command),
            ("preserve_roles", recipe.fidelity.preserve_roles),
        ],
    )
    _emit_section(
        lines,
        "[harness]",
        [
            ("capabilities", recipe.harness.capabilities),
            ("isolate_parent_context", recipe.harness.isolate_parent_context),
            ("model_tier", recipe.harness.model_tier),
            ("max_turns", recipe.harness.max_turns),
        ],
    )
    for mcp_spec in recipe.mcp:
        _emit_section(
            lines,
            "[[mcp]]",
            [
                ("name", mcp_spec.name),
                ("command", mcp_spec.command),
                ("args", mcp_spec.args),
                ("env", mcp_spec.env or None),
                (
                    "startup_timeout_s",
                    mcp_spec.startup_timeout_s if mcp_spec.startup_timeout_s != 15.0 else None,
                ),
            ],
        )
    for role in recipe.roles:
        _emit_section(
            lines,
            "[[roles]]",
            [
                ("id", role.id),
                ("phase", role.phase),
                ("description", role.description),
                ("prompt_source", role.prompt_source),
                ("readonly", role.readonly),
                ("readonly_paths", role.readonly_paths or None),
                ("hidden_paths", role.hidden_paths or None),
                ("allowed_tools", role.allowed_tools),
                ("model_tier", role.model_tier),
                ("max_turns", role.max_turns),
                ("skill_sources", role.skill_sources or None),
            ],
        )
    return "\n".join(lines).rstrip() + "\n"


def _entry_from_recipe(recipe: Recipe, toml_path: Path) -> RegistryEntry:
    resolved = toml_path.resolve()
    is_derivative = (resolved.parent.parent.name == "derivatives") or bool(recipe.lineage.parent)
    host_plat = current_host_platform()
    platforms = list(recipe.runtime.platforms)
    return RegistryEntry(
        coord=recipe.canonical_coord(),
        kind=recipe.lineage.kind,
        source=recipe.lineage.source,
        agent_name=recipe.agent.name,
        branch=recipe.lineage.branch,
        tier=recipe.lineage.tier,
        version=recipe.agent.version,
        description=recipe.agent.description,
        integration_mode=recipe.agent.integration_mode,
        upstream_repo=recipe.agent.upstream_repo,
        upstream_ref=recipe.agent.upstream_ref,
        parent=recipe.lineage.parent,
        parent_upstream_ref=recipe.lineage.parent_upstream_ref,
        overlay_notes=recipe.lineage.overlay_notes,
        roles=recipe.role_ids(),
        platforms=platforms,
        requires_linux_bwrap_internal=recipe.runtime.requires_linux_bwrap_internal,
        platform_notes=recipe.runtime.platform_notes,
        platform_supported=host_plat in platforms,
        is_derivative=is_derivative,
        recipe_path=str(resolved),
    )


def _effective_search_roots(
    recipes_dir: Path | None = None,
    *,
    agenv_home: Path | None = None,
) -> list[Path]:
    """Return deduplicated recipe search roots including ``$AGENV_HOME/recipes/installed``.

    Priority order when ``recipes_dir`` is omitted:
      1. ``$AGENV_HOME/recipes`` (user overrides & derivatives)
      2. ``$AGENV_HOME/recipes/installed`` (installed remote/third-party recipes)
      3. Repo-local ``<repo>/recipes``
      4. ``Path.cwd() / "recipes"``
      5. Wheel-bundled ``agenv/_bundled_recipes``
    """
    if recipes_dir is not None:
        base = Path(recipes_dir).resolve()
        roots = [base]
        installed_sub = (base / "installed").resolve()
        if installed_sub.is_dir() and installed_sub not in roots:
            roots.append(installed_sub)
        return roots

    base_roots = get_recipe_search_roots(recipes_dir=None, agenv_home=agenv_home)
    home_recipes = (get_agenv_home(agenv_home) / "recipes").resolve()
    installed_root = installed_recipes_dir(agenv_home).resolve()

    ordered: list[Path] = []
    seen: set[Path] = set()
    for root in base_roots:
        resolved = root.resolve()
        if resolved not in seen:
            seen.add(resolved)
            ordered.append(resolved)
        if resolved == home_recipes and installed_root not in seen:
            seen.add(installed_root)
            ordered.append(installed_root)
    if installed_root not in seen:
        seen.add(installed_root)
        ordered.append(installed_root)
    return ordered


def list_registry(
    recipes_dir: Path | None = None,
    *,
    agenv_home: Path | None = None,
) -> list[RegistryEntry]:
    """Scan recipe search roots and return canonical 4-level registry entries.

    When ``recipes_dir`` is explicitly provided, only that root (and its ``installed/``
    subdirectory if present) is scanned. Otherwise all default search roots
    (``$AGENV_HOME/recipes``, ``$AGENV_HOME/recipes/installed``, repo ``recipes/``,
    ``Path.cwd() / "recipes"``, and wheel-bundled ``agenv/_bundled_recipes``)
    are scanned in priority order and deduplicated by canonical coordinate so
    higher-priority roots override lower-priority ones.
    """
    roots = _effective_search_roots(recipes_dir=recipes_dir, agenv_home=agenv_home)

    entries: list[RegistryEntry] = []
    seen_coords: set[str] = set()
    for root in roots:
        root_coords: set[str] = set()
        for toml_path in _iter_recipe_toml_paths(root):
            recipe, resolved_path = load_recipe(toml_path)
            entry = _entry_from_recipe(recipe, resolved_path)
            if entry.coord in seen_coords:
                continue
            entries.append(entry)
            root_coords.add(entry.coord)
        seen_coords.update(root_coords)
    entries.sort(key=lambda e: (e.is_derivative, e.coord, e.recipe_path))
    return entries


def discover_recipes(
    recipes_dir: Path | None = None,
    *,
    agenv_home: Path | None = None,
) -> list[RegistryEntry]:
    """Discover all recipes across search roots including ``$AGENV_HOME/recipes/installed``."""
    return list_registry(recipes_dir=recipes_dir, agenv_home=agenv_home)


def _require_unique(matches: list[RegistryEntry], ref: str) -> RegistryEntry:
    if len(matches) == 1:
        return matches[0]
    joined = ", ".join(f"{m.coord} ({m.recipe_path})" for m in matches)
    raise RecipeValidationError(f"Ambiguous agent reference {ref!r}: matched {joined}")


def _validate_role_on_entry(entry: RegistryEntry, role_id: str | None) -> RegistryEntry:
    if role_id is not None and role_id not in entry.roles:
        available = ", ".join(entry.roles) or "none"
        raise RecipeValidationError(
            f"Unknown role {role_id!r} for agent {entry.coord!r} (available: {available})"
        )
    return entry


def resolve_coord(
    ref: str | Path,
    recipes_dir: Path | None = None,
    *,
    agenv_home: Path | None = None,
    entries: list[RegistryEntry] | None = None,
) -> RegistryEntry:
    """Resolve a 4-level coordinate, '<agent>--<branch>', '<agent>', or path to a RegistryEntry."""
    candidate = Path(ref)
    if candidate.is_file():
        recipe, resolved = load_recipe(candidate)
        return _entry_from_recipe(recipe, resolved)
    if candidate.is_dir() and (candidate / "agenv.toml").is_file():
        recipe, resolved = load_recipe(candidate / "agenv.toml")
        return _entry_from_recipe(recipe, resolved)

    raw = str(ref).strip()
    if not raw:
        raise RecipeValidationError(f"Invalid empty agent reference: {ref!r}")

    resolved_entries = (
        entries
        if entries is not None
        else list_registry(recipes_dir=recipes_dir, agenv_home=agenv_home)
    )

    if "::" in raw:
        pkg_ref, role_id, coord = parse_agent_coord(raw)
        if coord is not None:
            exact = [e for e in resolved_entries if e.coord == coord.canonical]
            if not exact:
                raise RecipeValidationError(
                    f"Agent coordinate not found: {coord.canonical!r}"
                )
            return _validate_role_on_entry(_require_unique(exact, raw), role_id)
        # 2-part '<pkg>::<role>'
        entry = resolve_coord(
            pkg_ref,
            recipes_dir=recipes_dir,
            agenv_home=agenv_home,
            entries=resolved_entries,
        )
        return _validate_role_on_entry(entry, role_id)

    # 1-part lookup: directory slug -> <agent>--<branch> -> unique agent_name
    by_dirname = [e for e in resolved_entries if Path(e.recipe_path).parent.name == raw]
    if by_dirname:
        return _require_unique(by_dirname, raw)

    if "--" in raw:
        by_slug = [e for e in resolved_entries if f"{e.agent_name}--{e.branch}" == raw]
        if by_slug:
            return _require_unique(by_slug, raw)

    by_agent_name = [e for e in resolved_entries if e.agent_name == raw]
    if by_agent_name:
        return _require_unique(by_agent_name, raw)

    raise RecipeValidationError(f"Agent recipe not found: {raw!r}")


def resolve_recipe_ref(
    ref: str | Path,
    recipes_dir: Path | None = None,
    *,
    agenv_home: Path | None = None,
) -> Path:
    """Resolve a recipe name, coord, derivative/installed slug, or path to agenv.toml."""
    candidate = Path(ref)
    if candidate.is_file():
        return candidate.resolve()
    if candidate.is_dir() and (candidate / "agenv.toml").is_file():
        return (candidate / "agenv.toml").resolve()

    raw = str(ref).strip()
    if not raw:
        raise RecipeValidationError(f"Invalid empty agent reference: {ref!r}")

    pkg_ref, _role_id, coord = parse_agent_coord(raw) if "::" in raw else (raw, None, None)
    search_roots = _effective_search_roots(recipes_dir=recipes_dir, agenv_home=agenv_home)

    if coord is not None:
        target = (coord.kind, coord.source, coord.agent_name, coord.branch)
        for root in search_roots:
            matches = [
                toml_path.resolve()
                for toml_path in _iter_recipe_toml_paths(root)
                if _read_recipe_coord_tuple(toml_path) == target
            ]
            if len(matches) == 1:
                return matches[0]
            if len(matches) > 1:
                joined = ", ".join(str(m) for m in matches)
                raise RecipeValidationError(
                    f"Ambiguous agent coordinate {coord.canonical!r}: matched {joined}"
                )
        raise RecipeValidationError(f"Recipe not found for coordinate: {coord.canonical!r}")

    for root in search_roots:
        toml_path = root / pkg_ref / "agenv.toml"
        if toml_path.is_file() and toml_path.resolve().is_relative_to(root):
            return toml_path.resolve()
        deriv_path = root / "derivatives" / pkg_ref / "agenv.toml"
        if deriv_path.is_file() and deriv_path.resolve().is_relative_to(root):
            return deriv_path.resolve()

    # Fallback: resolve by unique agent_name or '<agent>--<branch>' (e.g. aliased installed recipe)
    entry = resolve_coord(pkg_ref, recipes_dir=recipes_dir, agenv_home=agenv_home)
    return Path(entry.recipe_path).resolve()


def _copy_local_asset(
    source_uri: str,
    *,
    base_recipe_dir: Path,
    target_recipe_dir: Path,
) -> None:
    """Copy a small local:// prompt or skill file from base recipe into derivative dir."""
    if not source_uri.startswith("local://"):
        return
    rel = source_uri[len("local://") :].strip()
    if not rel:
        return
    base_root = base_recipe_dir.resolve()
    src = (base_root / rel).resolve()
    if not src.is_relative_to(base_root) or not src.is_file():
        return
    target_root = target_recipe_dir.resolve()
    dst = (target_root / rel).resolve()
    if not dst.is_relative_to(target_root):
        raise RecipeValidationError(f"Local asset path escapes target directory: {source_uri!r}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)


def _render_overlay_markdown(
    *,
    coord: str,
    parent_coord: str,
    parent_upstream_ref: str,
    branch: str,
    overlay_notes: str,
    prompt_overlay: str,
    base_recipe: Recipe,
) -> str:
    lines: list[str] = [
        f"# Derivative Overlay: `{coord}`",
        "",
        f"- **Parent Coordinate:** `{parent_coord}`",
        f"- **Parent Upstream Ref:** `{parent_upstream_ref or '(local)'}`",
        f"- **Derivative Branch:** `{branch}`",
    ]
    if overlay_notes:
        lines.append(f"- **Domain Delta:** {overlay_notes}")
    lines.extend(["", "## Inherited Safety & Fidelity Invariants"])
    lines.append(
        f"- Sandbox: `{base_recipe.isolation.sandbox}` | "
        f"Workspace: `{base_recipe.isolation.workspace_mode}`"
    )
    if base_recipe.isolation.readonly_paths:
        lines.append(f"- Read-only paths: `{', '.join(base_recipe.isolation.readonly_paths)}`")
    if base_recipe.isolation.hidden_paths:
        lines.append(f"- Hidden paths: `{', '.join(base_recipe.isolation.hidden_paths)}`")
    if base_recipe.fidelity.hash_protected_globs:
        lines.append(
            f"- Hash-protected globs: `{', '.join(base_recipe.fidelity.hash_protected_globs)}`"
        )
    lines.extend(["", "## Domain Overlay Instructions", ""])
    if prompt_overlay.strip():
        lines.append(prompt_overlay.strip())
    elif overlay_notes.strip():
        lines.append(
            f"Apply the `{branch}` domain adaptation ({overlay_notes.strip()}) while preserving "
            "all parent verification gates and anti-tamper boundaries."
        )
    else:
        lines.append(
            f"Apply the `{branch}` derivative specialization while preserving all parent "
            "verification gates and anti-tamper boundaries."
        )
    return "\n".join(lines).rstrip() + "\n"


def derive_recipe(
    base_ref: str | Path,
    *,
    branch: str,
    kind: str | None = None,
    source: str = "local",
    description: str | None = None,
    overlay_notes: str = "",
    prompt_overlay: str = "",
    verify_command: str | None = None,
    out_dir: Path | None = None,
    recipes_dir: Path | None = None,
    agenv_home: Path | None = None,
) -> DeriveResult:
    """Create a derivative recipe dir inheriting parent invariants without copying upstream."""
    if not NAME_RE.match(branch):
        raise RecipeValidationError(
            f"Invalid derivative branch {branch!r}: must match {NAME_RE.pattern}"
        )
    if not NAME_RE.match(source):
        raise RecipeValidationError(
            f"Invalid derivative source {source!r}: must match {NAME_RE.pattern}"
        )
    if kind is not None and not NAME_RE.match(kind):
        raise RecipeValidationError(
            f"Invalid derivative kind {kind!r}: must match {NAME_RE.pattern}"
        )

    base_entry = resolve_coord(base_ref, recipes_dir=recipes_dir, agenv_home=agenv_home)
    base_path = Path(base_entry.recipe_path)
    base_recipe, _ = load_recipe(base_path)

    effective_kind = kind if kind is not None else base_recipe.lineage.kind
    parent_coord = base_recipe.canonical_coord()
    derivative_coord = f"{effective_kind}::{source}::{base_recipe.agent.name}::{branch}"
    if derivative_coord == parent_coord:
        raise RecipeValidationError(
            f"Derivative coordinate {derivative_coord!r} must differ from parent {parent_coord!r}"
        )

    if out_dir is not None:
        target_dir = Path(out_dir).resolve()
    elif recipes_dir is not None:
        root = Path(recipes_dir).resolve()
        target_dir = (root / "derivatives" / f"{base_recipe.agent.name}--{branch}").resolve()
    else:
        cwd_recipes = (Path.cwd() / "recipes").resolve()
        if _is_writable_dir(cwd_recipes):
            target_dir = (
                cwd_recipes / "derivatives" / f"{base_recipe.agent.name}--{branch}"
            ).resolve()
        else:
            target_dir = (
                get_agenv_home(agenv_home)
                / "recipes"
                / "derivatives"
                / f"{base_recipe.agent.name}--{branch}"
            ).resolve()

    target_toml = target_dir / "agenv.toml"
    if target_toml.exists():
        raise RecipeValidationError(f"Derivative recipe already exists at {target_toml}")

    created_dir = not target_dir.exists()
    overlay_rel = "local://prompts/overlay.md"
    overlay_path = target_dir / "prompts" / "overlay.md"

    try:
        (target_dir / "prompts").mkdir(parents=True, exist_ok=True)

        overlay_text = _render_overlay_markdown(
            coord=derivative_coord,
            parent_coord=parent_coord,
            parent_upstream_ref=base_recipe.agent.upstream_ref,
            branch=branch,
            overlay_notes=overlay_notes,
            prompt_overlay=prompt_overlay,
            base_recipe=base_recipe,
        )
        overlay_path.write_text(overlay_text, encoding="utf-8")

        inherited_roles: list[RoleSpec] = []
        if base_recipe.roles:
            for role in base_recipe.roles:
                role_copy = role.model_copy(deep=True)
                _copy_local_asset(
                    role_copy.prompt_source,
                    base_recipe_dir=base_path.parent,
                    target_recipe_dir=target_dir,
                )
                for skill_src in role_copy.skill_sources:
                    _copy_local_asset(
                        skill_src,
                        base_recipe_dir=base_path.parent,
                        target_recipe_dir=target_dir,
                    )
                if overlay_rel not in role_copy.skill_sources:
                    role_copy.skill_sources = [*role_copy.skill_sources, overlay_rel]
                inherited_roles.append(role_copy)
        else:
            inherited_roles.append(
                RoleSpec(
                    id="worker",
                    phase=1,
                    description=description or f"{base_recipe.agent.description} ({branch})",
                    prompt_source=overlay_rel,
                    readonly=False,
                    allowed_tools=list(base_recipe.harness.capabilities),
                )
            )

        fidelity_copy = base_recipe.fidelity.model_copy(deep=True)
        if verify_command is not None:
            fidelity_copy.verify_command = verify_command

        workflow_copy = base_recipe.workflow.model_copy(deep=True)
        _copy_local_asset(
            workflow_copy.guide,
            base_recipe_dir=base_path.parent,
            target_recipe_dir=target_dir,
        )

        derivative_recipe = Recipe(
            schema_version="1.1",
            agent=AgentMeta(
                name=base_recipe.agent.name,
                version=base_recipe.agent.version,
                description=description
                or f"{base_recipe.agent.description} [derivative: {branch}]",
                upstream_repo=base_recipe.agent.upstream_repo,
                upstream_ref=base_recipe.agent.upstream_ref,
                integration_mode=base_recipe.agent.integration_mode,
            ),
            lineage=LineageSpec(
                kind=effective_kind,
                source=source,
                branch=branch,
                parent=parent_coord,
                parent_upstream_ref=base_recipe.agent.upstream_ref,
                overlay_notes=overlay_notes,
            ),
            workflow=workflow_copy,
            runtime=base_recipe.runtime.model_copy(deep=True),
            isolation=base_recipe.isolation.model_copy(deep=True),
            fidelity=fidelity_copy,
            harness=base_recipe.harness.model_copy(deep=True),
            mcp=[m.model_copy(deep=True) for m in base_recipe.mcp],
            roles=inherited_roles,
        )

        target_toml.write_text(render_recipe_toml(derivative_recipe), encoding="utf-8")
        # Round-trip validation guarantees the generated TOML parses and passes Schema v1.1.
        loaded, loaded_path = load_recipe(target_toml)
    except Exception:
        if created_dir and target_dir.exists():
            shutil.rmtree(target_dir, ignore_errors=True)
        raise

    return DeriveResult(
        coord=loaded.canonical_coord(),
        parent_coord=loaded.lineage.parent,
        agent_name=loaded.agent.name,
        branch=loaded.lineage.branch,
        recipe_dir=str(target_dir),
        recipe_path=str(loaded_path),
        overlay_prompt_path=str(overlay_path.resolve()),
        parent_upstream_ref=loaded.lineage.parent_upstream_ref,
    )


def _find_parent_entry(
    entry: RegistryEntry,
    entries: list[RegistryEntry],
) -> RegistryEntry | None:
    """Match entry.parent to a parent RegistryEntry (exact 4-part coord first, then fallback)."""
    if not entry.parent:
        return None
    others = [e for e in entries if e.recipe_path != entry.recipe_path]

    exact = [e for e in others if e.coord == entry.parent]
    if len(exact) == 1:
        return exact[0]

    if "::" in entry.parent:
        try:
            _, _, parent_coord = parse_agent_coord(entry.parent)
        except RecipeValidationError:
            parent_coord = None
        if parent_coord is not None:
            by_name_branch = [
                e
                for e in others
                if e.agent_name == parent_coord.agent_name and e.branch == parent_coord.branch
            ]
            if len(by_name_branch) == 1:
                return by_name_branch[0]
        return None

    by_dirname = [e for e in others if Path(e.recipe_path).parent.name == entry.parent]
    if len(by_dirname) == 1:
        return by_dirname[0]

    by_name = [e for e in others if e.agent_name == entry.parent and not e.is_derivative]
    if len(by_name) == 1:
        return by_name[0]

    return None


def _assess_drift(entry: RegistryEntry, parent_entry: RegistryEntry | None) -> DriftEntry:
    if not entry.parent:
        return DriftEntry(
            coord=entry.coord,
            parent="",
            parent_coord=None,
            parent_recipe_path=None,
            status="root",
            recorded_parent_upstream_ref="",
            current_parent_upstream_ref=entry.upstream_ref,
            needs_rebase=False,
            recipe_path=entry.recipe_path,
            reason="Root recipe (no parent)",
        )

    if parent_entry is None:
        return DriftEntry(
            coord=entry.coord,
            parent=entry.parent,
            parent_coord=None,
            parent_recipe_path=None,
            status="orphaned",
            recorded_parent_upstream_ref=entry.parent_upstream_ref,
            current_parent_upstream_ref="",
            needs_rebase=True,
            recipe_path=entry.recipe_path,
            reason=f"Parent recipe {entry.parent!r} not found in registry",
        )

    recorded = entry.parent_upstream_ref
    current = parent_entry.upstream_ref
    if recorded == current:
        return DriftEntry(
            coord=entry.coord,
            parent=entry.parent,
            parent_coord=parent_entry.coord,
            parent_recipe_path=parent_entry.recipe_path,
            status="in_sync",
            recorded_parent_upstream_ref=recorded,
            current_parent_upstream_ref=current,
            needs_rebase=False,
            recipe_path=entry.recipe_path,
            reason="Parent upstream_ref matches recorded parent_upstream_ref",
        )

    return DriftEntry(
        coord=entry.coord,
        parent=entry.parent,
        parent_coord=parent_entry.coord,
        parent_recipe_path=parent_entry.recipe_path,
        status="drifted",
        recorded_parent_upstream_ref=recorded,
        current_parent_upstream_ref=current,
        needs_rebase=True,
        recipe_path=entry.recipe_path,
        reason=(
            f"Parent upstream_ref changed from {recorded!r} to {current!r}; "
            "derivative needs rebase"
        ),
    )


def _collect_descendants(
    start_path: str,
    children_by_path: dict[str, list[str]],
) -> set[str]:
    visited: set[str] = set()
    stack = list(children_by_path.get(start_path, []))
    while stack:
        cur = stack.pop()
        if cur in visited:
            continue
        visited.add(cur)
        stack.extend(children_by_path.get(cur, []))
    return visited


def _build_lineage_graph(
    entries: list[RegistryEntry],
) -> tuple[
    dict[str, RegistryEntry],
    dict[str, RegistryEntry | None],
    dict[str, list[str]],
]:
    """Build O(N) parent/children lookup maps for registry entries."""
    entry_by_path = {e.recipe_path: e for e in entries}
    by_coord: dict[str, list[RegistryEntry]] = {}
    by_name_branch: dict[tuple[str, str], list[RegistryEntry]] = {}
    by_dirname: dict[str, list[RegistryEntry]] = {}
    by_root_name: dict[str, list[RegistryEntry]] = {}
    for e in entries:
        by_coord.setdefault(e.coord, []).append(e)
        by_name_branch.setdefault((e.agent_name, e.branch), []).append(e)
        by_dirname.setdefault(Path(e.recipe_path).parent.name, []).append(e)
        if not e.is_derivative:
            by_root_name.setdefault(e.agent_name, []).append(e)

    def _lookup_parent(entry: RegistryEntry) -> RegistryEntry | None:
        if not entry.parent:
            return None
        exact = [e for e in by_coord.get(entry.parent, ()) if e.recipe_path != entry.recipe_path]
        if len(exact) == 1:
            return exact[0]
        if "::" in entry.parent:
            try:
                _, _, parent_coord = parse_agent_coord(entry.parent)
            except RecipeValidationError:
                parent_coord = None
            if parent_coord is not None:
                matches = [
                    e
                    for e in by_name_branch.get((parent_coord.agent_name, parent_coord.branch), ())
                    if e.recipe_path != entry.recipe_path
                ]
                if len(matches) == 1:
                    return matches[0]
            return None
        dir_matches = [
            e for e in by_dirname.get(entry.parent, ()) if e.recipe_path != entry.recipe_path
        ]
        if len(dir_matches) == 1:
            return dir_matches[0]
        name_matches = [
            e for e in by_root_name.get(entry.parent, ()) if e.recipe_path != entry.recipe_path
        ]
        if len(name_matches) == 1:
            return name_matches[0]
        return None

    parent_by_path: dict[str, RegistryEntry | None] = {}
    children_by_path: dict[str, list[str]] = {e.recipe_path: [] for e in entries}
    for entry in entries:
        parent_entry = _lookup_parent(entry)
        parent_by_path[entry.recipe_path] = parent_entry
        if parent_entry is not None:
            children_by_path[parent_entry.recipe_path].append(entry.recipe_path)
    return entry_by_path, parent_by_path, children_by_path


def check_derivative_drift(
    ref: str | Path | None = None,
    recipes_dir: Path | None = None,
    *,
    agenv_home: Path | None = None,
) -> list[DriftEntry]:
    """Compare derivatives' parent_upstream_ref against their parent's current upstream_ref."""
    entries = list_registry(recipes_dir=recipes_dir, agenv_home=agenv_home)
    entry_by_path, parent_by_path, children_by_path = _build_lineage_graph(entries)

    if ref is None:
        targets = [e for e in entries if e.parent]
        return [_assess_drift(e, parent_by_path[e.recipe_path]) for e in targets]

    focus = resolve_coord(ref, recipes_dir=recipes_dir, agenv_home=agenv_home, entries=entries)
    descendants = _collect_descendants(focus.recipe_path, children_by_path)
    if focus.parent:
        selected_paths = {focus.recipe_path, *descendants}
    elif descendants:
        selected_paths = descendants
    else:
        return [_assess_drift(focus, None)]

    selected = [entry_by_path[p] for p in selected_paths if p in entry_by_path]
    selected.sort(key=lambda e: (e.coord, e.recipe_path))
    return [_assess_drift(e, parent_by_path[e.recipe_path]) for e in selected]


def rebase_derivative(
    ref: str | Path,
    *,
    recipes_dir: Path | None = None,
    agenv_home: Path | None = None,
) -> dict[str, Any]:
    """Atomically rebase a derivative recipe onto its parent's current agent.upstream_ref.

    Preserves overlay notes, tier, roles, prompts, isolation, fidelity, and MCP specs,
    re-validates round-trip via ``load_recipe``, and returns a structured before/after SHA diff.
    """
    entries = list_registry(recipes_dir=recipes_dir, agenv_home=agenv_home)
    entry = resolve_coord(ref, recipes_dir=recipes_dir, agenv_home=agenv_home, entries=entries)
    deriv_path = Path(entry.recipe_path).resolve()
    deriv_recipe, _ = load_recipe(deriv_path)

    if not deriv_recipe.lineage.parent:
        raise RecipeValidationError(
            f"Recipe {entry.coord!r} has no lineage.parent and cannot be rebased."
        )

    parent_entry = _find_parent_entry(entry, entries)
    if parent_entry is None:
        raise RecipeValidationError(
            f"Parent recipe {entry.parent!r} for derivative {entry.coord!r} not found in registry."
        )

    parent_path = Path(parent_entry.recipe_path).resolve()
    parent_recipe, _ = load_recipe(parent_path)

    before_upstream_ref = deriv_recipe.agent.upstream_ref
    before_parent_upstream_ref = deriv_recipe.lineage.parent_upstream_ref
    target_upstream_ref = parent_recipe.agent.upstream_ref
    changed = (
        before_upstream_ref != target_upstream_ref
        or before_parent_upstream_ref != target_upstream_ref
    )

    if changed:
        updated = deriv_recipe.model_copy(deep=True)
        updated.agent.upstream_ref = target_upstream_ref
        updated.lineage.parent_upstream_ref = target_upstream_ref
        validated = Recipe.model_validate(updated.model_dump(mode="python"))
        rendered = render_recipe_toml(validated)

        original_text = deriv_path.read_text(encoding="utf-8")
        atomic_write_text(deriv_path, rendered)
        try:
            reloaded, _ = load_recipe(deriv_path)
        except Exception:
            atomic_write_text(deriv_path, original_text)
            raise
    else:
        reloaded, _ = load_recipe(deriv_path)

    return {
        "ok": True,
        "coord": reloaded.canonical_coord(),
        "parent_coord": parent_recipe.canonical_coord(),
        "recipe_path": str(deriv_path),
        "parent_recipe_path": str(parent_path),
        "changed": changed,
        "status": "in_sync",
        "before": {
            "upstream_ref": before_upstream_ref,
            "parent_upstream_ref": before_parent_upstream_ref,
        },
        "after": {
            "upstream_ref": reloaded.agent.upstream_ref,
            "parent_upstream_ref": reloaded.lineage.parent_upstream_ref,
        },
        "before_upstream_ref": before_upstream_ref,
        "after_upstream_ref": reloaded.agent.upstream_ref,
        "before_parent_upstream_ref": before_parent_upstream_ref,
        "after_parent_upstream_ref": reloaded.lineage.parent_upstream_ref,
    }


def get_lineage_tree(
    ref: str | Path | None = None,
    recipes_dir: Path | None = None,
    *,
    agenv_home: Path | None = None,
) -> LineageTree:
    """Build parent -> child ancestry graph with drift status (root/in_sync/drifted/orphaned)."""
    entries = list_registry(recipes_dir=recipes_dir, agenv_home=agenv_home)
    entry_by_path, parent_by_path, children_by_path = _build_lineage_graph(entries)
    drift_by_path = {
        e.recipe_path: _assess_drift(e, parent_by_path[e.recipe_path]) for e in entries
    }

    focus_coord: str | None = None
    allowed_paths: set[str] | None = None
    if ref is not None:
        focus = resolve_coord(ref, recipes_dir=recipes_dir, agenv_home=agenv_home, entries=entries)
        focus_coord = focus.coord
        allowed_paths = {focus.recipe_path}
        # Include ancestors up to root (cycle-safe)
        cur_parent = parent_by_path.get(focus.recipe_path)
        while cur_parent is not None and cur_parent.recipe_path not in allowed_paths:
            allowed_paths.add(cur_parent.recipe_path)
            cur_parent = parent_by_path.get(cur_parent.recipe_path)
        # Include all descendants of focus
        allowed_paths.update(_collect_descendants(focus.recipe_path, children_by_path))

    def _build_node(path: str, ancestors: set[str]) -> LineageNode:
        entry = entry_by_path[path]
        drift = drift_by_path[path]
        child_nodes: list[LineageNode] = []
        for child_path in sorted(
            children_by_path.get(path, []),
            key=lambda p: (entry_by_path[p].coord, p),
        ):
            if allowed_paths is not None and child_path not in allowed_paths:
                continue
            if child_path in ancestors:
                continue
            child_nodes.append(_build_node(child_path, ancestors | {path}))
        return LineageNode(
            coord=entry.coord,
            agent_name=entry.agent_name,
            branch=entry.branch,
            upstream_ref=entry.upstream_ref,
            parent=entry.parent,
            drift_status=drift.status,
            needs_rebase=drift.needs_rebase,
            recipe_path=entry.recipe_path,
            children=child_nodes,
        )

    active_entries = [
        e for e in entries if allowed_paths is None or e.recipe_path in allowed_paths
    ]
    root_paths = [
        e.recipe_path
        for e in active_entries
        if parent_by_path[e.recipe_path] is None
        or (
            allowed_paths is not None
            and parent_by_path[e.recipe_path].recipe_path not in allowed_paths  # type: ignore[union-attr]
        )
    ]
    root_nodes = [_build_node(p, set()) for p in root_paths]

    nodes_map: dict[str, LineageNode] = {}
    edges: list[tuple[str, str]] = []

    def _collect_graph(node: LineageNode) -> None:
        nodes_map[node.coord] = node
        for child in node.children:
            edges.append((node.coord, child.coord))
            _collect_graph(child)

    for root_node in root_nodes:
        _collect_graph(root_node)

    return LineageTree(
        focus_coord=focus_coord,
        roots=root_nodes,
        nodes=nodes_map,
        edges=edges,
        drifted_coords=sorted(
            n.coord for n in nodes_map.values() if n.drift_status == "drifted"
        ),
        in_sync_coords=sorted(
            n.coord for n in nodes_map.values() if n.drift_status == "in_sync"
        ),
        root_coords=sorted(
            n.coord for n in nodes_map.values() if n.drift_status == "root"
        ),
        orphaned_coords=sorted(
            n.coord for n in nodes_map.values() if n.drift_status == "orphaned"
        ),
    )


def _resolve_installed_store_dir(
    agent_name: str,
    *,
    agenv_home: Path | None = None,
) -> Path | None:
    """Return installed upstream store_dir for agent_name if env.json exists (read-only)."""
    env_meta_file = get_envs_dir(agenv_home) / agent_name / "env.json"
    if not env_meta_file.is_file():
        return None
    try:
        raw = json.loads(env_meta_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    store_raw = raw.get("store_dir") if isinstance(raw, dict) else None
    if not isinstance(store_raw, str) or not store_raw.strip():
        return None
    store_path = Path(store_raw).expanduser().resolve()
    return store_path if store_path.is_dir() else None


def _resolve_workflow_guide(
    guide_source: str,
    *,
    recipe: Recipe,
    recipe_dir: Path,
    store_dir: Path | None,
) -> str:
    """Resolve workflow.guide while gracefully handling uninstalled upstream:// stores."""
    cleaned = guide_source.strip()
    if not cleaned:
        return ""
    if cleaned.startswith("upstream://"):
        rel = cleaned[len("upstream://") :].strip()
        if not rel:
            raise RecipeValidationError(f"Empty upstream guide path: {cleaned!r}")
        if store_dir is None:
            repo_hint = (
                f" ({recipe.agent.upstream_repo})" if recipe.agent.upstream_repo else ""
            )
            return (
                f"[Upstream guide `{cleaned}`{repo_hint} is not yet installed locally. "
                f"Run `agenv env create {recipe.agent.name}` to fetch the pinned upstream store "
                f"and read `{rel}`.]"
            )
        base = store_dir.resolve()
        target = (base / rel).resolve()
        if not target.is_relative_to(base):
            raise RecipeValidationError(
                f"Workflow guide path escapes store_dir: {cleaned!r} -> {target}"
            )
        if not target.is_file():
            return (
                f"[Upstream guide `{cleaned}` was not found in installed store "
                f"`{base}` (expected `{rel}`).]"
            )
        return resolve_prompt_source(
            cleaned,
            recipe_dir=recipe_dir,
            store_dir=base,
        ).strip()
    return resolve_prompt_source(
        cleaned,
        recipe_dir=recipe_dir,
        store_dir=store_dir,
    ).strip()


def _format_playbook_markdown(playbook: dict[str, Any]) -> str:
    """Format a structured workflow playbook into concise Markdown for any main agent."""
    agent_name = playbook["agent_name"]
    coord = playbook["coord"]
    tier = playbook["tier"]
    integration_mode = playbook["integration_mode"]
    description = playbook["description"]
    recommended_flow: list[str] = playbook["recommended_flow"]
    notes: str = playbook["notes"]
    guide_source: str = playbook["guide_source"]
    guide_text: str = playbook["guide_text"]
    roles: list[dict[str, Any]] = playbook["roles"]
    verify_command: str = playbook["verify_command"]
    hash_protected_globs: list[str] = playbook["hash_protected_globs"]

    coord_parts = coord.split("::")
    coord_branch = coord_parts[3] if len(coord_parts) == 4 else "main"
    is_derivative = bool(
        playbook.get("is_derivative")
        or playbook.get("parent")
        or coord_branch != "main"
    )

    def _role_ref(role_id: str) -> str:
        return f"{coord}@{role_id}" if is_derivative else f"{agent_name}::{role_id}"

    lines: list[str] = [
        f"# Workflow Playbook: `{agent_name}` (`{coord}`)",
        "",
        f"- **Tier**: `{tier}` | **Integration Mode**: `{integration_mode}`",
        f"- **Description**: {description}",
        f"- **Supported Platforms**: `{', '.join(playbook.get('platforms', ['linux', 'darwin']))}`",
    ]
    if not playbook.get("platform_supported", True):
        plat_note = playbook.get("platform_notes") or (
            "This workflow declares platform restrictions that do not include the current host OS."
        )
        lines.append(f"- **Platform Compatibility Warning**: {plat_note}")
    elif playbook.get("platform_notes"):
        lines.append(f"- **Platform Notes**: {playbook['platform_notes']}")
    if recommended_flow:
        flow_fmt = " -> ".join(f"`{step}`" for step in recommended_flow)
        lines.append(f"- **Recommended Flow (advisory — adapt flexibly)**: {flow_fmt}")
    if notes:
        lines.append(f"- **Orchestration Notes**: {notes}")

    lines.extend(["", "## Roles & Topology", ""])
    if roles:
        for role in roles:
            ro_label = "readonly" if role["readonly"] else "read-write"
            desc = role["description"] or "(no description)"
            lines.append(
                f"- **`{_role_ref(role['id'])}`** (phase {role['phase']}, {ro_label}): {desc}"
            )
            extras: list[str] = []
            if role["skill_sources"]:
                skills_fmt = ", ".join(f"`{s}`" for s in role["skill_sources"])
                extras.append(f"skills: {skills_fmt}")
            if role["readonly_paths"]:
                ro_fmt = ", ".join(f"`{p}`" for p in role["readonly_paths"])
                extras.append(f"readonly_paths: {ro_fmt}")
            if role["hidden_paths"]:
                hid_fmt = ", ".join(f"`{p}`" for p in role["hidden_paths"])
                extras.append(f"hidden_paths: {hid_fmt}")
            if extras:
                lines.append(f"  - {' | '.join(extras)}")
    else:
        lines.append("- `(no explicit roles declared — default worker role applies)`")

    if guide_text:
        guide_heading = (
            f"## Original Workflow Guide (`{guide_source}`)"
            if guide_source
            else "## Original Workflow Guide"
        )
        lines.extend(["", guide_heading, "", guide_text])

    first_role = roles[0]["id"] if roles else "worker"
    globs_fmt = (
        ", ".join(f"`{g}`" for g in hash_protected_globs) if hash_protected_globs else "none"
    )
    verify_fmt = (
        f"`{verify_command}`"
        if verify_command
        else "(managed via `agenv verify <run_id> --json`)"
    )
    lines.extend(
        [
            "",
            "## Checkpoints & Flexible Orchestration",
            "",
            f"- **Prepare role**: `agenv prepare {_role_ref(first_role)} --target . "
            "[--run-id <run_id>] --json`",
            "- **Dispatch subagent**: invoke native `agenv-runner-ro` for `readonly: true` roles "
            "or `agenv-runner` for writable roles, passing ONLY `boot_doc_path`.",
            "- **Freeze checkpoint (multi-phase)**: `agenv freeze <run_id> --json`",
            f"- **Hash-Protected Globs**: {globs_fmt}",
            f"- **Verify Command**: {verify_fmt}",
            "- **Verify & Cleanup**: `agenv verify <run_id> --json` -> "
            "`agenv finish <run_id> --cleanup --json`",
            "",
        ]
    )
    return "\n".join(lines)


def load_workflow_playbook(
    ref: str | Path,
    *,
    recipes_dir: Path | None = None,
    agenv_home: Path | None = None,
) -> dict[str, Any]:
    """Load a recipe's workflow playbook, role topology, and orchestration checkpoints."""
    pkg_ref, role_id, _ = parse_agent_coord(ref)
    resolved_toml = resolve_recipe_ref(
        pkg_ref,
        recipes_dir=recipes_dir,
        agenv_home=agenv_home,
    )
    recipe, recipe_path = load_recipe(resolved_toml)
    if role_id is not None:
        recipe.get_role(role_id)

    from agenv.env_manager import env_name_for_recipe

    env_name = env_name_for_recipe(recipe)
    store_dir = _resolve_installed_store_dir(env_name, agenv_home=agenv_home)
    if store_dir is None and env_name != recipe.agent.name:
        store_dir = _resolve_installed_store_dir(recipe.agent.name, agenv_home=agenv_home)
    guide_source = recipe.workflow.guide.strip()
    guide_text = _resolve_workflow_guide(
        guide_source,
        recipe=recipe,
        recipe_dir=recipe_path.parent,
        store_dir=store_dir,
    )

    sorted_roles = sorted(recipe.roles, key=lambda r: (r.phase, r.id))
    roles_data = [
        {
            "id": role.id,
            "phase": role.phase,
            "readonly": role.readonly,
            "description": role.description,
            "skill_sources": list(role.skill_sources),
            "readonly_paths": list(role.readonly_paths),
            "hidden_paths": list(role.hidden_paths),
        }
        for role in sorted_roles
    ]

    is_derivative = bool(recipe.lineage.parent) or recipe.lineage.branch != "main"
    host_plat = current_host_platform()
    platforms = list(recipe.runtime.platforms)
    playbook: dict[str, Any] = {
        "coord": recipe.canonical_coord(),
        "agent_name": recipe.agent.name,
        "branch": recipe.lineage.branch,
        "parent": recipe.lineage.parent,
        "is_derivative": is_derivative,
        "tier": recipe.lineage.tier,
        "integration_mode": recipe.agent.integration_mode,
        "description": recipe.agent.description,
        "platforms": platforms,
        "requires_linux_bwrap_internal": recipe.runtime.requires_linux_bwrap_internal,
        "platform_notes": recipe.runtime.platform_notes,
        "platform_supported": host_plat in platforms,
        "recommended_flow": list(recipe.workflow.recommended_flow),
        "notes": recipe.workflow.notes,
        "guide_source": guide_source,
        "guide_text": guide_text,
        "roles": roles_data,
        "verify_command": recipe.fidelity.verify_command,
        "hash_protected_globs": list(recipe.fidelity.hash_protected_globs),
    }
    playbook["markdown"] = _format_playbook_markdown(playbook)
    return playbook

