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
    root: Path,
    dirname: str,
    toml_text: str,
    extra_files: dict[str, str] | None = None,
) -> Path:
    recipe_dir = root / dirname
    recipe_dir.mkdir(parents=True, exist_ok=True)
    toml_path = recipe_dir / "agenv.toml"
    toml_path.write_text(toml_text, encoding="utf-8")
    for rel, content in (extra_files or {}).items():
        dst = recipe_dir / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(content, encoding="utf-8")
    return toml_path


# ---------------------------------------------------------------------------
# 1. WorkflowSpec & Schema backwards compatibility
# ---------------------------------------------------------------------------


def test_workflow_spec_defaults_validation_and_backwards_compat() -> None:
    default_wf = WorkflowSpec()
    assert default_wf.guide == ""
    assert default_wf.recommended_flow == []
    assert default_wf.notes == ""

    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        WorkflowSpec.model_validate({"guide": "inline://ok", "unexpected": True})

    # Existing v1.0 / v1.1 recipes without [workflow] remain 100% valid
    legacy = Recipe.model_validate(
        {
            "schema_version": "1.0",
            "agent": {"name": "legacy-agent", "description": "No workflow section"},
        }
    )
    assert legacy.workflow == WorkflowSpec()

    modern = Recipe(
        schema_version="1.1",
        agent=AgentMeta(name="wf-agent", description="With workflow"),
        workflow=WorkflowSpec(
            guide="local://workflow.md",
            recommended_flow=["triage", "reviewer", "fixer", "verify"],
            notes="Adapt freely based on repo size.",
        ),
    )
    assert modern.workflow.recommended_flow == ["triage", "reviewer", "fixer", "verify"]
    assert modern.workflow.notes == "Adapt freely based on repo size."


# ---------------------------------------------------------------------------
# 2. render_recipe_toml round-trip & derive_recipe workflow preservation
# ---------------------------------------------------------------------------


def test_render_recipe_toml_roundtrip_with_and_without_workflow(tmp_path: Path) -> None:
    plain = Recipe(
        schema_version="1.0",
        agent=AgentMeta(name="plain-wf", description="No workflow"),
    )
    plain_toml = render_recipe_toml(plain)
    assert "[workflow]" not in plain_toml

    rich = Recipe(
        schema_version="1.1",
        agent=AgentMeta(name="rich-wf", description="Has workflow"),
        lineage=LineageSpec(kind="audit", source="local", branch="main"),
        workflow=WorkflowSpec(
            guide="local://workflow.md",
            recommended_flow=["triage", "reviewer", "fixer", "verify"],
            notes="Run triage before editing; verify after fixes.",
        ),
        fidelity=FidelitySpec(
            hash_protected_globs=["tests/**"],
            verify_command="pytest -q",
        ),
        roles=[
            RoleSpec(id="triage", phase=1, readonly=True, prompt_source="inline://Triage."),
            RoleSpec(id="fixer", phase=2, readonly=False, prompt_source="inline://Fix."),
        ],
    )
    rendered = render_recipe_toml(rich)
    assert "[workflow]" in rendered
    assert 'guide = "local://workflow.md"' in rendered
    assert "recommended_flow" in rendered

    toml_path = tmp_path / "rich-wf" / "agenv.toml"
    toml_path.parent.mkdir(parents=True)
    toml_path.write_text(rendered, encoding="utf-8")

    reloaded, _ = load_recipe(toml_path)
    assert reloaded == rich


