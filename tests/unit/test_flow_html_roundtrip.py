"""Unit tests for bidirectional deterministic FlowDocument <-> Interactive HTML Studio compiler."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from agenv.errors import AgenvError, RecipeValidationError
from agenv.flow.html_compiler import (
    FLOW_IR_SCRIPT_ID,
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
                ref=parse_flow_ref("agent:plan::local::brainstorm::main"),
            ),
            GateStep(
                id="freeze-tests",
                ref=parse_flow_ref("gate:freeze(tests/**, pyproject.toml)"),
            ),
            LoopStep(
                id="dev-loop",
                max_iters=5,
                until=parse_condition("pytest passes AND main_agent: architecture is clean"),
                steps=[
                    AgentStep(
                        id="dev-loop-1",
                        ref=parse_flow_ref("agent:build::local::coder::main"),
                    ),
                    AgentStep(
                        id="dev-loop-2",
                        ref=parse_flow_ref("agent:debug::local::debugger::main"),
                        when=parse_condition("tests_failed"),
                    ),
                ],
            ),
            ChainStep(
                id="opt-chain",
                refs=[
                    parse_flow_ref("workflow:optimize::dagroup-pku::researchboost::main"),
                    parse_flow_ref("workflow:simplify::nvlabs::nanolize::main"),
                ],
            ),
            WorkflowStep(
                id="nested-check",
                ref=parse_flow_ref("workflow:./sub-check.flow.md"),
                when=parse_condition("diff_lines >= 40"),
            ),
            AgentStep(
                id="final-verify",
                ref=parse_flow_ref("agent:verify::local::verifier::main"),
            ),
            GateStep(
                id="final-gate",
                ref=parse_flow_ref("gate:verify"),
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
                    parse_flow_ref("workflow:optimize::dagroup-pku::researchboost::main"),
                    parse_flow_ref("workflow:simplify::nvlabs::nanolize::main"),
                    parse_flow_ref("workflow:review::local::deep-code-review::main@reviewer"),
                ],
            ),
            HookSpec(
                id="pre-promote-gate",
                on="before_promote",
                when=parse_condition("files_changed >= 5 AND not tests_failed"),
                run=[parse_flow_ref("gate:checkpoint")],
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
                        ref=parse_flow_ref("agent:verify::local::verifier::main"),
                    )
                ],
            )
        ],
        hooks=[
            HookSpec(
                id="xss-hook",
                on="after_loop_iter",
                when=parse_condition(hook_when_payload),
                run=[parse_flow_ref("workflow:review::local::deep-code-review::main")],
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


def test_provenance_badges_and_interactive_studio_elements_rendered() -> None:
    doc = _sample_dev_ship_flow()
    html_out = compile_flow_html(doc)

    # Provenance domain pill badges present in rendered HTML
    expected_domains = (
        "optimize::",
        "simplify::",
        "verify::",
        "plan::",
        "build::",
        "debug::",
        "review::",
    )
    for domain in expected_domains:
        assert domain in html_out, f"Missing provenance badge {domain!r} in rendered HTML"

    # Interactive studio controls present
    for required_id in (
        'id="topology-svg"',
        'id="btn-compact"',
        'id="btn-full"',
        'id="btn-theme"',
        'id="btn-md-drawer"',
        'id="btn-copy-md"',
        'id="btn-dl-md"',
        'id="btn-dl-html"',
        'id="sim-diff"',
        'id="sim-tests-failed"',
        'id="sim-iter"',
        'id="sim-nl"',
        'id="inspector-body"',
    ):
        assert required_id in html_out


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


def test_embedded_js_syntax_and_markdown_serializer_parity(tmp_path: Path) -> None:
    """When Node.js is available, verify embedded JS syntax and FLOW.md serializer parity."""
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
    ir_json = _extract_ir_script_payload(html_out)

    # Extract formatCodeSpan..formatFlowMd helpers from js_src and run them against IR
    helper_match = re.search(
        r"(/\* Deterministic Canonical FLOW\.md Serializer.*?)(\n\s*/\* Live Condition Simulator)",
        js_src,
        re.DOTALL,
    )
    assert helper_match is not None
    harness = (
        helper_match.group(1)
        + "\nconst doc = "
        + ir_json
        + ";\nconsole.log(JSON.stringify({raw: formatFlowMd(doc, false), "
        "canon: formatFlowMd(doc, true)}));\n"
    )
    harness_file = tmp_path / "parity.js"
    harness_file.write_text(harness, encoding="utf-8")
    proc = subprocess.run([node, str(harness_file)], capture_output=True, text=True, check=True)
    import json

    result = json.loads(proc.stdout)
    assert result["raw"] == expected_md
    assert result["canon"] == expected_canon_md
