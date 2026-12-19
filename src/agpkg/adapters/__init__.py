"""Harness adapters for compiling agpkg recipes to Claude Code, Antigravity, Codex, and dsh."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

from agpkg.errors import RecipeValidationError

if TYPE_CHECKING:
    from agpkg.adapters.base import HarnessAdapter
    from agpkg.schema import HarnessName

_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    "LEGAL_AGY_MODELS": ("agpkg.adapters.agy", "LEGAL_AGY_MODELS"),
    "LEGAL_AGY_TOOLS": ("agpkg.adapters.agy", "LEGAL_AGY_TOOLS"),
    "AntigravityAdapter": ("agpkg.adapters.agy", "AntigravityAdapter"),
    "map_agy_tools": ("agpkg.adapters.agy", "map_agy_tools"),
    "restore_agy_mcp_config": ("agpkg.adapters.agy", "restore_agy_mcp_config"),
    "HarnessAdapter": ("agpkg.adapters.base", "HarnessAdapter"),
    "MountArtifacts": ("agpkg.adapters.base", "MountArtifacts"),
    "guard_not_home_target": ("agpkg.adapters.base", "guard_not_home_target"),
    "resolve_model": ("agpkg.adapters.base", "resolve_model"),
    "resolve_prompt_source": ("agpkg.adapters.base", "resolve_prompt_source"),
    "restore_json_mcp_config": ("agpkg.adapters.base", "restore_json_mcp_config"),
    "restore_mcp_config": ("agpkg.adapters.base", "restore_mcp_config"),
    "ClaudeCodeAdapter": ("agpkg.adapters.claude", "ClaudeCodeAdapter"),
    "map_claude_tools": ("agpkg.adapters.claude", "map_claude_tools"),
    "CodexAdapter": ("agpkg.adapters.codex", "CodexAdapter"),
    "merge_codex_mcp_config": ("agpkg.adapters.codex", "merge_codex_mcp_config"),
    "render_codex_bootloader_files": ("agpkg.adapters.codex", "render_codex_bootloader_files"),
    "resolve_codex_model": ("agpkg.adapters.codex", "resolve_codex_model"),
    "restore_codex_mcp_config": ("agpkg.adapters.codex", "restore_codex_mcp_config"),
    "DshAdapter": ("agpkg.adapters.dsh", "DshAdapter"),
    "build_dsh_headless_command": ("agpkg.adapters.dsh", "build_dsh_headless_command"),
    "map_dsh_tool_plugins": ("agpkg.adapters.dsh", "map_dsh_tool_plugins"),
    "render_dsh_bootloader_files": ("agpkg.adapters.dsh", "render_dsh_bootloader_files"),
    "resolve_dsh_model": ("agpkg.adapters.dsh", "resolve_dsh_model"),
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
        from agpkg.adapters.claude import ClaudeCodeAdapter

        return ClaudeCodeAdapter()
    if harness == "agy":
        from agpkg.adapters.agy import AntigravityAdapter

        return AntigravityAdapter()
    if harness == "codex":
        from agpkg.adapters.codex import CodexAdapter

        return CodexAdapter()
    if harness == "dsh":
        from agpkg.adapters.dsh import DshAdapter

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