def test_derive_recipe_preserves_workflow_and_copies_local_guide(tmp_path: Path) -> None:
    recipes_root = tmp_path / "recipes"
    _write_recipe_dir(
        recipes_root,
        "audit-flow",
        f"""\
schema_version = "1.1"

[agent]
name = "audit-flow"
description = "Multi-role audit workflow"
upstream_repo = "https://github.com/example/audit-flow"
upstream_ref = "{SAMPLE_SHA}"

[lineage]
kind = "audit"
source = "example"
branch = "main"
tier = "verified_live"

[workflow]
guide = "local://workflow.md"
recommended_flow = ["triage", "fixer", "verify"]
notes = "Skip fixer if triage finds zero issues."

[[roles]]
id = "triage"
phase = 1
readonly = true
description = "Identify bugs"
prompt_source = "local://prompts/triage.md"

[[roles]]
id = "fixer"
phase = 2
readonly = false
description = "Patch verified findings"
prompt_source = "local://prompts/fixer.md"
""",
        extra_files={
            "workflow.md": (
                "# Original Audit Playbook\n\n"
                "1. Triage first.\n"
                "2. Patch only confirmed bugs.\n"
            ),
            "prompts/triage.md": "Read-only triage prompt.\n",
            "prompts/fixer.md": "Fixer prompt.\n",
        },
    )

    result = derive_recipe(
        "audit::example::audit-flow::main",
        branch="rust-sec",
        overlay_notes="Focus on unsafe Rust blocks",
        recipes_dir=recipes_root,
    )

    derived_recipe, derived_toml = load_recipe(result.recipe_path)
    assert derived_recipe.workflow.guide == "local://workflow.md"
    assert derived_recipe.workflow.recommended_flow == ["triage", "fixer", "verify"]
    assert derived_recipe.workflow.notes == "Skip fixer if triage finds zero issues."
    assert (derived_toml.parent / "workflow.md").is_file()

    pb = load_workflow_playbook(
        "audit::local::audit-flow::rust-sec",
        recipes_dir=recipes_root,
        agenv_home=tmp_path / "home",
    )
    assert pb["coord"] == "audit::local::audit-flow::rust-sec"
    assert pb["is_derivative"] is True
    assert "Original Audit Playbook" in pb["guide_text"]
    assert pb["recommended_flow"] == ["triage", "fixer", "verify"]

    # Derivative playbook markdown MUST reference the derivative via <coord>@<role>,
    # never the bare parent <agent_name>::<role>.
    md = pb["markdown"]
    assert "`audit::local::audit-flow::rust-sec@triage`" in md
    assert "`audit::local::audit-flow::rust-sec@fixer`" in md
    assert "agenv prepare audit::local::audit-flow::rust-sec@triage --target ." in md
    assert "`audit-flow::triage`" not in md
    assert "`audit-flow::fixer`" not in md
    assert "agenv prepare audit-flow::triage" not in md


# ---------------------------------------------------------------------------
# 3. load_workflow_playbook: local://, inline://, upstream:// (missing & present)
# ---------------------------------------------------------------------------


