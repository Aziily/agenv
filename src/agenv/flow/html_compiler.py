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
    """Render an escaped static provenance + ref pill for no-JS SSR fallback."""
    parts: list[str] = []
    prim_esc = _escape_html(ref.primitive.upper())
    parts.append(f'<span class="ssr-prim prim-{_escape_html(ref.primitive)}">{prim_esc}</span>')
    if ref.provenance_kind:
        kind_esc = _escape_html(ref.provenance_kind)
        parts.append(f'<span class="prov-pill prov-{kind_esc}">{kind_esc}</span>')
    label = ref.name or (ref.gate_op or ref.nested_flow_path or ref.target)
    parts.append(f'<span class="ssr-ref">{_escape_html(label)}</span>')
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
    """Render an escaped static fallback summary shown only if JS is disabled."""
    kinds = _collect_provenance_kinds(doc)
    pills = "".join(
        f'<span class="prov-pill prov-{_escape_html(k)}">{_escape_html(k)}</span>'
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
    return (
        f'<div id="ssr-fallback" class="ssr-fallback">'
        f'<div class="ssr-head"><strong>{name_esc}</strong></div>'
        f'<div class="ssr-provenance-pills">{pills}</div>'
        f'<ol class="ssr-steps">{steps_html}</ol>'
        f"{hooks_html}"
        f"</div>"
    )


_CSS_TEMPLATE = r"""
:root {
  --canvas-bg: #f8fafc;
  --canvas-dot: #cbd5e1;
  --surface: #ffffff;
  --surface-sub: #f1f5f9;
  --surface-glass: rgba(255, 255, 255, 0.84);
  --border: #e2e8f0;
  --border-strong: #cbd5e1;
  --text: #334155;
  --text-strong: #0f172a;
  --text-muted: #64748b;
  --accent: #3b82f6;
  --accent-soft: rgba(59, 130, 246, 0.10);
  --agent: #3b82f6;
  --agent-soft: rgba(59, 130, 246, 0.10);
  --workflow: #8b5cf6;
  --workflow-soft: rgba(139, 92, 246, 0.10);
  --workflow-back: #f5f3ff;
  --loop: #f59e0b;
  --loop-bg: rgba(245, 158, 11, 0.045);
  --hook: #10b981;
  --hook-hot: #f43f5e;
  --hook-bg: rgba(16, 185, 129, 0.06);
  --gate-amber: #d97706;
  --gate-amber-bg: #fffbeb;
  --gate-amber-border: #fcd34d;
  --gate-green: #059669;
  --gate-green-bg: #ecfdf5;
  --gate-green-border: #6ee7b7;
  --edge: #94a3b8;
  --edge-active: #3b82f6;
  --shadow-sm: 0 2px 8px rgba(15, 23, 42, 0.06), 0 1px 2px rgba(15, 23, 42, 0.04);
  --shadow-lg: 0 16px 40px rgba(15, 23, 42, 0.12), 0 4px 12px rgba(15, 23, 42, 0.06);
  --card-shadow: rgba(15, 23, 42, 0.07);
}

[data-theme="dark"] {
  --canvas-bg: #0b0f17;
  --canvas-dot: #1e293b;
  --surface: #131b2a;
  --surface-sub: #1a2438;
  --surface-glass: rgba(19, 27, 42, 0.84);
  --border: rgba(148, 163, 184, 0.18);
  --border-strong: rgba(148, 163, 184, 0.34);
  --text: #cbd5e1;
  --text-strong: #f8fafc;
  --text-muted: #94a3b8;
  --accent: #60a5fa;
  --accent-soft: rgba(96, 165, 250, 0.14);
  --agent: #60a5fa;
  --agent-soft: rgba(96, 165, 250, 0.14);
  --workflow: #a78bfa;
  --workflow-soft: rgba(167, 139, 250, 0.15);
  --workflow-back: #1b1730;
  --loop: #fbbf24;
  --loop-bg: rgba(251, 191, 36, 0.055);
  --hook: #34d399;
  --hook-hot: #fb7185;
  --hook-bg: rgba(52, 211, 153, 0.08);
  --gate-amber: #fbbf24;
  --gate-amber-bg: rgba(245, 158, 11, 0.12);
  --gate-amber-border: rgba(251, 191, 36, 0.42);
  --gate-green: #34d399;
  --gate-green-bg: rgba(16, 185, 129, 0.12);
  --gate-green-border: rgba(52, 211, 153, 0.42);
  --edge: #475569;
  --edge-active: #60a5fa;
  --shadow-sm: 0 2px 10px rgba(0, 0, 0, 0.32);
  --shadow-lg: 0 20px 48px rgba(0, 0, 0, 0.50);
  --card-shadow: rgba(0, 0, 0, 0.36);
}

* { box-sizing: border-box; }
html, body {
  width: 100%;
  height: 100%;
  margin: 0;
  padding: 0;
  overflow: hidden;
}
body {
  font-family: Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
  background: var(--canvas-bg);
  color: var(--text);
  line-height: 1.45;
  -webkit-font-smoothing: antialiased;
  user-select: none;
}
code, pre, .mono {
  font-family: "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
}

/* 100vw x 100vh Infinite Interactive Canvas */
.canvas-viewport {
  position: fixed;
  inset: 0;
  width: 100vw;
  height: 100vh;
  overflow: hidden;
  background-color: var(--canvas-bg);
  background-image: radial-gradient(circle, var(--canvas-dot) 1.15px, transparent 1.15px);
  background-size: 20px 20px;
  cursor: grab;
  touch-action: none;
}
.canvas-viewport.dragging { cursor: grabbing; }

#topology-svg {
  width: 100%;
  height: 100%;
  display: block;
}

/* Floating Glass Pills */
.floating-pill {
  position: fixed;
  z-index: 30;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  background: var(--surface-glass);
  backdrop-filter: blur(12px);
  -webkit-backdrop-filter: blur(12px);
  border: 1px solid var(--border);
  border-radius: 11px;
  box-shadow: var(--shadow-sm);
  color: var(--text-strong);
}

.pill-title {
  top: 14px;
  left: 14px;
  height: 36px;
  padding: 0 13px;
  font-size: 13px;
  font-weight: 600;
  letter-spacing: -0.01em;
  max-width: calc(100vw - 240px);
}
.title-dot {
  width: 7px;
  height: 7px;
  border-radius: 999px;
  background: var(--accent);
  flex-shrink: 0;
}
#flow-name {
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.pill-actions {
  top: 14px;
  right: 14px;
  height: 36px;
  padding: 3px;
  gap: 2px;
  transition: transform 0.22s cubic-bezier(0.22, 1, 0.36, 1), opacity 0.18s ease;
}
body.drawer-open .pill-actions {
  opacity: 0;
  pointer-events: none;
  transform: translateX(12px);
}

.pill-btn {
  height: 28px;
  padding: 0 10px;
  border: none;
  border-radius: 8px;
  background: transparent;
  color: var(--text);
  font-family: inherit;
  font-size: 12.5px;
  font-weight: 500;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  transition: background 0.14s ease, color 0.14s ease;
}
.pill-btn:hover {
  background: var(--surface-sub);
  color: var(--text-strong);
}
.pill-btn.active {
  background: var(--accent-soft);
  color: var(--accent);
  font-weight: 600;
}
.pill-btn.icon-only {
  width: 28px;
  padding: 0;
  justify-content: center;
}
.pill-sep {
  width: 1px;
  height: 16px;
  background: var(--border);
  margin: 0 2px;
}

.pill-zoom {
  bottom: 14px;
  left: 14px;
  height: 34px;
  padding: 3px;
  gap: 2px;
}
.zoom-val {
  min-width: 44px;
  text-align: center;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--text-muted);
  cursor: pointer;
  padding: 0 4px;
  border: none;
  background: transparent;
  font-family: inherit;
}
.zoom-val:hover { color: var(--text-strong); }

/* SVG Node & Edge Styles */
@keyframes dashFlow {
  to { stroke-dashoffset: -24; }
}
@keyframes dashFlowFast {
  to { stroke-dashoffset: -32; }
}

.edge-line {
  stroke: var(--edge);
  stroke-width: 1.75;
  fill: none;
  stroke-linecap: round;
  stroke-linejoin: round;
}
.edge-line.edge-sim-active {
  stroke: var(--edge-active);
  stroke-width: 2;
}
.edge-loop-return {
  stroke: var(--loop);
  stroke-width: 1.75;
  fill: none;
  stroke-dasharray: 5 4;
  opacity: 0.78;
}
.edge-loop-return.loop-hot {
  stroke-width: 2.3;
  opacity: 1;
  animation: dashFlow 1.1s linear infinite;
}
.edge-hook-link {
  stroke: var(--hook);
  stroke-width: 1.6;
  fill: none;
  stroke-dasharray: 5 4;
  opacity: 0.7;
  transition: stroke 0.2s, opacity 0.2s, stroke-width 0.2s;
}
.edge-hook-link.hook-fired {
  stroke: var(--hook-hot);
  stroke-width: 2.3;
  opacity: 1;
  animation: dashFlowFast 0.8s linear infinite;
}

.node-group { cursor: pointer; }
.node-card {
  transition: stroke 0.15s ease, stroke-width 0.15s ease, opacity 0.18s ease;
}
.node-group:hover .node-card-outline {
  stroke: var(--accent);
}
.node-selected .node-card-outline {
  stroke: var(--accent) !important;
  stroke-width: 2.2 !important;
}
.node-dimmed { opacity: 0.38; }

/* Slide-In Right Floating Edit Drawer (Hidden by Default) */
.edit-drawer {
  position: fixed;
  top: 14px;
  right: 14px;
  bottom: 14px;
  width: 372px;
  max-width: calc(100vw - 28px);
  z-index: 40;
  display: flex;
  flex-direction: column;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 14px;
  box-shadow: var(--shadow-lg);
  transform: translateX(calc(100% + 28px));
  transition: transform 0.24s cubic-bezier(0.22, 1, 0.36, 1);
  user-select: text;
  overflow: hidden;
}
.edit-drawer.open {
  transform: translateX(0);
}

.drawer-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 10px 12px;
  border-bottom: 1px solid var(--border);
  background: var(--surface);
  flex-shrink: 0;
}

.tab-bar {
  display: inline-flex;
  padding: 2px;
  border-radius: 9px;
  background: var(--surface-sub);
  border: 1px solid var(--border);
  gap: 2px;
}
.tab-btn {
  height: 26px;
  padding: 0 11px;
  border: none;
  border-radius: 7px;
  background: transparent;
  color: var(--text-muted);
  font-family: inherit;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  transition: background 0.14s ease, color 0.14s ease;
}
.tab-btn:hover { color: var(--text-strong); }
.tab-btn.active {
  background: var(--surface);
  color: var(--text-strong);
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.08);
}

.drawer-body {
  flex: 1;
  overflow-y: auto;
  padding: 14px;
  min-height: 0;
}
.tab-panel { display: none; }
.tab-panel.active { display: block; }

/* Form & Button Primitives inside Drawer */
.btn {
  height: 30px;
  padding: 0 10px;
  border-radius: 8px;
  background: var(--surface-sub);
  border: 1px solid var(--border);
  color: var(--text-strong);
  font-family: inherit;
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  transition: border-color 0.14s ease, background 0.14s ease, color 0.14s ease;
}
.btn:hover { border-color: var(--accent); color: var(--accent); }
.btn.primary {
  background: var(--accent);
  border-color: var(--accent);
  color: #ffffff;
  font-weight: 600;
}
.btn.primary:hover { filter: brightness(1.06); color: #ffffff; }
.btn.danger:hover { border-color: var(--hook-hot); color: var(--hook-hot); }
.btn.sm { height: 26px; padding: 0 8px; font-size: 11.5px; }

.btn-row { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 10px; }

.form-field { display: flex; flex-direction: column; gap: 4px; margin-bottom: 10px; }
.form-field label {
  font-size: 11px;
  font-weight: 600;
  color: var(--text-muted);
  letter-spacing: 0.02em;
}
.form-field input, .form-field select, .form-field textarea {
  width: 100%;
  padding: 7px 9px;
  border-radius: 8px;
  background: var(--surface-sub);
  border: 1px solid var(--border);
  color: var(--text-strong);
  font-size: 12px;
  font-family: "JetBrains Mono", ui-monospace, monospace;
}
.form-field textarea { min-height: 62px; resize: vertical; font-family: inherit; }
.form-field input:focus, .form-field select:focus, .form-field textarea:focus {
  outline: none;
  border-color: var(--accent);
}
.inline-pair {
  display: grid;
  grid-template-columns: 106px minmax(0, 1fr);
  gap: 6px;
}
.ref-list-item {
  display: flex;
  gap: 6px;
  align-items: center;
  margin-bottom: 6px;
}
.ref-list-item input { flex: 1; }

.hint-box {
  font-size: 11.5px;
  color: var(--text-muted);
  background: var(--surface-sub);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 8px 10px;
  margin-bottom: 12px;
}
.field-error {
  font-size: 11.5px;
  color: var(--hook-hot);
  margin-top: 8px;
  padding: 7px 9px;
  border-radius: 8px;
  background: rgba(244, 63, 94, 0.10);
  border: 1px solid rgba(244, 63, 94, 0.28);
}

/* Simulate Tab */
.sim-grid { display: flex; flex-direction: column; gap: 11px; }
.sim-row { display: flex; flex-direction: column; gap: 4px; }
.sim-row-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 12px;
  color: var(--text-strong);
}
.sim-row input[type="range"] { width: 100%; accent-color: var(--accent); }
.toggle-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 7px 10px;
  border-radius: 8px;
  background: var(--surface-sub);
  border: 1px solid var(--border);
  font-size: 12px;
  color: var(--text-strong);
  cursor: pointer;
}
.toggle-row input[type="checkbox"] { accent-color: var(--accent); width: 15px; height: 15px; }
.sim-trace {
  margin-top: 10px;
  padding: 8px 10px;
  border-radius: 8px;
  background: var(--surface-sub);
  border: 1px solid var(--border);
  font-size: 11.5px;
  display: flex;
  flex-direction: column;
  gap: 5px;
}
.trace-badge {
  display: inline-block;
  padding: 1px 6px;
  border-radius: 5px;
  font-weight: 700;
  font-size: 10px;
  margin-right: 6px;
}
.trace-fire { background: rgba(244, 63, 94, 0.16); color: var(--hook-hot); }
.trace-ok { background: rgba(16, 185, 129, 0.16); color: var(--hook); }
.trace-loop { background: rgba(245, 158, 11, 0.16); color: var(--loop); }

/* FLOW.md Tab */
.md-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 10px;
  font-size: 12px;
  color: var(--text-muted);
}
.md-pre {
  margin: 0 0 12px;
  padding: 12px;
  max-height: calc(100vh - 220px);
  overflow: auto;
  border-radius: 9px;
  background: var(--surface-sub);
  border: 1px solid var(--border);
  color: var(--text-strong);
  font-size: 11.5px;
  line-height: 1.55;
  white-space: pre;
}

.toast {
  position: fixed;
  bottom: 18px;
  left: 50%;
  transform: translateX(-50%);
  padding: 7px 14px;
  border-radius: 9px;
  background: var(--surface);
  border: 1px solid var(--accent);
  color: var(--text-strong);
  font-size: 12px;
  font-weight: 600;
  box-shadow: var(--shadow-lg);
  z-index: 90;
  display: none;
}
.toast.show { display: block; }

/* Static no-JS SSR fallback (hidden immediately on hydration) */
.ssr-fallback {
  max-width: 760px;
  margin: 64px auto 24px;
  padding: 16px 20px;
  border-radius: 12px;
  background: var(--surface);
  border: 1px solid var(--border);
  box-shadow: var(--shadow-sm);
}
.ssr-provenance-pills { display: flex; flex-wrap: wrap; gap: 6px; margin: 8px 0; }
.prov-pill {
  display: inline-flex;
  align-items: center;
  font-size: 11px;
  font-weight: 600;
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--surface-sub);
  border: 1px solid var(--border);
}
.ssr-hidden { display: none; }

@media (max-width: 640px) {
  .pill-title { top: 10px; left: 10px; max-width: calc(100vw - 190px); }
  .pill-actions { top: 10px; right: 10px; }
  .pill-zoom { bottom: 10px; left: 10px; }
  .edit-drawer { top: 10px; right: 10px; bottom: 10px; width: calc(100vw - 20px); }
}
"""


_JS_TEMPLATE = r"""
(function () {
  "use strict";

  const SVG_NS = "http://www.w3.org/2000/svg";
  const IR_SCRIPT_ID = "agenv-flow-ir";
  const NAME_RE = /^[a-z0-9][a-z0-9_-]{0,63}$/;
  const BRACKET_REF_RE = /^\[([^\]]*)\](.*)$/;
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

  const PROV_STYLE = {
    plan:     { fg: "#0284c7", fgDark: "#38bdf8", bg: "rgba(2,132,199,0.10)" },
    build:    { fg: "#4f46e5", fgDark: "#818cf8", bg: "rgba(79,70,229,0.10)" },
    debug:    { fg: "#ea580c", fgDark: "#fb923c", bg: "rgba(234,88,12,0.10)" },
    verify:   { fg: "#059669", fgDark: "#34d399", bg: "rgba(5,150,105,0.10)" },
    optimize: { fg: "#d97706", fgDark: "#fbbf24", bg: "rgba(217,119,6,0.11)" },
    simplify: { fg: "#0891b2", fgDark: "#22d3ee", bg: "rgba(8,145,178,0.10)" },
    review:   { fg: "#7c3aed", fgDark: "#c084fc", bg: "rgba(124,58,237,0.10)" },
    repair:   { fg: "#e11d48", fgDark: "#fb7185", bg: "rgba(225,29,72,0.10)" },
    security: { fg: "#dc2626", fgDark: "#f87171", bg: "rgba(220,38,38,0.10)" },
    evolve:   { fg: "#db2777", fgDark: "#f472b6", bg: "rgba(219,39,119,0.10)" },
    research: { fg: "#0d9488", fgDark: "#2dd4bf", bg: "rgba(13,148,136,0.10)" },
    science:  { fg: "#6d28d9", fgDark: "#a78bfa", bg: "rgba(109,40,217,0.10)" },
    smoke:    { fg: "#475569", fgDark: "#94a3b8", bg: "rgba(100,116,139,0.11)" },
    general:  { fg: "#475569", fgDark: "#94a3b8", bg: "rgba(100,116,139,0.11)" },
    flow:     { fg: "#475569", fgDark: "#94a3b8", bg: "rgba(100,116,139,0.11)" }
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

  /* Deterministic text wrapping & width estimation (never truncates with ellipsis) */
  function estimateTextWidth(text, fontSize, isMono) {
    const factor = isMono ? 0.62 : 0.56;
    return String(text || "").length * fontSize * factor;
  }

  function wrapTextLines(text, maxChars) {
    const raw = String(text || "").trim();
    if (!raw) return [];
    const limit = Math.max(12, maxChars);
    const words = raw.split(/\s+/);
    const lines = [];
    let current = "";
    for (let i = 0; i < words.length; i++) {
      const w = words[i];
      if (!current) {
        if (w.length <= limit) {
          current = w;
        } else {
          let rem = w;
          while (rem.length > limit) {
            lines.push(rem.slice(0, limit));
            rem = rem.slice(limit);
          }
          current = rem;
        }
      } else if (current.length + 1 + w.length <= limit) {
        current += " " + w;
      } else {
        lines.push(current);
        if (w.length <= limit) {
          current = w;
        } else {
          let rem = w;
          while (rem.length > limit) {
            lines.push(rem.slice(0, limit));
            rem = rem.slice(limit);
          }
          current = rem;
        }
      }
    }
    if (current) lines.push(current);
    return lines;
  }

  function refTarget(ref) {
    const prefix = "[" + ref.primitive + "] ";
    const canon = ref.canonical || ref.raw || "";
    return canon.startsWith(prefix) ? canon.slice(prefix.length) : canon;
  }

  function refMainLabel(ref) {
    if (ref.primitive === "gate" && ref.gate_op) return ref.gate_op;
    if (ref.nested_flow_path) {
      return ref.name || ref.nested_flow_path.split("/").pop().replace(/\.flow\.md$/, "");
    }
    return ref.name || refTarget(ref);
  }

  function refSourceBreadcrumb(ref) {
    if (ref.primitive === "gate") return "";
    if (ref.nested_flow_path) return ref.nested_flow_path;
    if (ref.source && ref.branch) return ref.source + " \u00b7 " + ref.branch;
    if (ref.source) return ref.source;
    return "";
  }

  function parseFlowRefJS(rawInput) {
    const cleaned = String(rawInput || "").trim();
    if (!cleaned) throw new Error("FlowRef cannot be empty");

    let primitive = "";
    let target = "";

    if (cleaned.startsWith("[")) {
      const bm = BRACKET_REF_RE.exec(cleaned);
      if (!bm) throw new Error("Unclosed '[' primitive prefix");
      primitive = bm[1].trim();
      if (!["agent", "workflow", "gate"].includes(primitive)) {
        throw new Error("Invalid primitive '" + primitive + "'");
      }
      const rest = bm[2];
      if (!rest || !rest.trim()) throw new Error("Empty target in FlowRef");
      if (!/^\s/.test(rest)) {
        throw new Error("Expected whitespace after '[" + primitive + "]'");
      }
      target = rest.trim();
      if (target.startsWith(":")) {
        throw new Error("Unexpected leading ':' in target");
      }
    } else {
      const colonIdx = cleaned.indexOf(":");
      if (colonIdx === -1) {
        throw new Error(
          "FlowRef must start with [agent], [workflow], or [gate] (or legacy colon syntax)"
        );
      }
      primitive = cleaned.slice(0, colonIdx).trim();
      const targetRaw = cleaned.slice(colonIdx + 1);
      if (!["agent", "workflow", "gate"].includes(primitive)) {
        throw new Error("Invalid primitive '" + primitive + "'");
      }
      if (!targetRaw || targetRaw.startsWith(":")) {
        throw new Error("Expected single ':' after " + primitive);
      }
      target = targetRaw.trim();
      if (!target) throw new Error("Empty target in FlowRef");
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
        ? "[gate] " + gateOp + "(" + gateArgs.join(", ") + ")"
        : "[gate] " + gateOp;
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
        throw new Error("Nested .flow.md path is only allowed on [workflow]");
      }
      if (
        !target.endsWith(".flow.md") ||
        target.startsWith("/") ||
        /[\s\x00]/.test(target)
      ) {
        throw new Error("Nested workflow path must be a relative .flow.md path");
      }
      const baseName = target.split("/").pop().replace(/\.flow\.md$/, "");
      const canonical = "[workflow] " + target;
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
    const canonical = "[" + primitive + "] " + base;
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
  function refCompact(ref) {
    if (ref.primitive === "gate" && ref.gate_op) {
      return ref.gate_args && ref.gate_args.length
        ? "[gate] " + ref.gate_op + "(" + ref.gate_args.join(", ") + ")"
        : "[gate] " + ref.gate_op;
    }
    if (ref.nested_flow_path) return "[workflow] " + ref.nested_flow_path;
    if (ref.name) {
      const kindPrefix = ref.provenance_kind ? (ref.provenance_kind + "::") : "";
      const roleSuffix = ref.role ? ("@" + ref.role) : "";
      return "[" + ref.primitive + "] " + kindPrefix + ref.name + roleSuffix;
    }
    return ref.canonical || ref.raw;
  }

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

  function formatRefMd(ref, canonicalRefs, compactRefs) {
    if (canonicalRefs) return formatCodeSpan(ref.canonical);
    if (compactRefs) return formatCodeSpan(refCompact(ref));
    return formatCodeSpan(ref.raw);
  }

  function formatStepLines(steps, indent, numbered, idPrefix, canonicalRefs, compactRefs) {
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
          formatStepLines(step.steps, indent + 3, false, step.id, canonicalRefs, compactRefs)
        );
        return;
      }
      let body = "";
      if (step.kind === "chain") {
        body = step.refs.map(function (r) {
          return formatRefMd(r, canonicalRefs, compactRefs);
        }).join(" -> ");
      } else {
        body = formatRefMd(step.ref, canonicalRefs, compactRefs);
      }
      const whenSuffix = step.when ? (" (when: " + formatCodeSpan(step.when.raw) + ")") : "";
      out.push(pad + marker + " " + idTag + body + whenSuffix);
    });
    return out;
  }

  function formatFlowMd(doc, canonicalRefs, compactRefs) {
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
    lines.push.apply(
      lines,
      formatStepLines(doc.steps, 0, true, "step", Boolean(canonicalRefs), Boolean(compactRefs))
    );
    if (doc.hooks && doc.hooks.length) {
      lines.push("", "## Hooks");
      doc.hooks.forEach(function (hook) {
        const runExpr = hook.run.map(function (r) {
          return formatRefMd(r, Boolean(canonicalRefs), Boolean(compactRefs));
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

  /* Application State */
  const irScriptEl = document.getElementById(IR_SCRIPT_ID);
  const state = {
    doc: JSON.parse(irScriptEl.textContent),
    provMode: "full",
    theme: "light",
    drawerOpen: false,
    activeTab: "edit",
    selected: null,
    mdFormat: "raw",
    simActive: false,
    sim: {
      diff_lines: 140,
      files_changed: 3,
      tests_failed: true,
      iter: 2,
      nl_match: false
    },
    view: {
      tx: 0,
      ty: 0,
      scale: 1,
      userMoved: false,
      bounds: { w: 600, h: 600 }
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

  function getProvColors(provKind) {
    const entry = PROV_STYLE[provKind] || PROV_STYLE.general;
    return {
      fg: state.theme === "dark" ? entry.fgDark : entry.fg,
      bg: entry.bg
    };
  }

  /* Pan & Zoom Engine */
  const viewportEl = document.getElementById("canvas-viewport");

  function applyTransform() {
    const g = document.getElementById("viewport-transform");
    if (g) {
      g.setAttribute(
        "transform",
        "translate(" + state.view.tx.toFixed(1) + "," + state.view.ty.toFixed(1) +
        ") scale(" + state.view.scale.toFixed(4) + ")"
      );
    }
    const gridStep = Math.max(10, 20 * state.view.scale);
    viewportEl.style.backgroundSize = gridStep.toFixed(2) + "px " + gridStep.toFixed(2) + "px";
    viewportEl.style.backgroundPosition =
      state.view.tx.toFixed(1) + "px " + state.view.ty.toFixed(1) + "px";
    const pctEl = document.getElementById("zoom-pct");
    if (pctEl) pctEl.textContent = Math.round(state.view.scale * 100) + "%";
  }

  function fitToViewport(resetUserFlag) {
    const vw = window.innerWidth || 1200;
    const vh = window.innerHeight || 800;
    const drawerReserve = (state.drawerOpen && vw > 820) ? 390 : 0;
    const padX = vw < 640 ? 20 : 44;
    const padTop = 64;
    const padBottom = 60;
    const availW = Math.max(200, vw - drawerReserve - padX * 2);
    const availH = Math.max(200, vh - padTop - padBottom);
    const bw = Math.max(1, state.view.bounds.w);
    const bh = Math.max(1, state.view.bounds.h);
    const scale = Math.max(0.28, Math.min(availW / bw, availH / bh, 1.12));
    state.view.scale = scale;
    state.view.tx = (vw - drawerReserve - bw * scale) / 2;
    state.view.ty = padTop + Math.max(0, (availH - bh * scale) / 2);
    if (resetUserFlag) state.view.userMoved = false;
    applyTransform();
  }

  function zoomAt(factor, clientX, clientY) {
    const oldScale = state.view.scale;
    const nextScale = Math.max(0.25, Math.min(2.5, oldScale * factor));
    const ratio = nextScale / oldScale;
    state.view.tx = clientX - (clientX - state.view.tx) * ratio;
    state.view.ty = clientY - (clientY - state.view.ty) * ratio;
    state.view.scale = nextScale;
    state.view.userMoved = true;
    applyTransform();
  }

  /* SVG Vector Icons */
  function drawGateIconSVG(g, x, y, op, color) {
    if (op === "freeze") {
      // Crisp lock icon
      g.appendChild(svgEl("path", {
        d: "M " + (x + 4) + " " + (y + 7) + " V " + (y + 5) +
           " A 3.5 3.5 0 0 1 " + (x + 11) + " " + (y + 5) + " V " + (y + 7),
        fill: "none", stroke: color, "stroke-width": "1.6", "stroke-linecap": "round"
      }));
      g.appendChild(svgEl("rect", {
        x: x + 2.5, y: y + 7, width: 10, height: 7.5, rx: 2,
        fill: color, "fill-opacity": "0.18", stroke: color, "stroke-width": "1.5"
      }));
      return;
    }
    if (op === "verify") {
      // Crisp shield-check icon
      g.appendChild(svgEl("path", {
        d: "M " + (x + 7.5) + " " + (y + 1.5) +
           " L " + (x + 13.5) + " " + (y + 4) +
           " V " + (y + 8.5) +
           " C " + (x + 13.5) + " " + (y + 12) + " " + (x + 10.5) + " " + (y + 14) +
           " " + (x + 7.5) + " " + (y + 15) +
           " C " + (x + 4.5) + " " + (y + 14) + " " + (x + 1.5) + " " + (y + 12) +
           " " + (x + 1.5) + " " + (y + 8.5) +
           " V " + (y + 4) + " Z",
        fill: color, "fill-opacity": "0.16", stroke: color, "stroke-width": "1.45"
      }));
      g.appendChild(svgEl("path", {
        d: "M " + (x + 5) + " " + (y + 8.2) +
           " L " + (x + 6.9) + " " + (y + 10.1) +
           " L " + (x + 10.4) + " " + (y + 6.3),
        fill: "none", stroke: color, "stroke-width": "1.6",
        "stroke-linecap": "round", "stroke-linejoin": "round"
      }));
      return;
    }
    // Checkpoint / Rollback circle icon
    g.appendChild(svgEl("circle", {
      cx: x + 7.5, cy: y + 8, r: 6,
      fill: color, "fill-opacity": "0.15", stroke: color, "stroke-width": "1.5"
    }));
    g.appendChild(svgEl("circle", {
      cx: x + 7.5, cy: y + 8, r: 2.2, fill: color
    }));
  }

  function drawDomainChipSVG(g, rightX, y, provKind) {
    if (!provKind) return 0;
    const c = getProvColors(provKind);
    const w = Math.max(46, Math.ceil(estimateTextWidth(provKind, 10.5, false)) + 16);
    const x = rightX - w;
    g.appendChild(svgEl("rect", {
      x: x, y: y, width: w, height: 20, rx: 10,
      fill: c.bg, stroke: c.fg, "stroke-opacity": "0.28", "stroke-width": "1"
    }));
    g.appendChild(svgEl("text", {
      x: x + w / 2, y: y + 13.5, "text-anchor": "middle",
      fill: c.fg, "font-size": "10.5", "font-weight": "600"
    }, provKind));
    return w;
  }

  function drawInlinePillSVG(g, x, y, text, fg, bg, isMono) {
    const fs = 10;
    const w = Math.max(36, Math.ceil(estimateTextWidth(text, fs, isMono)) + 14);
    g.appendChild(svgEl("rect", {
      x: x, y: y, width: w, height: 19, rx: 6,
      fill: bg, stroke: fg, "stroke-opacity": "0.30", "stroke-width": "1"
    }));
    g.appendChild(svgEl("text", {
      x: x + w / 2, y: y + 12.8, "text-anchor": "middle",
      fill: fg, "font-size": String(fs), "font-weight": "600",
      "font-family": isMono ? "JetBrains Mono, ui-monospace, monospace" : "inherit"
    }, text));
    return w;
  }

  /* Layout Measurement (Zero Ellipsis — All Text Wraps & Expands Cleanly) */
  function measureWhenHeight(cond, cardW) {
    if (!cond) return 0;
    const maxChars = Math.max(22, Math.floor((cardW - 44) / 6.6));
    const lines = wrapTextLines("when: " + cond.raw, maxChars);
    return 10 + lines.length * 14 + 6;
  }

  function measureGateHeight(step, cardW) {
    const ref = step.ref;
    let h = 46;
    if (ref.gate_args && ref.gate_args.length) {
      const argsStr = ref.gate_args.join(", ");
      const inlineSpace = cardW - 154;
      if (estimateTextWidth(argsStr, 11.5, true) + 18 > inlineSpace) {
        const lines = wrapTextLines(argsStr, Math.max(20, Math.floor((cardW - 48) / 7)));
        h += 8 + lines.length * 16;
      }
    }
    if (step.when) h += measureWhenHeight(step.when, cardW) + 4;
    return h;
  }

  function measureSingleCardHeight(step, cardW) {
    const ref = step.ref;
    const hasBread = state.provMode === "full" && Boolean(refSourceBreadcrumb(ref));
    let h = hasBread ? 82 : 66;
    if (step.when) h += measureWhenHeight(step.when, cardW) + 4;
    return h;
  }

  function measureChainRefCardHeight(ref, miniW) {
    if (ref.primitive === "gate") {
      if (ref.gate_args && ref.gate_args.length) {
        const lines = wrapTextLines(
          ref.gate_args.join(", "),
          Math.max(16, Math.floor((miniW - 24) / 6.8))
        );
        return 52 + lines.length * 15;
      }
      return 64;
    }
    const hasBread = state.provMode === "full" && Boolean(refSourceBreadcrumb(ref));
    return hasBread ? 78 : 62;
  }

  function measureChainHeight(step, cardW) {
    const cols = step.refs.length === 1 ? 1 : 2;
    const gapX = 24;
    const padX = 14;
    const miniW = (cardW - padX * 2 - (cols - 1) * gapX) / cols;
    const rows = Math.ceil(step.refs.length / cols);
    let total = 16;
    for (let r = 0; r < rows; r++) {
      let rowH = 0;
      for (let c = 0; c < cols; c++) {
        const idx = r * cols + c;
        if (idx < step.refs.length) {
          rowH = Math.max(rowH, measureChainRefCardHeight(step.refs[idx], miniW));
        }
      }
      total += rowH;
      if (r < rows - 1) total += 20;
    }
    total += 16;
    if (step.when) total += measureWhenHeight(step.when, cardW) + 6;
    return total;
  }

  function measureLoopHeaderHeight(step, boxW) {
    const maxChars = Math.max(26, Math.floor((boxW - 44) / 6.7));
    const untilLines = wrapTextLines("until: " + step.until.raw, maxChars);
    let h = 40 + untilLines.length * 15 + 10;
    if (step.when) {
      const whenLines = wrapTextLines("when: " + step.when.raw, maxChars);
      h += whenLines.length * 15 + 4;
    }
    return h;
  }

  function measureStepHeight(step, boxW) {
    if (step.kind === "loop") {
      const headH = measureLoopHeaderHeight(step, boxW);
      const childW = boxW - 56;
      let inner = 0;
      step.steps.forEach(function (child, i) {
        inner += measureStepHeight(child, childW);
        if (i < step.steps.length - 1) inner += 24;
      });
      return headH + inner + 22;
    }
    if (step.kind === "chain") return measureChainHeight(step, boxW);
    if (step.kind === "gate") return measureGateHeight(step, boxW);
    return measureSingleCardHeight(step, boxW);
  }

  function measureHookHeight(hook, hookW) {
    const maxChars = Math.max(24, Math.floor((hookW - 32) / 6.7));
    const whenLines = wrapTextLines("when: " + hook.when.raw, maxChars);
    let h = 58 + whenLines.length * 15 + 12;
    hook.run.forEach(function (ref) {
      const hasBread = state.provMode === "full" && Boolean(refSourceBreadcrumb(ref));
      if (ref.primitive === "gate" && ref.gate_args && ref.gate_args.length) {
        const argLines = wrapTextLines(
          ref.gate_args.join(", "),
          Math.max(18, Math.floor((hookW - 48) / 6.8))
        );
        h += 28 + argLines.length * 14 + 8;
      } else {
        h += (hasBread ? 46 : 32) + 8;
      }
    });
    return h + 6;
  }

  /* Clean Topology Renderer */
  function renderTopology() {
    const svg = document.getElementById("topology-svg");
    clearNode(svg);

    const defs = svgEl("defs");

    // Soft card drop shadow
    const filter = svgEl("filter", {
      id: "card-shadow", x: "-10%", y: "-10%", width: "120%", height: "128%"
    });
    filter.appendChild(svgEl("feDropShadow", {
      dx: "0", dy: "2", stdDeviation: "4",
      "flood-color": state.theme === "dark" ? "#000000" : "#0f172a",
      "flood-opacity": state.theme === "dark" ? "0.35" : "0.065"
    }));
    defs.appendChild(filter);

    function addArrow(id, color) {
      const m = svgEl("marker", {
        id: id, viewBox: "0 0 10 10", refX: "8", refY: "5",
        markerWidth: "5.5", markerHeight: "5.5", orient: "auto-start-reverse"
      });
      m.appendChild(svgEl("path", {
        d: "M 1 1.5 L 8.5 5 L 1 8.5 z", fill: color
      }));
      defs.appendChild(m);
    }
    const edgeCol = state.theme === "dark" ? "#64748b" : "#94a3b8";
    const activeCol = state.theme === "dark" ? "#60a5fa" : "#3b82f6";
    const loopCol = state.theme === "dark" ? "#fbbf24" : "#f59e0b";
    const hookCol = state.theme === "dark" ? "#34d399" : "#10b981";
    const hotCol = state.theme === "dark" ? "#fb7185" : "#f43f5e";

    addArrow("arrow-edge", edgeCol);
    addArrow("arrow-active", activeCol);
    addArrow("arrow-loop", loopCol);
    addArrow("arrow-hook", hookCol);
    addArrow("arrow-hook-hot", hotCol);
    svg.appendChild(defs);

    const rootG = svgEl("g", { id: "viewport-transform" });
    svg.appendChild(rootG);

    const hasHooks = state.doc.hooks && state.doc.hooks.length > 0;
    const spineX = 24;
    const spineW = 480;
    const hookGap = 68;
    const hookX = spineX + spineW + hookGap;
    const hookW = 340;

    const anchors = {
      after_step: null,
      after_loop_iter: null,
      before_promote: null,
      on_diff_changed: null
    };
    const traceLogs = [];

    let curY = 20;

    // Minimal Start Node
    const cx = spineX + spineW / 2;
    rootG.appendChild(svgEl("circle", {
      cx: cx, cy: curY + 8, r: 6.5,
      fill: "var(--accent)", stroke: "var(--surface)", "stroke-width": "2"
    }));
    curY += 16;

    function drawArrowLine(x1, y1, x2, y2, simHighlighted) {
      rootG.appendChild(svgEl("line", {
        x1: x1, y1: y1, x2: x2, y2: y2 - 2,
        class: simHighlighted ? "edge-line edge-sim-active" : "edge-line",
        "marker-end": simHighlighted ? "url(#arrow-active)" : "url(#arrow-edge)"
      }));
    }

    function bindNodeClicks(g, targetType, targetId) {
      g.addEventListener("click", function (ev) {
        ev.stopPropagation();
        state.selected = { type: targetType, id: targetId };
        renderAll();
      });
      g.addEventListener("dblclick", function (ev) {
        ev.stopPropagation();
        state.selected = { type: targetType, id: targetId };
        openDrawer("edit");
      });
    }

    function drawWhenStrip(g, x, y, w, cond, isActive) {
      const maxChars = Math.max(22, Math.floor((w - 26) / 6.6));
      const lines = wrapTextLines("when: " + cond.raw, maxChars);
      const bh = lines.length * 14 + 10;
      const fg = state.simActive
        ? (isActive ? "#059669" : "#64748b")
        : (state.theme === "dark" ? "#94a3b8" : "#475569");
      const bg = state.simActive && isActive
        ? "rgba(16,185,129,0.11)"
        : (state.theme === "dark" ? "rgba(148,163,184,0.10)" : "#f1f5f9");
      g.appendChild(svgEl("rect", {
        x: x, y: y, width: w, height: bh, rx: 7,
        fill: bg, stroke: fg, "stroke-opacity": "0.24", "stroke-width": "1"
      }));
      lines.forEach(function (ln, idx) {
        g.appendChild(svgEl("text", {
          x: x + 9, y: y + 14 + idx * 14,
          fill: fg, "font-size": "10.5", "font-weight": "500",
          "font-family": "JetBrains Mono, ui-monospace, monospace"
        }, ln));
      });
      return bh;
    }

    function renderMiniRefCard(parentG, ref, x, y, w, h) {
      if (ref.primitive === "gate") {
        const isVerify = ref.gate_op === "verify";
        const gCol = isVerify ? "var(--gate-green)" : "var(--gate-amber)";
        const gBg = isVerify ? "var(--gate-green-bg)" : "var(--gate-amber-bg)";
        const gBdr = isVerify ? "var(--gate-green-border)" : "var(--gate-amber-border)";
        parentG.appendChild(svgEl("rect", {
          x: x, y: y, width: w, height: h, rx: 14,
          fill: gBg, stroke: gBdr, "stroke-width": "1.2"
        }));
        drawGateIconSVG(parentG, x + 10, y + 11, ref.gate_op, gCol);
        parentG.appendChild(svgEl("text", {
          x: x + 30, y: y + 21, fill: gCol,
          "font-size": "9", "font-weight": "700", "letter-spacing": "0.08em"
        }, "GATE"));
        parentG.appendChild(svgEl("text", {
          x: x + 12, y: y + 43, fill: "var(--text-strong)",
          "font-size": "13.5", "font-weight": "600"
        }, refMainLabel(ref)));
        if (ref.gate_args && ref.gate_args.length) {
          const lines = wrapTextLines(
            ref.gate_args.join(", "),
            Math.max(16, Math.floor((w - 24) / 6.8))
          );
          lines.forEach(function (ln, idx) {
            parentG.appendChild(svgEl("text", {
              x: x + 12, y: y + 59 + idx * 14, fill: "var(--text-muted)",
              "font-size": "10.5", "font-family": "JetBrains Mono, ui-monospace, monospace"
            }, ln));
          });
        }
        return;
      }

      const isWf = ref.primitive === "workflow";
      const accent = isWf ? "var(--workflow)" : "var(--agent)";
      if (isWf) {
        parentG.appendChild(svgEl("rect", {
          x: x + 3, y: y + 3, width: w, height: h, rx: 10,
          fill: "var(--workflow-back)", stroke: "var(--border)", "stroke-width": "1"
        }));
      }
      parentG.appendChild(svgEl("rect", {
        x: x, y: y, width: w, height: h, rx: 10,
        fill: "var(--surface)", stroke: "var(--border)", "stroke-width": "1.1"
      }));
      parentG.appendChild(svgEl("rect", {
        x: x, y: y + 8, width: 3.5, height: h - 16, rx: 1.75, fill: accent
      }));
      parentG.appendChild(svgEl("text", {
        x: x + 12, y: y + 20, fill: accent,
        "font-size": "9", "font-weight": "700", "letter-spacing": "0.08em"
      }, isWf ? "WORKFLOW" : "AGENT"));
      if (ref.provenance_kind) {
        drawDomainChipSVG(parentG, x + w - 9, y + 7, ref.provenance_kind);
      }
      const label = refMainLabel(ref);
      parentG.appendChild(svgEl("text", {
        x: x + 12, y: y + 44, fill: "var(--text-strong)",
        "font-size": "13.5", "font-weight": "600"
      }, label));
      if (ref.role) {
        const lw = estimateTextWidth(label, 13.5, false);
        drawInlinePillSVG(
          parentG, x + 18 + lw, y + 30, "@" + ref.role,
          "#6366f1", "rgba(99,102,241,0.12)", true
        );
      }
      const bread = state.provMode === "full" ? refSourceBreadcrumb(ref) : "";
      if (bread) {
        parentG.appendChild(svgEl("text", {
          x: x + 12, y: y + 64, fill: "var(--text-muted)",
          "font-size": "10.5"
        }, bread));
      }
    }

    function renderStepNode(step, x, y, w, parentActive) {
      const h = measureStepHeight(step, w);
      const whenMet = evalCondition(step.when, state.sim);
      const active = parentActive && whenMet;
      const isSelected = state.selected &&
        state.selected.type === "step" && state.selected.id === step.id;
      const dimmed = state.simActive && !active;

      const anchorPt = { x: x + w, y: y + h / 2 };
      anchors.after_step = anchorPt;
      anchors.on_diff_changed = anchorPt;

      if (step.kind === "loop") {
        const headH = measureLoopHeaderHeight(step, w);
        anchors.after_loop_iter = { x: x + w, y: y + Math.min(headH + 36, h / 2) };
        const untilMet = evalCondition(step.until, state.sim);
        const loopG = svgEl("g", {
          class: "node-group" + (isSelected ? " node-selected" : "") +
            (dimmed ? " node-dimmed" : "")
        });
        bindNodeClicks(loopG, "step", step.id);

        loopG.appendChild(svgEl("rect", {
          x: x, y: y, width: w, height: h, rx: 16,
          fill: "var(--loop-bg)", stroke: "var(--loop)",
          "stroke-width": isSelected ? "2.2" : "1.5",
          "stroke-dasharray": "7 4", class: "node-card node-card-outline"
        }));

        // Loop header pills
        let lx = x + 14;
        const loopFg = state.theme === "dark" ? "#fbbf24" : "#b45309";
        const loopBg = state.theme === "dark"
          ? "rgba(251,191,36,0.16)" : "rgba(245,158,11,0.14)";
        lx += drawInlinePillSVG(loopG, lx, y + 12, "LOOP", loopFg, loopBg, false) + 6;
        const iterLabel = state.simActive
          ? ("iter " + Math.min(state.sim.iter, step.max_iters) + "/" + step.max_iters)
          : ("max " + step.max_iters + "\u00d7");
        lx += drawInlinePillSVG(loopG, lx, y + 12, iterLabel, loopFg, loopBg, true) + 6;
        if (state.simActive) {
          drawInlinePillSVG(
            loopG, x + w - 92, y + 12,
            untilMet ? "EXIT" : "ITERATING",
            untilMet ? "#059669" : loopFg,
            untilMet ? "rgba(16,185,129,0.16)" : loopBg,
            false
          );
        }

        // Wrapped until condition (zero truncation)
        const maxChars = Math.max(26, Math.floor((w - 44) / 6.7));
        const untilLines = wrapTextLines("until: " + step.until.raw, maxChars);
        let textY = y + 46;
        untilLines.forEach(function (ln) {
          loopG.appendChild(svgEl("text", {
            x: x + 16, y: textY, fill: "var(--text-muted)",
            "font-size": "11", "font-family": "JetBrains Mono, ui-monospace, monospace"
          }, ln));
          textY += 15;
        });
        if (step.when) {
          const whenLines = wrapTextLines("when: " + step.when.raw, maxChars);
          textY += 2;
          whenLines.forEach(function (ln) {
            loopG.appendChild(svgEl("text", {
              x: x + 16, y: textY, fill: "var(--text-muted)",
              "font-size": "10.5", "font-family": "JetBrains Mono, ui-monospace, monospace"
            }, ln));
            textY += 15;
          });
        }
        rootG.appendChild(loopG);

        if (active) {
          traceLogs.push({
            kind: untilMet ? "ok" : "loop",
            tag: untilMet ? "LOOP EXIT" : "LOOP ITER",
            text: step.id + " (" + Math.min(state.sim.iter, step.max_iters) + "/" +
              step.max_iters + ") -> " + (untilMet ? "until met" : "repeating")
          });
        }

        // Nested children
        let cy = y + headH;
        const childX = x + 18;
        const childW = w - 56;
        step.steps.forEach(function (child, idx) {
          const ch = measureStepHeight(child, childW);
          renderStepNode(child, childX, cy, childW, active);
          if (idx < step.steps.length - 1) {
            drawArrowLine(
              childX + childW / 2, cy + ch, childX + childW / 2, cy + ch + 24,
              state.simActive && active
            );
          }
          cy += ch + 24;
        });

        // Smooth return Bezier arc + subtle animated dot
        const arcCtrlX = x + w - 4;
        const botY = y + h - 22;
        const topY = y + headH + 12;
        const returnD = "M " + (childX + childW + 2) + " " + botY +
          " C " + arcCtrlX + " " + botY + ", " +
          arcCtrlX + " " + topY + ", " +
          (childX + childW + 4) + " " + topY;
        const loopHot = state.simActive && active && !untilMet;
        rootG.appendChild(svgEl("path", {
          d: returnD,
          class: loopHot ? "edge-loop-return loop-hot" : "edge-loop-return",
          "marker-end": "url(#arrow-loop)"
        }));
        if (!dimmed) {
          const dot = svgEl("circle", {
            r: loopHot ? "3.8" : "2.8",
            fill: (state.simActive && untilMet) ? "#10b981" : loopCol,
            opacity: loopHot ? "1" : "0.75"
          });
          dot.appendChild(svgEl("animateMotion", {
            dur: loopHot ? "1.6s" : "3.4s",
            repeatCount: "indefinite",
            path: returnD
          }));
          rootG.appendChild(dot);
        }
        return h;
      }

      const g = svgEl("g", {
        class: "node-group" + (isSelected ? " node-selected" : "") +
          (dimmed ? " node-dimmed" : "")
      });
      bindNodeClicks(g, "step", step.id);

      if (step.kind === "chain") {
        g.appendChild(svgEl("rect", {
          x: x, y: y, width: w, height: h, rx: 14,
          fill: state.theme === "dark"
            ? "rgba(255,255,255,0.025)" : "rgba(241,245,249,0.72)",
          stroke: "var(--border-strong)", "stroke-width": isSelected ? "2.2" : "1.2",
          class: "node-card node-card-outline"
        }));

        const cols = step.refs.length === 1 ? 1 : 2;
        const gapX = 24;
        const padX = 14;
        const miniW = (w - padX * 2 - (cols - 1) * gapX) / cols;
        const rows = Math.ceil(step.refs.length / cols);
        let curRowY = y + 16;

        for (let r = 0; r < rows; r++) {
          let rowH = 0;
          for (let c = 0; c < cols; c++) {
            const idx = r * cols + c;
            if (idx < step.refs.length) {
              rowH = Math.max(rowH, measureChainRefCardHeight(step.refs[idx], miniW));
            }
          }
          for (let c = 0; c < cols; c++) {
            const idx = r * cols + c;
            if (idx >= step.refs.length) break;
            const rx = x + padX + c * (miniW + gapX);
            renderMiniRefCard(g, step.refs[idx], rx, curRowY, miniW, rowH);
            if (c < cols - 1 && idx + 1 < step.refs.length) {
              const ax1 = rx + miniW + 6;
              const ax2 = rx + miniW + gapX - 3;
              const ay = curRowY + rowH / 2;
              g.appendChild(svgEl("line", {
                x1: ax1, y1: ay, x2: ax2, y2: ay,
                class: "edge-line", "marker-end": "url(#arrow-edge)"
              }));
            }
          }
          if (r < rows - 1) {
            const nextRowY = curRowY + rowH + 20;
            const fromX = x + padX + miniW + gapX + miniW / 2;
            const toX = x + padX + miniW / 2;
            const midY = curRowY + rowH + 10;
            g.appendChild(svgEl("path", {
              d: "M " + fromX + " " + (curRowY + rowH + 2) +
                 " L " + fromX + " " + midY +
                 " L " + toX + " " + midY +
                 " L " + toX + " " + (nextRowY - 3),
              class: "edge-line", "marker-end": "url(#arrow-edge)"
            }));
          }
          curRowY += rowH + 20;
        }
        if (step.when) {
          drawWhenStrip(g, x + 14, y + h - measureWhenHeight(step.when, w) - 10, w - 28,
            step.when, active);
        }
        rootG.appendChild(g);
        return h;
      }

      const ref = step.ref;

      if (step.kind === "gate") {
        const isVerify = ref.gate_op === "verify";
        const gCol = isVerify ? "var(--gate-green)" : "var(--gate-amber)";
        const gBg = isVerify ? "var(--gate-green-bg)" : "var(--gate-amber-bg)";
        const gBdr = isVerify ? "var(--gate-green-border)" : "var(--gate-amber-border)";
        const pillW = Math.min(w, 380);
        const px = x + (w - pillW) / 2;
        const rx = h <= 54 ? 23 : 16;

        g.appendChild(svgEl("rect", {
          x: px, y: y, width: pillW, height: h, rx: rx,
          fill: gBg, stroke: gBdr, "stroke-width": isSelected ? "2.2" : "1.3",
          filter: "url(#card-shadow)", class: "node-card node-card-outline"
        }));

        drawGateIconSVG(g, px + 16, y + 15, ref.gate_op, gCol);
        g.appendChild(svgEl("text", {
          x: px + 38, y: y + 27, fill: gCol,
          "font-size": "9.5", "font-weight": "700", "letter-spacing": "0.08em"
        }, "GATE"));
        g.appendChild(svgEl("text", {
          x: px + 76, y: y + 28, fill: "var(--text-strong)",
          "font-size": "14", "font-weight": "600"
        }, refMainLabel(ref)));

        if (ref.gate_args && ref.gate_args.length) {
          const argsStr = ref.gate_args.join(", ");
          const opW = estimateTextWidth(refMainLabel(ref), 14, false);
          const inlineX = px + 88 + opW;
          const inlineAvail = px + pillW - 14 - inlineX;
          if (estimateTextWidth(argsStr, 11.5, true) + 18 <= inlineAvail) {
            drawInlinePillSVG(
              g, inlineX, y + 13.5, argsStr, gCol,
              state.theme === "dark" ? "rgba(255,255,255,0.06)" : "rgba(255,255,255,0.75)",
              true
            );
          } else {
            const lines = wrapTextLines(argsStr, Math.max(20, Math.floor((pillW - 44) / 7)));
            lines.forEach(function (ln, idx) {
              g.appendChild(svgEl("text", {
                x: px + 38, y: y + 48 + idx * 16, fill: "var(--text-muted)",
                "font-size": "11.5", "font-family": "JetBrains Mono, ui-monospace, monospace"
              }, ln));
            });
          }
        }
        if (step.when) {
          const wh = measureWhenHeight(step.when, pillW);
          drawWhenStrip(g, px + 14, y + h - wh - 10, pillW - 28, step.when, active);
        }
        rootG.appendChild(g);
        return h;
      }

      // Agent or Workflow Node Card
      const isWf = step.kind === "workflow";
      const accent = isWf ? "var(--workflow)" : "var(--agent)";
      const cardW = Math.min(w, 408);
      const cardX = x + (w - cardW) / 2;

      if (isWf) {
        // Double-layered subtle stacked shadow card for composable Workflow
        g.appendChild(svgEl("rect", {
          x: cardX + 5, y: y + 5, width: cardW, height: h, rx: 12,
          fill: "var(--workflow-back)", stroke: "var(--border)", "stroke-width": "1.1"
        }));
      }

      g.appendChild(svgEl("rect", {
        x: cardX, y: y, width: cardW, height: h, rx: 12,
        fill: "var(--surface)", stroke: "var(--border)",
        "stroke-width": isSelected ? "2.2" : "1.15",
        filter: "url(#card-shadow)", class: "node-card node-card-outline"
      }));
      // Left accent stripe
      g.appendChild(svgEl("rect", {
        x: cardX, y: y + 10, width: 4, height: h - 20, rx: 2, fill: accent
      }));

      // Top row: Tiny uppercase primitive tag on left, Provenance domain chip on right
      g.appendChild(svgEl("text", {
        x: cardX + 16, y: y + 22, fill: accent,
        "font-size": "9.5", "font-weight": "700", "letter-spacing": "0.09em"
      }, isWf ? "WORKFLOW" : "AGENT"));

      if (ref.provenance_kind) {
        drawDomainChipSVG(g, cardX + cardW - 12, y + 9, ref.provenance_kind);
      }

      // Center main label: crisp semibold name ONLY
      const mainName = refMainLabel(ref);
      g.appendChild(svgEl("text", {
        x: cardX + 16, y: y + 48, fill: "var(--text-strong)",
        "font-size": "15", "font-weight": "600", "letter-spacing": "-0.01em"
      }, mainName));

      if (ref.role) {
        const nameW = estimateTextWidth(mainName, 15, false);
        drawInlinePillSVG(
          g, cardX + 24 + nameW, y + 33, "@" + ref.role,
          "#6366f1", "rgba(99,102,241,0.12)", true
        );
      }

      // Bottom provenance breadcrumb (Full mode only)
      const bread = state.provMode === "full" ? refSourceBreadcrumb(ref) : "";
      if (bread) {
        g.appendChild(svgEl("text", {
          x: cardX + 16, y: y + 68, fill: "var(--text-muted)",
          "font-size": "11"
        }, bread));
      }

      // Optional when condition (wrapped, never truncated)
      if (step.when) {
        const wh = measureWhenHeight(step.when, cardW);
        drawWhenStrip(g, cardX + 14, y + h - wh - 10, cardW - 28, step.when, active);
      }

      rootG.appendChild(g);
      return h;
    }

    // Render Main Spine
    state.doc.steps.forEach(function (step) {
      drawArrowLine(cx, curY, cx, curY + 26, state.simActive);
      curY += 26;
      const sh = renderStepNode(step, spineX, curY, spineW, true);
      curY += sh;
    });

    anchors.before_promote = { x: spineX + spineW, y: Math.max(60, curY - 24) };
    drawArrowLine(cx, curY, cx, curY + 26, state.simActive);
    curY += 26;

    // Minimal Terminal Node (double concentric ring)
    rootG.appendChild(svgEl("circle", {
      cx: cx, cy: curY + 9, r: 9,
      fill: "var(--surface)", stroke: "var(--hook)", "stroke-width": "1.8"
    }));
    rootG.appendChild(svgEl("circle", {
      cx: cx, cy: curY + 9, r: 4.5, fill: "var(--hook)"
    }));
    const spineEndY = curY + 34;

    // Render Floating Hook Cards on Right (only if hooks exist — zero empty clutter!)
    let maxHookY = 0;
    if (hasHooks) {
      let nextMinY = 20;
      state.doc.hooks.forEach(function (hook) {
        const fired = evalCondition(hook.when, state.sim);
        const showFired = state.simActive && fired;
        const isSelected = state.selected &&
          state.selected.type === "hook" && state.selected.id === hook.id;
        const hh = measureHookHeight(hook, hookW);
        const srcPt = anchors[hook.on] || anchors.after_step || { x: spineX + spineW, y: 120 };
        const idealY = Math.max(20, srcPt.y - 34);
        const hy = Math.max(nextMinY, idealY);
        const dstPt = { x: hookX, y: hy + 30 };
        const midX = (srcPt.x + dstPt.x) / 2;

        const pathD = "M " + srcPt.x + " " + srcPt.y +
          " C " + midX + " " + srcPt.y + ", " +
          midX + " " + dstPt.y + ", " +
          (dstPt.x - 3) + " " + dstPt.y;

        rootG.appendChild(svgEl("path", {
          d: pathD,
          class: showFired ? "edge-hook-link hook-fired" : "edge-hook-link",
          "marker-end": showFired ? "url(#arrow-hook-hot)" : "url(#arrow-hook)"
        }));

        if (showFired) {
          const pulse = svgEl("circle", { r: "3.8", fill: hotCol });
          pulse.appendChild(svgEl("animateMotion", {
            dur: "1.4s", repeatCount: "indefinite", path: pathD
          }));
          rootG.appendChild(pulse);
        }
        if (fired) {
          traceLogs.push({
            kind: "fire",
            tag: "HOOK FIRED",
            text: hook.id + " (" + hook.on + ") -> " + hook.run.map(refMainLabel).join(" -> ")
          });
        }

        const hg = svgEl("g", {
          class: "node-group" + (isSelected ? " node-selected" : "")
        });
        bindNodeClicks(hg, "hook", hook.id);

        const hAccent = showFired ? "var(--hook-hot)" : "var(--hook)";
        hg.appendChild(svgEl("rect", {
          x: hookX, y: hy, width: hookW, height: hh, rx: 12,
          fill: "var(--surface)",
          stroke: showFired ? "var(--hook-hot)" : "var(--border)",
          "stroke-width": isSelected ? "2.2" : (showFired ? "1.6" : "1.15"),
          filter: "url(#card-shadow)", class: "node-card node-card-outline"
        }));
        hg.appendChild(svgEl("rect", {
          x: hookX, y: hy + 10, width: 4, height: hh - 20, rx: 2, fill: hAccent
        }));

        // Top row: HOOK + trigger event pill
        hg.appendChild(svgEl("text", {
          x: hookX + 14, y: hy + 22, fill: hAccent,
          "font-size": "9.5", "font-weight": "700", "letter-spacing": "0.08em"
        }, "HOOK"));
        drawInlinePillSVG(
          hg, hookX + 54, hy + 9, hook.on,
          showFired ? hotCol : hookCol,
          showFired ? "rgba(244,63,94,0.12)" : "rgba(16,185,129,0.11)",
          true
        );
        if (state.simActive) {
          drawInlinePillSVG(
            hg, hookX + hookW - 62, hy + 9,
            fired ? "FIRED" : "IDLE",
            fired ? hotCol : "#64748b",
            fired ? "rgba(244,63,94,0.14)" : "rgba(100,116,139,0.12)",
            false
          );
        }

        // Hook Name
        hg.appendChild(svgEl("text", {
          x: hookX + 14, y: hy + 46, fill: "var(--text-strong)",
          "font-size": "14", "font-weight": "600"
        }, hook.id));

        // Wrapped when condition (zero truncation)
        const maxChars = Math.max(24, Math.floor((hookW - 32) / 6.7));
        const whenLines = wrapTextLines("when: " + hook.when.raw, maxChars);
        let wy = hy + 64;
        whenLines.forEach(function (ln) {
          hg.appendChild(svgEl("text", {
            x: hookX + 14, y: wy, fill: "var(--text-muted)",
            "font-size": "10.5", "font-family": "JetBrains Mono, ui-monospace, monospace"
          }, ln));
          wy += 15;
        });

        // Stacked target ref cards inside hook (zero truncation)
        let ry = wy + 4;
        hook.run.forEach(function (ref) {
          const isGate = ref.primitive === "gate";
          const isWf = ref.primitive === "workflow";
          const rAccent = isGate
            ? "var(--gate-amber)" : (isWf ? "var(--workflow)" : "var(--agent)");
          const hasBread = state.provMode === "full" && Boolean(refSourceBreadcrumb(ref));
          let rowH = hasBread ? 46 : 32;
          let gateArgLines = [];
          if (isGate && ref.gate_args && ref.gate_args.length) {
            gateArgLines = wrapTextLines(
              ref.gate_args.join(", "),
              Math.max(18, Math.floor((hookW - 48) / 6.8))
            );
            rowH = 28 + gateArgLines.length * 14;
          }

          hg.appendChild(svgEl("rect", {
            x: hookX + 14, y: ry, width: hookW - 26, height: rowH, rx: 8,
            fill: "var(--surface-sub)", stroke: "var(--border)", "stroke-width": "1"
          }));
          hg.appendChild(svgEl("rect", {
            x: hookX + 14, y: ry + 6, width: 3, height: rowH - 12, rx: 1.5, fill: rAccent
          }));

          const tagTxt = isGate ? "GATE" : (isWf ? "WF" : "AG");
          hg.appendChild(svgEl("text", {
            x: hookX + 24, y: ry + 20, fill: rAccent,
            "font-size": "9", "font-weight": "700", "letter-spacing": "0.06em"
          }, tagTxt));

          const nameX = hookX + (isGate ? 56 : 46);
          const lbl = refMainLabel(ref) + (ref.role ? (" @" + ref.role) : "");
          hg.appendChild(svgEl("text", {
            x: nameX, y: ry + 20, fill: "var(--text-strong)",
            "font-size": "12.5", "font-weight": "600"
          }, lbl));

          if (ref.provenance_kind) {
            drawDomainChipSVG(hg, hookX + hookW - 18, ry + 6, ref.provenance_kind);
          }
          if (hasBread) {
            hg.appendChild(svgEl("text", {
              x: nameX, y: ry + 37, fill: "var(--text-muted)",
              "font-size": "10"
            }, refSourceBreadcrumb(ref)));
          } else if (gateArgLines.length) {
            gateArgLines.forEach(function (gl, gIdx) {
              hg.appendChild(svgEl("text", {
                x: nameX, y: ry + 35 + gIdx * 14, fill: "var(--text-muted)",
                "font-size": "10", "font-family": "JetBrains Mono, ui-monospace, monospace"
              }, gl));
            });
          }
          ry += rowH + 8;
        });

        rootG.appendChild(hg);
        nextMinY = hy + hh + 20;
        maxHookY = Math.max(maxHookY, nextMinY);
      });
    }

    const totalW = hasHooks ? (hookX + hookW + 24) : (spineX + spineW + 24);
    const totalH = Math.max(spineEndY, maxHookY + 16, 260);
    state.view.bounds = { w: totalW, h: totalH };

    if (!state.view.userMoved) {
      fitToViewport(false);
    } else {
      applyTransform();
    }

    // Update Simulator Trace inside Simulate tab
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

  /* Drawer & Visual Editor */
  function openDrawer(tabName) {
    state.drawerOpen = true;
    document.getElementById("edit-drawer").classList.add("open");
    document.getElementById("edit-drawer").setAttribute("aria-hidden", "false");
    document.body.classList.add("drawer-open");
    document.getElementById("btn-edit").classList.add("active");
    if (tabName) switchTab(tabName);
    renderAll();
    if (!state.view.userMoved) fitToViewport(false);
  }

  function closeDrawer() {
    state.drawerOpen = false;
    document.getElementById("edit-drawer").classList.remove("open");
    document.getElementById("edit-drawer").setAttribute("aria-hidden", "true");
    document.body.classList.remove("drawer-open");
    document.getElementById("btn-edit").classList.remove("active");
    if (!state.view.userMoved) fitToViewport(false);
  }

  function switchTab(tabName) {
    state.activeTab = tabName;
    ["edit", "sim", "md"].forEach(function (t) {
      const btn = document.getElementById("tab-btn-" + t);
      const pnl = document.getElementById("tab-panel-" + t);
      if (btn) btn.classList.toggle("active", t === tabName);
      if (pnl) pnl.classList.toggle("active", t === tabName);
    });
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
    const ref = parseFlowRefJS("[agent] verify::local::verifier::main");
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
        parseFlowRefJS("[workflow] optimize::dagroup-pku::researchboost::main"),
        parseFlowRefJS("[workflow] simplify::nvlabs::nanolize::main")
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
    const childRef = parseFlowRefJS("[agent] build::local::coder::main");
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
      run: [parseFlowRefJS("[workflow] simplify::nvlabs::nanolize::main")]
    });
    state.selected = { type: "hook", id: id };
    commitAndRender("Added hook " + id);
  }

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
      renderFlowMetaEditor(body, showErr, clearErr);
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
      renderStepEditor(body, loc, showErr, clearErr);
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
      renderHookEditor(body, hIdx, showErr, clearErr);
      body.appendChild(errBox);
    }
  }

  function renderFlowMetaEditor(container, showErr, clearErr) {
    container.appendChild(el("div", { class: "hint-box" },
      "Click any node on the canvas to edit it, or update flow metadata below."));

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

  function renderStepEditor(container, loc, showErr, clearErr) {
    const step = loc.step;
    const idInput = el("input", { value: step.id });
    const whenInput = el("input", {
      value: step.when ? step.when.raw : "",
      placeholder: "Optional (e.g. tests_failed)"
    });

    function addField(lbl, input) {
      const wrap = el("div", { class: "form-field" });
      wrap.append(el("label", null, lbl), input);
      container.appendChild(wrap);
    }

    addField("Step ID", idInput);

    let primSelect = null;
    let targetInput = null;
    let maxInput = null;
    let untilInput = null;
    const chainInputs = [];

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
        const del = el("button", { class: "btn sm danger", type: "button" }, "\u00d7");
        del.addEventListener("click", function () {
          if (step.refs.length <= 2) { showErr("Chain requires at least 2 refs"); return; }
          step.refs.splice(idx, 1);
          commitAndRender("Removed chain ref");
        });
        row.append(inp, del);
        wrap.appendChild(row);
      });
      const addRefBtn = el("button", { class: "btn sm", type: "button" }, "+ Add Ref");
      addRefBtn.addEventListener("click", function () {
        step.refs.push(parseFlowRefJS("[agent] verify::local::verifier::main"));
        commitAndRender("Added chain ref");
      });
      wrap.appendChild(addRefBtn);
      container.appendChild(wrap);
    } else {
      const wrap = el("div", { class: "form-field" });
      wrap.appendChild(el("label", null, "Primitive & Provenance Coordinate"));
      const pair = el("div", { class: "inline-pair" });
      primSelect = el("select");
      ["agent", "workflow", "gate"].forEach(function (p) {
        const opt = el("option", { value: p }, "[" + p + "]");
        if (p === step.ref.primitive) opt.selected = true;
        primSelect.appendChild(opt);
      });
      targetInput = el("input", { value: refTarget(step.ref) });
      pair.append(primSelect, targetInput);
      wrap.appendChild(pair);
      container.appendChild(wrap);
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
          const rawTarget = targetInput.value.trim();
          const combined = (rawTarget.startsWith("[") ||
            /^(?:agent|workflow|gate):/.test(rawTarget))
            ? rawTarget
            : ("[" + primSelect.value + "] " + rawTarget);
          const parsedRef = parseFlowRefJS(combined);
          step.id = newId;
          step.kind = parsedRef.primitive;
          step.ref = parsedRef;
          step.when = newWhen;
        }
        state.selected = { type: "step", id: step.id };
        commitAndRender("Saved " + step.id);
      } catch (e) {
        showErr(e.message);
      }
    });

    const upBtn = el("button", { class: "btn sm", type: "button" }, "\u2191");
    upBtn.addEventListener("click", function () {
      if (loc.index <= 0) return;
      const tmp = loc.list[loc.index - 1];
      loc.list[loc.index - 1] = loc.list[loc.index];
      loc.list[loc.index] = tmp;
      commitAndRender("Moved step up");
    });

    const downBtn = el("button", { class: "btn sm", type: "button" }, "\u2193");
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
      commitAndRender("Deleted " + step.id);
    });

    actions.append(applyBtn, upBtn, downBtn, delBtn);
    if (step.kind === "loop") {
      const addChildBtn = el("button", { class: "btn sm", type: "button" }, "+ Child");
      addChildBtn.addEventListener("click", function () {
        addNewStep(step.steps, step.id);
      });
      actions.appendChild(addChildBtn);
    }
    container.appendChild(actions);
  }

  function renderHookEditor(container, hIdx, showErr, clearErr) {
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
    runWrap.appendChild(el("label", null, "Run FlowRefs"));
    hook.run.forEach(function (r, idx) {
      const row = el("div", { class: "ref-list-item" });
      const inp = el("input", { value: r.canonical || r.raw });
      runInputs.push(inp);
      const del = el("button", { class: "btn sm danger", type: "button" }, "\u00d7");
      del.addEventListener("click", function () {
        if (hook.run.length <= 1) { showErr("Hook requires at least 1 ref"); return; }
        hook.run.splice(idx, 1);
        commitAndRender("Removed hook ref");
      });
      row.append(inp, del);
      runWrap.appendChild(row);
    });
    const addRunBtn = el("button", { class: "btn sm", type: "button" }, "+ Add Run Ref");
    addRunBtn.addEventListener("click", function () {
      hook.run.push(parseFlowRefJS("[workflow] review::local::deep-code-review::main"));
      commitAndRender("Added hook ref");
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
        if (!newRun.length) throw new Error("Hook requires >= 1 ref");
        hook.id = newId;
        hook.on = onSelect.value;
        hook.when = newWhen;
        hook.run = newRun;
        state.selected = { type: "hook", id: hook.id };
        commitAndRender("Saved " + hook.id);
      } catch (e) {
        showErr(e.message);
      }
    });

    const delBtn = el("button", { class: "btn sm danger", type: "button" }, "Delete");
    delBtn.addEventListener("click", function () {
      state.doc.hooks.splice(hIdx, 1);
      state.selected = null;
      commitAndRender("Deleted " + hook.id);
    });

    actions.append(applyBtn, delBtn);
    container.appendChild(actions);
  }

  function updateTitlePill() {
    document.getElementById("flow-name").textContent = state.doc.name;
  }

  function updateMarkdownPreview() {
    const pre = document.getElementById("md-preview");
    const canon = state.mdFormat === "canonical";
    const compact = state.mdFormat === "compact";
    pre.textContent = formatFlowMd(state.doc, canon, compact);
  }

  function syncSimControls() {
    const maxIters = getMaxLoopIters(state.doc.steps);
    const iterSlider = document.getElementById("sim-iter");
    iterSlider.max = String(maxIters);
    if (state.sim.iter > maxIters) state.sim.iter = maxIters;
    iterSlider.value = String(state.sim.iter);
    document.getElementById("sim-active").checked = state.simActive;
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
    updateTitlePill();
    syncSimControls();
    renderTopology();
    renderInspector();
    updateMarkdownPreview();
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
    const cloneBody = clone.querySelector("body");
    if (cloneBody) cloneBody.classList.remove("drawer-open");
    const cloneDrawer = clone.querySelector("#edit-drawer");
    if (cloneDrawer) {
      cloneDrawer.classList.remove("open");
      cloneDrawer.setAttribute("aria-hidden", "true");
    }
    const cloneTitle = clone.querySelector("title");
    if (cloneTitle) cloneTitle.textContent = state.doc.name + " - agenv Flow";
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

  /* Pointer Pan + Touch Pinch + Mouse-Wheel Zoom */
  const pointers = new Map();
  let dragStart = null;
  let pinchStart = null;
  let lastDragMoved = false;

  viewportEl.addEventListener("pointerdown", function (e) {
    if (e.button !== 0 && e.pointerType === "mouse") return;
    pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (pointers.size === 1) {
      dragStart = {
        x: e.clientX, y: e.clientY, tx: state.view.tx, ty: state.view.ty, moved: false
      };
    } else if (pointers.size === 2) {
      const pts = Array.from(pointers.values());
      const dx = pts[0].x - pts[1].x;
      const dy = pts[0].y - pts[1].y;
      pinchStart = {
        dist: Math.hypot(dx, dy) || 1,
        scale: state.view.scale,
        cx: (pts[0].x + pts[1].x) / 2,
        cy: (pts[0].y + pts[1].y) / 2,
        tx: state.view.tx,
        ty: state.view.ty
      };
      dragStart = null;
    }
  });

  viewportEl.addEventListener("pointermove", function (e) {
    if (!pointers.has(e.pointerId)) return;
    pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (pointers.size === 2 && pinchStart) {
      const pts = Array.from(pointers.values());
      const dist = Math.hypot(pts[0].x - pts[1].x, pts[0].y - pts[1].y) || 1;
      const cx = (pts[0].x + pts[1].x) / 2;
      const cy = (pts[0].y + pts[1].y) / 2;
      const nextScale = Math.max(0.25, Math.min(2.5, pinchStart.scale * (dist / pinchStart.dist)));
      const ratio = nextScale / pinchStart.scale;
      state.view.scale = nextScale;
      state.view.tx = cx - (pinchStart.cx - pinchStart.tx) * ratio;
      state.view.ty = cy - (pinchStart.cy - pinchStart.ty) * ratio;
      state.view.userMoved = true;
      applyTransform();
    } else if (dragStart) {
      const dx = e.clientX - dragStart.x;
      const dy = e.clientY - dragStart.y;
      if (!dragStart.moved && Math.hypot(dx, dy) > 4) {
        dragStart.moved = true;
        viewportEl.classList.add("dragging");
      }
      if (dragStart.moved) {
        state.view.tx = dragStart.tx + dx;
        state.view.ty = dragStart.ty + dy;
        state.view.userMoved = true;
        applyTransform();
      }
    }
  });

  function endPointer(e) {
    if (dragStart && dragStart.moved) lastDragMoved = true;
    pointers.delete(e.pointerId);
    if (pointers.size < 2) pinchStart = null;
    if (pointers.size === 0) {
      dragStart = null;
      viewportEl.classList.remove("dragging");
    }
  }
  viewportEl.addEventListener("pointerup", endPointer);
  viewportEl.addEventListener("pointercancel", endPointer);

  viewportEl.addEventListener("wheel", function (e) {
    e.preventDefault();
    const factor = e.deltaY < 0 ? 1.09 : (1 / 1.09);
    zoomAt(factor, e.clientX, e.clientY);
  }, { passive: false });

  viewportEl.addEventListener("click", function () {
    if (lastDragMoved) {
      lastDragMoved = false;
      return;
    }
    if (state.selected) {
      state.selected = null;
      renderAll();
    }
  });

  /* Wire Floating Pills & Drawer Controls */
  document.getElementById("btn-edit").addEventListener("click", function () {
    if (state.drawerOpen) closeDrawer();
    else openDrawer("edit");
  });

  document.getElementById("btn-close-drawer").addEventListener("click", closeDrawer);

  document.getElementById("btn-prov-mode").addEventListener("click", function () {
    state.provMode = state.provMode === "full" ? "compact" : "full";
    const btn = document.getElementById("btn-prov-mode");
    btn.setAttribute("data-mode", state.provMode);
    btn.classList.toggle("active", state.provMode === "full");
    document.getElementById("prov-mode-label").textContent =
      state.provMode === "full" ? "Full" : "Compact";
    renderTopology();
  });

  function updateThemeIcon() {
    const sun = document.getElementById("icon-sun");
    const moon = document.getElementById("icon-moon");
    if (sun && moon) {
      sun.style.display = state.theme === "dark" ? "block" : "none";
      moon.style.display = state.theme === "dark" ? "none" : "block";
    }
  }

  document.getElementById("btn-theme").addEventListener("click", function () {
    state.theme = state.theme === "light" ? "dark" : "light";
    if (state.theme === "dark") {
      document.documentElement.setAttribute("data-theme", "dark");
    } else {
      document.documentElement.removeAttribute("data-theme");
    }
    updateThemeIcon();
    renderTopology();
  });

  document.getElementById("btn-zoom-in").addEventListener("click", function () {
    zoomAt(1.18, window.innerWidth / 2, window.innerHeight / 2);
  });
  document.getElementById("btn-zoom-out").addEventListener("click", function () {
    zoomAt(1 / 1.18, window.innerWidth / 2, window.innerHeight / 2);
  });
  document.getElementById("btn-zoom-fit").addEventListener("click", function () {
    fitToViewport(true);
  });
  document.getElementById("zoom-pct").addEventListener("click", function () {
    fitToViewport(true);
  });

  ["edit", "sim", "md"].forEach(function (t) {
    document.getElementById("tab-btn-" + t).addEventListener("click", function () {
      switchTab(t);
    });
  });

  document.getElementById("md-format-select").addEventListener("change", function (e) {
    state.mdFormat = e.target.value;
    updateMarkdownPreview();
  });

  document.getElementById("btn-copy-md").addEventListener("click", function () {
    const md = formatFlowMd(
      state.doc, state.mdFormat === "canonical", state.mdFormat === "compact"
    );
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(md).then(function () {
        showToast("Copied FLOW.md");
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
    const md = formatFlowMd(
      state.doc, state.mdFormat === "canonical", state.mdFormat === "compact"
    );
    downloadBlob(state.doc.name + ".flow.md", md, "text/markdown;charset=utf-8");
    showToast("Downloaded " + state.doc.name + ".flow.md");
  });

  document.getElementById("btn-dl-html").addEventListener("click", function () {
    const htmlOut = buildUpdatedHtml();
    downloadBlob(state.doc.name + ".flow.html", htmlOut, "text/html;charset=utf-8");
    showToast("Downloaded " + state.doc.name + ".flow.html");
  });

  document.getElementById("sim-active").addEventListener("change", function (e) {
    state.simActive = Boolean(e.target.checked);
    renderTopology();
  });

  document.getElementById("sim-diff").addEventListener("input", function (e) {
    state.sim.diff_lines = parseInt(e.target.value, 10) || 0;
    state.simActive = true;
    syncSimControls();
    renderTopology();
  });

  document.getElementById("sim-files").addEventListener("input", function (e) {
    state.sim.files_changed = parseInt(e.target.value, 10) || 0;
    state.simActive = true;
    syncSimControls();
    renderTopology();
  });

  document.getElementById("sim-iter").addEventListener("input", function (e) {
    state.sim.iter = parseInt(e.target.value, 10) || 1;
    state.simActive = true;
    syncSimControls();
    renderTopology();
  });

  document.getElementById("sim-tests-failed").addEventListener("change", function (e) {
    state.sim.tests_failed = Boolean(e.target.checked);
    state.simActive = true;
    syncSimControls();
    renderTopology();
  });

  document.getElementById("sim-nl").addEventListener("change", function (e) {
    state.sim.nl_match = Boolean(e.target.checked);
    state.simActive = true;
    syncSimControls();
    renderTopology();
  });

  window.addEventListener("keydown", function (e) {
    if (e.key === "Escape" && state.drawerOpen) {
      closeDrawer();
    }
  });

  let resizeRaf = 0;
  window.addEventListener("resize", function () {
    cancelAnimationFrame(resizeRaf);
    resizeRaf = requestAnimationFrame(function () {
      if (!state.view.userMoved) fitToViewport(false);
    });
  });

  const ssrEl = document.getElementById("ssr-fallback");
  if (ssrEl) ssrEl.classList.add("ssr-hidden");

  updateThemeIcon();
  renderAll();
  fitToViewport(true);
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
    page_title = title.strip() if title and title.strip() else f"{doc.name} — agenv Flow"
    title_escaped = _escape_html(page_title)
    name_escaped = _escape_html(doc.name)
    ssr_summary = _render_ssr_summary(doc)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1">
  <title>{title_escaped}</title>
  <style>
{_CSS_TEMPLATE}
  </style>
</head>
<body>
  <main id="canvas-viewport" class="canvas-viewport">
    {ssr_summary}
    <svg id="topology-svg" role="img" aria-label="Interactive flow diagram"></svg>
  </main>

  <div id="pill-title" class="floating-pill pill-title">
    <span class="title-dot" aria-hidden="true"></span>
    <span id="flow-name">{name_escaped}</span>
  </div>

  <div id="pill-actions" class="floating-pill pill-actions">
    <button id="btn-edit" class="pill-btn" type="button" title="Toggle editor drawer">
      <svg width="13" height="13" viewBox="0 0 16 16" fill="none" aria-hidden="true">
        <path d="M11.5 2.5l2 2-8.2 8.2-2.6.6.6-2.6 8.2-8.2z"
          stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"/>
      </svg>
      <span>Edit</span>
    </button>
    <span class="pill-sep" aria-hidden="true"></span>
    <button id="btn-prov-mode" class="pill-btn active" type="button"
      data-mode="full" title="Toggle full/compact provenance">
      <span id="prov-mode-label">Full</span>
    </button>
    <span class="pill-sep" aria-hidden="true"></span>
    <button id="btn-theme" class="pill-btn icon-only" type="button"
      aria-label="Toggle color theme" title="Toggle Light / Dark">
      <svg id="icon-moon" width="14" height="14" viewBox="0 0 16 16" fill="none" aria-hidden="true">
        <path d="M13.2 9.8A5.5 5.5 0 0 1 6.2 2.8a5.5 5.5 0 1 0 7 7z"
          stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"/>
      </svg>
      <svg id="icon-sun" width="14" height="14" viewBox="0 0 16 16" fill="none"
        style="display:none" aria-hidden="true">
        <circle cx="8" cy="8" r="3" stroke="currentColor" stroke-width="1.4"/>
        <path d="M8 1.5v1.6M8 12.9v1.6M1.5 8h1.6M12.9 8h1.6"
          stroke="currentColor" stroke-width="1.4" stroke-linecap="round"/>
        <path d="M3.4 3.4l1.1 1.1M11.5 11.5l1.1 1.1M12.6 3.4l-1.1 1.1M4.5 11.5l-1.1 1.1"
          stroke="currentColor" stroke-width="1.4" stroke-linecap="round"/>
      </svg>
    </button>
  </div>

  <div id="pill-zoom" class="floating-pill pill-zoom" aria-label="Zoom controls">
    <button id="btn-zoom-out" class="pill-btn icon-only" type="button"
      title="Zoom out">&minus;</button>
    <button id="zoom-pct" class="zoom-val" type="button" title="Reset zoom">100%</button>
    <button id="btn-zoom-in" class="pill-btn icon-only" type="button" title="Zoom in">+</button>
    <span class="pill-sep" aria-hidden="true"></span>
    <button id="btn-zoom-fit" class="pill-btn" type="button" title="Fit to viewport">Fit</button>
  </div>

  <aside id="edit-drawer" class="edit-drawer" aria-hidden="true" aria-label="Flow Editor">
    <div class="drawer-header">
      <div class="tab-bar" role="tablist">
        <button id="tab-btn-edit" class="tab-btn active" type="button" role="tab">Edit</button>
        <button id="tab-btn-sim" class="tab-btn" type="button" role="tab">Simulate</button>
        <button id="tab-btn-md" class="tab-btn" type="button" role="tab">FLOW.md</button>
      </div>
      <button id="btn-close-drawer" class="pill-btn icon-only" type="button"
        aria-label="Close editor" title="Close (Esc)">&times;</button>
    </div>

    <div class="drawer-body">
      <section id="tab-panel-edit" class="tab-panel active">
        <div id="inspector-body"></div>
      </section>

      <section id="tab-panel-sim" class="tab-panel">
        <div class="sim-grid">
          <label class="toggle-row">
            <span>Highlight simulation on canvas</span>
            <input id="sim-active" type="checkbox">
          </label>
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
            <span>NL / main_agent match</span>
            <input id="sim-nl" type="checkbox">
          </label>
        </div>
        <div id="sim-trace" class="sim-trace"></div>
      </section>

      <section id="tab-panel-md" class="tab-panel">
        <div class="md-toolbar">
          <label for="md-format-select">Ref style</label>
          <select id="md-format-select" class="btn sm">
            <option value="raw">Preserve source</option>
            <option value="canonical">Canonical 4-level</option>
            <option value="compact">Compact domain</option>
          </select>
        </div>
        <pre id="md-preview" class="md-pre mono"></pre>
        <div class="btn-row">
          <button id="btn-copy-md" class="btn sm" type="button">Copy</button>
          <button id="btn-dl-md" class="btn sm" type="button">Download .flow.md</button>
          <button id="btn-dl-html" class="btn primary sm" type="button">Download .html</button>
        </div>
      </section>
    </div>
  </aside>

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
