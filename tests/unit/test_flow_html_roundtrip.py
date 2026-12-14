"""Unit tests for bidirectional deterministic FlowDocument <-> Interactive HTML Studio compiler."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from agenv.errors import AgenvError, RecipeValidationError
from agenv.flow.html_compiler import (
    FLOW_CATALOG_SCRIPT_ID,
    FLOW_IR_SCRIPT_ID,
    _extract_catalog_script_payload,
    _extract_ir_script_payload,
    compile_flow_html,
    decompile_flow_html,
)
from agenv.flow.parser import format_flow_md, parse_flow_md
from agenv.flow.schema import (
    AgentStep,
    ChainStep,
    FlowDocument,
    GateStep,
    HookSpec,
    LoopStep,
    WorkflowStep,
    parse_condition,
    parse_flow_ref,
)
from agenv.lineage import list_registry


def _sample_dev_ship_flow() -> FlowDocument:
    """Build a rich FlowDocument covering all 5 primitives and provenance taxonomy badges."""
    return FlowDocument(
        name="dev-ship-loop",
        description="Brainstorm, freeze tests, iterate build/debug loop, verify & optimize.",
        provenance="flow::local::dev-ship-loop::main",
        harnesses=["claude", "agy", "codex", "dsh"],
        steps=[
            AgentStep(
                id="plan",
                ref=parse_flow_ref("[agent] plan::local::brainstorm::main"),
            ),
            GateStep(
                id="freeze-tests",
                ref=parse_flow_ref("[tool] gate::freeze(tests/**, pyproject.toml)"),
            ),
            LoopStep(
                id="dev-loop",
                max_iters=5,
                until=parse_condition("pytest passes AND main_agent: architecture is clean"),
                steps=[
                    AgentStep(
                        id="dev-loop-1",
                        ref=parse_flow_ref("[agent] build::local::coder::main"),
                    ),
                    AgentStep(
                        id="dev-loop-2",
                        ref=parse_flow_ref("[agent] build::local::debugger::main"),
                        when=parse_condition("tests_failed"),
                    ),
                ],
            ),
            ChainStep(
                id="opt-chain",
                refs=[
                    parse_flow_ref("[workflow] optimize::dagroup-pku::researchboost::main"),
                    parse_flow_ref("[workflow] optimize::nvlabs::nanolize::main"),
                ],
            ),
            WorkflowStep(
                id="nested-check",
                ref=parse_flow_ref("[workflow] ./sub-check.flow.md"),
                when=parse_condition("diff_lines >= 40"),
            ),
            AgentStep(
                id="final-verify",
                ref=parse_flow_ref("[agent] verify::local::verifier::main"),
            ),
            GateStep(
                id="final-gate",
                ref=parse_flow_ref("[tool] gate::verify"),
            ),
        ],
        hooks=[
            HookSpec(
                id="quality-guard",
                on="after_loop_iter",
                when=parse_condition(
                    "diff_lines >= 120 OR main_agent: code feels over-engineered or duplicated"
                ),
                run=[
                    parse_flow_ref("[workflow] optimize::dagroup-pku::researchboost::main"),
                    parse_flow_ref("[workflow] optimize::nvlabs::nanolize::main"),
                    parse_flow_ref("[workflow] verify::local::deep-code-review::main@reviewer"),
                ],
            ),
            HookSpec(
                id="pre-promote-gate",
                on="before_promote",
                when=parse_condition("files_changed >= 5 AND not tests_failed"),
                run=[parse_flow_ref("[tool] gate::checkpoint")],
            ),
        ],
    )


def test_html_roundtrip_exact_invariance() -> None:
    doc = _sample_dev_ship_flow()
    html_out = compile_flow_html(doc)

    # Deterministic output across repeated compilations
    assert html_out == compile_flow_html(doc)

    # Exact IR round-trip: decompile(compile(doc)) == doc
    restored = decompile_flow_html(html_out)
    assert restored == doc

    # Full Markdown <-> IR <-> HTML round-trip invariance
    md_roundtrip = format_flow_md(restored)
    reparsed = parse_flow_md(md_roundtrip, resolve_recipes=False)
    assert reparsed == doc


def test_html_roundtrip_preserves_doc_with_custom_title() -> None:
    doc = _sample_dev_ship_flow()
    html_out = compile_flow_html(doc, title="Custom Studio <Title> & View")
    assert "Custom Studio &lt;Title&gt; &amp; View" in html_out
    assert decompile_flow_html(html_out) == doc


def test_xss_and_script_breakout_escaping_roundtrip() -> None:
    xss_payload = "</script><img src=x onerror=alert(1)><!-- & \u2028 \u2029"
    until_payload = "pytest passes AND main_agent: no </script><img onerror=alert(1)> leaks"
    hook_when_payload = "diff_lines >= 10 OR main_agent: </script><svg onload=alert(2)>"

    doc = FlowDocument(
        name="xss-hardening",
        description=f"Untrusted desc: {xss_payload}",
        provenance="flow::local::xss-hardening::main",
        steps=[
            LoopStep(
                id="step-1",
                max_iters=3,
                until=parse_condition(until_payload),
                steps=[
                    AgentStep(
                        id="step-1-1",
                        ref=parse_flow_ref("[agent] verify::local::verifier::main"),
                    )
                ],
            )
        ],
        hooks=[
            HookSpec(
                id="xss-hook",
                on="after_loop_iter",
                when=parse_condition(hook_when_payload),
                run=[parse_flow_ref("[workflow] verify::local::deep-code-review::main")],
            )
        ],
    )

    html_out = compile_flow_html(doc, title=xss_payload)

    # Zero raw breakout or HTML tag injection anywhere in compiled HTML
    assert "</script><img" not in html_out
    assert "<img src=x onerror=" not in html_out
    assert "<img onerror=" not in html_out
    assert "<svg onload=" not in html_out
    assert "innerHTML" not in html_out

    # Raw JSON inside agenv-flow-ir must contain zero unescaped <, >, &, U+2028, U+2029
    raw_ir_payload = _extract_ir_script_payload(html_out)
    assert "<" not in raw_ir_payload
    assert ">" not in raw_ir_payload
    assert "&" not in raw_ir_payload
    assert "\u2028" not in raw_ir_payload
    assert "\u2029" not in raw_ir_payload
    assert "\\u003c/script\\u003e" in raw_ir_payload

    # Verbatim recovery on decompile
    restored = decompile_flow_html(html_out)
    assert restored == doc
    assert restored.description == doc.description
    assert isinstance(restored.steps[0], LoopStep)
    assert restored.steps[0].until.raw == until_payload
    assert restored.hooks[0].when.raw == hook_when_payload

    # Markdown round-trip also remains lossless (without raw U+2028/U+2029 line breaks in header)
    doc_md_safe = doc.model_copy(
        update={"description": "Untrusted desc: </script><img src=x onerror=alert(1)> & check"}
    )
    restored_md_safe = decompile_flow_html(compile_flow_html(doc_md_safe))
    assert parse_flow_md(format_flow_md(restored_md_safe), resolve_recipes=False) == doc_md_safe


def test_zero_external_cdn_dependencies() -> None:
    doc = _sample_dev_ship_flow()
    html_out = compile_flow_html(doc)

    # Must have no external script/stylesheet/font/CDN references
    assert not re.search(r"<script[^>]+src\s*=", html_out, re.IGNORECASE)
    assert not re.search(r"<link[^>]+href\s*=\s*[\"']?https?://", html_out, re.IGNORECASE)
    assert not re.search(r"@import\s+url\(\s*[\"']?https?://", html_out, re.IGNORECASE)
    assert "fonts.googleapis.com" not in html_out
    assert "unpkg.com" not in html_out
    assert "jsdelivr.net" not in html_out
    assert "cdnjs.cloudflare.com" not in html_out

    # Self-contained markers
    assert html_out.startswith("<!DOCTYPE html>")
    assert f'<script id="{FLOW_IR_SCRIPT_ID}" type="application/json">' in html_out
    assert "<style>" in html_out


def test_fullscreen_canvas_minimal_chrome_and_collapsible_edit_drawer() -> None:
    doc = _sample_dev_ship_flow()
    html_out = compile_flow_html(doc)

    # Clean provenance domain pills rendered in SSR fallback (no colon-soup)
    for domain in ("optimize", "verify", "plan", "build"):
        assert f'prov-{domain}">{domain}</span>' in html_out

    # Full-screen canvas & minimal floating controls present
    for required_id in (
        'id="canvas-viewport"',
        'id="topology-svg"',
        'id="pill-title"',
        'id="pill-actions"',
        'id="pill-zoom"',
        'id="btn-edit"',
        'id="btn-prov-mode"',
        'id="btn-theme"',
        'id="btn-zoom-in"',
        'id="btn-zoom-out"',
        'id="btn-zoom-fit"',
        'id="zoom-pct"',
        'id="edit-drawer"',
        'id="tab-btn-edit"',
        'id="tab-btn-sim"',
        'id="tab-btn-md"',
        'id="inspector-body"',
        'id="sim-diff"',
        'id="sim-tests-failed"',
        'id="sim-iter"',
        'id="sim-nl"',
        'id="btn-copy-md"',
        'id="btn-dl-md"',
        'id="btn-dl-html"',
    ):
        assert required_id in html_out

    # Edit drawer MUST be closed by default (no 'open' class, aria-hidden="true")
    assert 'id="edit-drawer" class="edit-drawer" aria-hidden="true"' in html_out
    assert 'class="edit-drawer open"' not in html_out

    # Zero cluttered legacy chrome (no top header bar, legend bar, subtitle banner, or bus banner)
    assert 'class="topbar"' not in html_out
    assert 'class="legend-bar"' not in html_out
    assert 'class="flow-subtitle"' not in html_out
    assert "HOOK EVENT TRIGGER BUS" not in html_out
    assert "FLOW ENTRY" not in html_out
    assert "FLOW COMPLETE" not in html_out


def test_decompile_accepts_reordered_script_attributes() -> None:
    doc = _sample_dev_ship_flow()
    html_out = compile_flow_html(doc)
    reordered = html_out.replace(
        f'<script id="{FLOW_IR_SCRIPT_ID}" type="application/json">',
        f"<script type='application/json' id='{FLOW_IR_SCRIPT_ID}'>",
        1,
    )
    assert decompile_flow_html(reordered) == doc


@pytest.mark.parametrize(
    "bad_html",
    [
        "",
        "   ",
        "<html><body><p>No IR block here</p></body></html>",
        (
            f'<html><body><!-- <script id="{FLOW_IR_SCRIPT_ID}" type="application/json">'
            '{"agenv_flow": 1}</script> --></body></html>'
        ),
        f'<script id="{FLOW_IR_SCRIPT_ID}" type="application/json"></script>',
        f'<script id="{FLOW_IR_SCRIPT_ID}" type="application/json">{{not-valid-json}}</script>',
        (
            f'<script id="{FLOW_IR_SCRIPT_ID}" type="application/json">'
            '["not", "an", "object"]</script>'
        ),
        f'<script id="{FLOW_IR_SCRIPT_ID}" type="text/javascript">{{"agenv_flow": 1}}</script>',
        f'<script id="{FLOW_IR_SCRIPT_ID}" type="application/json">{{"agenv_flow": 1}}',
        (
            f'<script id="{FLOW_IR_SCRIPT_ID}" type="application/json">{{"agenv_flow": 1}}'
            f'</script><script id="{FLOW_IR_SCRIPT_ID}" type="application/json">'
            '{"agenv_flow": 1}</script>'
        ),
        (
            f'<script id="{FLOW_IR_SCRIPT_ID}" type="application/json">'
            '{"agenv_flow": 99, "name": "bad", "steps": []}</script>'
        ),
        (
            f'<script id="{FLOW_IR_SCRIPT_ID}" type="application/json">'
            '{"agenv_flow": 1, "name": "bad", "extra_field": true, "steps": []}</script>'
        ),
    ],
)
def test_decompile_fails_closed_on_missing_or_corrupt_ir(bad_html: str) -> None:
    with pytest.raises((RecipeValidationError, AgenvError)):
        decompile_flow_html(bad_html)


def test_compile_rejects_non_flow_document() -> None:
    with pytest.raises(RecipeValidationError):
        compile_flow_html({"not": "a FlowDocument"})  # type: ignore[arg-type]


def test_embedded_js_syntax_ref_parser_and_markdown_serializer_parity(tmp_path: Path) -> None:
    """When Node.js is available, verify JS syntax, parseFlowRefJS, and formatFlowMd parity."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node binary not available")

    doc = _sample_dev_ship_flow()
    html_out = compile_flow_html(doc)

    # Extract main inline JS script block (the second <script> block without id)
    match = re.search(r"</script>\s*<script>\s*(.*?)\s*</script>", html_out, re.DOTALL)
    assert match is not None
    js_src = match.group(1)

    js_file = tmp_path / "studio.js"
    js_file.write_text(js_src, encoding="utf-8")
    syntax_check = subprocess.run([node, "--check", str(js_file)], capture_output=True, text=True)
    assert syntax_check.returncode == 0, syntax_check.stderr

    # Verify JS formatFlowMd produces byte-for-byte identical output to Python format_flow_md
    expected_md = format_flow_md(doc, canonical_refs=False)
    expected_canon_md = format_flow_md(doc, canonical_refs=True)
    expected_compact_md = format_flow_md(doc, compact_refs=True)
    ir_json = _extract_ir_script_payload(html_out)

    # Extract pure parser & serializer block from js_src and run parity assertions
    const_match = re.search(
        r"(const NAME_RE = .*?const GATE_OPS = new Set\([^\n]+\);)",
        js_src,
        re.DOTALL,
    )
    parser_match = re.search(
        r"(function parseFlowRefJS\(.*?)(\n\s*function isDetClause)",
        js_src,
        re.DOTALL,
    )
    helper_match = re.search(
        r"(/\* Deterministic Canonical FLOW\.md Serializer.*?)(\n\s*/\* Live Condition Simulator)",
        js_src,
        re.DOTALL,
    )
    assert const_match is not None
    assert parser_match is not None
    assert helper_match is not None

    ref_samples = [
        "[agent] plan::local::brainstorm::main",
        "agent:plan::local::brainstorm::main",
        "[workflow] optimize::dagroup-pku::researchboost::main",
        "workflow:optimize::dagroup-pku::researchboost::main",
        "[agent] verify::local::deep-code-review::main@reviewer",
        "[workflow] ./sub-check.flow.md",
        "workflow:./sub-check.flow.md",
        "[tool] gate::freeze(tests/**, pyproject.toml)",
        "[tool] gate::verify",
        "[tool] gate::checkpoint",
        "[tool] gate::rollback",
        "[tool] freeze(tests/**, pyproject.toml)",
        "[tool] verify",
        "tool:gate::verify",
        "tool:freeze(tests/**)",
        "[tool] mcp::github",
        "tool:mcp::github",
        "[gate] freeze(tests/**, pyproject.toml)",
        "gate:freeze(tests/**, pyproject.toml)",
        "[gate] verify",
        "gate:verify",
        "[agent] brainstorm",
        "[workflow] optimize::researchboost",
    ]
    harness = (
        const_match.group(1)
        + "\n"
        + parser_match.group(1)
        + "\n"
        + helper_match.group(1)
        + "\nconst doc = "
        + ir_json
        + ";\nconst samples = "
        + json.dumps(ref_samples)
        + ";\nconst parsed = samples.map((s) => {"
        "  const r = parseFlowRefJS(s);"
        "  return { raw: r.raw, canonical: r.canonical, compact: refCompact(r), full: r };"
        "});\n"
        "console.log(JSON.stringify({"
        "  raw: formatFlowMd(doc, false, false),"
        "  canon: formatFlowMd(doc, true, false),"
        "  compact: formatFlowMd(doc, false, true),"
        "  parsed: parsed"
        "}));\n"
    )
    harness_file = tmp_path / "parity.js"
    harness_file.write_text(harness, encoding="utf-8")
    proc = subprocess.run([node, str(harness_file)], capture_output=True, text=True, check=True)
    result = json.loads(proc.stdout)

    assert result["raw"] == expected_md
    assert result["canon"] == expected_canon_md
    assert result["compact"] == expected_compact_md

    for sample, js_ref in zip(ref_samples, result["parsed"], strict=True):
        py_ref = parse_flow_ref(sample)
        assert js_ref["raw"] == py_ref.raw
        assert js_ref["canonical"] == py_ref.canonical
        assert js_ref["compact"] == py_ref.compact
        assert js_ref["full"] == py_ref.model_dump(mode="json")


