"""Claude Code native subagent adapter (.claude/agents/*.md + scoped mcp.json)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from agpkg.adapters.base import (
    HarnessAdapter,
    MountArtifacts,
    build_mcp_server_entries,
    build_system_prompt_body,
    dedupe_preserve_order,
    effective_roles,
    format_agent_name,
    guard_not_home_target,
    merge_mcp_json_config,
    render_yaml_frontmatter,
    resolve_model,
    resolve_run_dir,
)
from agpkg.paths import write_redacted_json, write_redacted_text
from agpkg.schema import Capability, HarnessName, Recipe, RunState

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
    """Translate abstract agpkg capabilities to Claude Code native tool names."""
    mapped: list[str] = []
    for cap in capabilities:
        if readonly and cap == "file_write":
            continue
        mapped.extend(CLAUDE_TOOL_MAP.get(cap, ()))
        if cap == "mcp":
            for server_name in mcp_server_names:
                mapped.append(f"mcp__{server_name}__*")
    return dedupe_preserve_order(mapped)


class ClaudeCodeAdapter(HarnessAdapter):
    """Compile agpkg recipes into Claude Code native subagent Markdown definitions."""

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
        target_root = guard_not_home_target(target_root)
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
                proj_path, manifest, created_new = merge_mcp_json_config(
                    target_root / ".mcp.json",
                    run_dir / "claude_mcp_restore.json",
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
            model = resolve_model(
                tier,
                "claude",
                run_state.model_profile,
                agpkg_home=run_dir.parent.parent,
            )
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