def test_load_workflow_playbook_local_inline_and_coords(tmp_path: Path) -> None:
    recipes_root = tmp_path / "recipes"
    agenv_home = tmp_path / "agenv-home"

    _write_recipe_dir(
        recipes_root,
        "local-guide-wf",
        """\
schema_version = "1.1"

[agent]
name = "local-guide-wf"
description = "Local guide workflow"
integration_mode = "multi_phase_subagent"

[lineage]
kind = "review"
source = "local"
branch = "main"
tier = "install_tested"

[workflow]
guide = "local://workflow.md"
recommended_flow = ["reviewer", "fixer", "verify"]
notes = "Freeze tests before running fixer."

[fidelity]
hash_protected_globs = ["tests/**"]
verify_command = "pytest -q"

[[roles]]
id = "fixer"
phase = 2
readonly = false
description = "Implement minimal fixes"
prompt_source = "inline://Fix issues."
readonly_paths = ["tests"]

[[roles]]
id = "reviewer"
phase = 1
readonly = true
description = "Audit pull request diff"
prompt_source = "inline://Review diff."
hidden_paths = [".secrets"]
skill_sources = ["inline://Check edge cases."]
""",
        extra_files={
            "workflow.md": "Step 1: Run reviewer.\nStep 2: Only run fixer if needed.\n",
        },
    )

    # 1-part, 2-part, and 4-part coordinates all resolve cleanly
    pb_1 = load_workflow_playbook(
        "local-guide-wf", recipes_dir=recipes_root, agenv_home=agenv_home
    )
    pb_2 = load_workflow_playbook(
        "local-guide-wf::reviewer", recipes_dir=recipes_root, agenv_home=agenv_home
    )
    pb_4 = load_workflow_playbook(
        "review::local::local-guide-wf::main@fixer",
        recipes_dir=recipes_root,
        agenv_home=agenv_home,
    )
    assert pb_1 == pb_2 == pb_4

    assert pb_1["coord"] == "review::local::local-guide-wf::main"
    assert pb_1["agent_name"] == "local-guide-wf"
    assert pb_1["tier"] == "install_tested"
    assert pb_1["integration_mode"] == "multi_phase_subagent"
    assert pb_1["description"] == "Local guide workflow"
    assert pb_1["recommended_flow"] == ["reviewer", "fixer", "verify"]
    assert pb_1["notes"] == "Freeze tests before running fixer."
    assert pb_1["guide_source"] == "local://workflow.md"
    assert "Step 1: Run reviewer." in pb_1["guide_text"]
    assert pb_1["verify_command"] == "pytest -q"
    assert pb_1["hash_protected_globs"] == ["tests/**"]

    # Roles sorted by (phase, id) with full schema fields
    assert [r["id"] for r in pb_1["roles"]] == ["reviewer", "fixer"]
    reviewer_role, fixer_role = pb_1["roles"]
    assert reviewer_role == {
        "id": "reviewer",
        "phase": 1,
        "readonly": True,
        "description": "Audit pull request diff",
        "skill_sources": ["inline://Check edge cases."],
        "readonly_paths": [],
        "hidden_paths": [".secrets"],
    }
    assert fixer_role["readonly_paths"] == ["tests"]

    # Pre-formatted Markdown contains key orchestration guidance
    md = pb_1["markdown"]
    assert "# Workflow Playbook: `local-guide-wf`" in md
    assert "`reviewer` -> `fixer` -> `verify`" in md
    assert "Step 1: Run reviewer." in md
    assert "agenv freeze <run_id> --json" in md
    assert "agenv verify <run_id> --json" in md

    # Invalid role suffix raises RecipeValidationError
    with pytest.raises(RecipeValidationError, match="Unknown role"):
        load_workflow_playbook(
            "local-guide-wf::nonexistent", recipes_dir=recipes_root, agenv_home=agenv_home
        )

    # inline:// guide works directly
    _write_recipe_dir(
        recipes_root,
        "inline-wf",
        """\
schema_version = "1.1"

[agent]
name = "inline-wf"
description = "Inline workflow guide"

[workflow]
guide = "inline://Run worker, inspect diff, then verify."
recommended_flow = ["worker", "verify"]

[[roles]]
id = "worker"
prompt_source = "inline://Do work."
""",
    )
    pb_inline = load_workflow_playbook(
        "inline-wf", recipes_dir=recipes_root, agenv_home=agenv_home
    )
    assert pb_inline["guide_source"] == "inline://Run worker, inspect diff, then verify."
    assert pb_inline["guide_text"] == "Run worker, inspect diff, then verify."
    assert "Run worker, inspect diff, then verify." in pb_inline["markdown"]