def test_embedded_recipe_catalog_contains_all_builtin_recipes_and_leaves_ir_pure() -> None:
    doc = _sample_dev_ship_flow()
    html_out = compile_flow_html(doc)

    assert f'<script id="{FLOW_CATALOG_SCRIPT_ID}" type="application/json">' in html_out

    # Raw catalog JSON must be strictly escaped against XSS / script breakout
    raw_catalog = _extract_catalog_script_payload(html_out)
    assert "<" not in raw_catalog
    assert ">" not in raw_catalog
    assert "&" not in raw_catalog
    assert "\u2028" not in raw_catalog
    assert "\u2029" not in raw_catalog

    catalog = json.loads(raw_catalog)
    registry = list_registry()
    assert isinstance(catalog, list)
    assert len(catalog) == len(registry) == 15

    expected_coords = {e.coord for e in registry}
    actual_coords = {item["coord"] for item in catalog}
    assert actual_coords == expected_coords

    by_coord = {item["coord"]: item for item in catalog}
    for item in catalog:
        assert set(item.keys()) == {
            "coord",
            "name",
            "kind",
            "source",
            "branch",
            "description",
            "roles",
            "default_primitive",
        }
        expected_prim = "agent" if len(item["roles"]) <= 1 else "workflow"
        assert item["default_primitive"] == expected_prim

    assert by_coord["plan::local::brainstorm::main"]["default_primitive"] == "agent"
    assert by_coord["optimize::dagroup-pku::researchboost::main"]["default_primitive"] == "workflow"
    assert by_coord["verify::local::deep-code-review::main"]["roles"] == [
        "triage",
        "reviewer",
        "fixer",
    ]
    # All 15 built-in recipes belong exclusively to the 5 canonical domains in canonical order
    canonical_domains = ["plan", "build", "optimize", "verify", "research"]
    seen_domains: list[str] = []
    for item in catalog:
        if item["kind"] not in seen_domains:
            seen_domains.append(item["kind"])
    assert seen_domains == canonical_domains

    # IR script block stays 100% pure FlowDocument IR and decompile ignores catalog
    ir_obj = json.loads(_extract_ir_script_payload(html_out))
    assert "catalog" not in ir_obj
    assert decompile_flow_html(html_out) == doc


