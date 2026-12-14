"""Harness adapters for compiling agenv recipes to Claude Code, Antigravity, Codex, and dsh."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

from agenv.errors import RecipeValidationError

if TYPE_CHECKING:
    from agenv.adapters.base import HarnessAdapter
    from agenv.schema import HarnessName

_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    "LEGAL_AGY_MODELS": ("agenv.adapters.agy", "LEGAL_AGY_MODELS"),
    "LEGAL_AGY_TOOLS": ("agenv.adapters.agy", "LEGAL_AGY_TOOLS"),
    "AntigravityAdapter": ("agenv.adapters.agy", "AntigravityAdapter"),
    "map_agy_tools": ("agenv.adapters.agy", "map_agy_tools"),
    "restore_agy_mcp_config": ("agenv.adapters.agy", "restore_agy_mcp_config"),
    "HarnessAdapter": ("agenv.adapters.base", "HarnessAdapter"),
    "MountArtifacts": ("agenv.adapters.base", "MountArtifacts"),
    "guard_not_home_target": ("agenv.adapters.base", "guard_not_home_target"),
    "resolve_model": ("agenv.adapters.base", "resolve_model"),
    "resolve_prompt_source": ("agenv.adapters.base", "resolve_prompt_source"),
    "restore_json_mcp_config": ("agenv.adapters.base", "restore_json_mcp_config"),
    "restore_mcp_config": ("agenv.adapters.base", "restore_mcp_config"),
    "ClaudeCodeAdapter": ("agenv.adapters.claude", "ClaudeCodeAdapter"),
    "map_claude_tools": ("agenv.adapters.claude", "map_claude_tools"),
    "CodexAdapter": ("agenv.adapters.codex", "CodexAdapter"),
    "merge_codex_mcp_config": ("agenv.adapters.codex", "merge_codex_mcp_config"),
    "render_codex_bootloader_files": ("agenv.adapters.codex", "render_codex_bootloader_files"),
    "resolve_codex_model": ("agenv.adapters.codex", "resolve_codex_model"),
    "restore_codex_mcp_config": ("agenv.adapters.codex", "restore_codex_mcp_config"),
    "DshAdapter": ("agenv.adapters.dsh", "DshAdapter"),
    "build_dsh_headless_command": ("agenv.adapters.dsh", "build_dsh_headless_command"),
    "map_dsh_tool_plugins": ("agenv.adapters.dsh", "map_dsh_tool_plugins"),
    "render_dsh_bootloader_files": ("agenv.adapters.dsh", "render_dsh_bootloader_files"),
    "resolve_dsh_model": ("agenv.adapters.dsh", "resolve_dsh_model"),
}


def __getattr__(name: str) -> Any:
    spec = _LAZY_EXPORTS.get(name)
    if spec is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    mod_name, attr_name = spec
    value = getattr(importlib.import_module(mod_name), attr_name)
    globals()[name] = value
    return value


def get_adapter(harness: HarnessName) -> HarnessAdapter:
    """Return the HarnessAdapter instance for the requested harness."""
    if harness == "claude":
        from agenv.adapters.claude import ClaudeCodeAdapter

        return ClaudeCodeAdapter()
    if harness == "agy":
        from agenv.adapters.agy import AntigravityAdapter

        return AntigravityAdapter()
    if harness == "codex":
        from agenv.adapters.codex import CodexAdapter

        return CodexAdapter()
    if harness == "dsh":
        from agenv.adapters.dsh import DshAdapter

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