def test_load_workflow_playbook_upstream_graceful_fallback_and_installed_store(
    tmp_path: Path,
) -> None:
    recipes_root = tmp_path / "recipes"
    agenv_home = tmp_path / "agenv-home"

    _write_recipe_dir(
        recipes_root,
        "upstream-wf",
        f"""\
schema_version = "1.1"

[agent]
name = "upstream-wf"
description = "Upstream guide workflow"
upstream_repo = "https://github.com/example/upstream-wf"
upstream_ref = "{SAMPLE_SHA}"

[lineage]
kind = "optimize"
source = "example"
branch = "main"

[workflow]
guide = "upstream://README.md"
recommended_flow = ["analyze", "optimize", "verify"]

[[roles]]
id = "analyze"
phase = 1
readonly = true
prompt_source = "inline://Analyze."
""",
    )

    # Before env create: must NOT crash; gracefully notes upstream path & install hint
    pb_missing = load_workflow_playbook(
        "upstream-wf", recipes_dir=recipes_root, agenv_home=agenv_home
    )
    assert pb_missing["guide_source"] == "upstream://README.md"
    assert "upstream://README.md" in pb_missing["guide_text"]
    assert "agenv env create upstream-wf" in pb_missing["guide_text"]
    assert "upstream://README.md" in pb_missing["markdown"]

    # After env store is installed: reads the real upstream README.md
    store_dir = agenv_home / "store" / "upstream-wf"
    store_dir.mkdir(parents=True)
    (store_dir / "README.md").write_text("# Real Upstream Playbook\nRun analyze then optimize.\n")

    env_dir = agenv_home / "envs" / "upstream-wf"
    env_dir.mkdir(parents=True)
    (env_dir / "env.json").write_text(
        json.dumps({"name": "upstream-wf", "store_dir": str(store_dir)}),
        encoding="utf-8",
    )

    pb_installed = load_workflow_playbook(
        "upstream-wf", recipes_dir=recipes_root, agenv_home=agenv_home
    )
    assert "Real Upstream Playbook" in pb_installed["guide_text"]
    assert "Real Upstream Playbook" in pb_installed["markdown"]

    # Path traversal in upstream:// must still be rejected
    _write_recipe_dir(
        recipes_root,
        "evil-wf",
        """\
schema_version = "1.1"

[agent]
name = "evil-wf"
description = "Path traversal test"

[workflow]
guide = "upstream://../secret.txt"
""",
    )
    evil_env_dir = agenv_home / "envs" / "evil-wf"
    evil_env_dir.mkdir(parents=True)
    (evil_env_dir / "env.json").write_text(
        json.dumps({"name": "evil-wf", "store_dir": str(store_dir)}),
        encoding="utf-8",
    )
    with pytest.raises(RecipeValidationError, match="escapes store_dir"):
        load_workflow_playbook("evil-wf", recipes_dir=recipes_root, agenv_home=agenv_home)


# ---------------------------------------------------------------------------
# 4. BOOT.md Workflow Context, thin SKILL.md, and quickstart templates
# ---------------------------------------------------------------------------


def test_render_boot_md_workflow_context_and_thin_skill(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agenv_home = tmp_path / "agenv-home"
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))

    run_dir = agenv_home / "runs" / "run-wf-ctx"
    run_dir.mkdir(parents=True)
    ws_dir = tmp_path / "ws"
    ws_dir.mkdir()
    recipe_dir = tmp_path / "recipe"
    recipe_dir.mkdir()

    state = RunState(
        run_id="run-wf-ctx",
        agent_name="flow-demo",
        recipe_path=str(recipe_dir / "agenv.toml"),
        target_repo=str(tmp_path / "repo"),
        workspace_dir=str(ws_dir),
        workspace_mode="git-worktree",
        audit_log_path=str(run_dir / "audit.jsonl"),
    )

    recipe_with_wf = Recipe(
        schema_version="1.1",
        agent=AgentMeta(name="flow-demo", description="Flow demo"),
        workflow=WorkflowSpec(
            recommended_flow=["triage", "fixer", "verify"],
            notes="Keep patches minimal and re-run verify.",
        ),
        roles=[
            RoleSpec(id="triage", phase=1, readonly=True, prompt_source="inline://Triage."),
            RoleSpec(id="fixer", phase=2, readonly=False, prompt_source="inline://Fix."),
        ],
    )

    boot_path = render_boot_md(
        recipe_with_wf,
        state,
        recipe_dir=recipe_dir,
        role_id="triage",
    )
    boot_text = boot_path.read_text(encoding="utf-8")
    assert "## Workflow Context" in boot_text
    assert "`triage` -> `fixer` -> `verify`" in boot_text
    assert "`triage` (phase 1)" in boot_text
    assert "Keep patches minimal and re-run verify." in boot_text

    # Without workflow metadata, ## Workflow Context is omitted
    recipe_no_wf = Recipe(
        schema_version="1.0",
        agent=AgentMeta(name="flow-demo", description="No workflow"),
        roles=[RoleSpec(id="worker", phase=1, prompt_source="inline://Work.")],
    )
    boot_plain = render_boot_md(recipe_no_wf, state, recipe_dir=recipe_dir, role_id="worker")
    assert "## Workflow Context" not in boot_plain.read_text(encoding="utf-8")

    # Thin skill emphasizes registry -> playbook -> flexible orchestration
    proj = tmp_path / "proj"
    proj.mkdir()
    init_harness(proj, ["claude", "agy"], bootloader=True)
    skill_text = (proj / ".claude" / "skills" / "agenv" / "SKILL.md").read_text(encoding="utf-8")
    assert "agenv registry --json" in skill_text
    assert "agenv playbook" in skill_text
    assert "agenv prepare" in skill_text
    assert "agenv freeze" in skill_text
    assert "agenv verify" in skill_text
    assert "agenv finish" in skill_text
    assert len(skill_text.split()) < 200

    # Quickstart one-prompt templates all guide agents through playbook-driven orchestration
    templates = build_one_prompt_templates(proj, harnesses=["claude", "agy", "codex", "dsh"])
    for name, prompt in templates.items():
        assert "agenv registry --json" in prompt, f"missing registry in {name}"
        assert "agenv playbook" in prompt, f"missing playbook in {name}"


