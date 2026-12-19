"""Unit tests for the 4 zero-dependency atomic agent recipes and showcase .flow.md files."""

from __future__ import annotations

from pathlib import Path

import pytest

from agpkg.bootloader import render_boot_md
from agpkg.flow import (
    ChainStep,
    FlowDocument,
    GateStep,
    LoopStep,
    detect_flow_cycles,
    format_flow_md,
    load_flow_md,
    parse_flow_md,
    parse_flow_ref,
    resolve_flow_ref,
)
from agpkg.lineage import load_workflow_playbook
from agpkg.schema import RunState, load_recipe

REPO_ROOT = Path(__file__).resolve().parents[2]
RECIPES_DIR = REPO_ROOT / "recipes"
FLOWS_DIR = REPO_ROOT / "flows"

ATOMIC_RECIPES: dict[str, dict[str, object]] = {
    "brainstorm": {
        "coord": "plan::local::brainstorm::main",
        "kind": "plan",
        "readonly": True,
        "readonly_paths": [],
        "hash_protected_globs": [],
        "verify_command": "",
    },
    "coder": {
        "coord": "build::local::coder::main",
        "kind": "build",
        "readonly": False,
        "readonly_paths": ["tests"],
        "hash_protected_globs": ["tests/**"],
        "verify_command": "pytest -q",
    },
    "debugger": {
        "coord": "build::local::debugger::main",
        "kind": "build",
        "readonly": False,
        "readonly_paths": ["tests"],
        "hash_protected_globs": ["tests/**"],
        "verify_command": "pytest -q",
    },
    "verifier": {
        "coord": "verify::local::verifier::main",
        "kind": "verify",
        "readonly": True,
        "readonly_paths": [],
        "hash_protected_globs": ["tests/**"],
        "verify_command": "pytest -q",
    },
}


