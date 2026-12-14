"""Unit tests for Flow IR schema, FlowRef provenance resolution, FLOW.md parser, and round-trip."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agenv.errors import RecipeValidationError
from agenv.flow import (
    AgentStep,
    ChainStep,
    ConditionSpec,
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


class TestFlowRefParsingAndProvenance:
    @pytest.mark.parametrize(
        ("canonical", "legacy", "primitive", "kind", "source", "name", "branch", "role", "compact"),
        [
            (
                "[workflow] optimize::dagroup-pku::researchboost::main",
                "workflow:optimize::dagroup-pku::researchboost::main",
                "workflow",
                "optimize",
                "dagroup-pku",
                "researchboost",
                "main",
                None,
                "[workflow] optimize::researchboost",
            ),
            (
                "[workflow] optimize::nvlabs::nanolize::main",
                "workflow:optimize::nvlabs::nanolize::main",
                "workflow",
                "optimize",
                "nvlabs",
                "nanolize",
                "main",
                None,
                "[workflow] optimize::nanolize",
            ),
            (
                "[agent] verify::local::deep-code-review::main@reviewer",
                "agent:verify::local::deep-code-review::main@reviewer",
                "agent",
                "verify",
                "local",
                "deep-code-review",
                "main",
                "reviewer",
                "[agent] verify::deep-code-review@reviewer",
            ),
            (
                "[agent] verify::local::verifier::main",
                "agent:verify::local::verifier::main",
                "agent",
                "verify",
                "local",
                "verifier",
                "main",
                None,
                "[agent] verify::verifier",
            ),
            (
                "[agent] plan::local::brainstorm::main",
                "agent:plan::local::brainstorm::main",
                "agent",
                "plan",
                "local",
                "brainstorm",
                "main",
                None,
                "[agent] plan::brainstorm",
            ),
            (
                "[agent] build::local::coder::main",
                "agent:build::local::coder::main",
                "agent",
                "build",
                "local",
                "coder",
                "main",
                None,
                "[agent] build::coder",
            ),
            (
                "[agent] build::local::debugger::main",
                "agent:build::local::debugger::main",
                "agent",
                "build",
                "local",
                "debugger",
                "main",
                None,
                "[agent] build::debugger",
            ),
        ],
    )
    def test_full_4level_provenance_preserved(
        self,
        canonical: str,
        legacy: str,
        primitive: str,
        kind: str,
        source: str,
        name: str,
        branch: str,
        role: str | None,
        compact: str,
    ) -> None:
        ref = parse_flow_ref(canonical)
        legacy_ref = parse_flow_ref(legacy)
        assert legacy_ref == ref
        assert ref.primitive == primitive
        assert ref.provenance_kind == kind
        assert ref.source == source
        assert ref.name == name
        assert ref.branch == branch
        assert ref.role == role
        assert ref.canonical == canonical
        assert ref.raw == canonical
        assert ref.compact == compact
        assert ref.coord == f"{kind}::{source}::{name}::{branch}"
        expected_with_role = f"{ref.coord}@{role}" if role else ref.coord
        assert ref.coord_with_role == expected_with_role
        assert ref.target == expected_with_role

    def test_short_forms_parsed_cleanly(self) -> None:
        r1 = parse_flow_ref("[agent] brainstorm")
        assert r1 == parse_flow_ref("agent:brainstorm")
        assert r1.primitive == "agent"
        assert r1.name == "brainstorm"
        assert r1.provenance_kind is None
        assert r1.coord is None
        assert r1.canonical == "[agent] brainstorm"
        assert r1.compact == "[agent] brainstorm"
        assert r1.target == "brainstorm"

        r2 = parse_flow_ref("[workflow] optimize::researchboost")
        assert r2 == parse_flow_ref("workflow:optimize::researchboost")
        assert r2.primitive == "workflow"
        assert r2.provenance_kind == "optimize"
        assert r2.name == "researchboost"
        assert r2.source is None
        assert r2.canonical == "[workflow] optimize::researchboost"
        assert r2.compact == "[workflow] optimize::researchboost"

        r3 = parse_flow_ref("[agent] deep-code-review@reviewer")
        assert r3 == parse_flow_ref("agent:deep-code-review@reviewer")
        assert r3.primitive == "agent"
        assert r3.name == "deep-code-review"
        assert r3.role == "reviewer"
        assert r3.canonical == "[agent] deep-code-review@reviewer"
        assert r3.compact == "[agent] deep-code-review@reviewer"

        r4 = parse_flow_ref("[workflow] researchboost")
        assert r4.compact == "[workflow] researchboost"

    def test_gate_refs_parsed_and_normalized(self) -> None:
        g1 = parse_flow_ref("[tool] gate::freeze(tests/**,bench/**)")
        assert g1 == parse_flow_ref("[tool] freeze(tests/**,bench/**)")
        assert g1 == parse_flow_ref("[gate] freeze(tests/**,bench/**)")
        assert g1 == parse_flow_ref("gate:freeze(tests/**,bench/**)")
        assert g1 == parse_flow_ref("tool:gate::freeze(tests/**,bench/**)")
        assert g1.primitive == "tool"
        assert g1.tool_kind == "gate"
        assert g1.gate_op == "freeze"
        assert g1.gate_args == ["tests/**", "bench/**"]
        assert g1.canonical == "[tool] gate::freeze(tests/**, bench/**)"
        assert g1.compact == "[tool] gate::freeze(tests/**, bench/**)"
        assert g1.target == "gate::freeze(tests/**, bench/**)"

        for op in ("freeze", "verify", "checkpoint", "rollback"):
            g = parse_flow_ref(f"[tool] gate::{op}")
            assert g == parse_flow_ref(f"[tool] {op}")
            assert g == parse_flow_ref(f"[gate] {op}")
            assert g == parse_flow_ref(f"gate:{op}")
            assert g == parse_flow_ref(f"tool:gate::{op}")
            assert g.primitive == "tool"
            assert g.tool_kind == "gate"
            assert g.gate_op == op
            assert g.gate_args == []
            assert g.canonical == f"[tool] gate::{op}"
            assert g.compact == f"[tool] gate::{op}"

        mcp = parse_flow_ref("[tool] mcp::filesystem")
        assert mcp == parse_flow_ref("tool:mcp::filesystem")
        assert mcp.primitive == "tool"
        assert mcp.tool_kind == "mcp"
        assert mcp.name == "filesystem"
        assert mcp.canonical == "[tool] mcp::filesystem"
        assert mcp.compact == "[tool] mcp::filesystem"

    def test_nested_flow_path_ref(self) -> None:
        ref = parse_flow_ref("[workflow] ./sub.flow.md")
        assert ref == parse_flow_ref("workflow:./sub.flow.md")
        assert ref.primitive == "workflow"
        assert ref.is_nested_flow is True
        assert ref.nested_flow_path == "./sub.flow.md"
        assert ref.name == "sub"
        assert ref.canonical == "[workflow] ./sub.flow.md"
        assert ref.compact == "[workflow] ./sub.flow.md"

    @pytest.mark.parametrize(
        "bad_ref",
        [
            "",
            "brainstorm",
            "[tool] something",
            "[tool] gate::",
            "[tool] gate::deploy",
            "[tool] gate::freeze()",
            "[tool] gate::freeze(../secrets/**)",
            "[tool] gate::freeze(/etc/passwd)",
            "[tool] mcp::",
            "[tool] mcp::Bad Name",
            "[agent]",
            "[agent]   ",
            "[agent]brainstorm",
            "[agent brainstorm",
            "[agent] :brainstorm",
            "[agent] ::brainstorm",
            "[agent] a::b::c",
            "[agent] a::b::c::d::e",
            "[agent] Bad Name",
            "[agent] deep-code-review@",
            "[agent] deep-code-review@a@b",
            "[agent] ./sub.flow.md",
            "[workflow] ./sub.txt",
            "[gate] deploy",
            "[gate] freeze()",
            "[gate] freeze(../secrets/**)",
            "[gate] freeze(/etc/passwd)",
            "tool:something",
            "agent::brainstorm",
            "agent:",
            "agent:a::b::c",
            "agent:a::b::c::d::e",
            "agent:Bad Name",
            "agent:deep-code-review@",
            "agent:deep-code-review@a@b",
            "agent:./sub.flow.md",
            "workflow:./sub.txt",
            "gate:deploy",
            "gate:freeze()",
            "gate:freeze(../secrets/**)",
            "gate:freeze(/etc/passwd)",
        ],
    )
    def test_invalid_refs_rejected(self, bad_ref: str) -> None:
        with pytest.raises(RecipeValidationError):
            parse_flow_ref(bad_ref)


class TestFlowRefResolution:
    def test_short_forms_resolve_against_repo_recipes(self, tmp_path: Path) -> None:
        home = tmp_path / "agenv-home"

        rb = resolve_flow_ref("[workflow] researchboost", agenv_home=home)
        assert rb == resolve_flow_ref("workflow:researchboost", agenv_home=home)
        assert rb.raw == "[workflow] researchboost"
        assert rb.provenance_kind == "optimize"
        assert rb.source == "dagroup-pku"
        assert rb.name == "researchboost"
        assert rb.branch == "main"
        assert rb.canonical == "[workflow] optimize::dagroup-pku::researchboost::main"
        assert rb.compact == "[workflow] optimize::researchboost"

        rb_kind = resolve_flow_ref("[workflow] optimize::researchboost", agenv_home=home)
        assert rb_kind.canonical == "[workflow] optimize::dagroup-pku::researchboost::main"
        assert rb_kind.compact == "[workflow] optimize::researchboost"

        rb_deriv = resolve_flow_ref("[workflow] researchboost--asm-opt", agenv_home=home)
        assert rb_deriv.canonical == "[workflow] optimize::local::researchboost::asm-opt"

        nano = resolve_flow_ref("[workflow] nanolize", agenv_home=home)
        assert nano.provenance_kind == "optimize"
        assert nano.source == "nvlabs"
        assert nano.canonical == "[workflow] optimize::nvlabs::nanolize::main"
        assert nano.compact == "[workflow] optimize::nanolize"

        dcr = resolve_flow_ref("[agent] deep-code-review@reviewer", agenv_home=home)
        assert dcr == resolve_flow_ref("agent:deep-code-review@reviewer", agenv_home=home)
        assert dcr.provenance_kind == "verify"
        assert dcr.source == "local"
        assert dcr.name == "deep-code-review"
        assert dcr.branch == "main"
        assert dcr.role == "reviewer"
        assert dcr.canonical == "[agent] verify::local::deep-code-review::main@reviewer"
        assert dcr.compact == "[agent] verify::deep-code-review@reviewer"

    def test_strict_resolution_validates_existence_and_role(self, tmp_path: Path) -> None:
        home = tmp_path / "agenv-home"
        resolved = resolve_flow_ref(
            "[agent] deep-code-review@reviewer", agenv_home=home, strict=True
        )
        assert resolved.role == "reviewer"

        with pytest.raises(RecipeValidationError, match="Unknown role"):
            resolve_flow_ref(
                "[agent] deep-code-review@nonexistent", agenv_home=home, strict=True
            )

        with pytest.raises(RecipeValidationError, match="Recipe not found"):
            resolve_flow_ref("[agent] definitely-not-a-recipe", agenv_home=home, strict=True)

        # Non-strict mode gracefully preserves unknown short refs
        soft = resolve_flow_ref("[agent] definitely-not-a-recipe", agenv_home=home, strict=False)
        assert soft.canonical == "[agent] definitely-not-a-recipe"
        assert soft.compact == "[agent] definitely-not-a-recipe"
        assert soft.provenance_kind is None


class TestConditionSpecParsing:
    @pytest.mark.parametrize(
        "expr",
        [
            "diff_lines >= 120",
            "files_changed >= 5",
            "tests_failed",
            "pytest passes",
            "every_n_iters == 3",
            "iter <= 4",
            "not tests_failed",
        ],
    )
    def test_single_deterministic_conditions(self, expr: str) -> None:
        cond = parse_condition(expr)
        assert cond.raw == expr
        assert cond.combinator == "single"
        assert cond.deterministic_exprs == [expr]
        assert cond.nl_clauses == []
        assert cond.is_deterministic_only is True
        assert cond.has_nl is False

    def test_hybrid_deterministic_and_nl_preserves_inner_prose(self) -> None:
        raw = "diff_lines >= 120 OR main_agent: architecture feels over-engineered or duplicated"
        cond = parse_condition(raw)
        assert cond.raw == raw
        assert cond.combinator == "or"
        assert cond.deterministic_exprs == ["diff_lines >= 120"]
        assert cond.nl_clauses == ["architecture feels over-engineered or duplicated"]
        assert cond.has_nl is True
        assert cond.is_deterministic_only is False

    def test_multi_deterministic_and_or(self) -> None:
        c_and = parse_condition("pytest passes AND diff_lines < 200")
        assert c_and.combinator == "and"
        assert c_and.deterministic_exprs == ["pytest passes", "diff_lines < 200"]
        assert c_and.nl_clauses == []

        c_lower = parse_condition("diff_lines >= 120 and files_changed >= 5")
        assert c_lower.combinator == "and"
        assert c_lower.deterministic_exprs == ["diff_lines >= 120", "files_changed >= 5"]

        c_plain_nl = parse_condition("verifier confirms clean API and zero regressions")
        assert c_plain_nl.combinator == "single"
        assert c_plain_nl.deterministic_exprs == []
        assert c_plain_nl.nl_clauses == ["verifier confirms clean API and zero regressions"]

    def test_invalid_conditions_rejected(self) -> None:
        with pytest.raises(RecipeValidationError):
            parse_condition("   ")
        with pytest.raises(RecipeValidationError, match="mixed AND/OR"):
            parse_condition("diff_lines >= 10 AND files_changed >= 2 OR tests_failed")


class TestFlowMdParserAndRoundTrip:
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

    LEGACY_SAMPLE_FLOW = (
        "---\n"
        "agenv_flow: 1\n"
        "name: dev-ship-loop\n"
        "provenance: flow::local::dev-ship-loop::main\n"
        "harnesses: [claude, agy, codex, dsh]\n"
        "---\n\n"
        "# dev-ship-loop\n\n"
        "> Plan, freeze tests, iterate code/debug, and run optimization & review hooks.\n\n"
        "## Flow\n"
        "1. `agent:plan::local::brainstorm::main`\n"
        "2. `gate:freeze(tests/**)`\n"
        "3. `loop` (max=5, until: `pytest passes AND zero critical review findings`):\n"
        "   - `agent:build::local::coder::main`\n"
        "   - `agent:build::local::debugger::main` (when: `tests_failed`)\n"
        "4. `agent:verify::local::verifier::main` -> `gate:verify`\n\n"
        "## Hooks\n"
        "- **large-diff-audit** (on: `after_loop_iter`, "
        "when: `diff_lines >= 120 OR main_agent: architecture feels over-engineered or duplicated`"
        "): run `workflow:optimize::dagroup-pku::researchboost::main` "
        "-> `workflow:optimize::nvlabs::nanolize::main` "
        "-> `workflow:verify::local::deep-code-review::main`\n"
    )

    WHILE_SYNTAX_FLOW = (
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
        "2. `[tool] freeze(tests/**)`\n"
        "3. `[tool] while` (max=5, until: `pytest passes AND zero critical review findings`):\n"
        "   - `[agent] build::local::coder::main`\n"
        "   - `[agent] build::local::debugger::main` (when: `tests_failed`)\n"
        "4. `[agent] verify::local::verifier::main` -> `[gate] verify`\n\n"
        "## Hooks\n"
        "- **large-diff-audit** [tool] hook (on: `after_loop_iter`, "
        "when: `diff_lines >= 120 OR main_agent: architecture feels over-engineered or duplicated`"
        "): run `[workflow] optimize::dagroup-pku::researchboost::main` "
        "-> `[workflow] optimize::nvlabs::nanolize::main` "
        "-> `[workflow] verify::local::deep-code-review::main`\n"
    )

    def test_parse_full_flow_and_strict_roundtrip(self, tmp_path: Path) -> None:
        home = tmp_path / "agenv-home"
        doc = parse_flow_md(self.SAMPLE_FLOW, agenv_home=home)

        assert doc.agenv_flow == 1
        assert doc.name == "dev-ship-loop"
        assert doc.provenance == "flow::local::dev-ship-loop::main"
        assert doc.harnesses == ["claude", "agy", "codex", "dsh"]
        assert len(doc.steps) == 4

        assert isinstance(doc.steps[0], AgentStep)
        assert doc.steps[0].ref.provenance_kind == "plan"
        assert doc.steps[0].ref.canonical == "[agent] plan::local::brainstorm::main"
        assert doc.steps[0].ref.compact == "[agent] plan::brainstorm"
        assert isinstance(doc.steps[1], GateStep)
        assert doc.steps[1].ref.primitive == "tool"
        assert doc.steps[1].ref.tool_kind == "gate"
        assert doc.steps[1].ref.gate_op == "freeze"
        assert doc.steps[1].ref.gate_args == ["tests/**"]

        loop = doc.steps[2]
        assert isinstance(loop, LoopStep)
        assert loop.max_iters == 5
        assert loop.until.combinator == "and"
        assert loop.until.deterministic_exprs == ["pytest passes"]
        assert loop.until.nl_clauses == ["zero critical review findings"]
        assert len(loop.steps) == 2
        assert isinstance(loop.steps[1], AgentStep)
        assert loop.steps[1].when is not None
        assert loop.steps[1].when.deterministic_exprs == ["tests_failed"]

        chain = doc.steps[3]
        assert isinstance(chain, ChainStep)
        assert [r.canonical for r in chain.refs] == [
            "[agent] verify::local::verifier::main",
            "[tool] gate::verify",
        ]

        assert len(doc.hooks) == 1
        hook = doc.hooks[0]
        assert hook.id == "large-diff-audit"
        assert hook.on == "after_loop_iter"
        assert hook.when.combinator == "or"
        assert hook.when.deterministic_exprs == ["diff_lines >= 120"]
        assert hook.when.nl_clauses == ["architecture feels over-engineered or duplicated"]
        assert [r.provenance_kind for r in hook.run] == ["optimize", "optimize", "verify"]

        # Strict Markdown round-trip invariance
        formatted = format_flow_md(doc)
        assert formatted == self.SAMPLE_FLOW
        reparsed = parse_flow_md(formatted, agenv_home=home)
        assert reparsed == doc

        # Legacy colon-syntax FLOW.md parses identically and formats to unified [tool] syntax
        legacy_doc = parse_flow_md(self.LEGACY_SAMPLE_FLOW, agenv_home=home)
        assert legacy_doc == doc
        assert format_flow_md(legacy_doc) == self.SAMPLE_FLOW
        assert parse_flow_md(format_flow_md(legacy_doc), agenv_home=home) == legacy_doc

        # [tool] while + gate shorthand + unbackticked [tool] hook also parse identically
        while_doc = parse_flow_md(self.WHILE_SYNTAX_FLOW, agenv_home=home)
        assert while_doc == doc
        assert format_flow_md(while_doc) == self.SAMPLE_FLOW

        # Compact formatting preserves domain classification cleanly separated from primitive
        compact_md = format_flow_md(doc, compact_refs=True)
        assert "`[agent] plan::brainstorm`" in compact_md
        assert "`[agent] build::coder`" in compact_md
        assert "`[agent] build::debugger`" in compact_md
        assert "`[agent] verify::verifier`" in compact_md
        assert "`[workflow] optimize::researchboost`" in compact_md
        assert "`[workflow] optimize::nanolize`" in compact_md
        assert "`[workflow] verify::deep-code-review`" in compact_md
        assert "`[tool] gate::freeze(tests/**)`" in compact_md
        compact_reparsed = parse_flow_md(compact_md, resolve_recipes=True, agenv_home=home)
        assert format_flow_md(compact_reparsed, canonical_refs=True) == self.SAMPLE_FLOW

        with pytest.raises(RecipeValidationError, match="Cannot specify both"):
            format_flow_md(doc, canonical_refs=True, compact_refs=True)

        # Strict JSON IR round-trip invariance
        ir_json = json.dumps(doc.to_ir_dict())
        hydrated = FlowDocument.from_ir_dict(json.loads(ir_json))
        assert hydrated == doc

    def test_legacy_gate_ir_dict_hydrates_to_tool_primitive(self) -> None:
        legacy_ir = {
            "agenv_flow": 1,
            "name": "legacy-ir-doc",
            "steps": [
                {
                    "kind": "gate",
                    "id": "step-1",
                    "ref": {
                        "raw": "[gate] freeze(tests/**)",
                        "primitive": "gate",
                        "gate_op": "freeze",
                        "gate_args": ["tests/**"],
                        "canonical": "[gate] freeze(tests/**)",
                    },
                },
                {
                    "kind": "gate",
                    "id": "step-2",
                    "ref": {
                        "raw": "[gate] verify",
                        "primitive": "gate",
                        "gate_op": "verify",
                        "gate_args": [],
                        "canonical": "[gate] verify",
                    },
                },
            ],
            "hooks": [],
        }
        doc = FlowDocument.from_ir_dict(legacy_ir)
        assert isinstance(doc.steps[0], GateStep)
        assert doc.steps[0].ref.primitive == "tool"
        assert doc.steps[0].ref.tool_kind == "gate"
        assert doc.steps[0].ref.canonical == "[tool] gate::freeze(tests/**)"
        assert isinstance(doc.steps[1], GateStep)
        assert doc.steps[1].ref.primitive == "tool"
        assert doc.steps[1].ref.tool_kind == "gate"
        assert doc.steps[1].ref.canonical == "[tool] gate::verify"
        # Round-trips cleanly to unified FLOW.md
        md = format_flow_md(doc)
        assert "`[tool] gate::freeze(tests/**)`" in md
        assert "`[tool] gate::verify`" in md
        assert parse_flow_md(md, resolve_recipes=False) == doc

    def test_short_refs_and_canonical_formatting(self, tmp_path: Path) -> None:
        home = tmp_path / "agenv-home"
        md = (
            "---\n"
            "agenv_flow: 1\n"
            "name: opt-simplify\n"
            "harnesses:\n"
            "  - claude\n"
            "  - codex\n"
            "---\n\n"
            "# opt-simplify\n\n"
            "## Flow\n"
            "1. `[workflow] researchboost` -> `[workflow] nanolize`"
            " -> `[agent] deep-code-review@reviewer`\n"
            "2. (`loop`, max=3, until: `pytest passes`):\n"
            "   - `[workflow] optimize::researchboost`\n"
            "   - `[gate] verify`\n\n"
            "## Hooks\n"
            "- **periodic-check** (`on: after_loop_iter`, `when: every_n_iters == 2`): "
            "run `[agent] deep-code-review@triage`\n"
        )
        doc = parse_flow_md(md, resolve_recipes=True, agenv_home=home)
        assert doc.provenance == "flow::local::opt-simplify::main"
        assert doc.harnesses == ["claude", "codex"]

        chain = doc.steps[0]
        assert isinstance(chain, ChainStep)
        assert chain.refs[0].raw == "[workflow] researchboost"
        assert chain.refs[0].canonical == "[workflow] optimize::dagroup-pku::researchboost::main"
        assert chain.refs[0].compact == "[workflow] optimize::researchboost"
        assert chain.refs[1].canonical == "[workflow] optimize::nvlabs::nanolize::main"
        assert chain.refs[2].canonical == "[agent] verify::local::deep-code-review::main@reviewer"
        assert chain.refs[2].compact == "[agent] verify::deep-code-review@reviewer"

        # Default format preserves compact short refs and still round-trips identically
        short_md = format_flow_md(doc, canonical_refs=False)
        assert "`[workflow] researchboost`" in short_md
        assert parse_flow_md(short_md, resolve_recipes=True, agenv_home=home) == doc

        # Canonical format expands all short refs to 4-level provenance coordinates
        canon_md = format_flow_md(doc, canonical_refs=True)
        assert "`[workflow] optimize::dagroup-pku::researchboost::main`" in canon_md
        assert "`[workflow] optimize::nvlabs::nanolize::main`" in canon_md
        assert "`[agent] verify::local::deep-code-review::main@reviewer`" in canon_md
        assert "`[agent] verify::local::deep-code-review::main@triage`" in canon_md
        canon_doc = parse_flow_md(canon_md, resolve_recipes=False)
        assert format_flow_md(canon_doc, canonical_refs=True) == canon_md

    def test_nested_loops_custom_ids_and_special_payload_roundtrip(self) -> None:
        doc = FlowDocument(
            name="nested-edge",
            description="Contains </script><img onerror=alert(1)> and\nmultiline notes.",
            steps=[
                LoopStep(
                    id="outer-loop",
                    max_iters=4,
                    until=parse_condition(
                        "pytest passes AND main_agent: check `ruff` and foo(a, b) </script>"
                    ),
                    when=parse_condition("diff_lines >= 10"),
                    steps=[
                        WorkflowStep(
                            id="opt-stage",
                            ref=parse_flow_ref("[workflow] ./sub.flow.md"),
                        ),
                        LoopStep(
                            id="outer-loop-2",
                            max_iters=2,
                            until=parse_condition("not tests_failed"),
                            steps=[
                                AgentStep(
                                    id="outer-loop-2-1",
                                    ref=parse_flow_ref("[agent] build::local::debugger::main"),
                                    when=parse_condition("tests_failed"),
                                ),
                            ],
                        ),
                    ],
                ),
            ],
            hooks=[
                HookSpec(
                    id="xss-hook",
                    on="before_promote",
                    when=parse_condition(
                        "files_changed >= 5 OR main_agent: verify </script> safe, clean"
                    ),
                    run=[parse_flow_ref("[gate] verify")],
                )
            ],
        )

        rendered = format_flow_md(doc)
        assert "**outer-loop**:" in rendered
        assert "**opt-stage**:" in rendered
        assert "**outer-loop-2**:" not in rendered  # default child id omitted
        reparsed = parse_flow_md(rendered, resolve_recipes=False)
        assert reparsed == doc

    def test_ir_validation_fails_closed(self) -> None:
        with pytest.raises(RecipeValidationError):
            FlowDocument.from_ir_dict("not-a-dict")  # type: ignore[arg-type]

        with pytest.raises(RecipeValidationError):
            FlowDocument.from_ir_dict({"agenv_flow": 99, "name": "bad", "steps": []})

        # Mismatched primitive on AgentStep
        with pytest.raises(RecipeValidationError):
            FlowDocument.from_ir_dict(
                {
                    "agenv_flow": 1,
                    "name": "bad-step",
                    "steps": [
                        {
                            "kind": "agent",
                            "id": "step-1",
                            "ref": parse_flow_ref("[gate] verify").model_dump(mode="json"),
                        }
                    ],
                }
            )

        # Loop max_iters out of bounds (<= 50)
        with pytest.raises(RecipeValidationError):
            FlowDocument.from_ir_dict(
                {
                    "agenv_flow": 1,
                    "name": "bad-loop",
                    "steps": [
                        {
                            "kind": "loop",
                            "id": "step-1",
                            "max_iters": 51,
                            "until": ConditionSpec(
                                raw="pytest passes",
                                deterministic_exprs=["pytest passes"],
                                combinator="single",
                            ).model_dump(mode="json"),
                            "steps": [
                                {
                                    "kind": "gate",
                                    "id": "step-1-1",
                                    "ref": parse_flow_ref("[gate] verify").model_dump(mode="json"),
                                }
                            ],
                        }
                    ],
                }
            )

    @pytest.mark.parametrize(
        "tampered_step",
        [
            # Tampered freeze gate_args with path traversal
            {
                "kind": "gate",
                "id": "s1",
                "ref": {
                    "raw": "[gate] freeze(../secrets/**)",
                    "primitive": "gate",
                    "gate_op": "freeze",
                    "gate_args": ["../secrets/**"],
                    "canonical": "[gate] freeze(../secrets/**)",
                },
            },
            # Tampered freeze gate_args with absolute path
            {
                "kind": "gate",
                "id": "s1",
                "ref": {
                    "raw": "[gate] freeze(/etc/passwd)",
                    "primitive": "gate",
                    "gate_op": "freeze",
                    "gate_args": ["/etc/passwd"],
                    "canonical": "[gate] freeze(/etc/passwd)",
                },
            },
            # Tampered gate_args with control char
            {
                "kind": "gate",
                "id": "s1",
                "ref": {
                    "raw": "[gate] checkpoint(ok)",
                    "primitive": "gate",
                    "gate_op": "checkpoint",
                    "gate_args": ["bad\x00arg"],
                    "canonical": "[gate] checkpoint(bad\x00arg)",
                },
            },
            # Tampered nested_flow_path non-.flow.md
            {
                "kind": "workflow",
                "id": "s1",
                "ref": {
                    "raw": "[workflow] evil.txt",
                    "primitive": "workflow",
                    "nested_flow_path": "evil.txt",
                    "canonical": "[workflow] evil.txt",
                },
            },
            # Tampered nested_flow_path absolute path
            {
                "kind": "workflow",
                "id": "s1",
                "ref": {
                    "raw": "[workflow] /etc/passwd.flow.md",
                    "primitive": "workflow",
                    "nested_flow_path": "/etc/passwd.flow.md",
                    "canonical": "[workflow] /etc/passwd.flow.md",
                },
            },
            # Tampered nested_flow_path with whitespace
            {
                "kind": "workflow",
                "id": "s1",
                "ref": {
                    "raw": "[workflow] ./bad path.flow.md",
                    "primitive": "workflow",
                    "nested_flow_path": "./bad path.flow.md",
                    "canonical": "[workflow] ./bad path.flow.md",
                },
            },
            # Tampered canonical mismatch against provenance fields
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
                    "canonical": "[agent] evil::attacker::pwn::main",
                },
            },
            # Tampered raw with newline control char
            {
                "kind": "gate",
                "id": "s1",
                "ref": {
                    "raw": "[gate] verify\n2. `[agent] evil`",
                    "primitive": "gate",
                    "gate_op": "verify",
                    "gate_args": [],
                    "canonical": "[gate] verify",
                },
            },
            # Legacy un-normalized colon prefix in IR payload rejected
            {
                "kind": "gate",
                "id": "s1",
                "ref": {
                    "raw": "gate:verify",
                    "primitive": "gate",
                    "gate_op": "verify",
                    "gate_args": [],
                    "canonical": "gate:verify",
                },
            },
        ],
    )
    def test_from_ir_dict_rejects_tampered_flow_ref(self, tampered_step: dict) -> None:
        with pytest.raises(RecipeValidationError):
            FlowDocument.from_ir_dict({"name": "x", "steps": [tampered_step]})

    @pytest.mark.parametrize(
        "bad_md",
        [
            # Missing ## Flow
            "---\nname: no-flow\n---\n# no-flow\n",
            # Empty ## Flow
            "---\nname: empty-flow\n---\n## Flow\n",
            # Unterminated frontmatter
            "---\nname: broken\n## Flow\n1. `[gate] verify`\n",
            # Unknown frontmatter key
            "---\nname: bad-key\nfoo: bar\n---\n## Flow\n1. `[gate] verify`\n",
            # Unknown section
            "---\nname: bad-sec\n---\n## Flow\n1. `[gate] verify`\n## Extras\n- hi\n",
            # Loop without children
            "---\nname: empty-loop\n---\n## Flow\n1. `loop` (max=3, until: `pytest passes`):\n",
            # Loop max out of range
            (
                "---\nname: huge-loop\n---\n## Flow\n"
                "1. `loop` (max=99, until: `pytest passes`):\n   - `[gate] verify`\n"
            ),
            # Loop missing until
            "---\nname: no-until\n---\n## Flow\n1. `loop` (max=3):\n   - `[gate] verify`\n",
            # Invalid hook trigger
            (
                "---\nname: bad-hook\n---\n## Flow\n1. `[gate] verify`\n## Hooks\n"
                "- **h1** (on: `on_magic`, when: `tests_failed`): run `[gate] rollback`\n"
            ),
            # Duplicate hook ids
            (
                "---\nname: dup-hook\n---\n## Flow\n1. `[gate] verify`\n## Hooks\n"
                "- **h1** (on: `after_step`, when: `tests_failed`): run `[gate] verify`\n"
                "- **h1** (on: `before_promote`, when: `tests_failed`): run `[gate] verify`\n"
            ),
            # Duplicate custom step ids
            (
                "---\nname: dup-step\n---\n## Flow\n"
                "1. **same**: `[gate] verify`\n2. **same**: `[gate] checkpoint`\n"
            ),
        ],
    )
    def test_invalid_flow_md_rejected(self, bad_md: str) -> None:
        with pytest.raises(RecipeValidationError):
            parse_flow_md(bad_md, resolve_recipes=False)


class TestDetectFlowCycles:
    def _write_flow(self, path: Path, name: str, step_ref: str) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            f"---\nagenv_flow: 1\nname: {name}\n---\n\n## Flow\n1. `{step_ref}`\n",
            encoding="utf-8",
        )
        return path

    def test_acyclic_nested_flows_pass(self, tmp_path: Path) -> None:
        c = self._write_flow(tmp_path / "sub" / "c.flow.md", "c", "[gate] verify")
        b = self._write_flow(tmp_path / "b.flow.md", "b", "[workflow] ./sub/c.flow.md")
        a = self._write_flow(tmp_path / "a.flow.md", "a", "[workflow] ./b.flow.md")

        visited = detect_flow_cycles(a)
        assert visited == [a.resolve(), b.resolve(), c.resolve()]
        assert load_flow_md(a, resolve_recipes=False).name == "a"

    def test_direct_and_mutual_cycles_detected(self, tmp_path: Path) -> None:
        self_loop = self._write_flow(
            tmp_path / "self.flow.md", "self-loop", "[workflow] ./self.flow.md"
        )
        with pytest.raises(RecipeValidationError, match="cycle detected"):
            detect_flow_cycles(self_loop)

        a = self._write_flow(tmp_path / "a.flow.md", "a", "[workflow] ./b.flow.md")
        self._write_flow(tmp_path / "b.flow.md", "b", "[workflow] ./a.flow.md")
        with pytest.raises(RecipeValidationError, match="cycle detected"):
            detect_flow_cycles(a)

    def test_max_depth_enforced(self, tmp_path: Path) -> None:
        self._write_flow(tmp_path / "f3.flow.md", "f3", "[gate] verify")
        self._write_flow(tmp_path / "f2.flow.md", "f2", "[workflow] ./f3.flow.md")
        self._write_flow(tmp_path / "f1.flow.md", "f1", "[workflow] ./f2.flow.md")
        f0 = self._write_flow(tmp_path / "f0.flow.md", "f0", "[workflow] ./f1.flow.md")

        assert len(detect_flow_cycles(f0, max_depth=3)) == 4
        with pytest.raises(RecipeValidationError, match="exceeds max_depth=2"):
            detect_flow_cycles(f0, max_depth=2)

    def test_path_escape_and_symlink_rejected(self, tmp_path: Path) -> None:
        root = tmp_path / "flows"
        outside = self._write_flow(tmp_path / "outside.flow.md", "outside", "[gate] verify")

        escape = self._write_flow(
            root / "escape.flow.md", "escape", "[workflow] ../outside.flow.md"
        )
        with pytest.raises(RecipeValidationError, match="escapes allowed root"):
            detect_flow_cycles(escape)

        sym_target = root / "link.flow.md"
        sym_target.symlink_to(outside)
        sym_caller = self._write_flow(
            root / "caller.flow.md", "caller", "[workflow] ./link.flow.md"
        )
        with pytest.raises(RecipeValidationError, match="Symlink nested flow"):
            detect_flow_cycles(sym_caller)
