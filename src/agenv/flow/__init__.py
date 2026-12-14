"""Declarative composable Flow IR, FlowRef grammar, FLOW.md parser, and canonical formatter."""

from __future__ import annotations

import importlib
from typing import Any

_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    "detect_flow_cycles": ("agenv.flow.parser", "detect_flow_cycles"),
    "format_flow_md": ("agenv.flow.parser", "format_flow_md"),
    "load_flow_md": ("agenv.flow.parser", "load_flow_md"),
    "parse_flow_md": ("agenv.flow.parser", "parse_flow_md"),
    "FLOW_SCHEMA_VERSION": ("agenv.flow.schema", "FLOW_SCHEMA_VERSION"),
    "KNOWN_PROVENANCE_KINDS": ("agenv.flow.schema", "KNOWN_PROVENANCE_KINDS"),
    "VALID_GATE_OPS": ("agenv.flow.schema", "VALID_GATE_OPS"),
    "VALID_HARNESSES": ("agenv.flow.schema", "VALID_HARNESSES"),
    "VALID_HOOK_TRIGGERS": ("agenv.flow.schema", "VALID_HOOK_TRIGGERS"),
    "VALID_PRIMITIVES": ("agenv.flow.schema", "VALID_PRIMITIVES"),
    "VALID_TOOL_KINDS": ("agenv.flow.schema", "VALID_TOOL_KINDS"),
    "AgentStep": ("agenv.flow.schema", "AgentStep"),
    "ChainStep": ("agenv.flow.schema", "ChainStep"),
    "ConditionCombinator": ("agenv.flow.schema", "ConditionCombinator"),
    "ConditionSpec": ("agenv.flow.schema", "ConditionSpec"),
    "FlowDocument": ("agenv.flow.schema", "FlowDocument"),
    "FlowRef": ("agenv.flow.schema", "FlowRef"),
    "FlowStep": ("agenv.flow.schema", "FlowStep"),
    "GateOp": ("agenv.flow.schema", "GateOp"),
    "GateStep": ("agenv.flow.schema", "GateStep"),
    "HookSpec": ("agenv.flow.schema", "HookSpec"),
    "HookTrigger": ("agenv.flow.schema", "HookTrigger"),
    "LoopStep": ("agenv.flow.schema", "LoopStep"),
    "PrimitiveKind": ("agenv.flow.schema", "PrimitiveKind"),
    "ToolKind": ("agenv.flow.schema", "ToolKind"),
    "WorkflowStep": ("agenv.flow.schema", "WorkflowStep"),
    "parse_condition": ("agenv.flow.schema", "parse_condition"),
    "parse_flow_ref": ("agenv.flow.schema", "parse_flow_ref"),
    "resolve_flow_ref": ("agenv.flow.schema", "resolve_flow_ref"),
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
    "AgentStep",
    "ChainStep",
    "ConditionCombinator",
    "ConditionSpec",
    "FLOW_SCHEMA_VERSION",
    "FlowDocument",
    "FlowRef",
    "FlowStep",
    "GateOp",
    "GateStep",
    "HookSpec",
    "HookTrigger",
    "KNOWN_PROVENANCE_KINDS",
    "LoopStep",
    "PrimitiveKind",
    "ToolKind",
    "VALID_GATE_OPS",
    "VALID_HARNESSES",
    "VALID_HOOK_TRIGGERS",
    "VALID_PRIMITIVES",
    "VALID_TOOL_KINDS",
    "WorkflowStep",
    "detect_flow_cycles",
    "format_flow_md",
    "load_flow_md",
    "parse_condition",
    "parse_flow_md",
    "parse_flow_ref",
    "resolve_flow_ref",
]