def test_catalog_xss_and_script_breakout_escaping() -> None:
    doc = _sample_dev_ship_flow()
    malicious_desc = "</script><img src=x onerror=alert(9)> & \u2028 \u2029"
    evil_catalog = [
        {
            "coord": "plan::local::evil-recipe::main",
            "name": "evil-recipe",
            "kind": "plan",
            "source": "local",
            "branch": "main",
            "description": malicious_desc,
            "roles": ["planner"],
            "default_primitive": "agent",
        }
    ]

    html_out = compile_flow_html(doc, catalog=evil_catalog)
    assert "</script><img" not in html_out
    assert "<img src=x onerror=" not in html_out
    assert "innerHTML" not in html_out

    raw_catalog = _extract_catalog_script_payload(html_out)
    assert "<" not in raw_catalog
    assert ">" not in raw_catalog
    assert "&" not in raw_catalog
    assert "\u2028" not in raw_catalog
    assert "\u2029" not in raw_catalog
    assert "\\u003c/script\\u003e" in raw_catalog

    parsed_catalog = json.loads(raw_catalog)
    assert parsed_catalog[0]["description"] == malicious_desc
    assert decompile_flow_html(html_out) == doc


def test_catalog_safe_fallback_when_registry_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    import agenv.lineage as lineage_mod

    def _boom(*_args: object, **_kwargs: object) -> list[object]:
        raise RuntimeError("recipes dir unavailable")

    monkeypatch.setattr(lineage_mod, "list_registry", _boom)

    doc = _sample_dev_ship_flow()
    html_out = compile_flow_html(doc)
    catalog = json.loads(_extract_catalog_script_payload(html_out))
    assert catalog == []
    assert decompile_flow_html(html_out) == doc


