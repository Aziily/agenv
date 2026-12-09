"""Harness adapters for compiling agenv recipes to Claude Code and Antigravity (agy)."""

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
    resolve_model,
    resolve_prompt_source,
)
from agenv.adapters.claude import ClaudeCodeAdapter, map_claude_tools
from agenv.errors import RecipeValidationError
from agenv.schema import HarnessName


def get_adapter(harness: HarnessName) -> HarnessAdapter:
    """Return the HarnessAdapter instance for the requested harness."""
    if harness == "claude":
        return ClaudeCodeAdapter()
    if harness == "agy":
        return AntigravityAdapter()
    raise RecipeValidationError(f"Unsupported harness: {harness!r}")


__all__ = [
    "AntigravityAdapter",
    "ClaudeCodeAdapter",
    "HarnessAdapter",
    "LEGAL_AGY_MODELS",
    "LEGAL_AGY_TOOLS",
    "MountArtifacts",
    "get_adapter",
    "map_agy_tools",
    "map_claude_tools",
    "resolve_model",
    "resolve_prompt_source",
    "restore_agy_mcp_config",
]
