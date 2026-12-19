"""Validation, 4-harness dry-render, playbook, and registry tests for the curated catalog."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

from agpkg.adapters import (
    LEGAL_AGY_MODELS,
    LEGAL_AGY_TOOLS,
    AntigravityAdapter,
    ClaudeCodeAdapter,
    resolve_prompt_source,
)
from agpkg.adapters.codex import CodexAdapter
from agpkg.adapters.dsh import DSH_SKILL_NAME_RE, DshAdapter
from agpkg.lineage import get_lineage_tree, list_registry, load_workflow_playbook
from agpkg.schema import SHA40_RE, Recipe, RunState, load_recipe
from tests.helpers.env import REPO_ROOT

RECIPES_DIR = REPO_ROOT / "recipes"
TOOLS_DIR = REPO_ROOT / "tools"
CODEX_STRIPPED_KEYS = frozenset(
    {"sandbox_mode", "approval_policy", "mcp_servers", "model_provider"}
)

EXPECTED_11_COORDS = {
    "optimize::nvlabs::nanolize::main",
    "optimize::dagroup-pku::researchboost::main",
    "optimize::local::researchboost::asm-opt",
    "optimize::codelion::openevolve::main",
    "build::openautocoder::agentless::main",
    "verify::local::deep-code-review::main",
    "verify::trailofbits::trailofbits-skills::main",
    "plan::local::brainstorm::main",
    "build::local::coder::main",
    "build::local::debugger::main",
    "verify::local::verifier::main",
}


def _stub_store(slug: str, recipe: Recipe, tmp_path: Path) -> Path:
    stub = tmp_path / "stub-stores" / slug
    for role in recipe.roles:
        for src in [role.prompt_source, *role.skill_sources]:
            if src.startswith("upstream://"):
                t = stub / src[len("upstream://") :]
                t.parent.mkdir(parents=True, exist_ok=True)
                t.write_text(f"# Stub {slug}\n", encoding="utf-8")
    return stub


def test_full_curated_registry_lineage_playbooks_and_tool_separation() -> None:
    entries = list_registry(recipes_dir=RECIPES_DIR)
    coords = [e.coord for e in entries]
    assert len(entries) == len(set(coords)) == 11
    assert set(coords) == EXPECTED_11_COORDS
    assert all(e.tier == "verified_live" for e in entries)
    assert [e.coord for e in entries if e.is_derivative] == [
        "optimize::local::researchboost::asm-opt"
    ]

    for removed in ("serena", "browser-use", "aider", "mini-swe-agent", "pr-agent", "storm"):
        assert not (RECIPES_DIR / removed).exists()
    assert (TOOLS_DIR / "README.md").is_file()

    tree = get_lineage_tree(recipes_dir=RECIPES_DIR)
    assert tree.drifted_coords == [] and tree.orphaned_coords == []
    assert (
        "optimize::dagroup-pku::researchboost::main",
        "optimize::local::researchboost::asm-opt",
    ) in tree.edges

    # Every built-in recipe loads cleanly, resolves local prompts/guides, and uses native sandbox
    for entry in entries:
        recipe, toml_path = load_recipe(entry.coord, recipes_dir=RECIPES_DIR)
        assert recipe.isolation.sandbox == "native"
        if recipe.agent.upstream_repo:
            assert SHA40_RE.match(recipe.agent.upstream_ref)
        if recipe.workflow.guide:
            assert resolve_prompt_source(
                recipe.workflow.guide, recipe_dir=toml_path.parent, store_dir=None
            ).strip()
        pb = load_workflow_playbook(entry.coord, recipes_dir=RECIPES_DIR)
        assert pb["coord"] == entry.coord and pb["markdown"].strip()
        for role in recipe.roles:
            for src in [role.prompt_source, *role.skill_sources]:
                if src.startswith("local://"):
                    assert resolve_prompt_source(
                        src, recipe_dir=toml_path.parent, store_dir=None
                    ).strip()


def test_workflow_and_mcp_tool_isolation_and_fidelity_contracts() -> None:
    r_dcr, _ = load_recipe("verify::local::deep-code-review::main", recipes_dir=RECIPES_DIR)
    assert r_dcr.get_role("triage").readonly is True and r_dcr.get_role("reviewer").readonly is True
    assert "tests" in r_dcr.get_role("fixer").readonly_paths

    r_oe, _ = load_recipe("openevolve", recipes_dir=RECIPES_DIR)
    assert (
        "evaluator.py" in r_oe.fidelity.hash_protected_globs
        and r_oe.get_role("evaluator_auditor").readonly
    )

    r_tob, _ = load_recipe("trailofbits-skills", recipes_dir=RECIPES_DIR)
    assert r_tob.isolation.workspace_mode == "ro-snapshot" and all(r.readonly for r in r_tob.roles)

    r_al, _ = load_recipe("agentless", recipes_dir=RECIPES_DIR)
    assert [
        r.readonly
        for r in (r_al.get_role("localizer"), r_al.get_role("repairer"), r_al.get_role("validator"))
    ] == [True, False, True]

    r_serena, _ = load_recipe(TOOLS_DIR / "serena" / "agpkg.toml")
    assert r_serena.canonical_coord() == "code-nav::oraios::serena::main"
    assert r_serena.mcp[0].env.get("SERENA_HOME") == "{run_dir}/serena-home"
    assert r_serena.get_role("navigator").readonly is True


def test_all_4_adapters_dry_render_all_workflows_and_serena(tmp_path: Path) -> None:
    targets: list[tuple[str, Recipe, Path]] = []
    for entry in list_registry(recipes_dir=RECIPES_DIR):
        rec, path = load_recipe(entry.coord, recipes_dir=RECIPES_DIR)
        targets.append((entry.coord.split("::")[2] + "-" + entry.branch, rec, path))
    serena_rec, serena_path = load_recipe(TOOLS_DIR / "serena" / "agpkg.toml")
    targets.append(("serena", serena_rec, serena_path))

    for slug, recipe, toml_path in targets:
        base = tmp_path / slug
        run_dir, ws_dir, target_repo, shims_dir = (
            base / "run",
            base / "ws",
            base / "repo",
            base / "shims",
        )
        for d in (run_dir, ws_dir, target_repo, shims_dir):
            d.mkdir(parents=True, exist_ok=True)
        for shim in recipe.runtime.shims:
            (shims_dir / shim).write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
        store_dir = _stub_store(slug, recipe, base)
        state = RunState(
            run_id=f"run-{slug}",
            agent_name=recipe.agent.name,
            recipe_path=str(toml_path),
            harness=["claude", "agy", "codex", "dsh"],
            model_profile="deepseek-test",
            target_repo=str(target_repo),
            workspace_dir=str(ws_dir),
            workspace_mode=recipe.isolation.workspace_mode,
            sandbox=recipe.isolation.sandbox,
            audit_log_path=str(run_dir / "audit.jsonl"),
        )
        kw = {
            "target_root": target_repo,
            "recipe_dir": toml_path.parent,
            "store_dir": store_dir,
            "shims_dir": shims_dir,
        }

        cl = ClaudeCodeAdapter().mount(recipe, state, **kw)
        assert len(cl.generated_files) == len(recipe.roles)

        agy = AntigravityAdapter().mount(recipe, state, **kw)
        for gen in agy.generated_files:
            txt = gen.read_text(encoding="utf-8")
            assert "view_file" not in txt and "subagent: true" in txt
            fm = txt[4 : txt.index("\n---\n", 4)]
            m = re.search(r"^model:\s*(\S+)$", fm, flags=re.MULTILINE)
            assert m and m.group(1) in LEGAL_AGY_MODELS
            tools_block = re.search(r"^tools:\n((?:[ \t]+-[ \t]+\S+\n?)+)", fm, flags=re.MULTILINE)
            if tools_block:
                for tool in re.findall(r"^[ \t]+-[ \t]+(\S+)$", tools_block.group(1), re.MULTILINE):
                    assert tool in LEGAL_AGY_TOOLS

        cdx = CodexAdapter().mount(recipe, state, **kw)
        for p in [f for f in cdx.generated_files if f.suffix == ".toml"]:
            parsed = tomllib.loads(p.read_text(encoding="utf-8"))
            assert CODEX_STRIPPED_KEYS.isdisjoint(parsed.keys())

        dsh = DshAdapter().mount(recipe, state, **kw)
        assert all(DSH_SKILL_NAME_RE.match(n) for n in dsh.agent_names)
        assert (run_dir / "dsh-overlay.yml").is_file()
