"""Harness adapters for compiling agenv recipes to Claude Code, Antigravity, Codex, and dsh."""

from __future__ import annotations

from agenv.adapters.agy import (
    LEGAL_AGY_MODELS,
    LEGAL_AGY_TOOLS,
    AntigravityAdapter,
    map_agy_tools,
    restore_agy_mcp_config,
)
from agenv.adapters.base import (
    HarnessAdapter,
    MountArtifacts,
    guard_not_home_target,
    resolve_model,
    resolve_prompt_source,
    restore_json_mcp_config,
    restore_mcp_config,
)
from agenv.adapters.claude import ClaudeCodeAdapter, map_claude_tools
from agenv.adapters.codex import (
    CodexAdapter,
    merge_codex_mcp_config,
    render_codex_bootloader_files,
    resolve_codex_model,
    restore_codex_mcp_config,
)
from agenv.adapters.dsh import (
    DshAdapter,
    build_dsh_headless_command,
    map_dsh_tool_plugins,
    render_dsh_bootloader_files,
    resolve_dsh_model,
)
from agenv.errors import RecipeValidationError
from agenv.schema import HarnessName


def get_adapter(harness: HarnessName) -> HarnessAdapter:
    """Return the HarnessAdapter instance for the requested harness."""
    if harness == "claude":
        return ClaudeCodeAdapter()
    if harness == "agy":
        return AntigravityAdapter()
    if harness == "codex":
        return CodexAdapter()
    if harness == "dsh":
        return DshAdapter()
    raise RecipeValidationError(f"Unsupported harness: {harness!r}")


__all__ = [
    "AntigravityAdapter",
    "ClaudeCodeAdapter",
    "CodexAdapter",
    "DshAdapter",
    "HarnessAdapter",
    "LEGAL_AGY_MODELS",
    "LEGAL_AGY_TOOLS",
    "MountArtifacts",
    "build_dsh_headless_command",
    "get_adapter",
    "guard_not_home_target",
    "map_agy_tools",
    "map_claude_tools",
    "map_dsh_tool_plugins",
    "merge_codex_mcp_config",
    "render_codex_bootloader_files",
    "render_dsh_bootloader_files",
    "resolve_codex_model",
    "resolve_dsh_model",
    "resolve_model",
    "resolve_prompt_source",
    "restore_agy_mcp_config",
    "restore_codex_mcp_config",
    "restore_json_mcp_config",
    "restore_mcp_config",
]
