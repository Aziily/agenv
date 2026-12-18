"""Unit tests for Flow IR schema, FlowRef provenance resolution, FLOW.md parser, and round-trip."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agenv.errors import RecipeValidationError
from agenv.flow import (
    AgentStep,
    ChainStep,
    FlowDocument,
    GateStep,
    HookSpec,
    LoopStep,
    WorkflowStep,
    detect_flow_cycles,
    format_flow_md,
    load_flow_md,
    parse_condition,
    parse_flow_md,
    parse_flow_ref,
    resolve_flow_ref,
)

SAMPLE_FLOW = (
    "---\n"
    "agenv_flow: 1\n"
    "name: dev-ship-loop\n"
    "provenance: flow::local::dev-ship-loop::main\n"
    "harnesses: [claude, agy, codex, dsh]\n"
    "---\n\n"
    "# dev-ship-loop\n\n"
    "> Plan, freeze tests, iterate code/debug, and run optimization & review hooks.\n\n"
    "## Flow\n"
    "1. `[agent] plan::local::brainstorm::main`\n"
    "2. `[tool] gate::freeze(tests/**)`\n"
    "3. `[tool] loop` (max=5, until: `pytest passes AND zero critical review findings`):\n"
    "   - `[agent] build::local::coder::main`\n"
    "   - `[agent] build::local::debugger::main` (when: `tests_failed`)\n"
    "4. `[agent] verify::local::verifier::main` -> `[tool] gate::verify`\n\n"
    "## Hooks\n"
    "- **large-diff-audit** `[tool] hook` (on: `after_loop_iter`, "
    "when: `diff_lines >= 120 OR main_agent: architecture feels over-engineered or duplicated`"
    "): run `[workflow] optimize::dagroup-pku::researchboost::main` "
    "-> `[workflow] optimize::nvlabs::nanolize::main` "
    "-> `[workflow] verify::local::deep-code-review::main`\n"
)


def test_flow_ref_parsing_provenance_gates_and_invalid_rejections() -> None:
    # 4-level canonical coordinates + role + compact forms
    for canonical, prim, kind, name, role, compact in (
        (
            "[workflow] optimize::dagroup-pku::researchboost::main",
            "workflow",
            "optimize",
            "researchboost",
            None,
            "[workflow] optimize::researchboost",
        ),
        (
            "[agent] verify::local::deep-code-review::main@reviewer",
            "agent",
            "verify",
            "deep-code-review",
            "reviewer",
            "[agent] verify::deep-code-review@reviewer",
        ),
        (
            "[agent] build::local::coder::main",
            "agent",
            "build",
            "coder",
            None,
            "[agent] build::coder",
        ),
    ):
        ref = parse_flow_ref(canonical)
        assert (ref.primitive, ref.provenance_kind, ref.name, ref.role) == (prim, kind, name, role)
        assert ref.canonical == canonical and ref.compact == compact

    # Short forms & nested flow path
    assert parse_flow_ref("[agent] brainstorm").target == "brainstorm"
    assert parse_flow_ref("[workflow] optimize::researchboost").provenance_kind == "optimize"
    nested = parse_flow_ref("[workflow] ./sub.flow.md")
    assert nested.is_nested_flow is True and nested.nested_flow_path == "./sub.flow.md"


def test_flow_ref_gate_normalization() -> None:
    g1 = parse_flow_ref("[tool] gate::freeze(tests/**,bench/**)")
    assert g1 == parse_flow_ref("[tool] freeze(tests/**,bench/**)")
    assert g1.gate_args == ["tests/**", "bench/**"]
    for op in ("freeze", "verify", "checkpoint", "rollback"):
        assert parse_flow_ref(f"[tool] gate::{op}") == parse_flow_ref(f"[tool] {op}")


def test_flow_ref_rejects_invalid_and_legacy_forms() -> None:
    for bad in (
        "",
        "brainstorm",
        "[tool] gate::deploy",
        "[tool] gate::freeze()",
        "[tool] gate::freeze(../secrets/**)",
        "[tool] gate::freeze(/etc/passwd)",
        "[tool] mcp::filesystem",
        "[gate] verify",
        "agent:brainstorm",
        "gate:verify",
        "[agent] a::b::c",
        "[agent] Bad Name",
        "[agent] deep-code-review@",
        "[agent] ./sub.flow.md",
        "[workflow] ./sub.txt",
    ):
        with pytest.raises(RecipeValidationError):
            parse_flow_ref(bad)


def test_flow_ref_resolution_strict_and_soft(tmp_path: Path) -> None:
    home = tmp_path / "agenv-home"
    assert (
        resolve_flow_ref("[workflow] researchboost", agenv_home=home).canonical
        == "[workflow] optimize::dagroup-pku::researchboost::main"
    )
    assert (
        resolve_flow_ref("[workflow] researchboost--asm-opt", agenv_home=home).canonical
        == "[workflow] optimize::local::researchboost::asm-opt"
    )
    dcr = resolve_flow_ref("[agent] deep-code-review@reviewer", agenv_home=home, strict=True)
    assert dcr.canonical == "[agent] verify::local::deep-code-review::main@reviewer"

    with pytest.raises(RecipeValidationError, match="Unknown role"):
        resolve_flow_ref("[agent] deep-code-review@nonexistent", agenv_home=home, strict=True)
    with pytest.raises(RecipeValidationError, match="Recipe not found"):
        resolve_flow_ref("[agent] definitely-not-a-recipe", agenv_home=home, strict=True)
    soft = resolve_flow_ref("[agent] definitely-not-a-recipe", agenv_home=home, strict=False)
    assert soft.canonical == "[agent] definitely-not-a-recipe" and soft.provenance_kind is None


def test_condition_spec_parsing_and_rejection() -> None:
    for expr in (
        "diff_lines >= 120",
        "files_changed >= 5",
        "tests_failed",
        "pytest passes",
        "not tests_failed",
    ):
        c = parse_condition(expr)
        assert c.is_deterministic_only is True and c.deterministic_exprs == [expr]

    hybrid = parse_condition("diff_lines >= 120 OR main_agent: architecture feels duplicated")
    assert hybrid.combinator == "or" and hybrid.has_nl is True
    assert hybrid.deterministic_exprs == ["diff_lines >= 120"]
    assert hybrid.nl_clauses == ["architecture feels duplicated"]

    c_and = parse_condition("pytest passes AND diff_lines < 200")
    assert c_and.combinator == "and" and c_and.deterministic_exprs == [
        "pytest passes",
        "diff_lines < 200",
    ]


def test_condition_spec_rejects_empty_and_mixed_boolean_ops() -> None:
    with pytest.raises(RecipeValidationError):
        parse_condition("   ")
    with pytest.raises(RecipeValidationError, match="mixed AND/OR"):
        parse_condition("diff_lines >= 10 AND files_changed >= 2 OR tests_failed")


def test_parse_full_flow_roundtrip_short_compact_and_while_syntax(tmp_path: Path) -> None:
    home = tmp_path / "agenv-home"
    doc = parse_flow_md(SAMPLE_FLOW, agenv_home=home)
    assert doc.name == "dev-ship-loop" and len(doc.steps) == 4 and len(doc.hooks) == 1
    assert isinstance(doc.steps[0], AgentStep) and isinstance(doc.steps[1], GateStep)
    assert isinstance(doc.steps[2], LoopStep) and isinstance(doc.steps[3], ChainStep)

    # Strict Markdown + JSON IR roundtrip invariance
    assert format_flow_md(doc) == SAMPLE_FLOW
    assert parse_flow_md(format_flow_md(doc), agenv_home=home) == doc
    assert FlowDocument.from_ir_dict(json.loads(json.dumps(doc.to_ir_dict()))) == doc


def test_flow_compact_and_while_shorthand_roundtrip(tmp_path: Path) -> None:
    home = tmp_path / "agenv-home"
    doc = parse_flow_md(SAMPLE_FLOW, agenv_home=home)
    compact_md = format_flow_md(doc, compact_refs=True)
    assert (
        "`[agent] plan::brainstorm`" in compact_md
        and "`[workflow] optimize::nanolize`" in compact_md
    )
    assert (
        format_flow_md(
            parse_flow_md(compact_md, resolve_recipes=True, agenv_home=home), canonical_refs=True
        )
        == SAMPLE_FLOW
    )
    with pytest.raises(RecipeValidationError, match="Cannot specify both"):
        format_flow_md(doc, canonical_refs=True, compact_refs=True)

    # `[tool] while` + `[tool] freeze(...)` shorthand normalizes identically; legacy colon fails
    while_md = (
        SAMPLE_FLOW.replace("`[tool] gate::freeze(tests/**)`", "`[tool] freeze(tests/**)`")
        .replace("`[tool] loop`", "`[tool] while`")
        .replace("`[tool] hook`", "[tool] hook")
    )
    assert parse_flow_md(while_md, agenv_home=home) == doc
    with pytest.raises(RecipeValidationError):
        parse_flow_md(SAMPLE_FLOW.replace("`[agent] ", "`agent:"), agenv_home=home)


def test_nested_loops_custom_ids_and_special_payload_roundtrip() -> None:
    doc = FlowDocument(
        name="nested-edge",
        description="Contains </script><img onerror=alert(1)> and\nmultiline notes.",
        steps=[
            LoopStep(
                id="outer-loop",
                max_iters=4,
                until=parse_condition("pytest passes AND main_agent: check `ruff` </script>"),
                when=parse_condition("diff_lines >= 10"),
                steps=[
                    WorkflowStep(id="opt-stage", ref=parse_flow_ref("[workflow] ./sub.flow.md")),
                    LoopStep(
                        id="outer-loop-2",
                        max_iters=2,
                        until=parse_condition("not tests_failed"),
                        steps=[
                            AgentStep(
                                id="outer-loop-2-1",
                                ref=parse_flow_ref("[agent] build::local::debugger::main"),
                                when=parse_condition("tests_failed"),
                            )
                        ],
                    ),
                ],
            )
        ],
        hooks=[
            HookSpec(
                id="xss-hook",
                on="before_promote",
                when=parse_condition("files_changed >= 5 OR main_agent: verify </script> clean"),
                run=[parse_flow_ref("[tool] gate::verify")],
            )
        ],
    )
    rendered = format_flow_md(doc)
    assert "**outer-loop**:" in rendered and "**outer-loop-2**:" not in rendered
    assert parse_flow_md(rendered, resolve_recipes=False) == doc


def test_ir_and_markdown_fail_closed_on_tampered_or_invalid_inputs() -> None:
    # Invalid top-level & tampered FlowRef IR payloads
    for bad_ir in (
        "not-a-dict",
        {"agenv_flow": 99, "name": "bad", "steps": []},
        {
            "name": "x",
            "steps": [
                {
                    "kind": "gate",
                    "id": "s1",
                    "ref": {
                        "raw": "[gate] verify",
                        "primitive": "gate",
                        "gate_op": "verify",
                        "gate_args": [],
                        "canonical": "[gate] verify",
                    },
                }
            ],
        },
        {
            "name": "x",
            "steps": [
                {
                    "kind": "gate",
                    "id": "s1",
                    "ref": {
                        "raw": "[tool] gate::freeze(../sec)",
                        "primitive": "tool",
                        "tool_kind": "gate",
                        "gate_op": "freeze",
                        "gate_args": ["../sec"],
                        "canonical": "[tool] gate::freeze(../sec)",
                    },
                }
            ],
        },
        {
            "name": "x",
            "steps": [
                {
                    "kind": "workflow",
                    "id": "s1",
                    "ref": {
                        "raw": "[workflow] /etc/passwd.flow.md",
                        "primitive": "workflow",
                        "nested_flow_path": "/etc/passwd.flow.md",
                        "canonical": "[workflow] /etc/passwd.flow.md",
                    },
                }
            ],
        },
        {
            "name": "x",
            "steps": [
                {
                    "kind": "agent",
                    "id": "s1",
                    "ref": {
                        "raw": "[agent] plan::local::brainstorm::main",
                        "primitive": "agent",
                        "provenance_kind": "plan",
                        "source": "local",
                        "name": "brainstorm",
                        "branch": "main",
                        "canonical": "[agent] evil::a::pwn::main",
                    },
                }
            ],
        },
    ):
        with pytest.raises(RecipeValidationError):
            FlowDocument.from_ir_dict(bad_ir)  # type: ignore[arg-type]


def test_markdown_parser_fails_closed_on_invalid_flows() -> None:
    for bad_md in (
        "---\nname: no-flow\n---\n# no-flow\n",
        "---\nname: empty\n---\n## Flow\n",
        "---\nname: bad-key\nfoo: bar\n---\n## Flow\n1. `[tool] gate::verify`\n",
        "---\nname: empty-loop\n---\n## Flow\n1. `[tool] loop` (max=3, until: `pytest passes`):\n",
        (
            "---\nname: huge-loop\n---\n## Flow\n"
            "1. `[tool] loop` (max=99, until: `pytest passes`):\n   - `[tool] gate::verify`\n"
        ),
        (
            "---\nname: dup\n---\n## Flow\n"
            "1. **same**: `[tool] gate::verify`\n2. **same**: `[tool] gate::checkpoint`\n"
        ),
    ):
        with pytest.raises(RecipeValidationError):
            parse_flow_md(bad_md, resolve_recipes=False)


def test_detect_flow_cycles_depth_escape_and_symlink_guards(tmp_path: Path) -> None:
    def _write(path: Path, name: str, ref: str) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            f"---\nagenv_flow: 1\nname: {name}\n---\n\n## Flow\n1. `{ref}`\n", encoding="utf-8"
        )
        return path

    # Acyclic & max_depth
    c = _write(tmp_path / "ok" / "sub" / "c.flow.md", "c", "[tool] gate::verify")
    b = _write(tmp_path / "ok" / "b.flow.md", "b", "[workflow] ./sub/c.flow.md")
    a = _write(tmp_path / "ok" / "a.flow.md", "a", "[workflow] ./b.flow.md")
    assert detect_flow_cycles(a, max_depth=3) == [a.resolve(), b.resolve(), c.resolve()]
    assert load_flow_md(a, resolve_recipes=False).name == "a"
    with pytest.raises(RecipeValidationError, match="exceeds max_depth=1"):
        detect_flow_cycles(a, max_depth=1)


def test_detect_flow_cycles_rejects_direct_mutual_escape_and_symlinks(tmp_path: Path) -> None:
    def _write(path: Path, name: str, ref: str) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            f"---\nagenv_flow: 1\nname: {name}\n---\n\n## Flow\n1. `{ref}`\n", encoding="utf-8"
        )
        return path

    self_f = _write(tmp_path / "cyc" / "self.flow.md", "self", "[workflow] ./self.flow.md")
    with pytest.raises(RecipeValidationError, match="cycle detected"):
        detect_flow_cycles(self_f)
    m1 = _write(tmp_path / "mut" / "a.flow.md", "a", "[workflow] ./b.flow.md")
    _write(tmp_path / "mut" / "b.flow.md", "b", "[workflow] ./a.flow.md")
    with pytest.raises(RecipeValidationError, match="cycle detected"):
        detect_flow_cycles(m1)

    # Escape & symlink rejection
    root = tmp_path / "flows"
    outside = _write(tmp_path / "outside.flow.md", "outside", "[tool] gate::verify")
    esc = _write(root / "escape.flow.md", "escape", "[workflow] ../outside.flow.md")
    with pytest.raises(RecipeValidationError, match="escapes allowed root"):
        detect_flow_cycles(esc)
    (root / "link.flow.md").symlink_to(outside)
    sym = _write(root / "caller.flow.md", "caller", "[workflow] ./link.flow.md")
    with pytest.raises(RecipeValidationError, match="Symlink nested flow"):
        detect_flow_cycles(sym)
