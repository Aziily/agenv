"""Claude Code native subagent adapter (.claude/agents/*.md + scoped mcp.json)."""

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
from agenv.paths import write_redacted_json, write_redacted_text
from agenv.schema import Capability, HarnessName, Recipe, RunState

CLAUDE_TOOL_MAP: dict[Capability, tuple[str, ...]] = {
    "file_read": ("Read",),
    "file_write": ("Edit", "Write"),
    "search": ("Glob", "Grep"),
    "shell_exec": ("Bash",),
    "mcp": (),
}


def map_claude_tools(
    capabilities: list[Capability],
    *,
    readonly: bool = False,
    mcp_server_names: list[str] = (),
) -> list[str]:
    """Translate abstract agenv capabilities to Claude Code native tool names."""
    mapped: list[str] = []
    for cap in capabilities:
        if readonly and cap == "file_write":
            continue
        mapped.extend(CLAUDE_TOOL_MAP.get(cap, ()))
        if cap == "mcp":
            for server_name in mcp_server_names:
                mapped.append(f"mcp__{server_name}__*")
    return dedupe_preserve_order(mapped)


def _merge_project_mcp_json(
    target_root: Path,
    run_dir: Path,
    mcp_servers: dict[str, dict[str, Any]],
) -> tuple[Path, dict[str, Any], bool]:
    """Merge scoped MCP servers into <target_root>/.mcp.json without clobbering user entries."""
    project_mcp_path = target_root / ".mcp.json"
    existed = project_mcp_path.exists()
    existing_doc: dict[str, Any] = {}
    if existed:
        try:
            loaded = json.loads(project_mcp_path.read_text(encoding="utf-8"))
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
    write_redacted_json(project_mcp_path, merged_doc)

    manifest: dict[str, Any] = {
        "config_path": str(project_mcp_path),
        "existed": existed,
        "added_servers": added_servers,
        "previous_servers": previous_servers,
    }
    write_redacted_json(run_dir / "claude_mcp_restore.json", manifest)
    return project_mcp_path, manifest, not existed


class ClaudeCodeAdapter(HarnessAdapter):
    """Compile agenv recipes into Claude Code native subagent Markdown definitions."""

    harness: HarnessName = "claude"

    def __init__(self, *, write_project_mcp: bool = False) -> None:
        self.write_project_mcp = write_project_mcp

    def mount(
        self,
        recipe: Recipe,
        run_state: RunState,
        target_root: Path,
        recipe_dir: Path,
        store_dir: Path | None = None,
        shims_dir: Path | None = None,
        phase: int | None = None,
        *,
        write_project_mcp: bool | None = None,
    ) -> MountArtifacts:
        artifacts = MountArtifacts()
        roles = effective_roles(recipe, phase=phase)
        run_dir = resolve_run_dir(run_state)

        mcp_config_path: Path | None = None
        mcp_server_names = [m.name for m in recipe.mcp]
        if recipe.mcp:
            mcp_servers = build_mcp_server_entries(
                recipe,
                run_state,
                shims_dir=shims_dir,
                store_dir=store_dir,
            )
            mcp_config_path = run_dir / "mcp.json"
            write_redacted_json(mcp_config_path, {"mcpServers": mcp_servers})
            artifacts.mcp_configs.append(mcp_config_path)

            emit_project_mcp = (
                self.write_project_mcp if write_project_mcp is None else write_project_mcp
            )
            if emit_project_mcp:
                proj_path, manifest, created_new = _merge_project_mcp_json(
                    target_root,
                    run_dir,
                    mcp_servers,
                )
                artifacts.mcp_restore_manifests[str(proj_path)] = manifest
                if created_new:
                    artifacts.mcp_configs.append(proj_path)

        agents_dir = target_root / ".claude" / "agents"
        for role, explicit_role in roles:
            agent_name = format_agent_name(recipe, role, explicit_role=explicit_role)
            description = role.description.strip() or recipe.agent.description.strip()
            tools = map_claude_tools(
                role.allowed_tools,
                readonly=role.readonly,
                mcp_server_names=mcp_server_names,
            )
            tier = role.model_tier or recipe.harness.model_tier
            model = resolve_model(tier, "claude", run_state.model_profile)
            max_turns = role.max_turns or recipe.harness.max_turns

            frontmatter_fields: dict[str, Any] = {
                "name": agent_name,
                "description": description,
                "tools": ", ".join(tools),
                "model": model,
                "maxTurns": max_turns,
            }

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

            agent_path = agents_dir / f"{agent_name}.md"
            write_redacted_text(agent_path, rendered)
            artifacts.generated_files.append(agent_path)
            artifacts.agent_names.append(agent_name)

        return artifacts
