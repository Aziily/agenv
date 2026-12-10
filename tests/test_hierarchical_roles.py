"""Offline tests for hierarchical <pkg>::<role> addressing, multi-phase prepare, and CLI hooks."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from agenv.cli import app
from agenv.errors import RecipeValidationError
from agenv.schema import parse_agent_ref

runner = CliRunner()


def _init_git_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=repo, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "t@t"], cwd=repo, check=True, capture_output=True
    )
    (repo / "README.md").write_text("demo\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)


def test_parse_agent_ref_valid_and_invalid() -> None:
    assert parse_agent_ref("nanolize") == ("nanolize", None)
    assert parse_agent_ref("nanolize::discover") == ("nanolize", "discover")
    assert parse_agent_ref("researchboost::optimizer") == ("researchboost", "optimizer")
    assert parse_agent_ref("/tmp/foo/agenv.toml::worker") == ("/tmp/foo/agenv.toml", "worker")

    for bad in ("nanolize::", "::discover", "nanolize::BadRole", "nanolize::has space"):
        with pytest.raises(RecipeValidationError):
            parse_agent_ref(bad)


def test_roles_cli_lists_nanolize_and_researchboost_hierarchy() -> None:
    r_rba = runner.invoke(app, ["roles", "researchboost", "--json"])
    assert r_rba.exit_code == 0, r_rba.output
    rba_data = json.loads(r_rba.output)
    assert rba_data["ok"] is True
    assert [r["ref"] for r in rba_data["roles"]] == [
        "researchboost::formulator",
        "researchboost::optimizer",
    ]
    assert len(rba_data["roles"][1]["skill_sources"]) == 6

    r_nano = runner.invoke(app, ["roles", "nanolize", "--json"])
    assert r_nano.exit_code == 0, r_nano.output
    nano_data = json.loads(r_nano.output)
    refs = [r["ref"] for r in nano_data["roles"]]
    assert "nanolize::discover" in refs
    assert "nanolize::run" in refs
    assert "nanolize::verify" in refs


def test_prepare_hierarchical_role_reattach_and_skill_materialization(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    agenv_home = tmp_path / "agenv-home"

    recipe_dir = tmp_path / "multi-recipe"
    (recipe_dir / "prompts").mkdir(parents=True)
    (recipe_dir / "skills" / "perf-card").mkdir(parents=True)
    (recipe_dir / "prompts" / "design.md").write_text("Design frozen checks.", encoding="utf-8")
    (recipe_dir / "prompts" / "impl.md").write_text("Implement fast code.", encoding="utf-8")
    (recipe_dir / "skills" / "perf-card" / "SKILL.md").write_text(
        "---\nname: perf-card\ndescription: perf skill\n---\nVectorize loops.\n",
        encoding="utf-8",
    )
    (recipe_dir / "agenv.toml").write_text(
        """\
schema_version = "1.0"

[agent]
name = "multi-demo"
description = "Two-role hierarchical demo"
integration_mode = "multi_phase_subagent"

[isolation]
workspace_mode = "git-worktree"
sandbox = "bwrap"

[[roles]]
id = "design"
phase = 1
description = "Design phase"
prompt_source = "local://prompts/design.md"
allowed_tools = ["file_read", "file_write", "shell_exec"]

[[roles]]
id = "impl"
phase = 2
description = "Implement phase"
prompt_source = "local://prompts/impl.md"
readonly_paths = ["tests"]
hidden_paths = ["notes"]
allowed_tools = ["file_read", "file_write", "shell_exec"]
skill_sources = ["local://skills/perf-card/SKILL.md"]
""",
        encoding="utf-8",
    )

    env = {"AGENV_HOME": str(agenv_home)}

    # Phase 1: prepare multi-demo::design
    p1 = runner.invoke(
        app,
        [
            "prepare",
            f"{recipe_dir / 'agenv.toml'}::design",
            "--target",
            str(repo),
            "--model-profile",
            "deepseek-test",
            "--json",
        ],
        env=env,
    )
    assert p1.exit_code == 0, p1.output
    d1 = json.loads(p1.output)
    run_id = d1["run_id"]
    ws1 = Path(d1["workspace_dir"])
    boot1 = Path(d1["boot_doc_path"])
    assert d1["role"] == "design"
    assert d1["active_phase"] == 1
    assert boot1.name == "BOOT-design.md"
    assert "multi-demo::design" in boot1.read_text(encoding="utf-8")
    assert "Implement fast code." not in boot1.read_text(encoding="utf-8")

    # Simulate Phase 1 creating tests/ and notes/, then freeze
    (ws1 / "tests").mkdir()
    (ws1 / "tests" / "check.py").write_text("assert True\n", encoding="utf-8")
    (ws1 / "notes").mkdir()
    (ws1 / "notes" / "secret.txt").write_text("hidden\n", encoding="utf-8")
    fr = runner.invoke(
        app,
        ["freeze", run_id, "--protect", "tests", "--hide", "notes", "--json"],
        env=env,
    )
    assert fr.exit_code == 0, fr.output

    # Phase 2: reattach SAME run_id with multi-demo::impl
    p2 = runner.invoke(
        app,
        [
            "prepare",
            f"{recipe_dir / 'agenv.toml'}::impl",
            "--target",
            str(repo),
            "--run-id",
            run_id,
            "--json",
        ],
        env=env,
    )
    assert p2.exit_code == 0, p2.output
    d2 = json.loads(p2.output)
    assert d2["run_id"] == run_id
    assert Path(d2["workspace_dir"]) == ws1
    assert d2["role"] == "impl"
    assert d2["active_phase"] == 2
    boot2 = Path(d2["boot_doc_path"])
    assert boot2.name == "BOOT-impl.md"
    boot2_text = boot2.read_text(encoding="utf-8")
    assert "multi-demo::impl" in boot2_text
    assert "Vectorize loops." in boot2_text
    assert "Design frozen checks." not in boot2_text

    # Skill card was materialized into run-scoped skills/ directory
    materialized = agenv_home / "runs" / run_id / "skills" / "impl" / "perf-card" / "SKILL.md"
    assert materialized.is_file()
    assert "Vectorize loops." in materialized.read_text(encoding="utf-8")

    # Clean up
    fin = runner.invoke(app, ["finish", run_id, "--cleanup", "--json"], env=env)
    assert fin.exit_code == 0, fin.output
    assert not ws1.exists()
