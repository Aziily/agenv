"""Declarative agenv.toml Schema v1 and run lifecycle Pydantic models."""

from __future__ import annotations

import re
import tomllib
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from agenv.errors import RecipeValidationError

SHA40_RE = re.compile(r"^[0-9a-fA-F]{40}$")
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")

Capability = Literal["file_read", "file_write", "shell_exec", "search", "mcp"]
IntegrationMode = Literal[
    "native_subagent",
    "mcp_orchestrated",
    "multi_phase_subagent",
    "external_orchestrator",
    "hybrid",
]
WorkspaceMode = Literal["git-worktree", "ro-snapshot", "dedicated-dir"]
SandboxMode = Literal["none", "bwrap", "docker"]
ModelTier = Literal["fast", "balanced", "strong"]
HarnessName = Literal["claude", "agy"]


class RunStatus(StrEnum):
    """Standard 5-stage run lifecycle (SPEC.md Section 3.2)."""

    PREPARED = "PREPARED"
    RUNNING = "RUNNING"
    VERIFYING = "VERIFYING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CLEANED = "CLEANED"


class AgentMeta(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    version: str = "0.1.0"
    description: str
    upstream_repo: str = ""
    upstream_ref: str = ""
    integration_mode: IntegrationMode = "native_subagent"

    @field_validator("name")
    @classmethod
    def _validate_name(cls, v: str) -> str:
        if not NAME_RE.match(v):
            raise ValueError(
                f"Invalid agent name {v!r}: must match ^[a-z0-9][a-z0-9_-]{{0,63}}$"
            )
        return v

    @model_validator(mode="after")
    def _validate_upstream_ref(self) -> AgentMeta:
        # Remote GitHub/HTTPS upstream repos must pin a 40-char commit SHA.
        if self.upstream_repo.startswith(("http://", "https://", "git@")) and not SHA40_RE.match(
            self.upstream_ref
        ):
            raise ValueError(
                "Production recipes with remote upstream_repo must pin a 40-char commit SHA "
                f"in upstream_ref (got {self.upstream_ref!r})"
            )
        return self


class RuntimeSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    python: str = ">=3.11"
    node: str | None = None
    system_bins: list[str] = Field(default_factory=lambda: ["git"])
    install_steps: list[str] = Field(default_factory=list)
    shims: list[str] = Field(default_factory=list)
    env_passthrough: list[str] = Field(default_factory=list)


class IsolationSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    workspace_mode: WorkspaceMode = "git-worktree"
    sandbox: SandboxMode = "bwrap"
    readonly_paths: list[str] = Field(default_factory=list)
    hidden_paths: list[str] = Field(default_factory=list)
    extra_expose_paths: list[str] = Field(default_factory=list)
    gpu_passthrough: bool = False


class FidelitySpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    hash_protected_globs: list[str] = Field(default_factory=list)
    verify_command: str = ""
    cleanup_command: str = ""
    preserve_roles: bool = True


class HarnessSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    capabilities: list[Capability] = Field(
        default_factory=lambda: ["file_read", "file_write", "shell_exec", "search"]
    )
    isolate_parent_context: bool = True
    model_tier: ModelTier = "balanced"
    max_turns: int = Field(default=40, ge=1, le=500)


class McpServerSpec(BaseModel):
    """Optional scoped MCP server configuration (used by mcp_orchestrated recipes)."""

    model_config = ConfigDict(extra="forbid")

    name: str
    command: str
    args: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)
    startup_timeout_s: float = Field(default=15.0, gt=0)


class RoleSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    description: str = ""
    prompt_source: str
    readonly: bool = False
    readonly_paths: list[str] = Field(default_factory=list)
    hidden_paths: list[str] = Field(default_factory=list)
    allowed_tools: list[Capability] = Field(
        default_factory=lambda: ["file_read", "file_write", "shell_exec"]
    )
    phase: int = Field(default=1, ge=1)
    model_tier: ModelTier | None = None
    max_turns: int | None = Field(default=None, ge=1, le=500)
    skill_sources: list[str] = Field(default_factory=list)

    @field_validator("id")
    @classmethod
    def _validate_id(cls, v: str) -> str:
        if not NAME_RE.match(v):
            raise ValueError(f"Invalid role id {v!r}")
        return v