def test_structured_picker_controls_and_visual_polish_markers() -> None:
    doc = _sample_dev_ship_flow()
    html_out = compile_flow_html(doc)

    # Structured selection pickers & unified 3-pillar taxonomy present in Studio JS
    for marker in (
        "function createRefPicker(",
        "function createConditionBuilder(",
        "function createStepper(",
        "function createRefListEditor(",
        '{ id: "agent", label: "Agent" }',
        '{ id: "workflow", label: "Workflow" }',
        '{ id: "tool", label: "Tool" }',
        '"tool-add-group"',
        '"+ Gate"',
        '"+ Loop"',
        '"+ Hook"',
        '"TOOL \\u00b7 GATE"',
        '"TOOL \\u00b7 LOOP"',
        '"TOOL \\u00b7 HOOK"',
        "`[tool] loop` (",
        "`[tool] hook` (on: ",
        'step.kind = isGateRef(parsedRef) ? "gate" : parsedRef.primitive;',
        "Custom / nested .flow.md...",
        "evaluator.py",
        "every_n_iters ==",
        "HOOK_TRIGGER_HINTS",
    ):
        assert marker in html_out

    # Visual QA polish fixes verified
    assert 'rows: "5"' in html_out
    assert "white-space: pre-wrap;" in html_out
    assert "overflow-wrap: anywhere;" in html_out
    assert 'isWf ? "WORKFLOW" : "AGENT"' in html_out
    assert 'isWf ? "WF" : "AG"' not in html_out
    assert "untilPillW" in html_out
    assert 'const DOMAIN_ORDER = ["plan", "build", "optimize", "verify", "research"];' in html_out


