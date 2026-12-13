"""Bidirectional deterministic compiler between FlowDocument IR and self-contained HTML Studio."""

from __future__ import annotations

import html
import json
from html.parser import HTMLParser
from typing import Any

from agenv.errors import RecipeValidationError
from agenv.flow.schema import FlowDocument, FlowRef, FlowStep, LoopStep

FLOW_IR_SCRIPT_ID = "agenv-flow-ir"


def _serialize_ir_json_safe(ir_dict: dict[str, Any]) -> str:
    """Serialize IR JSON with strict escaping so </script> breakout or XSS is impossible."""
    raw = json.dumps(ir_dict, ensure_ascii=False, indent=2)
    return (
        raw.replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


class _FlowIRHTMLParser(HTMLParser):
    """Strict HTML parser extracting the embedded agenv-flow-ir JSON script block."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self._in_ir_script = False
        self._current_chunks: list[str] = []
        self.payloads: list[str] = []
        self.unterminated = False
        self.bad_type: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() != "script":
            return
        attr_map = {k.lower(): (v or "").strip() for k, v in attrs}
        if attr_map.get("id") != FLOW_IR_SCRIPT_ID:
            return
        script_type = attr_map.get("type", "")
        if script_type and script_type.lower() != "application/json":
            self.bad_type = script_type
            return
        self._in_ir_script = True
        self._current_chunks = []

    def handle_data(self, data: str) -> None:
        if self._in_ir_script:
            self._current_chunks.append(data)

    def handle_endtag(self, tag: str) -> None:
        if self._in_ir_script and tag.lower() == "script":
            self.payloads.append("".join(self._current_chunks))
            self._current_chunks = []
            self._in_ir_script = False

    def close(self) -> None:
        super().close()
        if self._in_ir_script:
            self.unterminated = True


def _extract_ir_script_payload(html_text: str) -> str:
    """Extract and validate presence of the single embedded JSON IR script payload."""
    if not isinstance(html_text, str) or not html_text.strip():
        raise RecipeValidationError("HTML input must be a non-empty string")

    parser = _FlowIRHTMLParser()
    try:
        parser.feed(html_text)
        parser.close()
    except Exception as exc:  # pragma: no cover - defensive fail-closed guard
        raise RecipeValidationError(f"Failed to parse HTML document: {exc}") from exc

    if parser.bad_type is not None:
        raise RecipeValidationError(
            f"Invalid type {parser.bad_type!r} on <script id=\"{FLOW_IR_SCRIPT_ID}\">: "
            "expected 'application/json'"
        )
    if parser.unterminated:
        raise RecipeValidationError(
            f"Unterminated <script id=\"{FLOW_IR_SCRIPT_ID}\"> block in HTML"
        )
    if not parser.payloads:
        raise RecipeValidationError(
            f"Missing <script id=\"{FLOW_IR_SCRIPT_ID}\" type=\"application/json\"> block in HTML"
        )
    if len(parser.payloads) > 1:
        raise RecipeValidationError(
            f"Duplicate <script id=\"{FLOW_IR_SCRIPT_ID}\"> blocks found in HTML"
        )

    payload = parser.payloads[0].strip()
    if not payload:
        raise RecipeValidationError(f"Empty JSON payload in <script id=\"{FLOW_IR_SCRIPT_ID}\">")
    return payload


def _collect_provenance_kinds(doc: FlowDocument) -> list[str]:
    """Return ordered unique provenance domain kinds referenced across the flow."""
    seen: list[str] = []
    if doc.provenance and "::" in doc.provenance:
        doc_kind = doc.provenance.split("::", 1)[0]
        if doc_kind and doc_kind not in seen:
            seen.append(doc_kind)
    for ref in doc.all_refs():
        if ref.provenance_kind and ref.provenance_kind not in seen:
            seen.append(ref.provenance_kind)
    return seen


def _escape_html(text: str) -> str:
    return html.escape(text, quote=True)


def _render_ssr_ref_badge(ref: FlowRef) -> str:
    """Render an escaped static provenance + ref pill for SSR fallback."""
    parts: list[str] = []
    if ref.provenance_kind:
        kind_esc = _escape_html(ref.provenance_kind)
        parts.append(f'<span class="prov-pill prov-{kind_esc}">{kind_esc}::</span>')
    prim_esc = _escape_html(ref.primitive)
    canon_esc = _escape_html(ref.canonical)
    parts.append(f'<span class="ssr-ref prim-{prim_esc}">{canon_esc}</span>')
    return " ".join(parts)


def _render_ssr_steps(steps: list[FlowStep]) -> str:
    items: list[str] = []
    for step in steps:
        sid = _escape_html(step.id)
        if isinstance(step, LoopStep):
            until_esc = _escape_html(step.until.raw)
            nested = _render_ssr_steps(step.steps)
            items.append(
                f'<li class="ssr-step ssr-loop"><strong>{sid}</strong> '
                f"<span>loop (max={step.max_iters}, until: {until_esc})</span>"
                f"<ul>{nested}</ul></li>"
            )
        elif step.kind == "chain":
            chain_html = " &rarr; ".join(_render_ssr_ref_badge(r) for r in step.refs)
            items.append(f'<li class="ssr-step"><strong>{sid}</strong> {chain_html}</li>')
        else:
            ref_html = _render_ssr_ref_badge(step.ref)
            items.append(f'<li class="ssr-step"><strong>{sid}</strong> {ref_html}</li>')
    return "".join(items)


def _render_ssr_summary(doc: FlowDocument) -> str:
    """Render an escaped static summary strip with provenance badges before JS hydrates."""
    kinds = _collect_provenance_kinds(doc)
    pills = "".join(
        f'<span class="prov-pill prov-{_escape_html(k)}">{_escape_html(k)}::</span>'
        for k in kinds
    )
    steps_html = _render_ssr_steps(doc.steps)
    hooks_html = ""
    if doc.hooks:
        hook_items = []
        for hook in doc.hooks:
            hid = _escape_html(hook.id)
            hon = _escape_html(hook.on)
            hwhen = _escape_html(hook.when.raw)
            hrun = " &rarr; ".join(_render_ssr_ref_badge(r) for r in hook.run)
            hook_items.append(
                f"<li><strong>{hid}</strong> (on: {hon}, when: {hwhen}): {hrun}</li>"
            )
        hooks_html = f'<ul class="ssr-hooks">{"".join(hook_items)}</ul>'
    name_esc = _escape_html(doc.name)
    prov_esc = _escape_html(doc.provenance)
    desc_esc = _escape_html(doc.description)
    return (
        f'<div id="ssr-fallback" class="ssr-fallback">'
        f'<div class="ssr-head"><strong>{name_esc}</strong> '
        f'<span class="mono">{prov_esc}</span></div>'
        f'<div class="ssr-desc">{desc_esc}</div>'
        f'<div class="ssr-provenance-pills">{pills}</div>'
        f'<ol class="ssr-steps">{steps_html}</ol>'
        f"{hooks_html}"
        f"</div>"
    )


_CSS_TEMPLATE = r"""
:root {
  --bg: #0b0f19;
  --bg-elevated: #111827;
  --bg-card: #131c2e;
  --bg-code: #0d1322;
  --bg-hover: rgba(99, 102, 241, 0.14);
  --border: rgba(148, 163, 184, 0.18);
  --border-strong: rgba(148, 163, 184, 0.34);
  --text: #e2e8f0;
  --text-strong: #f8fafc;
  --text-muted: #94a3b8;
  --accent: #6366f1;
  --accent-2: #06b6d4;
  --agent: #06b6d4;
  --agent-bg: rgba(6, 182, 212, 0.12);
  --workflow: #a855f7;
  --workflow-bg: rgba(168, 85, 247, 0.13);
  --loop: #f59e0b;
  --loop-bg: rgba(245, 158, 11, 0.10);
  --hook: #10b981;
  --hook-alt: #f43f5e;
  --hook-bg: rgba(16, 185, 129, 0.11);
  --gate: #eab308;
  --gate-bg: rgba(234, 179, 8, 0.12);
  --radius: 12px;
  --shadow: 0 12px 32px rgba(0, 0, 0, 0.38);
}

[data-theme="light"] {
  --bg: #f8fafc;
  --bg-elevated: #ffffff;
  --bg-card: #ffffff;
  --bg-code: #f1f5f9;
  --bg-hover: rgba(79, 70, 229, 0.08);
  --border: rgba(15, 23, 42, 0.11);
  --border-strong: rgba(15, 23, 42, 0.24);
  --text: #334155;
  --text-strong: #0f172a;
  --text-muted: #64748b;
  --accent: #4f46e5;
  --accent-2: #0891b2;
  --agent: #0891b2;
  --agent-bg: rgba(8, 145, 178, 0.09);
  --workflow: #7c3aed;
  --workflow-bg: rgba(124, 58, 237, 0.09);
  --loop: #d97706;
  --loop-bg: rgba(217, 119, 6, 0.08);
  --hook: #059669;
  --hook-alt: #e11d48;
  --hook-bg: rgba(5, 150, 105, 0.08);
  --gate: #ca8a04;
  --gate-bg: rgba(202, 138, 4, 0.10);
  --shadow: 0 8px 24px rgba(15, 23, 42, 0.08);
}

* { box-sizing: border-box; }
html, body { height: 100%; margin: 0; }
body {
  font-family: Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
  background: var(--bg);
  color: var(--text);
  line-height: 1.5;
  -webkit-font-smoothing: antialiased;
}
code, pre, .mono {
  font-family: "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
}

.studio-shell {
  display: flex;
  flex-direction: column;
  min-height: 100vh;
}

.topbar {
  position: sticky;
  top: 0;
  z-index: 40;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 18px;
  background: color-mix(in srgb, var(--bg-elevated) 88%, transparent);
  backdrop-filter: blur(12px);
  border-bottom: 1px solid var(--border);
}

.brand-group { display: flex; align-items: center; gap: 12px; min-width: 0; }
.brand-mark {
  width: 30px; height: 30px; border-radius: 9px; flex-shrink: 0;
  background: linear-gradient(135deg, var(--accent), var(--accent-2));
  display: grid; place-items: center; color: #fff; font-weight: 800; font-size: 13px;
  box-shadow: 0 0 18px rgba(99, 102, 241, 0.35);
}
.title-meta { min-width: 0; }
.flow-title {
  margin: 0; font-size: 16px; font-weight: 700; color: var(--text-strong);
  display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
}
.flow-subtitle {
  margin: 2px 0 0; font-size: 12px; color: var(--text-muted);
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 520px;
}

.toolbar { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.btn {
  height: 32px; padding: 0 11px; border-radius: 8px;
  background: var(--bg-code); border: 1px solid var(--border);
  color: var(--text); font-size: 12.5px; font-weight: 500;
  cursor: pointer; display: inline-flex; align-items: center; gap: 6px;
  transition: all 0.16s ease;
}
.btn:hover { border-color: var(--accent); color: var(--text-strong); }
.btn.active {
  background: var(--bg-hover); border-color: var(--accent); color: var(--text-strong);
}
.btn.primary {
  background: linear-gradient(135deg, var(--accent), var(--accent-2));
  border-color: transparent; color: #ffffff; font-weight: 600;
}
.btn.primary:hover { filter: brightness(1.08); }
.btn.danger:hover { border-color: var(--hook-alt); color: var(--hook-alt); }
.btn.sm { height: 26px; padding: 0 8px; font-size: 11.5px; }

.segmented {
  display: inline-flex; border-radius: 8px; overflow: hidden;
  border: 1px solid var(--border); background: var(--bg-code);
}
.segmented button {
  height: 30px; padding: 0 10px; border: none; background: transparent;
  color: var(--text-muted); font-size: 12px; font-weight: 600; cursor: pointer;
}
.segmented button.active { background: var(--accent); color: #fff; }

.chip {
  display: inline-flex; align-items: center; gap: 4px;
  font-size: 11px; font-weight: 600; padding: 2px 7px; border-radius: 999px;
  background: var(--bg-code); border: 1px solid var(--border); color: var(--text-muted);
}

/* Provenance Domain Pill Badges */
.prov-pill {
  display: inline-flex; align-items: center;
  font-family: "JetBrains Mono", ui-monospace, monospace;
  font-size: 10.5px; font-weight: 700; padding: 1px 7px; border-radius: 999px;
  border: 1px solid var(--border); background: var(--bg-code); color: var(--text);
}
.prov-verify {
  color: #10b981; border-color: rgba(16,185,129,0.45); background: rgba(16,185,129,0.12);
}
.prov-optimize {
  color: #f59e0b; border-color: rgba(245,158,11,0.45); background: rgba(245,158,11,0.12);
}
.prov-simplify {
  color: #06b6d4; border-color: rgba(6,182,212,0.45); background: rgba(6,182,212,0.12);
}
.prov-review {
  color: #a855f7; border-color: rgba(168,85,247,0.45); background: rgba(168,85,247,0.12);
}
.prov-repair {
  color: #f43f5e; border-color: rgba(244,63,94,0.45); background: rgba(244,63,94,0.12);
}
.prov-plan {
  color: #38bdf8; border-color: rgba(56,189,248,0.45); background: rgba(56,189,248,0.12);
}
.prov-build {
  color: #6366f1; border-color: rgba(99,102,241,0.45); background: rgba(99,102,241,0.12);
}
.prov-debug {
  color: #fb923c; border-color: rgba(251,146,60,0.45); background: rgba(251,146,60,0.12);
}
.prov-security {
  color: #ef4444; border-color: rgba(239,68,68,0.45); background: rgba(239,68,68,0.12);
}
.prov-evolve {
  color: #ec4899; border-color: rgba(236,72,153,0.45); background: rgba(236,72,153,0.12);
}
.prov-research {
  color: #14b8a6; border-color: rgba(20,184,166,0.45); background: rgba(20,184,166,0.12);
}
.prov-science {
  color: #8b5cf6; border-color: rgba(139,92,246,0.45); background: rgba(139,92,246,0.12);
}
.prov-flow {
  color: #94a3b8; border-color: rgba(148,163,184,0.45); background: rgba(148,163,184,0.12);
}

.workspace {
  flex: 1;
  display: grid;
  grid-template-columns: minmax(0, 1fr) 360px;
  min-height: 0;
}

@media (max-width: 1080px) {
  .workspace { grid-template-columns: 1fr; }
}

.canvas-pane {
  display: flex;
  flex-direction: column;
  min-width: 0;
  border-right: 1px solid var(--border);
}

.legend-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 10px 18px;
  border-bottom: 1px solid var(--border);
  background: var(--bg-elevated);
  font-size: 12px;
}

.legend-items { display: flex; flex-wrap: wrap; align-items: center; gap: 12px; }
.legend-item { display: inline-flex; align-items: center; gap: 6px; color: var(--text-muted); }
.legend-dot { width: 10px; height: 10px; border-radius: 3px; }

.canvas-scroll {
  flex: 1;
  overflow: auto;
  padding: 20px;
  background-image:
    radial-gradient(circle at 1px 1px, var(--border) 1px, transparent 0);
  background-size: 22px 22px;
}

#topology-svg {
  width: 100%;
  max-width: 1080px;
  display: block;
  margin: 0 auto;
  overflow: visible;
}

/* SVG Animations */
@keyframes dashFlow {
  to { stroke-dashoffset: -28; }
}
@keyframes dashFlowFast {
  to { stroke-dashoffset: -40; }
}
@keyframes pulseGlow {
  0%, 100% { opacity: 0.75; }
  50% { opacity: 1; }
}

.edge-flow {
  stroke: var(--border-strong);
  stroke-width: 2;
  fill: none;
}
.edge-active {
  stroke: var(--accent-2);
  stroke-width: 2.2;
  stroke-dasharray: 6 4;
  animation: dashFlow 1.4s linear infinite;
}
.edge-loop-back {
  stroke: var(--loop);
  stroke-width: 2.4;
  fill: none;
  stroke-dasharray: 7 5;
  animation: dashFlow 1.2s linear infinite;
}
.edge-loop-back.loop-hot {
  stroke-width: 3;
  animation: dashFlowFast 0.65s linear infinite;
}
.edge-hook {
  stroke: var(--hook);
  stroke-width: 1.8;
  fill: none;
  stroke-dasharray: 5 5;
  opacity: 0.45;
  transition: opacity 0.2s, stroke-width 0.2s;
}
.edge-hook.hook-fired {
  stroke: var(--hook-alt);
  stroke-width: 2.6;
  opacity: 1;
  animation: dashFlowFast 0.75s linear infinite;
}

.node-group { cursor: pointer; }
.node-card {
  transition: filter 0.16s ease, stroke-width 0.16s ease, opacity 0.2s ease;
}
.node-group:hover .node-card { filter: brightness(1.08); }
.node-selected .node-card { stroke-width: 2.8 !important; }
.node-skipped { opacity: 0.44; }
.node-fired .node-card { animation: pulseGlow 1.6s ease-in-out infinite; }

/* Right Inspector + Simulator Panel */
.side-pane {
  display: flex;
  flex-direction: column;
  background: var(--bg-elevated);
  overflow-y: auto;
  max-height: calc(100vh - 54px);
}

.panel-section {
  padding: 14px 16px;
  border-bottom: 1px solid var(--border);
}
.panel-title {
  margin: 0 0 10px;
  font-size: 11.5px;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.08em;
  color: var(--text-muted);
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.sim-grid { display: flex; flex-direction: column; gap: 10px; }
.sim-row { display: flex; flex-direction: column; gap: 4px; }
.sim-row-head {
  display: flex; align-items: center; justify-content: space-between;
  font-size: 12px; color: var(--text);
}
.sim-row input[type="range"] { width: 100%; accent-color: var(--accent); }
.toggle-row {
  display: flex; align-items: center; justify-content: space-between;
  padding: 6px 9px; border-radius: 8px;
  background: var(--bg-code); border: 1px solid var(--border);
  font-size: 12px; cursor: pointer;
}
.toggle-row input[type="checkbox"] { accent-color: var(--accent); width: 15px; height: 15px; }

.sim-trace {
  margin-top: 8px; padding: 8px 10px; border-radius: 8px;
  background: var(--bg-code); border: 1px solid var(--border);
  font-size: 11.5px; display: flex; flex-direction: column; gap: 4px;
}
.trace-badge {
  display: inline-block; padding: 1px 6px; border-radius: 5px; font-weight: 700;
  font-size: 10.5px; margin-right: 6px;
}
.trace-fire { background: rgba(244,63,94,0.16); color: var(--hook-alt); }
.trace-ok { background: rgba(16,185,129,0.16); color: var(--hook); }
.trace-loop { background: rgba(245,158,11,0.16); color: var(--loop); }

.form-field { display: flex; flex-direction: column; gap: 4px; margin-bottom: 10px; }
.form-field label { font-size: 11.5px; font-weight: 600; color: var(--text-muted); }
.form-field input, .form-field select, .form-field textarea {
  width: 100%; padding: 7px 9px; border-radius: 8px;
  background: var(--bg-code); border: 1px solid var(--border);
  color: var(--text-strong); font-size: 12.5px;
  font-family: "JetBrains Mono", ui-monospace, monospace;
}
.form-field textarea { min-height: 58px; resize: vertical; }
.form-field input:focus, .form-field select:focus, .form-field textarea:focus {
  outline: none; border-color: var(--accent);
}
.field-error {
  font-size: 11.5px; color: var(--hook-alt); margin-top: 4px;
  padding: 6px 8px; border-radius: 7px; background: rgba(244, 63, 94, 0.1);
}
.btn-row { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }
.ref-list-item {
  display: flex; gap: 6px; align-items: center; margin-bottom: 6px;
}
.ref-list-item input { flex: 1; }

/* FLOW.md Preview Drawer */
.drawer {
  border-top: 1px solid var(--border);
  background: var(--bg-elevated);
  display: none;
  flex-direction: column;
}
.drawer.open { display: flex; }
.drawer-head {
  display: flex; align-items: center; justify-content: space-between;
  padding: 8px 18px; border-bottom: 1px solid var(--border);
  font-size: 12px; font-weight: 600;
}
.drawer-pre {
  margin: 0; padding: 14px 18px; max-height: 260px; overflow: auto;
  background: var(--bg-code); color: var(--text-strong);
  font-size: 12px; line-height: 1.55; white-space: pre;
}

.toast {
  position: fixed; bottom: 18px; left: 50%; transform: translateX(-50%);
  padding: 8px 14px; border-radius: 9px;
  background: var(--bg-card); border: 1px solid var(--accent);
  color: var(--text-strong); font-size: 12.5px; font-weight: 600;
  box-shadow: var(--shadow); z-index: 90; display: none;
}
.toast.show { display: block; }

.ssr-fallback {
  padding: 14px 18px;
  border-radius: var(--radius);
  background: var(--bg-card);
  border: 1px solid var(--border);
  margin: 16px auto;
  max-width: 960px;
}
.ssr-provenance-pills { display: flex; flex-wrap: wrap; gap: 6px; margin: 8px 0; }
.ssr-hidden { display: none; }
"""


_JS_TEMPLATE = r"""
(function () {
  "use strict";

  const SVG_NS = "http://www.w3.org/2000/svg";
  const IR_SCRIPT_ID = "agenv-flow-ir";
  const NAME_RE = /^[a-z0-9][a-z0-9_-]{0,63}$/;
  const GATE_OPS = new Set(["freeze", "verify", "checkpoint", "rollback"]);
  const HOOK_TRIGGERS = [
    "after_step",
    "after_loop_iter",
    "before_promote",
    "on_diff_changed"
  ];
  const DET_METRIC_RE = new RegExp(
    "^(diff_lines|files_changed|every_n_iters|iter|iterations|exit_code|" +
    "tests_failed_count|changed_files|added_lines|deleted_lines)" +
    "\\s*(==|!=|>=|<=|>|<)\\s*(-?\\d+)$"
  );
  const DET_BOOL_RE = new RegExp(
    "^(?:(?:not\\s+|!)\\s*)?" +
    "(?:tests_failed|tests_passed|verify_passed|verify_failed|diff_changed|" +
    "always|true|false|" +
    "(?:all\\s+)?(?:pytest|tests|build|lint|ruff)\\s+" +
    "(?:pass(?:es)?|fail(?:s|ed)?))$",
    "i"
  );
  const NL_PREFIX_RE = /^(?:main_agent|judge)\s*:\s*(.+)$/i;

  const PROV_COLORS = {
    verify: "#10b981",
    optimize: "#f59e0b",
    simplify: "#06b6d4",
    review: "#a855f7",
    repair: "#f43f5e",
    plan: "#38bdf8",
    build: "#6366f1",
    debug: "#fb923c",
    security: "#ef4444",
    evolve: "#ec4899",
    research: "#14b8a6",
    science: "#8b5cf6",
    smoke: "#64748b",
    general: "#94a3b8",
    flow: "#94a3b8"
  };

  function el(tag, attrs, text) {
    const node = document.createElement(tag);
    if (attrs) {
      for (const [k, v] of Object.entries(attrs)) {
        if (v !== undefined && v !== null) node.setAttribute(k, String(v));
      }
    }
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function svgEl(tag, attrs, text) {
    const node = document.createElementNS(SVG_NS, tag);
    if (attrs) {
      for (const [k, v] of Object.entries(attrs)) {
        if (v !== undefined && v !== null) node.setAttribute(k, String(v));
      }
    }
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function clearNode(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
  }

  function safeJsonForScript(obj) {
    return JSON.stringify(obj, null, 2)
      .replace(/&/g, "\\u0026")
      .replace(/</g, "\\u003c")
      .replace(/>/g, "\\u003e")
      .replace(/\u2028/g, "\\u2028")
      .replace(/\u2029/g, "\\u2029");
  }

  function truncate(text, maxLen) {
    const s = String(text || "");
    return s.length > maxLen ? s.slice(0, maxLen - 1) + "..." : s;
  }

  function refCompact(ref) {
    if (ref.primitive === "gate" && ref.gate_op) {
      return ref.gate_args && ref.gate_args.length
        ? "gate:" + ref.gate_op + "(" + ref.gate_args.join(", ") + ")"
        : "gate:" + ref.gate_op;
    }
    if (ref.nested_flow_path) return "workflow:" + ref.nested_flow_path;
    if (ref.name) {
      return ref.primitive + ":" + ref.name + (ref.role ? "@" + ref.role : "");
    }
    return ref.canonical || ref.raw;
  }

  function refDisplay(ref, mode) {
    return mode === "compact" ? refCompact(ref) : (ref.canonical || ref.raw);
  }

  function parseFlowRefJS(rawInput) {
    const cleaned = String(rawInput || "").trim();
    if (!cleaned) throw new Error("FlowRef cannot be empty");
    const colonIdx = cleaned.indexOf(":");
    if (colonIdx === -1) {
      throw new Error("FlowRef must start with agent:, workflow:, or gate:");
    }
    const primitive = cleaned.slice(0, colonIdx).trim();
    const target = cleaned.slice(colonIdx + 1).trim();
    if (!["agent", "workflow", "gate"].includes(primitive)) {
      throw new Error("Invalid primitive '" + primitive + "'");
    }
    if (!target || target.startsWith(":")) {
      throw new Error("Expected single ':' after " + primitive);
    }

    if (primitive === "gate") {
      const m = /^([a-z0-9_-]+)(?:\((.*)\))?$/.exec(target);
      if (!m || !GATE_OPS.has(m[1])) {
        throw new Error("Invalid gate op (allowed: freeze, verify, checkpoint, rollback)");
      }
      const gateOp = m[1];
      let gateArgs = [];
      if (m[2] !== undefined) {
        if (!m[2].trim()) throw new Error("Empty gate argument list");
        gateArgs = m[2].split(",").map(function (a) {
          const c = a.trim();
          if (!c) throw new Error("Empty gate argument");
          if (gateOp === "freeze") {
            const norm = c.replace(/\\/g, "/");
            if (norm.startsWith("/") || norm.split("/").includes("..")) {
              throw new Error("Unsafe freeze path: " + c);
            }
          }
          return c;
        });
      }
      const canonical = gateArgs.length
        ? "gate:" + gateOp + "(" + gateArgs.join(", ") + ")"
        : "gate:" + gateOp;
      return {
        raw: canonical,
        primitive: "gate",
        provenance_kind: null,
        source: null,
        name: null,
        branch: null,
        role: null,
        gate_op: gateOp,
        gate_args: gateArgs,
        nested_flow_path: null,
        canonical: canonical
      };
    }

    const isPath = target.endsWith(".flow.md") || target.endsWith(".md") ||
      target.startsWith("./") || target.startsWith("../") || target.includes("/");
    if (isPath) {
      if (primitive !== "workflow") {
        throw new Error("Nested .flow.md path is only allowed on workflow:");
      }
      if (
        !target.endsWith(".flow.md") ||
        target.startsWith("/") ||
        /[\s\x00]/.test(target)
      ) {
        throw new Error("Nested workflow path must be a relative .flow.md path");
      }
      const baseName = target.split("/").pop().replace(/\.flow\.md$/, "");
      const canonical = "workflow:" + target;
      return {
        raw: canonical,
        primitive: "workflow",
        provenance_kind: null,
        source: null,
        name: NAME_RE.test(baseName) ? baseName : null,
        branch: null,
        role: null,
        gate_op: null,
        gate_args: [],
        nested_flow_path: target,
        canonical: canonical
      };
    }

    let role = null;
    let body = target;
    if (target.includes("@")) {
      const idx = target.indexOf("@");
      body = target.slice(0, idx).trim();
      const roleRaw = target.slice(idx + 1).trim();
      if (!body || !roleRaw || roleRaw.includes("@") || !NAME_RE.test(roleRaw)) {
        throw new Error("Invalid @role suffix");
      }
      role = roleRaw;
    }

    const parts = body.split("::").map(function (p) { return p.trim(); });
    if (parts.some(function (p) { return !p; })) {
      throw new Error("Empty coordinate segment");
    }

    let provKind = null, source = null, name = null, branch = null;
    if (parts.length === 1) {
      name = parts[0];
    } else if (parts.length === 2) {
      provKind = parts[0];
      name = parts[1];
    } else if (parts.length === 4) {
      provKind = parts[0];
      source = parts[1];
      name = parts[2];
      branch = parts[3];
    } else {
      throw new Error("Expected <name>, <kind>::<name>, or <kind>::<source>::<name>::<branch>");
    }

    for (const seg of [provKind, source, name, branch]) {
      if (seg !== null && !NAME_RE.test(seg)) {
        throw new Error("Invalid segment '" + seg + "'");
      }
    }

    let base = name;
    if (provKind && source && branch) {
      base = provKind + "::" + source + "::" + name + "::" + branch;
    } else if (provKind) {
      base = provKind + "::" + name;
    }
    if (role) base += "@" + role;
    const canonical = primitive + ":" + base;
    return {
      raw: canonical,
      primitive: primitive,
      provenance_kind: provKind,
      source: source,
      name: name,
      branch: branch,
      role: role,
      gate_op: null,
      gate_args: [],
      nested_flow_path: null,
      canonical: canonical
    };
  }

  function isDetClause(c) {
    const s = c.trim();
    return Boolean(s) && (DET_METRIC_RE.test(s) || DET_BOOL_RE.test(s));
  }

  function isStructuredClause(c) {
    const s = c.trim();
    return isDetClause(s) || NL_PREFIX_RE.test(s);
  }

  function parseConditionJS(rawInput) {
    const cleaned = String(rawInput || "").trim();
    if (!cleaned) throw new Error("Condition expression cannot be empty");
    const hasUAnd = /\s+AND\s+|\s*&&\s*/.test(cleaned);
    const hasUOr = /\s+OR\s+|\s*\|\|\s*/.test(cleaned);
    if (hasUAnd && hasUOr) {
      throw new Error("Mixed AND/OR combinators are not allowed");
    }

    let combinator = "single";
    let clauses = [cleaned];
    if (hasUAnd) {
      clauses = cleaned.split(/\s+AND\s+|\s*&&\s*/).map(function (c) { return c.trim(); });
      combinator = "and";
    } else if (hasUOr) {
      clauses = cleaned.split(/\s+OR\s+|\s*\|\|\s*/).map(function (c) { return c.trim(); });
      combinator = "or";
    } else {
      const lAnd = cleaned.split(/\s+and\s+/).map(function (c) { return c.trim(); });
      const lOr = cleaned.split(/\s+or\s+/).map(function (c) { return c.trim(); });
      if (lAnd.length > 1 && lOr.length === 1 && lAnd.every(isStructuredClause)) {
        clauses = lAnd;
        combinator = "and";
      } else if (lOr.length > 1 && lAnd.length === 1 && lOr.every(isStructuredClause)) {
        clauses = lOr;
        combinator = "or";
      }
    }

    if (clauses.some(function (c) { return !c; })) {
      throw new Error("Empty clause in condition");
    }

    const detExprs = [];
    const nlClauses = [];
    for (const c of clauses) {
      if (isDetClause(c)) {
        detExprs.push(c);
      } else {
        const m = NL_PREFIX_RE.exec(c);
        if (m) {
          const txt = m[1].trim();
          if (!txt) throw new Error("Empty NL clause");
          nlClauses.push(txt);
        } else {
          nlClauses.push(c);
        }
      }
    }
    if (detExprs.length + nlClauses.length === 1) combinator = "single";
    return {
      raw: cleaned,
      deterministic_exprs: detExprs,
      nl_clauses: nlClauses,
      combinator: combinator
    };
  }

  /* Deterministic Canonical FLOW.md Serializer matching agenv.flow.parser.format_flow_md */
  function formatCodeSpan(text) {
    const s = String(text);
    if (!s.includes("`")) return "`" + s + "`";
    let ticks = "``";
    while (s.includes(ticks)) ticks += "`";
    if (s.startsWith("`") || s.endsWith("`") || s.startsWith(" ") || s.endsWith(" ")) {
      return ticks + " " + s + " " + ticks;
    }
    return ticks + s + ticks;
  }

  function formatRefMd(ref, canonicalRefs) {
    return formatCodeSpan(canonicalRefs ? ref.canonical : ref.raw);
  }

  function formatStepLines(steps, indent, numbered, idPrefix, canonicalRefs) {
    const out = [];
    const pad = " ".repeat(indent);
    steps.forEach(function (step, idx) {
      const n = idx + 1;
      const marker = numbered ? (n + ".") : "-";
      const defId = idPrefix + "-" + n;
      const idTag = step.id === defId ? "" : ("**" + step.id + "**: ");
      if (step.kind === "loop") {
        const params = [
          "max=" + step.max_iters,
          "until: " + formatCodeSpan(step.until.raw)
        ];
        if (step.when) params.push("when: " + formatCodeSpan(step.when.raw));
        out.push(pad + marker + " " + idTag + "`loop` (" + params.join(", ") + "):");
        out.push.apply(
          out,
          formatStepLines(step.steps, indent + 3, false, step.id, canonicalRefs)
        );
        return;
      }
      let body = "";
      if (step.kind === "chain") {
        body = step.refs.map(function (r) {
          return formatRefMd(r, canonicalRefs);
        }).join(" -> ");
      } else {
        body = formatRefMd(step.ref, canonicalRefs);
      }
      const whenSuffix = step.when ? (" (when: " + formatCodeSpan(step.when.raw) + ")") : "";
      out.push(pad + marker + " " + idTag + body + whenSuffix);
    });
    return out;
  }

  function formatFlowMd(doc, canonicalRefs) {
    const lines = [
      "---",
      "agenv_flow: " + doc.agenv_flow,
      "name: " + doc.name,
      "provenance: " + doc.provenance,
      "harnesses: [" + doc.harnesses.join(", ") + "]",
      "---",
      "",
      "# " + doc.name
    ];
    if (doc.description) {
      lines.push("");
      doc.description.split("\n").forEach(function (dl) {
        lines.push(dl ? ("> " + dl) : ">");
      });
    }
    lines.push("", "## Flow");
    lines.push.apply(lines, formatStepLines(doc.steps, 0, true, "step", canonicalRefs));
    if (doc.hooks && doc.hooks.length) {
      lines.push("", "## Hooks");
      doc.hooks.forEach(function (hook) {
        const runExpr = hook.run.map(function (r) {
          return formatRefMd(r, canonicalRefs);
        }).join(" -> ");
        lines.push(
          "- **" + hook.id + "** (on: " + formatCodeSpan(hook.on) +
          ", when: " + formatCodeSpan(hook.when.raw) + "): run " + runExpr
        );
      });
    }
    return lines.join("\n").replace(/\s+$/, "") + "\n";
  }

  /* Live Condition Simulator */
  function evalDetExpr(expr, sim) {
    const s = expr.trim();
    const mm = DET_METRIC_RE.exec(s);
    if (mm) {
      const metric = mm[1];
      const op = mm[2];
      const target = parseInt(mm[3], 10);
      if (metric === "every_n_iters" && op === "==" && target > 0) {
        return sim.iter % target === 0;
      }
      const map = {
        diff_lines: sim.diff_lines,
        added_lines: sim.diff_lines,
        deleted_lines: 0,
        files_changed: sim.files_changed,
        changed_files: sim.files_changed,
        every_n_iters: sim.iter,
        iter: sim.iter,
        iterations: sim.iter,
        exit_code: sim.tests_failed ? 1 : 0,
        tests_failed_count: sim.tests_failed ? 1 : 0
      };
      const val = map[metric] !== undefined ? map[metric] : 0;
      if (op === "==") return val === target;
      if (op === "!=") return val !== target;
      if (op === ">=") return val >= target;
      if (op === "<=") return val <= target;
      if (op === ">") return val > target;
      if (op === "<") return val < target;
    }
    const lower = s.toLowerCase();
    let neg = false;
    let body = lower;
    if (body.startsWith("not ")) { neg = true; body = body.slice(4).trim(); }
    else if (body.startsWith("!")) { neg = true; body = body.slice(1).trim(); }
    let res = false;
    if (body === "always" || body === "true") res = true;
    else if (body === "false") res = false;
    else if (body === "diff_changed") res = sim.diff_lines > 0;
    else if (body.includes("fail")) res = sim.tests_failed;
    else if (body.includes("pass")) res = !sim.tests_failed;
    return neg ? !res : res;
  }

  function evalCondition(cond, sim) {
    if (!cond) return true;
    const results = [];
    (cond.deterministic_exprs || []).forEach(function (expr) {
      results.push(evalDetExpr(expr, sim));
    });
    (cond.nl_clauses || []).forEach(function () {
      results.push(Boolean(sim.nl_match));
    });
    if (!results.length) return true;
    if (cond.combinator === "or") return results.some(Boolean);
    return results.every(Boolean);
  }

  /* State */
  const irScriptEl = document.getElementById(IR_SCRIPT_ID);
  const state = {
    doc: JSON.parse(irScriptEl.textContent),
    viewMode: "full",
    theme: "dark",
    selected: null,
    expandedWorkflows: new Set(),
    drawerOpen: false,
    canonicalMd: false,
    sim: {
      diff_lines: 140,
      files_changed: 3,
      tests_failed: true,
      iter: 2,
      nl_match: false
    }
  };

  function collectAllStepIds(steps, out) {
    steps.forEach(function (st) {
      out.add(st.id);
      if (st.kind === "loop") collectAllStepIds(st.steps, out);
    });
    return out;
  }

  function getMaxLoopIters(steps) {
    let maxVal = 5;
    steps.forEach(function (st) {
      if (st.kind === "loop") {
        maxVal = Math.max(maxVal, st.max_iters, getMaxLoopIters(st.steps));
      }
    });
    return maxVal;
  }

  function findStepLocation(steps, targetId, parentLoop) {
    for (let i = 0; i < steps.length; i++) {
      if (steps[i].id === targetId) {
        return { list: steps, index: i, step: steps[i], parentLoop: parentLoop || null };
      }
      if (steps[i].kind === "loop") {
        const nested = findStepLocation(steps[i].steps, targetId, steps[i]);
        if (nested) return nested;
      }
    }
    return null;
  }

  function showToast(msg) {
    const t = document.getElementById("toast");
    t.textContent = msg;
    t.classList.add("show");
    clearTimeout(t._timer);
    t._timer = setTimeout(function () { t.classList.remove("show"); }, 2200);
  }

  function syncEmbeddedIR() {
    irScriptEl.textContent = "\n" + safeJsonForScript(state.doc) + "\n";
  }

  function updateHeader() {
    document.getElementById("flow-name").textContent = state.doc.name;
    document.getElementById("flow-prov").textContent = state.doc.provenance;
    document.getElementById("flow-desc").textContent =
      state.doc.description || "Composable declarative agent flow";
    const hWrap = document.getElementById("flow-harnesses");
    clearNode(hWrap);
    state.doc.harnesses.forEach(function (h) {
      hWrap.appendChild(el("span", { class: "chip mono" }, h));
    });
  }

  function updateMarkdownDrawer() {
    const pre = document.getElementById("md-preview");
    pre.textContent = formatFlowMd(state.doc, state.canonicalMd);
  }

  /* SVG Topology Renderer */
  function drawProvPillSVG(g, x, y, provKind) {
    if (!provKind) return 0;
    const label = provKind + "::";
    const color = PROV_COLORS[provKind] || "#94a3b8";
    const w = Math.max(54, label.length * 7.2 + 14);
    g.appendChild(svgEl("rect", {
      x: x, y: y, width: w, height: 20, rx: 10,
      fill: color, "fill-opacity": "0.16",
      stroke: color, "stroke-opacity": "0.65", "stroke-width": "1"
    }));
    g.appendChild(svgEl("text", {
      x: x + w / 2, y: y + 13.5, "text-anchor": "middle",
      fill: color, "font-size": "10.5", "font-weight": "700",
      "font-family": "JetBrains Mono, ui-monospace, monospace"
    }, label));
    return w + 6;
  }

  function drawBadgeSVG(g, x, y, text, color, bgOpacity) {
    const w = Math.max(44, text.length * 6.6 + 14);
    g.appendChild(svgEl("rect", {
      x: x, y: y, width: w, height: 19, rx: 6,
      fill: color, "fill-opacity": String(bgOpacity || 0.16),
      stroke: color, "stroke-opacity": "0.55", "stroke-width": "1"
    }));
    g.appendChild(svgEl("text", {
      x: x + w / 2, y: y + 13, "text-anchor": "middle",
      fill: color, "font-size": "10", "font-weight": "700",
      "font-family": "JetBrains Mono, ui-monospace, monospace"
    }, text));
    return w + 6;
  }

  function drawShieldIcon(g, x, y, color) {
    const path = "M " + (x + 10) + " " + y +
      " L " + (x + 20) + " " + (y + 4) +
      " L " + (x + 20) + " " + (y + 12) +
      " C " + (x + 20) + " " + (y + 17) + " " + (x + 15) + " " + (y + 21) +
      " " + (x + 10) + " " + (y + 23) +
      " C " + (x + 5) + " " + (y + 21) + " " + x + " " + (y + 17) +
      " " + x + " " + (y + 12) +
      " L " + x + " " + (y + 4) + " Z";
    g.appendChild(svgEl("path", {
      d: path, fill: color, "fill-opacity": "0.18",
      stroke: color, "stroke-width": "1.6"
    }));
    g.appendChild(svgEl("path", {
      d: "M " + (x + 6) + " " + (y + 11.5) +
         " L " + (x + 9) + " " + (y + 14.5) +
         " L " + (x + 14.5) + " " + (y + 8.5),
      fill: "none", stroke: color, "stroke-width": "1.7", "stroke-linecap": "round"
    }));
  }

  function measureStepHeight(step) {
    if (step.kind === "loop") {
      let inner = 0;
      step.steps.forEach(function (child, i) {
        inner += measureStepHeight(child);
        if (i < step.steps.length - 1) inner += 26;
      });
      return 62 + inner + 22;
    }
    if (step.kind === "workflow") {
      return state.expandedWorkflows.has(step.id) ? 158 : 96;
    }
    if (step.kind === "chain") {
      const rows = Math.ceil(step.refs.length / 2);
      return 48 + rows * 68;
    }
    if (step.kind === "gate") return 82;
    return 92;
  }

  function renderTopology() {
    const svg = document.getElementById("topology-svg");
    clearNode(svg);

    const defs = svgEl("defs");
    function addMarker(id, color) {
      const m = svgEl("marker", {
        id: id, viewBox: "0 0 10 10", refX: "8.5", refY: "5",
        markerWidth: "6", markerHeight: "6", orient: "auto-start-reverse"
      });
      m.appendChild(svgEl("path", { d: "M 0 1 L 10 5 L 0 9 z", fill: color }));
      defs.appendChild(m);
    }
    addMarker("arrow-main", "#94a3b8");
    addMarker("arrow-active", "#06b6d4");
    addMarker("arrow-loop", "#f59e0b");
    addMarker("arrow-hook", "#10b981");
    addMarker("arrow-hook-hot", "#f43f5e");
    svg.appendChild(defs);

    const spineX = 48;
    const spineW = 544;
    const hookX = 668;
    const hookW = 356;

    const anchors = {
      after_step: null,
      after_loop_iter: null,
      before_promote: null,
      on_diff_changed: null
    };
    const traceLogs = [];

    let curY = 20;

    // Entry pill
    const entryG = svgEl("g");
    entryG.appendChild(svgEl("rect", {
      x: spineX + spineW / 2 - 78, y: curY, width: 156, height: 28, rx: 14,
      fill: "var(--bg-card)", stroke: "var(--accent)", "stroke-width": "1.4"
    }));
    entryG.appendChild(svgEl("text", {
      x: spineX + spineW / 2, y: curY + 18, "text-anchor": "middle",
      fill: "var(--text-strong)", "font-size": "11", "font-weight": "700",
      "letter-spacing": "0.06em"
    }, "FLOW ENTRY"));
    svg.appendChild(entryG);
    curY += 28;

    function drawConnector(x, y1, y2, active) {
      svg.appendChild(svgEl("line", {
        x1: x, y1: y1, x2: x, y2: y2 - 2,
        class: active ? "edge-flow edge-active" : "edge-flow",
        "marker-end": active ? "url(#arrow-active)" : "url(#arrow-main)"
      }));
    }

    function renderStepNode(step, x, y, w, parentActive) {
      const h = measureStepHeight(step);
      const whenActive = evalCondition(step.when, state.sim);
      const active = parentActive && whenActive;
      const isSelected = state.selected &&
        state.selected.type === "step" && state.selected.id === step.id;

      const anchorPt = { x: x + w, y: y + h / 2 };
      anchors.after_step = anchorPt;
      anchors.on_diff_changed = anchorPt;

      if (step.kind === "loop") {
        anchors.after_loop_iter = { x: x + w, y: y + Math.min(64, h / 2) };
        const untilMet = evalCondition(step.until, state.sim);
        const loopG = svgEl("g", {
          class: "node-group" + (isSelected ? " node-selected" : "") +
            (active ? "" : " node-skipped")
        });
        loopG.addEventListener("click", function (ev) {
          ev.stopPropagation();
          state.selected = { type: "step", id: step.id };
          renderAll();
        });

        loopG.appendChild(svgEl("rect", {
          x: x, y: y, width: w, height: h, rx: 14,
          fill: "var(--loop-bg)", stroke: "var(--loop)",
          "stroke-width": isSelected ? "2.8" : "1.8",
          "stroke-dasharray": "8 4", class: "node-card"
        }));

        // Loop header bar
        loopG.appendChild(svgEl("rect", {
          x: x + 1, y: y + 1, width: w - 2, height: 42, rx: 13,
          fill: "var(--bg-card)", "fill-opacity": "0.86"
        }));
        let hx = x + 14;
        hx += drawBadgeSVG(loopG, hx, y + 12, "LOOP", "#f59e0b", 0.2);
        loopG.appendChild(svgEl("text", {
          x: hx + 4, y: y + 25, fill: "var(--text-strong)",
          "font-size": "12.5", "font-weight": "700",
          "font-family": "JetBrains Mono, ui-monospace, monospace"
        }, step.id));
        const maxLabel = "iter " + Math.min(state.sim.iter, step.max_iters) +
          "/" + step.max_iters;
        drawBadgeSVG(
          loopG, x + w - 210, y + 12, maxLabel, "#f59e0b", 0.16
        );
        drawBadgeSVG(
          loopG, x + w - 118, y + 12,
          untilMet ? "UNTIL MET" : "ITERATING",
          untilMet ? "#10b981" : "#f59e0b", 0.22
        );

        const loopInfo = "until: " + truncate(step.until.raw, 48) +
          (step.when ? ("  |  when: " + truncate(step.when.raw, 24)) : "");
        loopG.appendChild(svgEl("text", {
          x: x + 14, y: y + 54, fill: "var(--text-muted)",
          "font-size": "11", "font-family": "JetBrains Mono, ui-monospace, monospace"
        }, loopInfo));
        svg.appendChild(loopG);

        if (active) {
          traceLogs.push({
            kind: untilMet ? "ok" : "loop",
            tag: untilMet ? "LOOP EXIT" : "LOOP ITER",
            text: step.id + " (" + maxLabel + ") -> " +
              (untilMet ? "until satisfied" : "back-edge active")
          });
        }

        // Render nested children
        let cy = y + 66;
        const childX = x + 22;
        const childW = w - 58;
        step.steps.forEach(function (child, idx) {
          const ch = measureStepHeight(child);
          renderStepNode(child, childX, cy, childW, active);
          if (idx < step.steps.length - 1) {
            drawConnector(childX + childW / 2, cy + ch, cy + ch + 26, active);
          }
          cy += ch + 26;
        });

        // Animated SVG back-edge & moving signal dot
        const bx = x + w - 16;
        const topY = y + 34;
        const botY = y + h - 18;
        const backPathId = "loop-back-" + step.id.replace(/[^a-zA-Z0-9_-]/g, "_");
        const backD = "M " + (childX + childW) + " " + (botY - 12) +
          " C " + (bx + 18) + " " + (botY - 12) + ", " +
          (bx + 18) + " " + (topY + 12) + ", " +
          (x + w - 4) + " " + (topY + 12);
        const loopHot = active && !untilMet;
        svg.appendChild(svgEl("path", {
          id: backPathId, d: backD,
          class: loopHot ? "edge-loop-back loop-hot" : "edge-loop-back",
          "marker-end": "url(#arrow-loop)"
        }));
        if (active) {
          const dot = svgEl("circle", {
            r: loopHot ? "4.8" : "3.4",
            fill: untilMet ? "#10b981" : "#f59e0b"
          });
          const anim = svgEl("animateMotion", {
            dur: loopHot ? "1.6s" : "3.6s",
            repeatCount: "indefinite",
            path: backD
          });
          dot.appendChild(anim);
          svg.appendChild(dot);
        }
        return h;
      }

      const g = svgEl("g", {
        class: "node-group" + (isSelected ? " node-selected" : "") +
          (active ? "" : " node-skipped")
      });
      g.addEventListener("click", function (ev) {
        ev.stopPropagation();
        state.selected = { type: "step", id: step.id };
        renderAll();
      });

      if (step.kind === "chain") {
        g.appendChild(svgEl("rect", {
          x: x, y: y, width: w, height: h, rx: 12,
          fill: "var(--bg-card)", stroke: "var(--accent)",
          "stroke-width": isSelected ? "2.8" : "1.6", class: "node-card"
        }));
        let cx = x + 12;
        cx += drawBadgeSVG(g, cx, y + 10, "CHAIN x" + step.refs.length, "#6366f1", 0.2);
        g.appendChild(svgEl("text", {
          x: cx + 4, y: y + 23, fill: "var(--text-strong)",
          "font-size": "12", "font-weight": "700",
          "font-family": "JetBrains Mono, ui-monospace, monospace"
        }, step.id));
        if (step.when) {
          drawBadgeSVG(
            g, x + w - 122, y + 10,
            active ? "WHEN: TRUE" : "SKIPPED",
            active ? "#10b981" : "#94a3b8", 0.18
          );
        }
        const cols = 2;
        const innerW = (w - 36) / cols;
        step.refs.forEach(function (ref, rIdx) {
          const row = Math.floor(rIdx / cols);
          const col = rIdx % cols;
          const rx = x + 12 + col * (innerW + 12);
          const ry = y + 38 + row * 66;
          const rColor = ref.primitive === "agent"
            ? "#06b6d4" : (ref.primitive === "workflow" ? "#a855f7" : "#eab308");
          g.appendChild(svgEl("rect", {
            x: rx, y: ry, width: innerW, height: 54, rx: 8,
            fill: "var(--bg-code)", stroke: rColor, "stroke-width": "1.3"
          }));
          let px = rx + 8;
          px += drawProvPillSVG(g, px, ry + 7, ref.provenance_kind);
          drawBadgeSVG(g, px, ry + 7, ref.primitive.toUpperCase(), rColor, 0.18);
          g.appendChild(svgEl("text", {
            x: rx + 8, y: ry + 42, fill: "var(--text-strong)",
            "font-size": "11", "font-family": "JetBrains Mono, ui-monospace, monospace"
          }, truncate(refDisplay(ref, state.viewMode), 30)));
          if (rIdx < step.refs.length - 1 && col === 0) {
            g.appendChild(svgEl("text", {
              x: rx + innerW + 2, y: ry + 32, fill: "var(--text-muted)",
              "font-size": "13", "font-weight": "700"
            }, "->"));
          }
        });
        svg.appendChild(g);
        return h;
      }

      const ref = step.ref;
      const isGate = step.kind === "gate";
      const isWf = step.kind === "workflow";
      const strokeColor = isGate ? "var(--gate)" : (isWf ? "var(--workflow)" : "var(--agent)");
      const fillColor = isGate
        ? "var(--gate-bg)" : (isWf ? "var(--workflow-bg)" : "var(--agent-bg)");
      const primColor = isGate ? "#eab308" : (isWf ? "#a855f7" : "#06b6d4");

      g.appendChild(svgEl("rect", {
        x: x, y: y, width: w, height: h, rx: 12,
        fill: fillColor, stroke: strokeColor,
        "stroke-width": isSelected ? "2.8" : "1.6", class: "node-card"
      }));
      // Left accent stripe
      g.appendChild(svgEl("rect", {
        x: x, y: y + 8, width: 4, height: h - 16, rx: 2, fill: primColor
      }));

      let bx = x + 14;
      if (isGate) {
        drawShieldIcon(g, bx, y + 12, primColor);
        bx += 28;
      }
      bx += drawBadgeSVG(g, bx, y + 12, step.kind.toUpperCase(), primColor, 0.22);
      bx += drawProvPillSVG(g, bx, y + 12, ref.provenance_kind);
      if (ref.role) {
        bx += drawBadgeSVG(g, bx, y + 12, "@" + ref.role, "#6366f1", 0.2);
      }

      g.appendChild(svgEl("text", {
        x: x + w - 14, y: y + 25, "text-anchor": "end",
        fill: "var(--text-muted)", "font-size": "11",
        "font-family": "JetBrains Mono, ui-monospace, monospace"
      }, step.id));

      g.appendChild(svgEl("text", {
        x: x + 16, y: y + 54, fill: "var(--text-strong)",
        "font-size": "13", "font-weight": "600",
        "font-family": "JetBrains Mono, ui-monospace, monospace"
      }, truncate(refDisplay(ref, state.viewMode), 56)));

      if (step.when) {
        const wText = (active ? "ACTIVE" : "SKIPPED") + " | when: " +
          truncate(step.when.raw, 34);
        drawBadgeSVG(
          g, x + 14, y + h - 26, wText,
          active ? "#10b981" : "#94a3b8", 0.18
        );
      } else if (isGate && ref.gate_args && ref.gate_args.length) {
        drawBadgeSVG(
          g, x + 14, y + h - 26,
          "locks: " + truncate(ref.gate_args.join(", "), 44),
          "#eab308", 0.16
        );
      } else if (isWf) {
        const expanded = state.expandedWorkflows.has(step.id);
        const btnG = svgEl("g", { style: "cursor:pointer" });
        btnG.addEventListener("click", function (ev) {
          ev.stopPropagation();
          if (expanded) state.expandedWorkflows.delete(step.id);
          else state.expandedWorkflows.add(step.id);
          renderAll();
        });
        drawBadgeSVG(
          btnG, x + 14, y + 66,
          expanded ? "- Hide Sub-Stages" : "+ Inspect Nested Workflow",
          "#a855f7", 0.22
        );
        g.appendChild(btnG);

        if (expanded) {
          g.appendChild(svgEl("rect", {
            x: x + 14, y: y + 94, width: w - 28, height: 52, rx: 8,
            fill: "var(--bg-card)", stroke: "#a855f7", "stroke-opacity": "0.45"
          }));
          const metaLine = ref.nested_flow_path
            ? "Nested .flow.md: " + ref.nested_flow_path
            : "Source: " + (ref.source || "local") + "  |  Branch: " +
              (ref.branch || "main") + "  |  Isolated git-worktree";
          g.appendChild(svgEl("text", {
            x: x + 24, y: y + 114, fill: "var(--text)",
            "font-size": "11", "font-family": "JetBrains Mono, ui-monospace, monospace"
          }, truncate(metaLine, 58)));
          g.appendChild(svgEl("text", {
            x: x + 24, y: y + 134, fill: "#a855f7",
            "font-size": "10.5", "font-weight": "600",
            "font-family": "JetBrains Mono, ui-monospace, monospace"
          }, "sub-stages: prepare -> execute -> checkpoint -> verify"));
        }
      }

      svg.appendChild(g);
      return h;
    }

    state.doc.steps.forEach(function (step) {
      drawConnector(spineX + spineW / 2, curY, curY + 26, true);
      curY += 26;
      const sh = renderStepNode(step, spineX, curY, spineW, true);
      curY += sh;
    });

    anchors.before_promote = { x: spineX + spineW, y: curY - 24 };
    drawConnector(spineX + spineW / 2, curY, curY + 26, true);
    curY += 26;

    // Exit pill
    svg.appendChild(svgEl("rect", {
      x: spineX + spineW / 2 - 84, y: curY, width: 168, height: 28, rx: 14,
      fill: "var(--bg-card)", stroke: "var(--hook)", "stroke-width": "1.4"
    }));
    svg.appendChild(svgEl("text", {
      x: spineX + spineW / 2, y: curY + 18, "text-anchor": "middle",
      fill: "var(--text-strong)", "font-size": "11", "font-weight": "700",
      "letter-spacing": "0.06em"
    }, "FLOW COMPLETE"));
    const spineEndY = curY + 46;

    // Hook Side-Rail Event Trigger Bus
    let hookY = 20;
    svg.appendChild(svgEl("rect", {
      x: hookX, y: hookY, width: hookW, height: 28, rx: 10,
      fill: "var(--bg-card)", stroke: "var(--hook)", "stroke-width": "1.3"
    }));
    svg.appendChild(svgEl("text", {
      x: hookX + hookW / 2, y: hookY + 18, "text-anchor": "middle",
      fill: "var(--hook)", "font-size": "11", "font-weight": "700",
      "letter-spacing": "0.08em"
    }, "HOOK EVENT TRIGGER BUS"));
    hookY += 44;

    if (!state.doc.hooks.length) {
      svg.appendChild(svgEl("rect", {
        x: hookX, y: hookY, width: hookW, height: 74, rx: 12,
        fill: "var(--bg-card)", stroke: "var(--border)", "stroke-dasharray": "6 4"
      }));
      svg.appendChild(svgEl("text", {
        x: hookX + hookW / 2, y: hookY + 42, "text-anchor": "middle",
        fill: "var(--text-muted)", "font-size": "12"
      }, "No hooks declared (use Inspector to add)"));
      hookY += 94;
    }

    state.doc.hooks.forEach(function (hook) {
      const fired = evalCondition(hook.when, state.sim);
      const isSelected = state.selected &&
        state.selected.type === "hook" && state.selected.id === hook.id;
      const runRows = hook.run.length;
      const hh = 82 + runRows * 28;
      const borderCol = fired ? "var(--hook-alt)" : "var(--hook)";

      const srcPt = anchors[hook.on] || anchors.after_step ||
        { x: spineX + spineW, y: 120 };
      const dstPt = { x: hookX, y: hookY + 32 };
      const midX = (srcPt.x + dstPt.x) / 2;
      const pathD = "M " + srcPt.x + " " + srcPt.y +
        " C " + midX + " " + srcPt.y + ", " +
        midX + " " + dstPt.y + ", " +
        (dstPt.x - 4) + " " + dstPt.y;

      svg.appendChild(svgEl("path", {
        d: pathD,
        class: fired ? "edge-hook hook-fired" : "edge-hook",
        "marker-end": fired ? "url(#arrow-hook-hot)" : "url(#arrow-hook)"
      }));
      if (fired) {
        const pulse = svgEl("circle", { r: "4.5", fill: "#f43f5e" });
        pulse.appendChild(svgEl("animateMotion", {
          dur: "1.4s", repeatCount: "indefinite", path: pathD
        }));
        svg.appendChild(pulse);
        traceLogs.push({
          kind: "fire",
          tag: "HOOK FIRED",
          text: hook.id + " (" + hook.on + ") -> " +
            hook.run.map(refCompact).join(" -> ")
        });
      }

      const hg = svgEl("g", {
        class: "node-group" + (isSelected ? " node-selected" : "") +
          (fired ? " node-fired" : "")
      });
      hg.addEventListener("click", function (ev) {
        ev.stopPropagation();
        state.selected = { type: "hook", id: hook.id };
        renderAll();
      });

      hg.appendChild(svgEl("rect", {
        x: hookX, y: hookY, width: hookW, height: hh, rx: 12,
        fill: fired ? "rgba(244,63,94,0.11)" : "var(--hook-bg)",
        stroke: borderCol, "stroke-width": isSelected ? "2.8" : "1.6",
        class: "node-card"
      }));

      let hx = hookX + 12;
      hx += drawBadgeSVG(hg, hx, hookY + 11, hook.on, fired ? "#f43f5e" : "#10b981", 0.2);
      drawBadgeSVG(
        hg, hookX + hookW - 72, hookY + 11,
        fired ? "FIRED" : "IDLE",
        fired ? "#f43f5e" : "#94a3b8", 0.22
      );
      hg.appendChild(svgEl("text", {
        x: hookX + 12, y: hookY + 46, fill: "var(--text-strong)",
        "font-size": "12.5", "font-weight": "700",
        "font-family": "JetBrains Mono, ui-monospace, monospace"
      }, hook.id));
      hg.appendChild(svgEl("text", {
        x: hookX + 12, y: hookY + 65, fill: "var(--text-muted)",
        "font-size": "10.5", "font-family": "JetBrains Mono, ui-monospace, monospace"
      }, "when: " + truncate(hook.when.raw, 42)));

      hook.run.forEach(function (r, idx) {
        const ry = hookY + 76 + idx * 28;
        let rx = hookX + 12;
        rx += drawProvPillSVG(hg, rx, ry, r.provenance_kind);
        hg.appendChild(svgEl("text", {
          x: rx + 2, y: ry + 14, fill: "var(--text-strong)",
          "font-size": "10.8", "font-family": "JetBrains Mono, ui-monospace, monospace"
        }, truncate(refDisplay(r, state.viewMode), 34)));
      });

      svg.appendChild(hg);
      hookY += hh + 20;
    });

    const totalH = Math.max(spineEndY, hookY + 24, 340);
    svg.setAttribute("viewBox", "0 0 1044 " + totalH);
    svg.setAttribute("height", String(totalH));

    // Update Simulator Trace
    const traceEl = document.getElementById("sim-trace");
    clearNode(traceEl);
    if (!traceLogs.length) {
      traceEl.appendChild(el("div", null, "All unconditional steps execute; no hooks fired."));
    } else {
      traceLogs.forEach(function (entry) {
        const row = el("div");
        const cls = entry.kind === "fire"
          ? "trace-badge trace-fire"
          : (entry.kind === "loop" ? "trace-badge trace-loop" : "trace-badge trace-ok");
        row.appendChild(el("span", { class: cls }, entry.tag));
        row.appendChild(el("span", { class: "mono" }, entry.text));
        traceEl.appendChild(row);
      });
    }
  }

  /* Inspector & Visual Editor */
  function renderInspector() {
    const body = document.getElementById("inspector-body");
    clearNode(body);

    const addBar = el("div", { class: "btn-row", style: "margin-top:0;margin-bottom:12px" });
    const addStepBtn = el("button", { class: "btn sm", type: "button" }, "+ Step");
    addStepBtn.addEventListener("click", function () { addNewStep(state.doc.steps, "step"); });
    const addChainBtn = el("button", { class: "btn sm", type: "button" }, "+ Chain");
    addChainBtn.addEventListener("click", function () { addNewChain(state.doc.steps, "chain"); });
    const addLoopBtn = el("button", { class: "btn sm", type: "button" }, "+ Loop");
    addLoopBtn.addEventListener("click", function () { addNewLoop(); });
    const addHookBtn = el("button", { class: "btn sm", type: "button" }, "+ Hook");
    addHookBtn.addEventListener("click", function () { addNewHook(); });
    const metaBtn = el("button", { class: "btn sm", type: "button" }, "Flow Meta");
    metaBtn.addEventListener("click", function () {
      state.selected = null;
      renderAll();
    });
    addBar.append(addStepBtn, addChainBtn, addLoopBtn, addHookBtn, metaBtn);
    body.appendChild(addBar);

    const errBox = el("div", { class: "field-error", style: "display:none" });
    function showErr(msg) {
      errBox.textContent = msg;
      errBox.style.display = "block";
    }
    function clearErr() {
      errBox.style.display = "none";
    }

    if (!state.selected) {
      renderFlowMetaEditor(body, errBox, showErr, clearErr);
      body.appendChild(errBox);
      return;
    }

    if (state.selected.type === "step") {
      const loc = findStepLocation(state.doc.steps, state.selected.id, null);
      if (!loc) {
        state.selected = null;
        renderInspector();
        return;
      }
      renderStepEditor(body, loc, errBox, showErr, clearErr);
      body.appendChild(errBox);
      return;
    }

    if (state.selected.type === "hook") {
      const hIdx = state.doc.hooks.findIndex(function (h) {
        return h.id === state.selected.id;
      });
      if (hIdx === -1) {
        state.selected = null;
        renderInspector();
        return;
      }
      renderHookEditor(body, hIdx, errBox, showErr, clearErr);
      body.appendChild(errBox);
    }
  }

  function makeUniqueId(base, existingSet) {
    let candidate = base;
    let n = 1;
    while (existingSet.has(candidate)) {
      n += 1;
      candidate = base + "-" + n;
    }
    return candidate;
  }

  function addNewStep(targetList, prefix) {
    const ids = collectAllStepIds(state.doc.steps, new Set());
    const id = makeUniqueId(prefix + "-" + (targetList.length + 1), ids);
    const ref = parseFlowRefJS("agent:verify::local::verifier::main");
    targetList.push({ kind: "agent", id: id, ref: ref, when: null });
    state.selected = { type: "step", id: id };
    commitAndRender("Added step " + id);
  }

  function addNewChain(targetList, prefix) {
    const ids = collectAllStepIds(state.doc.steps, new Set());
    const id = makeUniqueId(prefix + "-" + (targetList.length + 1), ids);
    targetList.push({
      kind: "chain",
      id: id,
      refs: [
        parseFlowRefJS("workflow:optimize::dagroup-pku::researchboost::main"),
        parseFlowRefJS("workflow:simplify::nvlabs::nanolize::main")
      ],
      when: null
    });
    state.selected = { type: "step", id: id };
    commitAndRender("Added chain " + id);
  }

  function addNewLoop() {
    const ids = collectAllStepIds(state.doc.steps, new Set());
    const id = makeUniqueId("loop-" + (state.doc.steps.length + 1), ids);
    const childId = makeUniqueId(id + "-1", ids);
    const childRef = parseFlowRefJS("agent:build::local::coder::main");
    state.doc.steps.push({
      kind: "loop",
      id: id,
      max_iters: 3,
      until: parseConditionJS("pytest passes"),
      steps: [{ kind: "agent", id: childId, ref: childRef, when: null }],
      when: null
    });
    state.selected = { type: "step", id: id };
    commitAndRender("Added loop " + id);
  }

  function addNewHook() {
    const ids = new Set(state.doc.hooks.map(function (h) { return h.id; }));
    const id = makeUniqueId("hook-" + (state.doc.hooks.length + 1), ids);
    state.doc.hooks.push({
      id: id,
      on: "after_loop_iter",
      when: parseConditionJS("diff_lines >= 120"),
      run: [parseFlowRefJS("workflow:simplify::nvlabs::nanolize::main")]
    });
    state.selected = { type: "hook", id: id };
    commitAndRender("Added hook " + id);
  }

  function renderFlowMetaEditor(container, errBox, showErr, clearErr) {
    container.appendChild(el("div", { class: "chip", style: "margin-bottom:10px" },
      "Click any canvas node to edit it, or edit flow metadata below"));

    const nameInput = el("input", { value: state.doc.name });
    const provInput = el("input", { value: state.doc.provenance });
    const descInput = el("textarea");
    descInput.value = state.doc.description || "";

    function addField(lbl, input) {
      const wrap = el("div", { class: "form-field" });
      wrap.append(el("label", null, lbl), input);
      container.appendChild(wrap);
    }
    addField("Flow Name", nameInput);
    addField("Provenance (kind::source::name::branch)", provInput);
    addField("Description", descInput);

    const saveBtn = el("button", { class: "btn primary", type: "button" }, "Apply Metadata");
    saveBtn.addEventListener("click", function () {
      clearErr();
      const n = nameInput.value.trim();
      const p = provInput.value.trim();
      if (!NAME_RE.test(n)) { showErr("Invalid flow name"); return; }
      const pParts = p.split("::");
      if (pParts.length !== 4 || !pParts.every(function (s) { return NAME_RE.test(s); })) {
        showErr("Provenance must be <kind>::<source>::<name>::<branch>");
        return;
      }
      state.doc.name = n;
      state.doc.provenance = p;
      state.doc.description = descInput.value.trim();
      commitAndRender("Updated flow metadata");
    });
    container.appendChild(saveBtn);
  }

  function renderStepEditor(container, loc, errBox, showErr, clearErr) {
    const step = loc.step;
    const idInput = el("input", { value: step.id });
    const whenInput = el("input", {
      value: step.when ? step.when.raw : "",
      placeholder: "Optional condition (e.g. tests_failed)"
    });

    function addField(lbl, input) {
      const wrap = el("div", { class: "form-field" });
      wrap.append(el("label", null, lbl), input);
      container.appendChild(wrap);
    }

    addField("Step ID", idInput);

    let refInput = null;
    let maxInput = null;
    let untilInput = null;
    let chainInputs = [];

    if (step.kind === "loop") {
      maxInput = el("input", {
        type: "number", min: "1", max: "50", value: String(step.max_iters)
      });
      untilInput = el("input", { value: step.until.raw });
      addField("Max Iterations (1..50)", maxInput);
      addField("Until Condition", untilInput);
    } else if (step.kind === "chain") {
      const wrap = el("div", { class: "form-field" });
      wrap.appendChild(el("label", null, "Chained FlowRefs (min 2)"));
      step.refs.forEach(function (r, idx) {
        const row = el("div", { class: "ref-list-item" });
        const inp = el("input", { value: r.canonical || r.raw });
        chainInputs.push(inp);
        const del = el("button", { class: "btn sm danger", type: "button" }, "x");
        del.addEventListener("click", function () {
          if (step.refs.length <= 2) { showErr("Chain requires at least 2 refs"); return; }
          step.refs.splice(idx, 1);
          commitAndRender("Removed chain ref");
        });
        row.append(inp, del);
        wrap.appendChild(row);
      });
      const addRefBtn = el("button", { class: "btn sm", type: "button" }, "+ Add Chain Ref");
      addRefBtn.addEventListener("click", function () {
        step.refs.push(parseFlowRefJS("agent:verify::local::verifier::main"));
        commitAndRender("Added chain ref");
      });
      wrap.appendChild(addRefBtn);
      container.appendChild(wrap);
    } else {
      refInput = el("input", { value: step.ref.canonical || step.ref.raw });
      addField("FlowRef (agent:/workflow:/gate:)", refInput);
    }

    addField("When Condition (optional)", whenInput);

    const actions = el("div", { class: "btn-row" });
    const applyBtn = el("button", { class: "btn primary sm", type: "button" }, "Apply");
    applyBtn.addEventListener("click", function () {
      clearErr();
      try {
        const newId = idInput.value.trim();
        if (!NAME_RE.test(newId)) throw new Error("Invalid step id '" + newId + "'");
        const existing = collectAllStepIds(state.doc.steps, new Set());
        existing.delete(step.id);
        if (existing.has(newId)) throw new Error("Duplicate step id '" + newId + "'");

        const whenRaw = whenInput.value.trim();
        const newWhen = whenRaw ? parseConditionJS(whenRaw) : null;

        if (step.kind === "loop") {
          const m = parseInt(maxInput.value, 10);
          if (isNaN(m) || m < 1 || m > 50) throw new Error("max_iters must be 1..50");
          const newUntil = parseConditionJS(untilInput.value);
          step.id = newId;
          step.max_iters = m;
          step.until = newUntil;
          step.when = newWhen;
        } else if (step.kind === "chain") {
          const parsedRefs = chainInputs.map(function (inp) {
            return parseFlowRefJS(inp.value);
          });
          if (parsedRefs.length < 2) throw new Error("Chain requires >= 2 refs");
          step.id = newId;
          step.refs = parsedRefs;
          step.when = newWhen;
        } else {
          const parsedRef = parseFlowRefJS(refInput.value);
          step.id = newId;
          step.kind = parsedRef.primitive;
          step.ref = parsedRef;
          step.when = newWhen;
        }
        state.selected = { type: "step", id: step.id };
        commitAndRender("Saved step " + step.id);
      } catch (e) {
        showErr(e.message);
      }
    });

    const upBtn = el("button", { class: "btn sm", type: "button" }, "Up");
    upBtn.addEventListener("click", function () {
      if (loc.index <= 0) return;
      const tmp = loc.list[loc.index - 1];
      loc.list[loc.index - 1] = loc.list[loc.index];
      loc.list[loc.index] = tmp;
      commitAndRender("Moved step up");
    });

    const downBtn = el("button", { class: "btn sm", type: "button" }, "Down");
    downBtn.addEventListener("click", function () {
      if (loc.index >= loc.list.length - 1) return;
      const tmp = loc.list[loc.index + 1];
      loc.list[loc.index + 1] = loc.list[loc.index];
      loc.list[loc.index] = tmp;
      commitAndRender("Moved step down");
    });

    const delBtn = el("button", { class: "btn sm danger", type: "button" }, "Delete");
    delBtn.addEventListener("click", function () {
      clearErr();
      if (loc.list.length <= 1) {
        showErr("Cannot delete the last step in a flow or loop");
        return;
      }
      loc.list.splice(loc.index, 1);
      state.selected = null;
      commitAndRender("Deleted step " + step.id);
    });

    actions.append(applyBtn, upBtn, downBtn, delBtn);
    if (step.kind === "loop") {
      const addChildBtn = el("button", { class: "btn sm", type: "button" }, "+ Child Step");
      addChildBtn.addEventListener("click", function () {
        addNewStep(step.steps, step.id);
      });
      actions.appendChild(addChildBtn);
    }
    container.appendChild(actions);
  }

  function renderHookEditor(container, hIdx, errBox, showErr, clearErr) {
    const hook = state.doc.hooks[hIdx];
    const idInput = el("input", { value: hook.id });
    const onSelect = el("select");
    HOOK_TRIGGERS.forEach(function (t) {
      const opt = el("option", { value: t }, t);
      if (t === hook.on) opt.selected = true;
      onSelect.appendChild(opt);
    });
    const whenInput = el("input", { value: hook.when.raw });

    function addField(lbl, input) {
      const wrap = el("div", { class: "form-field" });
      wrap.append(el("label", null, lbl), input);
      container.appendChild(wrap);
    }
    addField("Hook ID", idInput);
    addField("Trigger Event (on)", onSelect);
    addField("When Condition", whenInput);

    const runInputs = [];
    const runWrap = el("div", { class: "form-field" });
    runWrap.appendChild(el("label", null, "Run FlowRefs (chained)"));
    hook.run.forEach(function (r, idx) {
      const row = el("div", { class: "ref-list-item" });
      const inp = el("input", { value: r.canonical || r.raw });
      runInputs.push(inp);
      const del = el("button", { class: "btn sm danger", type: "button" }, "x");
      del.addEventListener("click", function () {
        if (hook.run.length <= 1) { showErr("Hook requires at least 1 run ref"); return; }
        hook.run.splice(idx, 1);
        commitAndRender("Removed hook run ref");
      });
      row.append(inp, del);
      runWrap.appendChild(row);
    });
    const addRunBtn = el("button", { class: "btn sm", type: "button" }, "+ Add Run Ref");
    addRunBtn.addEventListener("click", function () {
      hook.run.push(parseFlowRefJS("workflow:review::local::deep-code-review::main"));
      commitAndRender("Added hook run ref");
    });
    runWrap.appendChild(addRunBtn);
    container.appendChild(runWrap);

    const actions = el("div", { class: "btn-row" });
    const applyBtn = el("button", { class: "btn primary sm", type: "button" }, "Apply");
    applyBtn.addEventListener("click", function () {
      clearErr();
      try {
        const newId = idInput.value.trim();
        if (!NAME_RE.test(newId)) throw new Error("Invalid hook id '" + newId + "'");
        const dup = state.doc.hooks.some(function (h, i) {
          return i !== hIdx && h.id === newId;
        });
        if (dup) throw new Error("Duplicate hook id '" + newId + "'");
        const newWhen = parseConditionJS(whenInput.value);
        const newRun = runInputs.map(function (inp) { return parseFlowRefJS(inp.value); });
        if (!newRun.length) throw new Error("Hook requires >= 1 run ref");
        hook.id = newId;
        hook.on = onSelect.value;
        hook.when = newWhen;
        hook.run = newRun;
        state.selected = { type: "hook", id: hook.id };
        commitAndRender("Saved hook " + hook.id);
      } catch (e) {
        showErr(e.message);
      }
    });

    const upHookBtn = el("button", { class: "btn sm", type: "button" }, "Up");
    upHookBtn.addEventListener("click", function () {
      if (hIdx <= 0) return;
      const tmp = state.doc.hooks[hIdx - 1];
      state.doc.hooks[hIdx - 1] = state.doc.hooks[hIdx];
      state.doc.hooks[hIdx] = tmp;
      commitAndRender("Moved hook up");
    });

    const downHookBtn = el("button", { class: "btn sm", type: "button" }, "Down");
    downHookBtn.addEventListener("click", function () {
      if (hIdx >= state.doc.hooks.length - 1) return;
      const tmp = state.doc.hooks[hIdx + 1];
      state.doc.hooks[hIdx + 1] = state.doc.hooks[hIdx];
      state.doc.hooks[hIdx] = tmp;
      commitAndRender("Moved hook down");
    });

    const delBtn = el("button", { class: "btn sm danger", type: "button" }, "Delete Hook");
    delBtn.addEventListener("click", function () {
      state.doc.hooks.splice(hIdx, 1);
      state.selected = null;
      commitAndRender("Deleted hook " + hook.id);
    });

    actions.append(applyBtn, upHookBtn, downHookBtn, delBtn);
    container.appendChild(actions);
  }

  function syncSimControls() {
    const maxIters = getMaxLoopIters(state.doc.steps);
    const iterSlider = document.getElementById("sim-iter");
    iterSlider.max = String(maxIters);
    if (state.sim.iter > maxIters) state.sim.iter = maxIters;
    iterSlider.value = String(state.sim.iter);
    document.getElementById("sim-iter-val").textContent =
      state.sim.iter + " / " + maxIters;
    document.getElementById("sim-diff-val").textContent =
      state.sim.diff_lines + " lines";
    document.getElementById("sim-files-val").textContent =
      state.sim.files_changed + " files";
  }

  function commitAndRender(toastMsg) {
    syncEmbeddedIR();
    renderAll();
    if (toastMsg) showToast(toastMsg);
  }

  function renderAll() {
    updateHeader();
    syncSimControls();
    renderTopology();
    renderInspector();
    updateMarkdownDrawer();
  }

  function downloadBlob(filename, content, mime) {
    const blob = new Blob([content], { type: mime });
    const url = URL.createObjectURL(blob);
    const a = el("a", { href: url, download: filename });
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    setTimeout(function () { URL.revokeObjectURL(url); }, 500);
  }

  function buildUpdatedHtml() {
    syncEmbeddedIR();
    const clone = document.documentElement.cloneNode(true);
    clone.removeAttribute("data-theme");
    const cloneTitle = clone.querySelector("title");
    if (cloneTitle) cloneTitle.textContent = state.doc.name + " - agenv Flow Studio";
    const cloneIr = clone.querySelector("#" + IR_SCRIPT_ID);
    if (cloneIr) cloneIr.textContent = "\n" + safeJsonForScript(state.doc) + "\n";
    const cloneSvg = clone.querySelector("#topology-svg");
    if (cloneSvg) clearNode(cloneSvg);
    const cloneInsp = clone.querySelector("#inspector-body");
    if (cloneInsp) clearNode(cloneInsp);
    const cloneMd = clone.querySelector("#md-preview");
    if (cloneMd) cloneMd.textContent = "";
    const cloneToast = clone.querySelector("#toast");
    if (cloneToast) {
      cloneToast.textContent = "";
      cloneToast.classList.remove("show");
    }
    return "<!DOCTYPE html>\n" + clone.outerHTML;
  }

  /* Wire controls */
  document.getElementById("btn-compact").addEventListener("click", function () {
    state.viewMode = "compact";
    document.getElementById("btn-compact").classList.add("active");
    document.getElementById("btn-full").classList.remove("active");
    renderTopology();
  });

  document.getElementById("btn-full").addEventListener("click", function () {
    state.viewMode = "full";
    document.getElementById("btn-full").classList.add("active");
    document.getElementById("btn-compact").classList.remove("active");
    renderTopology();
  });

  document.getElementById("btn-theme").addEventListener("click", function () {
    state.theme = state.theme === "dark" ? "light" : "dark";
    if (state.theme === "light") {
      document.documentElement.setAttribute("data-theme", "light");
    } else {
      document.documentElement.removeAttribute("data-theme");
    }
    document.getElementById("btn-theme").textContent =
      state.theme === "dark" ? "Light Mode" : "Dark Mode";
  });

  document.getElementById("btn-md-drawer").addEventListener("click", function () {
    state.drawerOpen = !state.drawerOpen;
    document.getElementById("md-drawer").classList.toggle("open", state.drawerOpen);
    document.getElementById("btn-md-drawer").classList.toggle("active", state.drawerOpen);
  });

  document.getElementById("chk-canonical-md").addEventListener("change", function (e) {
    state.canonicalMd = Boolean(e.target.checked);
    updateMarkdownDrawer();
  });

  document.getElementById("btn-copy-md").addEventListener("click", function () {
    const md = formatFlowMd(state.doc, state.canonicalMd);
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(md).then(function () {
        showToast("Copied FLOW.md to clipboard");
      });
    } else {
      const ta = el("textarea", { style: "position:fixed;opacity:0" });
      ta.value = md;
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      document.body.removeChild(ta);
      showToast("Copied FLOW.md");
    }
  });

  document.getElementById("btn-dl-md").addEventListener("click", function () {
    const md = formatFlowMd(state.doc, state.canonicalMd);
    downloadBlob(state.doc.name + ".flow.md", md, "text/markdown;charset=utf-8");
    showToast("Downloaded " + state.doc.name + ".flow.md");
  });

  document.getElementById("btn-dl-html").addEventListener("click", function () {
    const htmlOut = buildUpdatedHtml();
    downloadBlob(state.doc.name + ".flow.html", htmlOut, "text/html;charset=utf-8");
    showToast("Downloaded updated lossless HTML");
  });

  document.getElementById("sim-diff").addEventListener("input", function (e) {
    state.sim.diff_lines = parseInt(e.target.value, 10) || 0;
    syncSimControls();
    renderTopology();
  });

  document.getElementById("sim-files").addEventListener("input", function (e) {
    state.sim.files_changed = parseInt(e.target.value, 10) || 0;
    syncSimControls();
    renderTopology();
  });

  document.getElementById("sim-iter").addEventListener("input", function (e) {
    state.sim.iter = parseInt(e.target.value, 10) || 1;
    syncSimControls();
    renderTopology();
  });

  document.getElementById("sim-tests-failed").addEventListener("change", function (e) {
    state.sim.tests_failed = Boolean(e.target.checked);
    renderTopology();
  });

  document.getElementById("sim-nl").addEventListener("change", function (e) {
    state.sim.nl_match = Boolean(e.target.checked);
    renderTopology();
  });

  document.getElementById("topology-svg").addEventListener("click", function () {
    state.selected = null;
    renderAll();
  });

  const ssrEl = document.getElementById("ssr-fallback");
  if (ssrEl) ssrEl.classList.add("ssr-hidden");

  renderAll();
})();
"""


def compile_flow_html(doc: FlowDocument, *, title: str | None = None) -> str:
    """Compile a FlowDocument IR into a 100% self-contained interactive HTML Studio document."""
    if not isinstance(doc, FlowDocument):
        raise RecipeValidationError(
            f"compile_flow_html expected FlowDocument, got {type(doc).__name__}"
        )

    ir_dict = doc.to_ir_dict()
    ir_json_safe = _serialize_ir_json_safe(ir_dict)
    page_title = title.strip() if title and title.strip() else f"{doc.name} — agenv Flow Studio"
    title_escaped = _escape_html(page_title)
    name_escaped = _escape_html(doc.name)
    prov_escaped = _escape_html(doc.provenance)
    desc_escaped = _escape_html(doc.description or "Composable declarative agent flow")
    ssr_summary = _render_ssr_summary(doc)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{title_escaped}</title>
  <style>
{_CSS_TEMPLATE}
  </style>
</head>
<body>
  <div class="studio-shell">
    <header class="topbar">
      <div class="brand-group">
        <div class="brand-mark">ag</div>
        <div class="title-meta">
          <h1 class="flow-title">
            <span id="flow-name">{name_escaped}</span>
            <span id="flow-prov" class="chip mono">{prov_escaped}</span>
            <span id="flow-harnesses" style="display:inline-flex;gap:4px"></span>
          </h1>
          <p id="flow-desc" class="flow-subtitle">{desc_escaped}</p>
        </div>
      </div>
      <div class="toolbar">
        <div class="segmented" role="group" aria-label="Provenance display mode">
          <button id="btn-compact" type="button">Compact</button>
          <button id="btn-full" type="button" class="active">Full Provenance</button>
        </div>
        <button id="btn-theme" class="btn" type="button">Light Mode</button>
        <button id="btn-md-drawer" class="btn" type="button">FLOW.md</button>
        <button id="btn-copy-md" class="btn" type="button">Copy FLOW.md</button>
        <button id="btn-dl-md" class="btn" type="button">Download FLOW.md</button>
        <button id="btn-dl-html" class="btn primary" type="button">Download Updated .html</button>
      </div>
    </header>

    <div class="workspace">
      <main class="canvas-pane">
        <div class="legend-bar">
          <div class="legend-items">
            <span class="legend-item">
              <span class="legend-dot" style="background:var(--agent)"></span>agent:
            </span>
            <span class="legend-item">
              <span class="legend-dot" style="background:var(--workflow)"></span>workflow:
            </span>
            <span class="legend-item">
              <span class="legend-dot" style="background:var(--loop)"></span>loop
            </span>
            <span class="legend-item">
              <span class="legend-dot" style="background:var(--hook)"></span>hook
            </span>
            <span class="legend-item">
              <span class="legend-dot" style="background:var(--gate)"></span>gate:
            </span>
          </div>
          <span class="chip">Offline Self-Contained &bull; Lossless IR</span>
        </div>

        <div class="canvas-scroll">
          {ssr_summary}
          <svg id="topology-svg" role="img" aria-label="Interactive flow topology"></svg>
        </div>

        <section id="md-drawer" class="drawer" aria-label="Canonical FLOW.md preview">
          <div class="drawer-head">
            <span>Live Canonical FLOW.md Preview</span>
            <label style="display:inline-flex;align-items:center;gap:6px;cursor:pointer">
              <input id="chk-canonical-md" type="checkbox">
              <span>Canonical 4-level refs</span>
            </label>
          </div>
          <pre id="md-preview" class="drawer-pre mono"></pre>
        </section>
      </main>

      <aside class="side-pane">
        <section class="panel-section">
          <h2 class="panel-title">
            <span>Live Trigger Simulator</span>
            <span class="chip">Interactive</span>
          </h2>
          <div class="sim-grid">
            <div class="sim-row">
              <div class="sim-row-head">
                <label for="sim-diff">diff_lines</label>
                <span id="sim-diff-val" class="mono">140 lines</span>
              </div>
              <input id="sim-diff" type="range" min="0" max="500" value="140">
            </div>
            <div class="sim-row">
              <div class="sim-row-head">
                <label for="sim-files">files_changed</label>
                <span id="sim-files-val" class="mono">3 files</span>
              </div>
              <input id="sim-files" type="range" min="0" max="30" value="3">
            </div>
            <div class="sim-row">
              <div class="sim-row-head">
                <label for="sim-iter">loop iter</label>
                <span id="sim-iter-val" class="mono">2 / 5</span>
              </div>
              <input id="sim-iter" type="range" min="1" max="5" value="2">
            </div>
            <label class="toggle-row">
              <span>tests_failed (pytest fails)</span>
              <input id="sim-tests-failed" type="checkbox" checked>
            </label>
            <label class="toggle-row">
              <span>NL / main_agent condition match</span>
              <input id="sim-nl" type="checkbox">
            </label>
          </div>
          <div id="sim-trace" class="sim-trace"></div>
        </section>

        <section class="panel-section">
          <h2 class="panel-title">
            <span>Visual Inspector &amp; Editor</span>
            <span class="chip">Live IR Sync</span>
          </h2>
          <div id="inspector-body"></div>
        </section>
      </aside>
    </div>
  </div>

  <div id="toast" class="toast" role="status" aria-live="polite"></div>

  <script id="{FLOW_IR_SCRIPT_ID}" type="application/json">
{ir_json_safe}
  </script>
  <script>
{_JS_TEMPLATE}
  </script>
</body>
</html>
"""


def decompile_flow_html(html_text: str) -> FlowDocument:
    """Extract and validate a FlowDocument IR from a compiled agenv Flow HTML document."""
    payload = _extract_ir_script_payload(html_text)
    try:
        parsed = json.loads(payload)
    except json.JSONDecodeError as exc:
        raise RecipeValidationError(
            f"Malformed JSON in <script id=\"{FLOW_IR_SCRIPT_ID}\">: {exc}"
        ) from exc
    return FlowDocument.from_ir_dict(parsed)
