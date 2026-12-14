"""Unit tests for the 4 zero-dependency atomic agent recipes and showcase .flow.md files."""

from __future__ import annotations

from pathlib import Path

import pytest

from agenv.bootloader import render_boot_md
from agenv.flow import (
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
from agenv.lineage import load_workflow_playbook
from agenv.schema import RunState, load_recipe

REPO_ROOT = Path(__file__).resolve().parents[2]
RECIPES_DIR = REPO_ROOT / "recipes"
FLOWS_DIR = REPO_ROOT / "flows"

ATOMIC_RECIPES: dict[str, dict[str, object]] = {
    "brainstorm": {
        "coord": "plan::local::brainstorm::main",
        "kind": "plan",
        "role": "brainstorm",
        "readonly": True,
        "readonly_paths": [],
        "hash_protected_globs": [],
        "verify_command": "",
    },
    "coder": {
        "coord": "build::local::coder::main",
        "kind": "build",
        "role": "coder",
        "readonly": False,
        "readonly_paths": ["tests"],
        "hash_protected_globs": ["tests/**"],
        "verify_command": "pytest -q",
    },
    "debugger": {
        "coord": "build::local::debugger::main",
        "kind": "build",
        "role": "debugger",
        "readonly": False,
        "readonly_paths": ["tests"],
        "hash_protected_globs": ["tests/**"],
        "verify_command": "pytest -q",
    },
    "verifier": {
        "coord": "verify::local::verifier::main",
        "kind": "verify",
        "role": "verifier",
        "readonly": True,
        "readonly_paths": [],
        "hash_protected_globs": ["tests/**"],
        "verify_command": "pytest -q",
    },
}


@pytest.mark.parametrize("name", sorted(ATOMIC_RECIPES))
def test_atomic_recipe_loads_by_short_name_and_4level_coord(
    name: str,
    tmp_path: Path,
) -> None:
    spec = ATOMIC_RECIPES[name]
    coord = str(spec["coord"])
    agenv_home = tmp_path / "agenv-home"

    recipe_short, path_short = load_recipe(name, recipes_dir=RECIPES_DIR, agenv_home=agenv_home)
    recipe_coord, path_coord = load_recipe(coord, recipes_dir=RECIPES_DIR, agenv_home=agenv_home)

    assert path_short == path_coord
    assert path_short == (RECIPES_DIR / name / "agenv.toml").resolve()
    assert recipe_short == recipe_coord

    assert recipe_short.schema_version == "1.1"
    assert recipe_short.agent.name == name
    assert recipe_short.agent.integration_mode == "native_subagent"
    assert recipe_short.agent.upstream_repo == ""
    assert recipe_short.agent.upstream_ref == ""
    assert recipe_short.lineage.kind == spec["kind"]
    assert recipe_short.lineage.source == "local"
    assert recipe_short.lineage.branch == "main"
    assert recipe_short.lineage.tier == "verified_live"
    assert recipe_short.canonical_coord() == coord

    # Zero-dependency runtime invariants
    assert recipe_short.runtime.install_steps == []
    assert recipe_short.runtime.shims == []
    assert "git" in recipe_short.runtime.system_bins
    assert "bwrap" in recipe_short.runtime.system_bins

    # Fidelity and single-role isolation invariants
    assert recipe_short.fidelity.hash_protected_globs == spec["hash_protected_globs"]
    assert recipe_short.fidelity.verify_command == spec["verify_command"]
    assert len(recipe_short.roles) == 1

    role = recipe_short.get_role(str(spec["role"]))
    assert role.readonly is spec["readonly"]
    assert role.readonly_paths == spec["readonly_paths"]
    assert role.prompt_source == f"local://prompts/{name}.md"
    assert (path_short.parent / "prompts" / f"{name}.md").is_file()
    assert (path_short.parent / "workflow.md").is_file()

    if spec["readonly"]:
        assert "file_write" not in role.allowed_tools
        assert "file_write" not in recipe_short.harness.capabilities
    else:
        assert "file_write" in role.allowed_tools

    # Workflow playbook resolves cleanly by 4-level coord
    playbook = load_workflow_playbook(coord, recipes_dir=RECIPES_DIR, agenv_home=agenv_home)
    assert playbook["coord"] == coord
    assert playbook["guide_source"] == "local://workflow.md"
    assert playbook["guide_text"].strip()
    assert len(playbook["roles"]) == 1

    # Short FlowRef (canonical bracket & legacy colon) resolves to 4-level provenance coordinate
    short_ref = parse_flow_ref(f"[agent] {name}")
    assert short_ref == parse_flow_ref(f"agent:{name}")
    resolved_ref = resolve_flow_ref(
        short_ref,
        recipes_dir=RECIPES_DIR,
        agenv_home=agenv_home,
        strict=True,
    )
    assert resolved_ref.canonical == f"[agent] {coord}"
    assert resolved_ref.compact == f"[agent] {spec['kind']}::{name}"
    assert resolved_ref.provenance_kind == spec["kind"]
    assert resolved_ref.source == "local"
    assert resolved_ref.name == name
    assert resolved_ref.branch == "main"


@pytest.mark.parametrize("name", sorted(ATOMIC_RECIPES))
def test_atomic_recipe_render_boot_md(
    name: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spec = ATOMIC_RECIPES[name]
    agenv_home = tmp_path / "agenv-home"
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))

    recipe, toml_path = load_recipe(
        str(spec["coord"]),
        recipes_dir=RECIPES_DIR,
        agenv_home=agenv_home,
    )
    run_id = f"run-atomic-{name}"
    run_dir = agenv_home / "runs" / run_id
    run_dir.mkdir(parents=True)
    ws_dir = tmp_path / f"ws-{name}"
    ws_dir.mkdir()

    state = RunState(
        run_id=run_id,
        agent_name=name,
        recipe_path=str(toml_path),
        target_repo=str(tmp_path / "repo"),
        workspace_dir=str(ws_dir),
        workspace_mode="git-worktree",
        audit_log_path=str(run_dir / "audit.jsonl"),
    )

    boot_path = render_boot_md(
        recipe,
        state,
        recipe_dir=toml_path.parent,
        role_id=str(spec["role"]),
    )
    assert boot_path.is_file()
    boot_text = boot_path.read_text(encoding="utf-8")
    assert f"`{name}::{spec['role']}`" in boot_text
    assert "## Workflow Context" in boot_text
    if spec["readonly"]:
        assert "READ-ONLY for this role" in boot_text
    else:
        assert "tests" in boot_text