def test_canonical_five_domains_order_and_custom_domain_extensibility(tmp_path: Path) -> None:
    """Built-in catalog exposes only 5 canonical domains, while custom domains remain supported."""
    from agenv.schema import LineageSpec

    doc = _sample_dev_ship_flow()
    html_out = compile_flow_html(doc)
    catalog = json.loads(_extract_catalog_script_payload(html_out))
    counts: dict[str, int] = {}
    for entry in catalog:
        counts[entry["kind"]] = counts.get(entry["kind"], 0) + 1
    assert counts == {
        "plan": 1,
        "build": 4,
        "optimize": 4,
        "verify": 4,
        "research": 2,
    }

    # Custom user domains remain valid in LineageSpec & FlowRef
    custom_lineage = LineageSpec(kind="custom-sec", source="acme", branch="main")
    assert custom_lineage.kind == "custom-sec"
    custom_ref = parse_flow_ref("[agent] custom-sec::acme::scanner::main")
    assert custom_ref.provenance_kind == "custom-sec"
    assert custom_ref.canonical == "[agent] custom-sec::acme::scanner::main"

    # When Node.js is available, verify getCatalogDomains() appends custom domains after the 5
    node = shutil.which("node")
    if not node:
        return
    match = re.search(r"</script>\s*<script>\s*(.*?)\s*</script>", html_out, re.DOTALL)
    assert match is not None
    js_src = match.group(1)
    fn_match = re.search(
        r"(function getCatalogDomains\(\)\s*\{.*?\n  \})",
        js_src,
        re.DOTALL,
    )
    assert fn_match is not None
    order_match = re.search(r"(const DOMAIN_ORDER = \[[^\]]+\];)", js_src)
    assert order_match is not None
    mixed_catalog = catalog + [
        {"kind": "zeta-ops", "coord": "zeta-ops::acme::z::main"},
        {"kind": "audit", "coord": "audit::acme::a::main"},
    ]
    harness = (
        order_match.group(1)
        + "\nconst CATALOG = "
        + json.dumps(mixed_catalog)
        + ";\n"
        + fn_match.group(1)
        + "\nconsole.log(JSON.stringify(getCatalogDomains()));\n"
    )
    harness_file = tmp_path / "domains.js"
    harness_file.write_text(harness, encoding="utf-8")
    proc = subprocess.run([node, str(harness_file)], capture_output=True, text=True, check=True)
    assert json.loads(proc.stdout) == [
        "plan",
        "build",
        "optimize",
        "verify",
        "research",
        "audit",
        "zeta-ops",
    ]