@pytest.mark.parametrize("name", sorted(ATOMIC_RECIPES))
def test_atomic_recipe_contract_playbook_ref_and_boot_md(
    name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = ATOMIC_RECIPES[name]
    coord = str(spec["coord"])
    agpkg_home = tmp_path / "agpkg-home"
    monkeypatch.setenv("AGPKG_HOME", str(agpkg_home))

    rec, path = load_recipe(name, recipes_dir=RECIPES_DIR, agpkg_home=agpkg_home)
    rec_c, path_c = load_recipe(coord, recipes_dir=RECIPES_DIR, agpkg_home=agpkg_home)
    assert path == path_c == (RECIPES_DIR / name / "agpkg.toml").resolve() and rec == rec_c
    assert rec.schema_version == "1.1" and rec.agent.integration_mode == "native_subagent"
    assert rec.agent.upstream_repo == "" and rec.agent.upstream_ref == ""
    assert rec.canonical_coord() == coord and rec.lineage.tier == "verified_live"
    assert rec.runtime.install_steps == [] and rec.runtime.shims == []
    assert "git" in rec.runtime.system_bins and rec.isolation.sandbox == "native"
    assert rec.fidelity.hash_protected_globs == spec["hash_protected_globs"]
    assert rec.fidelity.verify_command == spec["verify_command"] and len(rec.roles) == 1

    role = rec.get_role(name)
    assert role.readonly is spec["readonly"] and role.readonly_paths == spec["readonly_paths"]
    assert role.prompt_source == f"local://prompts/{name}.md"
    assert (path.parent / "prompts" / f"{name}.md").is_file()
    assert (path.parent / "workflow.md").is_file()
    if spec["readonly"]:
        assert "file_write" not in role.allowed_tools
        assert "file_write" not in rec.harness.capabilities
    else:
        assert "file_write" in role.allowed_tools

    pb = load_workflow_playbook(coord, recipes_dir=RECIPES_DIR, agpkg_home=agpkg_home)
    assert pb["coord"] == coord and pb["guide_source"] == "local://workflow.md"
    assert pb["guide_text"].strip() and len(pb["roles"]) == 1

    ref = resolve_flow_ref(
        parse_flow_ref(f"[agent] {name}"),
        recipes_dir=RECIPES_DIR,
        agpkg_home=agpkg_home,
        strict=True,
    )
    assert ref.canonical == f"[agent] {coord}" and ref.compact == f"[agent] {spec['kind']}::{name}"

    run_dir = agpkg_home / "runs" / f"run-atomic-{name}"
    ws_dir = tmp_path / f"ws-{name}"
    run_dir.mkdir(parents=True)
    ws_dir.mkdir()
    state = RunState(
        run_id=f"run-atomic-{name}",
        agent_name=name,
        recipe_path=str(path),
        target_repo=str(tmp_path / "repo"),
        workspace_dir=str(ws_dir),
        workspace_mode="git-worktree",
        audit_log_path=str(run_dir / "audit.jsonl"),
    )
    boot_txt = render_boot_md(rec, state, recipe_dir=path.parent, role_id=name).read_text("utf-8")
    assert f"`{name}::{name}`" in boot_txt and "## Workflow Context" in boot_txt
    assert ("READ-ONLY for this role" if spec["readonly"] else "tests") in boot_txt


def test_dev_ship_loop_flow_parses_and_roundtrips(tmp_path: Path) -> None:
    flow_path = FLOWS_DIR / "dev-ship-loop.flow.md"
    raw = flow_path.read_text(encoding="utf-8")
    agpkg_home = tmp_path / "agpkg-home"

    doc = load_flow_md(flow_path, recipes_dir=RECIPES_DIR, agpkg_home=agpkg_home)
    assert doc.name == "dev-ship-loop" and doc.provenance == "flow::local::dev-ship-loop::main"
    assert len(doc.steps) == 5
    assert doc.steps[0].ref.canonical == "[agent] plan::local::brainstorm::main"
    assert isinstance(doc.steps[1], GateStep)
    assert doc.steps[1].ref.canonical == "[tool] gate::freeze(tests/**)"

    loop = doc.steps[2]
    assert isinstance(loop, LoopStep) and loop.max_iters == 5
    assert loop.until.deterministic_exprs == ["pytest passes"]
    assert [s.ref.canonical for s in loop.steps] == [
        "[agent] build::local::coder::main",
        "[agent] build::local::debugger::main",
    ]
    assert loop.steps[1].when and loop.steps[1].when.deterministic_exprs == ["tests_failed"]
    assert doc.steps[3].ref.canonical == "[agent] verify::local::verifier::main"
    assert doc.steps[4].ref.canonical == "[tool] gate::verify"

    assert len(doc.hooks) == 1 and doc.hooks[0].id == "polish_large_diff"
    assert doc.hooks[0].on == "after_loop_iter" and doc.hooks[0].when.combinator == "or"
    assert doc.hooks[0].when.deterministic_exprs == ["diff_lines >= 120"]
    assert len(doc.hooks[0].when.nl_clauses) == 1
    assert [r.canonical for r in doc.hooks[0].run] == [
        "[workflow] optimize::dagroup-pku::researchboost::main",
        "[workflow] optimize::nvlabs::nanolize::main",
        "[workflow] verify::local::deep-code-review::main",
    ]
    formatted = format_flow_md(doc, canonical_refs=True)
    assert formatted == raw
    assert parse_flow_md(formatted, recipes_dir=RECIPES_DIR, agpkg_home=agpkg_home) == doc
    assert FlowDocument.from_ir_dict(doc.to_ir_dict()) == doc
    assert detect_flow_cycles(flow_path, base_root=REPO_ROOT) == [flow_path.resolve()]


def test_optimize_and_simplify_flow_parses_and_roundtrips(tmp_path: Path) -> None:
    flow_path = FLOWS_DIR / "optimize-and-simplify.flow.md"
    raw = flow_path.read_text(encoding="utf-8")
    agpkg_home = tmp_path / "agpkg-home"

    doc = load_flow_md(flow_path, recipes_dir=RECIPES_DIR, agpkg_home=agpkg_home)
    assert doc.name == "optimize-and-simplify"
    assert doc.provenance == "flow::local::optimize-and-simplify::main" and len(doc.steps) == 2
    assert isinstance(doc.steps[0], GateStep)
    assert doc.steps[0].ref.canonical == "[tool] gate::freeze(tests/**)"

    loop = doc.steps[1]
    assert isinstance(loop, LoopStep) and loop.max_iters == 3 and loop.until.combinator == "and"
    assert loop.until.deterministic_exprs == ["pytest passes"] and len(loop.until.nl_clauses) == 1
    chain = loop.steps[0]
    assert isinstance(chain, ChainStep) and [r.canonical for r in chain.refs] == [
        "[workflow] optimize::dagroup-pku::researchboost::main",
        "[workflow] optimize::nvlabs::nanolize::main",
        "[agent] verify::local::verifier::main",
        "[tool] gate::verify",
    ]
    assert len(doc.hooks) == 1 and doc.hooks[0].on == "before_promote"
    assert doc.hooks[0].when.deterministic_exprs == ["files_changed >= 5"]
    assert [r.canonical for r in doc.hooks[0].run] == [
        "[workflow] verify::local::deep-code-review::main"
    ]
    formatted = format_flow_md(doc, canonical_refs=True)
    assert formatted == raw
    assert parse_flow_md(formatted, recipes_dir=RECIPES_DIR, agpkg_home=agpkg_home) == doc
    assert FlowDocument.from_ir_dict(doc.to_ir_dict()) == doc
    assert detect_flow_cycles(flow_path, base_root=REPO_ROOT) == [flow_path.resolve()]