def test_dev_ship_loop_flow_parses_and_roundtrips(tmp_path: Path) -> None:
    flow_path = FLOWS_DIR / "dev-ship-loop.flow.md"
    assert flow_path.is_file()
    raw_text = flow_path.read_text(encoding="utf-8")
    agenv_home = tmp_path / "agenv-home"

    doc = load_flow_md(flow_path, recipes_dir=RECIPES_DIR, agenv_home=agenv_home)
    assert doc.name == "dev-ship-loop"
    assert doc.provenance == "flow::local::dev-ship-loop::main"
    assert len(doc.steps) == 5

    # 1. brainstorm -> 2. [tool] gate::freeze(tests/**) -> 3. loop -> 4. verifier -> 5. verify
    assert doc.steps[0].kind == "agent"
    assert doc.steps[0].ref.canonical == "[agent] plan::local::brainstorm::main"
    assert doc.steps[0].ref.compact == "[agent] plan::brainstorm"

    assert isinstance(doc.steps[1], GateStep)
    assert doc.steps[1].ref.primitive == "tool"
    assert doc.steps[1].ref.tool_kind == "gate"
    assert doc.steps[1].ref.canonical == "[tool] gate::freeze(tests/**)"

    loop = doc.steps[2]
    assert isinstance(loop, LoopStep)
    assert loop.max_iters == 5
    assert loop.until.deterministic_exprs == ["pytest passes"]
    assert len(loop.steps) == 2
    assert loop.steps[0].ref.canonical == "[agent] build::local::coder::main"
    assert loop.steps[1].ref.canonical == "[agent] build::local::debugger::main"
    assert loop.steps[1].when is not None
    assert loop.steps[1].when.deterministic_exprs == ["tests_failed"]

    assert doc.steps[3].kind == "agent"
    assert doc.steps[3].ref.canonical == "[agent] verify::local::verifier::main"
    assert doc.steps[4].kind == "gate"
    assert doc.steps[4].ref.primitive == "tool"
    assert doc.steps[4].ref.tool_kind == "gate"
    assert doc.steps[4].ref.canonical == "[tool] gate::verify"

    # Hybrid deterministic + NL hook running 2nd-level workflows
    assert len(doc.hooks) == 1
    hook = doc.hooks[0]
    assert hook.id == "polish_large_diff"
    assert hook.on == "after_loop_iter"
    assert hook.when.combinator == "or"
    assert hook.when.deterministic_exprs == ["diff_lines >= 120"]
    assert len(hook.when.nl_clauses) == 1
    assert [r.canonical for r in hook.run] == [
        "[workflow] optimize::dagroup-pku::researchboost::main",
        "[workflow] optimize::nvlabs::nanolize::main",
        "[workflow] verify::local::deep-code-review::main",
    ]

    # Strict Markdown + IR round-trip invariance and cycle check
    formatted = format_flow_md(doc, canonical_refs=True)
    assert formatted == raw_text
    assert parse_flow_md(formatted, recipes_dir=RECIPES_DIR, agenv_home=agenv_home) == doc
    assert FlowDocument.from_ir_dict(doc.to_ir_dict()) == doc
    assert detect_flow_cycles(flow_path, base_root=REPO_ROOT) == [flow_path.resolve()]


