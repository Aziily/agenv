"""Local protocol bridges for agent harnesses (Responses API & Gemini REST -> Chat Completions)."""

from __future__ import annotations

import importlib
from typing import Any

_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    "GeminiBridgeConfig": ("agenv.bridges.gemini_proxy", "GeminiBridgeConfig"),
    "GeminiToChatBridge": ("agenv.bridges.gemini_proxy", "GeminiToChatBridge"),
    "normalize_gemini_schema": ("agenv.bridges.gemini_proxy", "normalize_gemini_schema"),
    "parse_gemini_endpoint_path": ("agenv.bridges.gemini_proxy", "parse_gemini_endpoint_path"),
    "run_gemini_bridge": ("agenv.bridges.gemini_proxy", "run_gemini_bridge"),
    "translate_chat_response_to_gemini": (
        "agenv.bridges.gemini_proxy",
        "translate_chat_response_to_gemini",
    ),
    "translate_gemini_request_to_chat": (
        "agenv.bridges.gemini_proxy",
        "translate_gemini_request_to_chat",
    ),
    "translate_gemini_tools_to_openai": (
        "agenv.bridges.gemini_proxy",
        "translate_gemini_tools_to_openai",
    ),
    "ResponsesToChatBridge": ("agenv.bridges.responses_proxy", "ResponsesToChatBridge"),
    "render_codex_bridge_config_toml": (
        "agenv.bridges.responses_proxy",
        "render_codex_bridge_config_toml",
    ),
    "run_responses_bridge": ("agenv.bridges.responses_proxy", "run_responses_bridge"),
    "translate_chat_response_to_responses": (
        "agenv.bridges.responses_proxy",
        "translate_chat_response_to_responses",
    ),
    "translate_responses_request_to_chat": (
        "agenv.bridges.responses_proxy",
        "translate_responses_request_to_chat",
    ),
}


def __getattr__(name: str) -> Any:
    spec = _LAZY_EXPORTS.get(name)
    if spec is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    mod_name, attr_name = spec
    value = getattr(importlib.import_module(mod_name), attr_name)
    globals()[name] = value
    return value

__all__ = [
    "GeminiBridgeConfig",
    "GeminiToChatBridge",
    "ResponsesToChatBridge",
    "normalize_gemini_schema",
    "parse_gemini_endpoint_path",
    "render_codex_bridge_config_toml",
    "run_gemini_bridge",
    "run_responses_bridge",
    "translate_chat_response_to_gemini",
    "translate_chat_response_to_responses",
    "translate_gemini_request_to_chat",
    "translate_gemini_tools_to_openai",
    "translate_responses_request_to_chat",
]
