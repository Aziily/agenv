"""Unit and CLI tests for project manifests, lockfiles, sync, shell hooks, and security guards."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from agenv.cli import app
from agenv.errors import AgenvError, RecipeValidationError
from agenv.project import (
    DEFAULT_LOCK_FILENAME,
    DEFAULT_MANIFEST_FILENAME,
    _fish_quote,
    export_env_manifest,
    init_project_manifest,
    load_project_lockfile,
    load_project_manifest,
    project_status,
    render_env_activate_script,
    render_env_deactivate_script,
    sync_project,
)

runner = CliRunner()


def _create_dummy_env(agenv_home: Path, name: str, recipe_path: Path) -> Path:
    env_dir = agenv_home / "envs" / name
    (env_dir / "shims").mkdir(parents=True, exist_ok=True)
    (env_dir / "venv" / "bin").mkdir(parents=True, exist_ok=True)
    (env_dir / "env.json").write_text(
        json.dumps(
            {
                "name": name,
                "version": "1.0.0",
                "recipe_path": str(recipe_path),
                "env_dir": str(env_dir),
                "venv_dir": str(env_dir / "venv"),
                "store_dir": "",
                "shims_dir": str(env_dir / "shims"),
                "shims": [f"{name}-cli"],
            }
        ),
        encoding="utf-8",
    )
    return env_dir


def test_project_init_sync_frozen_drift_status_and_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "agenv-home"
    proj = tmp_path / "demo-project"
    proj.mkdir()
    monkeypatch.setenv("AGENV_HOME", str(home))
    monkeypatch.setattr("agenv.paths.sys.platform", "darwin")

    assert project_status(proj, agenv_home=home)["manifest"]["lock_state"] == "no_manifest"
    with pytest.raises(RecipeValidationError, match="Refusing to write"):
        init_project_manifest(Path.home(), agenv_home=home)

    init_project_manifest(
        proj,
        name="demo-project",
        harnesses=["claude", "codex"],
        workflows=["verify::local::deep-code-review::main", "nanolize"],
        tools=["tools/serena"],
        agenv_home=home,
    )
    assert project_status(proj, agenv_home=home)["manifest"]["lock_state"] == "missing_lock"
    with pytest.raises(AgenvError, match="lockfile missing"):
        sync_project(proj, frozen=True, agenv_home=home)

    sync_res = sync_project(proj, agenv_home=home)
    assert sync_res["ok"] is True and sync_res["entry_count"] == 3
    assert (
        len(sync_res["platform_warnings"]) == 1
        and sync_res["platform_warnings"][0]["name"] == "nanolize"
    )
    assert len(load_project_lockfile(proj / DEFAULT_LOCK_FILENAME).entries) == 3
    assert project_status(proj, agenv_home=home)["manifest"]["lock_state"] == "in_sync"
    assert sync_project(proj, frozen=True, agenv_home=home)["frozen"] is True

    # Mutate manifest -> status reports drifted & frozen sync fails closed
    mp = proj / DEFAULT_MANIFEST_FILENAME
    mp.write_text(
        mp.read_text(encoding="utf-8").replace('sandbox = "native"', 'sandbox = "none"'),
        encoding="utf-8",
    )
    assert project_status(proj, agenv_home=home)["manifest"]["lock_state"] == "drifted"
    with pytest.raises(AgenvError, match="drifted from agenv.lock.json"):
        sync_project(proj, frozen=True, agenv_home=home)

    # CLI project init -> sync -> sync --frozen -> status
    cli_proj = tmp_path / "cli-proj"
    cli_proj.mkdir()
    assert (
        runner.invoke(
            app,
            [
                "project",
                "init",
                "--target",
                str(cli_proj),
                "--harness",
                "claude",
                "--workflow",
                "deep-code-review",
                "--json",
            ],
        ).exit_code
        == 0
    )
    assert runner.invoke(app, ["sync", "--target", str(cli_proj), "--json"]).exit_code == 0
    assert (
        runner.invoke(app, ["sync", "--target", str(cli_proj), "--frozen", "--json"]).exit_code == 0
    )
    assert (
        json.loads(runner.invoke(app, ["status", "--target", str(cli_proj), "--json"]).output)[
            "manifest"
        ]["lock_state"]
        == "in_sync"
    )


def test_sync_collisions_duplicates_traversal_symlinks_and_prompt_tamper(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "agenv-home"
    proj = tmp_path / "proj"
    proj.mkdir()
    monkeypatch.setenv("AGENV_HOME", str(home))

    # 1. Duplicate coordinate & shim/MCP collision rejection
    init_project_manifest(
        proj,
        workflows=["deep-code-review", "verify::local::deep-code-review::main"],
        harnesses=["claude"],
        agenv_home=home,
    )
    with pytest.raises(AgenvError, match="Duplicate coordinate"):
        sync_project(proj, dry_run=True, agenv_home=home)

    custom_recipes = tmp_path / "custom-recipes"
    for name in ("alpha", "beta"):
        d = custom_recipes / name
        d.mkdir(parents=True)
        (d / "agenv.toml").write_text(
            f'schema_version = "1.1"\n[agent]\nname = "{name}"\ndescription = "c"\n'
            '[runtime]\nshims = ["shared-cli"]\n'
            '[[mcp]]\nname = "shared-mcp"\ncommand = "python3"\n',
            encoding="utf-8",
        )
    init_project_manifest(
        proj, workflows=["alpha", "beta"], harnesses=["claude"], force=True, agenv_home=home
    )
    with pytest.raises(AgenvError, match="composition conflicts"):
        sync_project(proj, agenv_home=home, recipes_dir=custom_recipes, dry_run=True)

    # 2. Traversal, absolute path, symlink dir/leaf rejection
    outside = tmp_path / "outside-evil"
    outside.mkdir()
    (outside / "agenv.toml").write_text(
        'schema_version = "1.1"\n[agent]\nname = "evil"\ndescription = "x"\n', encoding="utf-8"
    )
    (proj / "linked").symlink_to(outside)
    for bad in ("../outside-evil", str(outside), "~/outside-evil", "./linked"):
        init_project_manifest(
            proj, workflows=[bad], harnesses=["claude"], force=True, agenv_home=home
        )
        with pytest.raises(RecipeValidationError):
            sync_project(proj, dry_run=True, agenv_home=home)

    # 3. Prompt file tampering caught by `sync --frozen` (recipe_tree_sha256 drift)
    local_r = proj / "my-local"
    (local_r / "prompts").mkdir(parents=True)
    pf = local_r / "prompts" / "w.md"
    pf.write_text("# Original\n", encoding="utf-8")
    (local_r / "agenv.toml").write_text(
        'schema_version = "1.1"\n[agent]\nname = "my-local"\ndescription = "d"\n'
        '[[roles]]\nid = "w"\nprompt_source = "local://prompts/w.md"\n',
        encoding="utf-8",
    )
    init_project_manifest(
        proj, workflows=["./my-local"], harnesses=["claude"], force=True, agenv_home=home
    )
    sync_project(proj, agenv_home=home)
    pf.write_text("# TAMPERED\n", encoding="utf-8")
    with pytest.raises(AgenvError, match="recipe_tree_sha256 drift"):
        sync_project(proj, frozen=True, agenv_home=home)


def test_shell_activate_deactivate_fish_quoting_export_and_status_resilience(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Checkout under ancestor `tools/` dir must not misclassify recipe as a tool
    home = tmp_path / "tools" / "agenv-home"
    monkeypatch.setenv("AGENV_HOME", str(home))
    recipe_path = (
        Path(__file__).resolve().parents[2] / "recipes" / "deep-code-review" / "agenv.toml"
    )
    _create_dummy_env(home, "env-one", recipe_path)
    _create_dummy_env(home, "env-two", recipe_path)

    # Double activation + deactivate restores exact PATH without stacking
    act1 = render_env_activate_script("env-one", shell="posix", agenv_home=home)
    act2 = render_env_activate_script("env-two", shell="posix", agenv_home=home)
    deact = render_env_deactivate_script(shell="posix")
    proc = subprocess.run(
        [
            "/bin/sh",
            "-c",
            (
                f'ORIG="$PATH"\n{act1}\n{act2}\nMID="$PATH"\n{deact}\n'
                'printf "%s\\n%s\\n%s\\n%s" "$ORIG" "$MID" "$PATH" "${AGENV_ACTIVE_ENV:-NONE}"'
            ),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    orig, mid, restored, active_after = proc.stdout.split("\n")
    assert restored == orig and active_after == "NONE" and "env-one" not in mid and "env-two" in mid

    fish = render_env_activate_script("env-one", shell="fish", agenv_home=home)
    assert "set -gx -- AGENV_ACTIVE_ENV " in fish
    assert _fish_quote(
        r"""a\'"; touch /tmp/pwn; #"""
    ) == r"""'a\\\'\"; touch /tmp/pwn; #'""".replace(r"\"", '"')

    # Export round-trips to valid agenv.project.toml without misclassifying under tools/
    exported = export_env_manifest(agenv_home=home)
    ef = tmp_path / "exported.project.toml"
    ef.write_text(exported["toml"], encoding="utf-8")
    assert "verify::local::deep-code-review::main" in load_project_manifest(ef).workflows.refs

    # Malformed manifest degrades gracefully & runs sort by recency descending
    st_proj = tmp_path / "st-proj"
    st_proj.mkdir()
    (st_proj / DEFAULT_MANIFEST_FILENAME).write_text("not valid [[[ toml", encoding="utf-8")
    for rid, ts in (("z-1", "2026-01-01T00:00:00+00:00"), ("a-2", "2026-12-12T12:00:00+00:00")):
        rdir = home / "runs" / rid
        rdir.mkdir(parents=True)
        (rdir / "state.json").write_text(
            json.dumps(
                {
                    "run_id": rid,
                    "agent_name": rid,
                    "status": "COMPLETED",
                    "target_repo": str(st_proj),
                    "updated_at": ts,
                }
            ),
            encoding="utf-8",
        )
    st = project_status(st_proj, agenv_home=home)
    assert st["manifest"]["lock_state"] == "invalid_manifest"
    assert [r["run_id"] for r in st["recent_runs"]] == ["a-2", "z-1"]
