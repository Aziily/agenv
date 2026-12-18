"""Unit and CLI tests for WorkflowSpec, Workflow Playbook loading, BOOT context, and CLI."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError
from typer.testing import CliRunner

from agenv.bootloader import init_harness, render_boot_md
from agenv.cli import app
from agenv.errors import RecipeValidationError
from agenv.lineage import derive_recipe, load_workflow_playbook, render_recipe_toml
from agenv.quickstart import build_one_prompt_templates
from agenv.schema import (
    AgentMeta,
    FidelitySpec,
    LineageSpec,
    Recipe,
    RoleSpec,
    RunState,
    WorkflowSpec,
    load_recipe,
)

runner = CliRunner()
SAMPLE_SHA = "1111111111111111111111111111111111111111"


def _write_recipe_dir(
    root: Path, dirname: str, toml_text: str, extra: dict[str, str] | None = None
) -> Path:
    rdir = root / dirname
    rdir.mkdir(parents=True, exist_ok=True)
    p = rdir / "agenv.toml"
    p.write_text(toml_text, encoding="utf-8")
    for rel, content in (extra or {}).items():
        dst = rdir / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(content, encoding="utf-8")
    return p


def test_workflow_spec_toml_roundtrip_and_derive_preservation(tmp_path: Path) -> None:
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        WorkflowSpec.model_validate({"guide": "inline://ok", "unexpected": True})

    plain = Recipe(schema_version="1.0", agent=AgentMeta(name="plain-wf", description="No wf"))
    assert "[workflow]" not in render_recipe_toml(plain)

    rich = Recipe(
        schema_version="1.1",
        agent=AgentMeta(name="rich-wf", description="Has wf"),
        lineage=LineageSpec(kind="audit", source="local", branch="main"),
        workflow=WorkflowSpec(
            guide="local://workflow.md",
            recommended_flow=["triage", "fixer", "verify"],
            notes="Verify.",
        ),
        fidelity=FidelitySpec(hash_protected_globs=["tests/**"], verify_command="pytest -q"),
        roles=[
            RoleSpec(id="triage", phase=1, readonly=True, prompt_source="inline://Triage."),
            RoleSpec(id="fixer", phase=2, readonly=False, prompt_source="inline://Fix."),
        ],
    )
    tp = tmp_path / "rich-wf" / "agenv.toml"
    tp.parent.mkdir(parents=True)
    tp.write_text(render_recipe_toml(rich), encoding="utf-8")
    assert load_recipe(tp)[0] == rich

    # derive_recipe keeps [workflow], copies local workflow.md, and uses derivative <coord>@<role>
    recipes_root = tmp_path / "recipes"
    _write_recipe_dir(
        recipes_root,
        "audit-flow",
        f'schema_version = "1.1"\n[agent]\nname = "audit-flow"\ndescription = "d"\n'
        f'upstream_repo = "https://github.com/example/audit-flow"\nupstream_ref = "{SAMPLE_SHA}"\n'
        '[lineage]\nkind = "audit"\nsource = "example"\nbranch = "main"\ntier = "verified_live"\n'
        '[workflow]\nguide = "local://workflow.md"\n'
        'recommended_flow = ["triage", "fixer", "verify"]\n'
        '[[roles]]\nid = "triage"\nphase = 1\nreadonly = true\nprompt_source = "inline://T."\n'
        '[[roles]]\nid = "fixer"\nphase = 2\nreadonly = false\nprompt_source = "inline://F."\n',
        extra={"workflow.md": "# Original Audit Playbook\n"},
    )
    derive_recipe("audit::example::audit-flow::main", branch="rust-sec", recipes_dir=recipes_root)
    pb = load_workflow_playbook(
        "audit::local::audit-flow::rust-sec", recipes_dir=recipes_root, agenv_home=tmp_path / "h"
    )
    assert pb["is_derivative"] is True and "Original Audit Playbook" in pb["guide_text"]
    assert "`audit::local::audit-flow::rust-sec@triage`" in pb["markdown"]
    assert "`audit-flow::triage`" not in pb["markdown"]


def test_load_playbook_local_inline_upstream_fallback_and_escape_guard(tmp_path: Path) -> None:
    recipes_root = tmp_path / "recipes"
    home = tmp_path / "agenv-home"
    _write_recipe_dir(
        recipes_root,
        "local-wf",
        'schema_version = "1.1"\n[agent]\nname = "local-wf"\ndescription = "d"\n'
        '[lineage]\nkind = "review"\nsource = "local"\nbranch = "main"\n'
        '[workflow]\nguide = "local://workflow.md"\n'
        'recommended_flow = ["reviewer", "fixer", "verify"]\n'
        '[[roles]]\nid = "fixer"\nphase = 2\nprompt_source = "inline://F."\n'
        '[[roles]]\nid = "reviewer"\nphase = 1\nreadonly = true\nprompt_source = "inline://R."\n',
        extra={"workflow.md": "Step 1: Run reviewer.\n"},
    )
    pb1 = load_workflow_playbook("local-wf", recipes_dir=recipes_root, agenv_home=home)
    pb4 = load_workflow_playbook(
        "review::local::local-wf::main@fixer", recipes_dir=recipes_root, agenv_home=home
    )
    assert pb1 == pb4 and [r["id"] for r in pb1["roles"]] == ["reviewer", "fixer"]
    with pytest.raises(RecipeValidationError, match="Unknown role"):
        load_workflow_playbook("local-wf::missing", recipes_dir=recipes_root, agenv_home=home)

    # Upstream guide falls back before install, reads store after install, rejects traversal
    _write_recipe_dir(
        recipes_root,
        "up-wf",
        f'schema_version = "1.1"\n[agent]\nname = "up-wf"\ndescription = "d"\n'
        f'upstream_repo = "https://github.com/example/up"\nupstream_ref = "{SAMPLE_SHA}"\n'
        '[workflow]\nguide = "upstream://README.md"\n',
    )
    pb_miss = load_workflow_playbook("up-wf", recipes_dir=recipes_root, agenv_home=home)
    assert "agenv env create up-wf" in pb_miss["guide_text"]

    store_dir = home / "store" / "up-wf"
    store_dir.mkdir(parents=True)
    (store_dir / "README.md").write_text("# Real Upstream Playbook\n", encoding="utf-8")
    (home / "envs" / "up-wf").mkdir(parents=True)
    (home / "envs" / "up-wf" / "env.json").write_text(
        json.dumps({"name": "up-wf", "store_dir": str(store_dir)}), encoding="utf-8"
    )
    assert (
        "Real Upstream Playbook"
        in load_workflow_playbook("up-wf", recipes_dir=recipes_root, agenv_home=home)["guide_text"]
    )

    _write_recipe_dir(
        recipes_root,
        "evil-wf",
        'schema_version = "1.1"\n[agent]\nname = "evil-wf"\ndescription = "d"\n'
        '[workflow]\nguide = "upstream://../secret.txt"\n',
    )
    (home / "envs" / "evil-wf").mkdir(parents=True)
    (home / "envs" / "evil-wf" / "env.json").write_text(
        json.dumps({"name": "evil-wf", "store_dir": str(store_dir)}), encoding="utf-8"
    )
    with pytest.raises(RecipeValidationError, match="escapes store_dir"):
        load_workflow_playbook("evil-wf", recipes_dir=recipes_root, agenv_home=home)


def test_boot_workflow_context_thin_skill_and_cli_playbook(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "agenv-home"
    monkeypatch.setenv("AGENV_HOME", str(home))
    run_dir = home / "runs" / "run-wf"
    run_dir.mkdir(parents=True)
    ws_dir, rdir = tmp_path / "ws", tmp_path / "recipe"
    ws_dir.mkdir()
    rdir.mkdir()
    state = RunState(
        run_id="run-wf",
        agent_name="flow-demo",
        recipe_path=str(rdir / "agenv.toml"),
        target_repo=str(tmp_path / "repo"),
        workspace_dir=str(ws_dir),
        workspace_mode="git-worktree",
        audit_log_path=str(run_dir / "audit.jsonl"),
    )
    rec = Recipe(
        schema_version="1.1",
        agent=AgentMeta(name="flow-demo", description="d"),
        workflow=WorkflowSpec(
            recommended_flow=["triage", "fixer", "verify"], notes="Minimal patches."
        ),
        roles=[RoleSpec(id="triage", phase=1, readonly=True, prompt_source="inline://T.")],
    )
    boot = render_boot_md(rec, state, recipe_dir=rdir, role_id="triage").read_text(encoding="utf-8")
    assert "## Workflow Context" in boot and "`triage` -> `fixer` -> `verify`" in boot

    proj = tmp_path / "proj"
    proj.mkdir()
    init_harness(proj, ["claude"], bootloader=True)
    skill = (proj / ".claude" / "skills" / "agenv" / "SKILL.md").read_text(encoding="utf-8")
    assert "agenv playbook" in skill and len(skill.split()) < 200
    assert all(
        "agenv playbook" in p
        for p in build_one_prompt_templates(proj, harnesses=["claude"]).values()
    )

    # CLI `agenv playbook` Markdown, JSON, and missing error
    r_md = runner.invoke(app, ["playbook", "deep-code-review"])
    assert r_md.exit_code == 0 and "# Workflow Playbook: `deep-code-review`" in r_md.output
    r_js = runner.invoke(
        app, ["playbook", "verify::local::deep-code-review::main@reviewer", "--json"]
    )
    assert r_js.exit_code == 0 and json.loads(r_js.output)["agent_name"] == "deep-code-review"
    assert runner.invoke(app, ["playbook", "does-not-exist", "--json"]).exit_code != 0