def test_decompile_legacy_gate_primitive_ir_backward_compatible() -> None:
    """Decompiling HTML with legacy primitive='gate' IR normalizes cleanly to [tool] gate::..."""
    legacy_ir = {
        "agenv_flow": 1,
        "name": "legacy-gate-flow",
        "description": "Legacy IR with primitive='gate'",
        "provenance": "flow::local::legacy-gate-flow::main",
        "harnesses": ["claude", "agy"],
        "steps": [
            {
                "kind": "gate",
                "id": "step-1",
                "ref": {
                    "raw": "[gate] freeze(tests/**, pyproject.toml)",
                    "primitive": "gate",
                    "provenance_kind": None,
                    "source": None,
                    "name": None,
                    "branch": None,
                    "role": None,
                    "gate_op": "freeze",
                    "gate_args": ["tests/**", "pyproject.toml"],
                    "nested_flow_path": None,
                    "canonical": "[gate] freeze(tests/**, pyproject.toml)",
                },
                "when": None,
            },
            {
                "kind": "agent",
                "id": "step-2",
                "ref": {
                    "raw": "[agent] build::local::coder::main",
                    "primitive": "agent",
                    "provenance_kind": "build",
                    "source": "local",
                    "name": "coder",
                    "branch": "main",
                    "role": None,
                    "gate_op": None,
                    "gate_args": [],
                    "nested_flow_path": None,
                    "canonical": "[agent] build::local::coder::main",
                },
                "when": None,
            },
            {
                "kind": "gate",
                "id": "step-3",
                "ref": {
                    "raw": "[gate] verify",
                    "primitive": "gate",
                    "provenance_kind": None,
                    "source": None,
                    "name": None,
                    "branch": None,
                    "role": None,
                    "gate_op": "verify",
                    "gate_args": [],
                    "nested_flow_path": None,
                    "canonical": "[gate] verify",
                },
                "when": None,
            },
        ],
        "hooks": [
            {
                "id": "save-ckpt",
                "on": "before_promote",
                "when": {
                    "raw": "files_changed >= 1",
                    "deterministic_exprs": ["files_changed >= 1"],
                    "nl_clauses": [],
                    "combinator": "single",
                },
                "run": [
                    {
                        "raw": "[gate] checkpoint",
                        "primitive": "gate",
                        "provenance_kind": None,
                        "source": None,
                        "name": None,
                        "branch": None,
                        "role": None,
                        "gate_op": "checkpoint",
                        "gate_args": [],
                        "nested_flow_path": None,
                        "canonical": "[gate] checkpoint",
                    }
                ],
            }
        ],
    }
    legacy_html = (
        f'<!DOCTYPE html><html><body><script id="{FLOW_IR_SCRIPT_ID}" type="application/json">'
        f"{json.dumps(legacy_ir)}</script></body></html>"
    )
    doc = decompile_flow_html(legacy_html)
    assert isinstance(doc.steps[0], GateStep)
    assert doc.steps[0].ref.primitive == "tool"
    assert doc.steps[0].ref.tool_kind == "gate"
    assert doc.steps[0].ref.canonical == "[tool] gate::freeze(tests/**, pyproject.toml)"
    assert isinstance(doc.steps[2], GateStep)
    assert doc.steps[2].ref.primitive == "tool"
    assert doc.steps[2].ref.tool_kind == "gate"
    assert doc.steps[2].ref.canonical == "[tool] gate::verify"
    assert doc.hooks[0].run[0].primitive == "tool"
    assert doc.hooks[0].run[0].tool_kind == "gate"
    assert doc.hooks[0].run[0].canonical == "[tool] gate::checkpoint"

    # Re-compiling normalized doc emits unified IR and round-trips identically
    recompiled = compile_flow_html(doc)
    assert decompile_flow_html(recompiled) == doc

    # Tampered legacy gate IR must still fail closed
    tampered_ir = json.loads(json.dumps(legacy_ir))
    tampered_ir["steps"][0]["ref"]["gate_args"] = ["../escape"]
    tampered_html = (
        f'<!DOCTYPE html><html><body><script id="{FLOW_IR_SCRIPT_ID}" type="application/json">'
        f"{json.dumps(tampered_ir)}</script></body></html>"
    )
    with pytest.raises((RecipeValidationError, AgenvError)):
        decompile_flow_html(tampered_html)