# ---------------------------------------------------------------------------
# 5. CLI: agenv playbook <ref> [--json]
# ---------------------------------------------------------------------------


def test_cli_playbook_markdown_and_json(tmp_path: Path) -> None:
    recipes_root = tmp_path / "recipes"
    _write_recipe_dir(
        recipes_root,
        "cli-wf",
        """\
schema_version = "1.1"

[agent]
name = "cli-wf"
description = "CLI playbook test workflow"

[lineage]
kind = "audit"
source = "local"
branch = "main"
tier = "verified_live"

[workflow]
guide = "local://workflow.md"
recommended_flow = ["inspect", "patch", "verify"]
notes = "Verify after patching."

[fidelity]
hash_protected_globs = ["tests/*.py"]
verify_command = "pytest -q"

[[roles]]
id = "inspect"
phase = 1
readonly = true
description = "Inspect target"
prompt_source = "inline://Inspect."

[[roles]]
id = "patch"
phase = 2
readonly = false
description = "Apply patch"
prompt_source = "inline://Patch."
""",
        extra_files={"workflow.md": "# CLI Playbook Guide\nInspect first, then patch.\n"},
    )

    # Default Markdown output
    res_md = runner.invoke(app, ["playbook", "cli-wf", "--recipes-dir", str(recipes_root)])
    assert res_md.exit_code == 0, res_md.output
    assert "# Workflow Playbook: `cli-wf`" in res_md.output
    assert "`inspect` -> `patch` -> `verify`" in res_md.output
    assert "CLI Playbook Guide" in res_md.output

    # JSON output via 4-level coord
    res_json = runner.invoke(
        app,
        [
            "playbook",
            "audit::local::cli-wf::main@inspect",
            "--recipes-dir",
            str(recipes_root),
            "--json",
        ],
    )
    assert res_json.exit_code == 0, res_json.output
    payload = json.loads(res_json.output)
    assert payload["ok"] is True
    assert payload["coord"] == "audit::local::cli-wf::main"
    assert payload["agent_name"] == "cli-wf"
    assert payload["tier"] == "verified_live"
    assert payload["recommended_flow"] == ["inspect", "patch", "verify"]
    assert payload["notes"] == "Verify after patching."
    assert payload["guide_source"] == "local://workflow.md"
    assert "CLI Playbook Guide" in payload["guide_text"]
    assert len(payload["roles"]) == 2
    assert payload["verify_command"] == "pytest -q"
    assert payload["hash_protected_globs"] == ["tests/*.py"]
    assert "CLI Playbook Guide" in payload["markdown"]

    # Missing recipe returns clean error JSON
    res_err = runner.invoke(
        app, ["playbook", "does-not-exist", "--recipes-dir", str(recipes_root), "--json"]
    )
    assert res_err.exit_code != 0
    err_doc = json.loads(res_err.output)
    assert err_doc["ok"] is False
