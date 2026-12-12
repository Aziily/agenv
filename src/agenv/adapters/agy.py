"""Antigravity (agy) native subagent adapter (.agents/agents/<name>/agent.md + MCP config)."""

from __future__ import annotations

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
    guard_not_home_target,
    merge_mcp_json_config,
    render_yaml_frontmatter,
    resolve_model,
    resolve_run_dir,
    restore_json_mcp_config,
)
from agenv.errors import RecipeValidationError
from agenv.paths import write_redacted_text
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
    has_shell_exec = "shell_exec" in capabilities
    mapped: list[str] = []
    for cap in capabilities:
        if readonly and cap == "file_write":
            continue
        if readonly and cap == "search" and not has_shell_exec:
            mapped.append("read_file")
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
    """Merge scoped MCP entries into <target_root>/.agents/mcp_config.json safely."""
    return merge_mcp_json_config(
        target_root / ".agents" / "mcp_config.json",
        run_dir / "agy_mcp_restore.json",
        mcp_servers,
    )


def restore_agy_mcp_config(manifest_or_path: dict[str, Any] | Path) -> bool:
    """Restore or remove <target_root>/.agents/mcp_config.json using its restore manifest."""
    return restore_json_mcp_config(manifest_or_path)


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
        target_root = guard_not_home_target(target_root)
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
            model = resolve_model(
                tier,
                "agy",
                run_state.model_profile,
                agenv_home=run_dir.parent.parent,
            )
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