def test_optimize_and_simplify_flow_parses_and_roundtrips(tmp_path: Path) -> None:
    flow_path = FLOWS_DIR / "optimize-and-simplify.flow.md"
    assert flow_path.is_file()
    raw_text = flow_path.read_text(encoding="utf-8")
    agenv_home = tmp_path / "agenv-home"

    doc = load_flow_md(flow_path, recipes_dir=RECIPES_DIR, agenv_home=agenv_home)
    assert doc.name == "optimize-and-simplify"
    assert doc.provenance == "flow::local::optimize-and-simplify::main"
    assert len(doc.steps) == 2

    assert isinstance(doc.steps[0], GateStep)
    assert doc.steps[0].ref.primitive == "tool"
    assert doc.steps[0].ref.tool_kind == "gate"
    assert doc.steps[0].ref.canonical == "[tool] gate::freeze(tests/**)"

    loop = doc.steps[1]
    assert isinstance(loop, LoopStep)
    assert loop.max_iters == 3
    assert loop.until.combinator == "and"
    assert loop.until.deterministic_exprs == ["pytest passes"]
    assert len(loop.until.nl_clauses) == 1
    assert len(loop.steps) == 1

    chain = loop.steps[0]
    assert isinstance(chain, ChainStep)
    assert [r.canonical for r in chain.refs] == [
        "[workflow] optimize::dagroup-pku::researchboost::main",
        "[workflow] optimize::nvlabs::nanolize::main",
        "[agent] verify::local::verifier::main",
        "[tool] gate::verify",
    ]

    assert len(doc.hooks) == 1
    assert doc.hooks[0].on == "before_promote"
    assert doc.hooks[0].when.deterministic_exprs == ["files_changed >= 5"]
    assert [r.canonical for r in doc.hooks[0].run] == [
        "[workflow] verify::local::deep-code-review::main"
    ]

    # Strict Markdown + IR round-trip invariance and cycle check
    formatted = format_flow_md(doc, canonical_refs=True)
    assert formatted == raw_text
    assert parse_flow_md(formatted, recipes_dir=RECIPES_DIR, agenv_home=agenv_home) == doc
    assert FlowDocument.from_ir_dict(doc.to_ir_dict()) == doc
    assert detect_flow_cycles(flow_path, base_root=REPO_ROOT) == [flow_path.resolve()]