class Recipe(BaseModel):
    """Top-level parsed representation of recipes/<name>/agenv.toml (Schema v1)."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0"] = "1.0"
    agent: AgentMeta
    runtime: RuntimeSpec = Field(default_factory=RuntimeSpec)
    isolation: IsolationSpec = Field(default_factory=IsolationSpec)
    fidelity: FidelitySpec = Field(default_factory=FidelitySpec)
    harness: HarnessSpec = Field(default_factory=HarnessSpec)
    mcp: list[McpServerSpec] = Field(default_factory=list)
    roles: list[RoleSpec] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_roles(self) -> Recipe:
        seen: set[str] = set()
        for role in self.roles:
            if role.id in seen:
                raise ValueError(f"Duplicate role id {role.id!r}")
            seen.add(role.id)
        return self

    def role_ids(self) -> list[str]:
        return [role.id for role in self.roles]

    def get_role(self, role_id: str) -> RoleSpec:
        for role in self.roles:
            if role.id == role_id:
                return role
        available = ", ".join(self.role_ids()) or "none"
        raise RecipeValidationError(
            f"Unknown role {role_id!r} for agent {self.agent.name!r} (available: {available})"
        )


class EnvMetadata(BaseModel):
    """Persisted metadata for an installed environment under $AGENV_HOME/envs/<name>/env.json."""

    name: str
    version: str
    recipe_path: str
    upstream_repo: str = ""
    upstream_ref: str = ""
    store_dir: str | None = None
    env_dir: str
    venv_dir: str | None = None
    shims_dir: str
    shims: list[str] = Field(default_factory=list)
    installed_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())


class FreezeManifest(BaseModel):
    """SHA-256 snapshot of protected paths captured at PREPARED / freeze time."""

    created_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())
    globs: list[str] = Field(default_factory=list)
    protected_dirs: list[str] = Field(default_factory=list)
    files: dict[str, str] = Field(default_factory=dict)


class VerifyResult(BaseModel):
    """Structured output of deterministic agenv verify."""

    run_id: str
    ok: bool
    status: Literal["PASS", "FAIL_TAMPERED", "FAIL_VERIFY_CMD", "FAIL_ERROR"]
    tampered_files: list[str] = Field(default_factory=list)
    missing_files: list[str] = Field(default_factory=list)
    unexpected_files: list[str] = Field(default_factory=list)
    verify_command: str = ""
    verify_returncode: int | None = None
    verify_stdout: str = ""
    verify_stderr: str = ""
    diff_path: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)
    verified_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())


class RunState(BaseModel):
    """Persisted state machine record under $AGENV_HOME/runs/<run_id>/state.json."""

    run_id: str
    agent_name: str
    recipe_path: str
    status: RunStatus = RunStatus.PREPARED
    harness: list[HarnessName] = Field(default_factory=list)
    model_profile: str = "default"
    mode: Literal["static", "bootloader"] = "static"
    target_repo: str
    workspace_dir: str
    workspace_mode: WorkspaceMode
    worktree_branch: str | None = None
    sandbox: SandboxMode = "bwrap"
    readonly_paths: list[str] = Field(default_factory=list)
    hidden_paths: list[str] = Field(default_factory=list)
    extra_expose_paths: list[str] = Field(default_factory=list)
    frozen_manifest_path: str | None = None
    boot_doc_path: str | None = None
    generated_files: list[str] = Field(default_factory=list)
    mcp_configs: list[str] = Field(default_factory=list)
    background_pids: list[int] = Field(default_factory=list)
    audit_log_path: str
    report_path: str | None = None
    created_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())
    updated_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())
    active_phase: int = 1
    metadata: dict[str, Any] = Field(default_factory=dict)


def parse_agent_ref(ref: str | Path) -> tuple[str, str | None]:
    """Parse '<pkg>::<role>' into (pkg_ref, role_id), or (ref, None) if unscoped."""
    raw = str(ref)
    if "::" not in raw:
        return raw, None
    pkg_part, role_part = raw.rsplit("::", 1)
    pkg_clean = pkg_part.strip()
    role_clean = role_part.strip()
    if not pkg_clean or not role_clean:
        raise RecipeValidationError(
            f"Invalid hierarchical agent ref {raw!r}: expected '<pkg>::<role>'"
        )
    if not NAME_RE.match(role_clean):
        raise RecipeValidationError(
            f"Invalid role segment {role_clean!r} in {raw!r}: must match {NAME_RE.pattern}"
        )
    return pkg_clean, role_clean


def resolve_recipe_path(name_or_path: str | Path, recipes_dir: Path | None = None) -> Path:
    """Resolve a recipe name (e.g. 'smoke-refactor') or file/dir path to agenv.toml."""
    candidate = Path(name_or_path)
    if candidate.is_file():
        return candidate.resolve()
    if candidate.is_dir() and (candidate / "agenv.toml").is_file():
        return (candidate / "agenv.toml").resolve()

    search_roots: list[Path] = []
    if recipes_dir is not None:
        search_roots.append(recipes_dir)
    # Default repo-local recipes/ directory
    repo_recipes = Path(__file__).resolve().parents[2] / "recipes"
    if repo_recipes not in search_roots:
        search_roots.append(repo_recipes)
    cwd_recipes = Path.cwd() / "recipes"
    if cwd_recipes not in search_roots:
        search_roots.append(cwd_recipes)

    for root in search_roots:
        toml_path = root / str(name_or_path) / "agenv.toml"
        if toml_path.is_file():
            return toml_path.resolve()

    raise RecipeValidationError(f"Recipe not found: {name_or_path!r}")


def load_recipe(name_or_path: str | Path, recipes_dir: Path | None = None) -> tuple[Recipe, Path]:
    """Load and validate an agenv.toml file against Schema v1."""
    toml_path = resolve_recipe_path(name_or_path, recipes_dir=recipes_dir)
    try:
        raw = tomllib.loads(toml_path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise RecipeValidationError(f"Failed to parse TOML {toml_path}: {exc}") from exc

    try:
        recipe = Recipe.model_validate(raw)
    except ValidationError as exc:
        raise RecipeValidationError(f"Schema validation failed for {toml_path}:\n{exc}") from exc

    return recipe, toml_path