@pytest.mark.parametrize(
    "flow_rel",
    [
        "flows/dev-ship-loop.flow.md",
        "flows/optimize-and-simplify.flow.md",
    ],
)
def test_cli_byte_for_byte_roundtrip_builtin_flows(
    flow_rel: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify byte-for-byte CLI render -> decompile --canonical round-trip and JS parity."""
    from typer.testing import CliRunner

    from agenv.cli import app

    repo_root = Path(__file__).resolve().parents[2]
    src_flow = repo_root / flow_rel
    assert src_flow.is_file()
    expected_bytes = src_flow.read_bytes()

    monkeypatch.setenv("AGENV_HOME", str(tmp_path / "agenv-home"))
    runner = CliRunner()

    out_html = tmp_path / f"{src_flow.stem}.html"
    out_md = tmp_path / f"{src_flow.stem}.roundtrip.flow.md"

    res_render = runner.invoke(app, ["flow", "render", str(src_flow), "-o", str(out_html)])
    assert res_render.exit_code == 0, res_render.output
    assert out_html.is_file()

    html_text = out_html.read_text(encoding="utf-8")
    assert "innerHTML" not in html_text
    assert not re.search(r"<script[^>]+src\s*=", html_text, re.IGNORECASE)

    res_decompile = runner.invoke(
        app, ["flow", "decompile", str(out_html), "--canonical", "-o", str(out_md)]
    )
    assert res_decompile.exit_code == 0, res_decompile.output
    assert out_md.read_bytes() == expected_bytes

    # Also verify embedded JS formatFlowMd matches source file byte-for-byte
    node = shutil.which("node")
    if not node:
        return
    match = re.search(r"</script>\s*<script>\s*(.*?)\s*</script>", html_text, re.DOTALL)
    assert match is not None
    js_src = match.group(1)
    helper_match = re.search(
        r"(/\* Deterministic Canonical FLOW\.md Serializer.*?)(\n\s*/\* Live Condition Simulator)",
        js_src,
        re.DOTALL,
    )
    assert helper_match is not None
    ir_json = _extract_ir_script_payload(html_text)
    harness = (
        helper_match.group(1)
        + "\nconst doc = "
        + ir_json
        + ";\nprocess.stdout.write(formatFlowMd(doc, true, false));\n"
    )
    harness_file = tmp_path / "flow_parity.js"
    harness_file.write_text(harness, encoding="utf-8")
    proc = subprocess.run([node, str(harness_file)], capture_output=True, text=True, check=True)
    assert proc.stdout.encode("utf-8") == expected_bytes
