"""Antigravity (agy) native subagent adapter (.agents/agents/<name>/agent.md + MCP config)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from agenv.adapters.base import (
    HarnessAdapter,
    MountArtifacts,
    build_mcp_server_entries,
    build_system_prompt_body,
    dedupe_preserve_order,
    effective_roles,
    format_agent_name,
    render_yaml_frontmatter,
    resolve_model,
    resolve_run_dir,
)
from agenv.errors import RecipeValidationError
from agenv.paths import write_redacted_json, write_redacted_text
from agenv.schema import Capability, HarnessName, Recipe, RunState

# Strictly verified legal Antigravity (agy) subagent tool names.
# NEVER emit `view_file` or other unverified tool names: unknown tools cause agy subagents to hang.
LEGAL_AGY_TOOLS: frozenset[str] = frozenset(
    {
        "read_file",
        "edit_file",
        "write_file",
        "run_command",
        "send_message",
    }
)

LEGAL_AGY_MODELS: frozenset[str] = frozenset({"inherit", "flash", "pro"})

AGY_TOOL_MAP: dict[Capability, tuple[str, ...]] = {
    "file_read": ("read_file",),
    "file_write": ("edit_file", "write_file"),
    "search": ("read_file", "run_command"),
    "shell_exec": ("run_command",),
    "mcp": (),
}


def map_agy_tools(
    capabilities: list[Capability],
    *,
    readonly: bool = False,
) -> list[str]:
    """Translate abstract capabilities into ONLY verified legal agy tool names."""
    mapped: list[str] = []
    for cap in capabilities:
        if readonly and cap == "file_write":
            continue
        mapped.extend(AGY_TOOL_MAP.get(cap, ()))

    # Always include send_message so the agy subagent can report back cleanly.
    mapped.append("send_message")
    tools = dedupe_preserve_order(mapped)

    illegal = [tool for tool in tools if tool not in LEGAL_AGY_TOOLS]
    if illegal:
        raise RecipeValidationError(
            f"Illegal Antigravity tool name(s) produced: {illegal!r}"
        )
    return tools


def merge_agy_mcp_config(
    target_root: Path,
    run_dir: Path,
    mcp_servers: dict[str, dict[str, Any]],
) -> tuple[Path, dict[str, Any], bool]:
    """Merge scoped MCP entries into <target_root>/.agents/mcp_config.json safely.

    Pre-existing user servers are preserved and a restore manifest is written to
    ``run_dir / "agy_mcp_restore.json"`` so cleanup never destroys pre-existing user config.
    """
    mcp_config_path = target_root / ".agents" / "mcp_config.json"
    existed = mcp_config_path.exists()
    existing_doc: dict[str, Any] = {}
    if existed:
        try:
            loaded = json.loads(mcp_config_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                existing_doc = loaded
        except json.JSONDecodeError:
            existing_doc = {}

    existing_servers = dict(existing_doc.get("mcpServers", {}))
    previous_servers: dict[str, Any] = {}
    added_servers: list[str] = []

    for name, cfg in mcp_servers.items():
        if name in existing_servers:
            previous_servers[name] = existing_servers[name]
        else:
            added_servers.append(name)
        existing_servers[name] = cfg

    merged_doc = dict(existing_doc)
    merged_doc["mcpServers"] = existing_servers
    write_redacted_json(mcp_config_path, merged_doc)

    manifest: dict[str, Any] = {
        "config_path": str(mcp_config_path),
        "existed": existed,
        "added_servers": added_servers,
        "previous_servers": previous_servers,
    }
    write_redacted_json(run_dir / "agy_mcp_restore.json", manifest)
    return mcp_config_path, manifest, not existed


def restore_agy_mcp_config(manifest_or_path: dict[str, Any] | Path) -> bool:
    """Restore or remove <target_root>/.agents/mcp_config.json using its restore manifest."""
    if isinstance(manifest_or_path, Path):
        if not manifest_or_path.is_file():
            return False
        manifest = json.loads(manifest_or_path.read_text(encoding="utf-8"))
    else:
        manifest = manifest_or_path

    config_path = Path(manifest["config_path"])
    existed = bool(manifest.get("existed", False))
    if not existed:
        if config_path.exists():
            config_path.unlink()
            return True
        return False

    if not config_path.is_file():
        return False

    current_doc = json.loads(config_path.read_text(encoding="utf-8"))
    if not isinstance(current_doc, dict):
        return False

    servers = dict(current_doc.get("mcpServers", {}))
    for name in manifest.get("added_servers", []):
        servers.pop(name, None)
    for name, prev_cfg in manifest.get("previous_servers", {}).items():
        servers[name] = prev_cfg

    current_doc["mcpServers"] = servers
    write_redacted_json(config_path, current_doc)
    return True


class AntigravityAdapter(HarnessAdapter):
    """Compile agenv recipes into Antigravity (agy) native subagent definitions."""

    harness: HarnessName = "agy"

    def mount(
        self,
        recipe: Recipe,
        run_state: RunState,
        target_root: Path,
        recipe_dir: Path,
        store_dir: Path | None = None,
        shims_dir: Path | None = None,
        phase: int | None = None,
    ) -> MountArtifacts:
        artifacts = MountArtifacts()
        roles = effective_roles(recipe, phase=phase)
        run_dir = resolve_run_dir(run_state)

        mcp_servers: dict[str, dict[str, Any]] = {}
        mcp_config_path: Path | None = None
        if recipe.mcp:
            mcp_servers = build_mcp_server_entries(
                recipe,
                run_state,
                shims_dir=shims_dir,
                store_dir=store_dir,
            )
            mcp_config_path, manifest, created_new = merge_agy_mcp_config(
                target_root,
                run_dir,
                mcp_servers,
            )
            artifacts.mcp_restore_manifests[str(mcp_config_path)] = manifest
            if created_new:
                artifacts.mcp_configs.append(mcp_config_path)

        agents_root = target_root / ".agents" / "agents"
        for role, explicit_role in roles:
            agent_name = format_agent_name(recipe, role, explicit_role=explicit_role)
            description = role.description.strip() or recipe.agent.description.strip()
            tools = map_agy_tools(role.allowed_tools, readonly=role.readonly)
            tier = role.model_tier or recipe.harness.model_tier
            model = resolve_model(tier, "agy", run_state.model_profile)
            if model not in LEGAL_AGY_MODELS:
                valid_models = sorted(LEGAL_AGY_MODELS)
                raise RecipeValidationError(
                    f"Illegal Antigravity model {model!r}; expected one of {valid_models}"
                )

            frontmatter_fields: dict[str, Any] = {
                "name": agent_name,
                "description": description,
                "tools": tools,
                "subagent": True,
                "mainAgent": False,
                "model": model,
                "commandExecutionPolicy": "sandbox",
                "skills": [],
            }
            if mcp_servers:
                frontmatter_fields["mcpServers"] = mcp_servers

            frontmatter = render_yaml_frontmatter(frontmatter_fields)
            body = build_system_prompt_body(
                recipe=recipe,
                role=role,
                run_state=run_state,
                recipe_dir=recipe_dir,
                store_dir=store_dir,
                shims_dir=shims_dir,
                mcp_config_path=mcp_config_path,
            )
            rendered = f"{frontmatter}\n\n{body}"

            agent_path = agents_root / agent_name / "agent.md"
            write_redacted_text(agent_path, rendered)
            artifacts.generated_files.append(agent_path)
            artifacts.agent_names.append(agent_name)

        return artifacts
