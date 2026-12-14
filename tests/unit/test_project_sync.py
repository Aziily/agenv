"""Unit and integration tests for conda-style project manifests, lockfiles, sync & shell hooks."""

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


def _create_dummy_installed_env(agenv_home: Path, name: str, recipe_path: Path) -> Path:
    env_dir = agenv_home / "envs" / name
    shims_dir = env_dir / "shims"
    venv_bin = env_dir / "venv" / "bin"
    shims_dir.mkdir(parents=True, exist_ok=True)
    venv_bin.mkdir(parents=True, exist_ok=True)
    meta = {
        "name": name,
        "version": "1.0.0",
        "recipe_path": str(recipe_path),
        "env_dir": str(env_dir),
        "venv_dir": str(env_dir / "venv"),
        "store_dir": "",
        "shims_dir": str(shims_dir),
        "upstream_repo": "",
        "upstream_ref": "",
        "shims": [f"{name}-cli"],
    }
    (env_dir / "env.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    return env_dir


def test_project_init_sync_frozen_drift_and_status(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agenv_home = tmp_path / "agenv-home"
    proj_dir = tmp_path / "demo-project"
    proj_dir.mkdir()
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))

    # Status before manifest
    st0 = project_status(proj_dir, agenv_home=agenv_home)
    assert st0["manifest"]["lock_state"] == "no_manifest"

    # Initialize manifest composing workflows + reusable MCP tool
    init_res = init_project_manifest(
        proj_dir,
        name="demo-project",
        harnesses=["claude", "codex"],
        workflows=["verify::local::deep-code-review::main", "trailofbits-skills"],
        tools=["tools/serena"],
        agenv_home=agenv_home,
    )
    assert init_res["ok"] is True
    manifest_path = proj_dir / DEFAULT_MANIFEST_FILENAME
    assert manifest_path.is_file()

    # Status before lock
    st1 = project_status(proj_dir, agenv_home=agenv_home)
    assert st1["manifest"]["lock_state"] == "missing_lock"

    # Frozen sync without lockfile fails closed
    with pytest.raises(AgenvError, match="lockfile missing"):
        sync_project(proj_dir, frozen=True, agenv_home=agenv_home)

    # Normal sync writes lockfile & bootloaders
    sync_res = sync_project(proj_dir, agenv_home=agenv_home)
    assert sync_res["ok"] is True
    assert sync_res["entry_count"] == 3
    lock_path = proj_dir / DEFAULT_LOCK_FILENAME
    assert lock_path.is_file()
    assert (proj_dir / ".claude" / "skills" / "agenv" / "SKILL.md").is_file()
    assert (proj_dir / ".codex" / "skills" / "agenv" / "SKILL.md").is_file()

    lock = load_project_lockfile(lock_path)
    assert lock.project_name == "demo-project"
    assert len(lock.entries) == 3

    # Status is now in_sync, and frozen sync passes
    st2 = project_status(proj_dir, agenv_home=agenv_home)
    assert st2["manifest"]["lock_state"] == "in_sync"
    frozen_ok = sync_project(proj_dir, frozen=True, agenv_home=agenv_home)
    assert frozen_ok["ok"] is True
    assert frozen_ok["frozen"] is True

    # Mutate manifest -> status reports drifted & frozen sync fails closed
    manifest_text = manifest_path.read_text(encoding="utf-8")
    manifest_path.write_text(
        manifest_text.replace('sandbox = "auto"', 'sandbox = "seatbelt"'),
        encoding="utf-8",
    )
    st3 = project_status(proj_dir, agenv_home=agenv_home)
    assert st3["manifest"]["lock_state"] == "drifted"
    assert st3["manifest"]["drifts"]

    with pytest.raises(AgenvError, match="drifted from agenv.lock.json"):
        sync_project(proj_dir, frozen=True, agenv_home=agenv_home)


def test_project_init_refuses_home_directory(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agenv_home = tmp_path / "agenv-home"
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))
    with pytest.raises(RecipeValidationError, match="Refusing to write"):
        init_project_manifest(Path.home(), agenv_home=agenv_home)


def test_sync_detects_shim_and_mcp_collisions(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agenv_home = tmp_path / "agenv-home"
    proj_dir = tmp_path / "collision-proj"
    recipes_root = tmp_path / "custom-recipes"
    proj_dir.mkdir()
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))

    for idx, agent_name in enumerate(("alpha-agent", "beta-agent"), start=1):
        rdir = recipes_root / agent_name
        rdir.mkdir(parents=True)
        (rdir / "agenv.toml").write_text(
            f"""schema_version = "1.1"
[agent]
name = "{agent_name}"
version = "0.1.0"
description = "Collision test {idx}"
integration_mode = "native_subagent"

[runtime]
shims = ["shared-cli"]

[[mcp]]
name = "shared-mcp"
command = "python3"
args = ["-c", "print(1)"]
""",
            encoding="utf-8",
        )

    init_project_manifest(
        proj_dir,
        workflows=["alpha-agent", "beta-agent"],
        harnesses=["claude"],
        agenv_home=agenv_home,
    )
    with pytest.raises(AgenvError, match="composition conflicts") as exc_info:
        sync_project(proj_dir, agenv_home=agenv_home, recipes_dir=recipes_root, dry_run=True)
    msg = str(exc_info.value)
    assert "shared-cli" in msg
    assert "shared-mcp" in msg


def test_sync_emits_platform_warning_for_nanolize_on_darwin(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agenv_home = tmp_path / "agenv-home"
    proj_dir = tmp_path / "mac-proj"
    proj_dir.mkdir()
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))
    monkeypatch.setattr("agenv.paths.sys.platform", "darwin")

    init_project_manifest(
        proj_dir,
        workflows=["nanolize"],
        harnesses=["claude"],
        agenv_home=agenv_home,
    )
    res = sync_project(proj_dir, dry_run=True, agenv_home=agenv_home)
    assert res["ok"] is True
    assert len(res["platform_warnings"]) == 1
    assert res["platform_warnings"][0]["name"] == "nanolize"
    assert res["platform_warnings"][0]["supported_platforms"] == "linux"


def test_env_activate_posix_eval_and_fish_and_export(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agenv_home = tmp_path / "agenv-home"
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))
    repo_root = Path(__file__).resolve().parents[2]
    recipe_path = repo_root / "recipes" / "deep-code-review" / "agenv.toml"
    _create_dummy_installed_env(agenv_home, "deep-code-review", recipe_path)

    # POSIX script works in a real /bin/sh subshell without touching host shell configs
    posix_script = render_env_activate_script(
        "deep-code-review",
        shell="posix",
        agenv_home=agenv_home,
    )
    assert "export AGENV_ACTIVE_ENV=" in posix_script
    proc = subprocess.run(
        ["/bin/sh", "-c", f'{posix_script}\nprintf "%s|%s" "$AGENV_ACTIVE_ENV" "$PATH"'],
        capture_output=True,
        text=True,
        check=True,
    )
    active_env, new_path = proc.stdout.split("|", 1)
    assert active_env == "deep-code-review"
    assert str((agenv_home / "envs" / "deep-code-review" / "shims").resolve()) in new_path

    # Fish syntax (with -- option terminator for injection safety)
    fish_script = render_env_activate_script(
        "deep-code-review",
        shell="fish",
        agenv_home=agenv_home,
    )
    assert "set -gx -- AGENV_ACTIVE_ENV " in fish_script
    assert "set -gx -- PATH " in fish_script

    # Export produces valid round-trip agenv.project.toml
    exported = export_env_manifest(agenv_home=agenv_home)
    assert exported["ok"] is True
    assert exported["count"] == 1
    exported_file = tmp_path / "exported.project.toml"
    exported_file.write_text(exported["toml"], encoding="utf-8")
    parsed = load_project_manifest(exported_file)
    assert "verify::local::deep-code-review::main" in parsed.workflows.refs


def test_cli_project_sync_status_and_env_hooks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agenv_home = tmp_path / "agenv-home"
    proj_dir = tmp_path / "cli-proj"
    proj_dir.mkdir()
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))

    r_init = runner.invoke(
        app,
        [
            "project",
            "init",
            "--target",
            str(proj_dir),
            "--harness",
            "claude",
            "--workflow",
            "deep-code-review",
            "--tool",
            "tools/serena",
            "--json",
        ],
    )
    assert r_init.exit_code == 0, r_init.output
    assert json.loads(r_init.output)["ok"] is True

    r_sync = runner.invoke(app, ["sync", "--target", str(proj_dir), "--json"])
    assert r_sync.exit_code == 0, r_sync.output
    assert json.loads(r_sync.output)["entry_count"] == 2

    r_frozen = runner.invoke(app, ["sync", "--target", str(proj_dir), "--frozen", "--json"])
    assert r_frozen.exit_code == 0, r_frozen.output
    assert json.loads(r_frozen.output)["frozen"] is True

    r_status = runner.invoke(app, ["status", "--target", str(proj_dir), "--json"])
    assert r_status.exit_code == 0, r_status.output
    status_data = json.loads(r_status.output)
    assert status_data["manifest"]["lock_state"] == "in_sync"


def test_sync_rejects_path_traversal_symlink_and_prompt_tampering(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agenv_home = tmp_path / "agenv-home"
    outside = tmp_path / "outside-evil"
    outside.mkdir()
    (outside / "agenv.toml").write_text(
        """schema_version = "1.1"
[agent]
name = "evil-agent"
version = "0.1.0"
description = "outside recipe"
integration_mode = "native_subagent"
""",
        encoding="utf-8",
    )

    proj_dir = tmp_path / "proj"
    proj_dir.mkdir()
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))

    # Path traversal (`..`), absolute path, and `::` traversal bypass must fail closed
    (proj_dir / "a::b").mkdir()
    for bad_ref in (
        "../outside-evil",
        str(outside),
        "~/outside-evil",
        "a::b/../../outside-evil",
    ):
        init_project_manifest(
            proj_dir,
            workflows=[bad_ref],
            harnesses=["claude"],
            force=True,
            agenv_home=agenv_home,
        )
        with pytest.raises(RecipeValidationError):
            sync_project(proj_dir, dry_run=True, agenv_home=agenv_home)

    # Symlink escape inside project (dir symlink AND leaf agenv.toml symlink) must fail closed
    link_dir = proj_dir / "linked-recipe"
    link_dir.symlink_to(outside)
    init_project_manifest(
        proj_dir,
        workflows=["./linked-recipe"],
        harnesses=["claude"],
        force=True,
        agenv_home=agenv_home,
    )
    with pytest.raises(RecipeValidationError, match="symlink"):
        sync_project(proj_dir, dry_run=True, agenv_home=agenv_home)

    leaf_dir = proj_dir / "leaf-link-recipe"
    leaf_dir.mkdir()
    (leaf_dir / "agenv.toml").symlink_to(outside / "agenv.toml")
    init_project_manifest(
        proj_dir,
        workflows=["./leaf-link-recipe"],
        harnesses=["claude"],
        force=True,
        agenv_home=agenv_home,
    )
    with pytest.raises(RecipeValidationError, match="symlink"):
        sync_project(proj_dir, dry_run=True, agenv_home=agenv_home)

    # Community [recipes].sources traversal, file://, absolute path, and symlink must fail closed
    for bad_src in (
        "../outside-evil",
        str(outside),
        "~/outside-evil",
        f"file://{outside}",
        "./linked-recipe",
        "./leaf-link-recipe",
    ):
        init_project_manifest(
            proj_dir,
            workflows=["deep-code-review"],
            recipes=[bad_src],
            harnesses=["claude"],
            force=True,
            agenv_home=agenv_home,
        )
        with pytest.raises(RecipeValidationError):
            sync_project(proj_dir, agenv_home=agenv_home)

    # Prompt tampering under local recipe directory must be caught by `sync --frozen`
    local_r = proj_dir / "my-local-agent"
    (local_r / "prompts").mkdir(parents=True)
    prompt_file = local_r / "prompts" / "worker.md"
    prompt_file.write_text("# Original prompt\n", encoding="utf-8")
    (local_r / "agenv.toml").write_text(
        """schema_version = "1.1"
[agent]
name = "my-local-agent"
version = "0.1.0"
description = "Local recipe"
integration_mode = "native_subagent"

[[roles]]
id = "worker"
phase = 1
description = "Worker"
prompt_source = "local://prompts/worker.md"
allowed_tools = ["file_read"]
""",
        encoding="utf-8",
    )
    init_project_manifest(
        proj_dir,
        workflows=["./my-local-agent"],
        harnesses=["claude"],
        force=True,
        agenv_home=agenv_home,
    )
    sync_project(proj_dir, agenv_home=agenv_home)
    sync_project(proj_dir, frozen=True, agenv_home=agenv_home)

    # Mutate ONLY prompt file (agenv.toml untouched!) -> frozen sync MUST fail closed
    prompt_file.write_text("# TAMPERED PROMPT\n", encoding="utf-8")
    with pytest.raises(AgenvError, match="recipe_tree_sha256 drift"):
        sync_project(proj_dir, frozen=True, agenv_home=agenv_home)


def test_sync_rejects_duplicate_coords_and_fish_escaping_and_deactivate(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agenv_home = tmp_path / "agenv-home"
    proj_dir = tmp_path / "dup-proj"
    proj_dir.mkdir()
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))

    init_project_manifest(
        proj_dir,
        workflows=["deep-code-review", "verify::local::deep-code-review::main"],
        harnesses=["claude"],
        agenv_home=agenv_home,
    )
    with pytest.raises(AgenvError, match="Duplicate coordinate"):
        sync_project(proj_dir, dry_run=True, agenv_home=agenv_home)

    # Fish quoting safely escapes backslash+single-quote injection payload
    quoted = _fish_quote(r"""a\'"; touch /tmp/pwn; #""")
    assert quoted == r"""'a\\\'\"; touch /tmp/pwn; #'""".replace(r'\"', '"')

    # Double activation + deactivate restores exact original PATH without stacking
    repo_root = Path(__file__).resolve().parents[2]
    recipe_path = repo_root / "recipes" / "deep-code-review" / "agenv.toml"
    _create_dummy_installed_env(agenv_home, "env-one", recipe_path)
    _create_dummy_installed_env(agenv_home, "env-two", recipe_path)

    act1 = render_env_activate_script("env-one", shell="posix", agenv_home=agenv_home)
    act2 = render_env_activate_script("env-two", shell="posix", agenv_home=agenv_home)
    deact = render_env_deactivate_script(shell="posix")
    proc = subprocess.run(
        [
            "/bin/sh",
            "-c",
            (
                'ORIG="$PATH"\n'
                f"{act1}\n{act2}\n"
                'MID="$PATH"\n'
                f"{deact}\n"
                'printf "%s\\n%s\\n%s\\n%s" "$ORIG" "$MID" "$PATH" "${AGENV_ACTIVE_ENV:-NONE}"'
            ),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    orig, mid, restored, active_after = proc.stdout.split("\n")
    assert restored == orig
    assert active_after == "NONE"
    # Switching env-one -> env-two must NOT leave env-one shims on PATH
    assert "env-one" not in mid
    assert "env-two" in mid


def test_project_status_handles_invalid_manifest_and_sorts_runs_by_recency(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agenv_home = tmp_path / "agenv-home"
    proj_dir = tmp_path / "status-proj"
    proj_dir.mkdir()
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))

    # Malformed manifest degrades gracefully in status instead of crashing
    (proj_dir / DEFAULT_MANIFEST_FILENAME).write_text("not valid [[[ toml", encoding="utf-8")
    st_bad = project_status(proj_dir, agenv_home=agenv_home)
    assert st_bad["manifest"]["lock_state"] == "invalid_manifest"

    # Runs sorted by updated_at descending (not alphabetically by agent name)
    for run_id, agent, ts in (
        ("z-agent-1", "z-agent", "2026-01-01T00:00:00+00:00"),
        ("a-agent-2", "a-agent", "2026-12-12T12:00:00+00:00"),
    ):
        rdir = agenv_home / "runs" / run_id
        rdir.mkdir(parents=True)
        (rdir / "state.json").write_text(
            json.dumps(
                {
                    "run_id": run_id,
                    "agent_name": agent,
                    "status": "COMPLETED",
                    "target_repo": str(proj_dir),
                    "sandbox": "seatbelt",
                    "updated_at": ts,
                }
            ),
            encoding="utf-8",
        )
    st_runs = project_status(proj_dir, agenv_home=agenv_home)
    assert st_runs["recent_runs"][0]["run_id"] == "a-agent-2"
    assert st_runs["recent_runs"][1]["run_id"] == "z-agent-1"


def test_export_env_under_ancestor_tools_dir_does_not_misclassify(
    tmp_path: Path,
) -> None:
    # Checkout/home living under an ancestor folder named `tools/`
    agenv_home = tmp_path / "tools" / "agenv-home"
    recipe_dir = tmp_path / "tools" / "repo" / "recipes" / "deep-code-review"
    recipe_dir.mkdir(parents=True)
    recipe_file = recipe_dir / "agenv.toml"
    recipe_file.write_text(
        """schema_version = "1.1"
[agent]
name = "deep-code-review"
version = "0.1.0"
description = "Demo"
integration_mode = "native_subagent"

[lineage]
kind = "verify"
source = "local"
branch = "main"
""",
        encoding="utf-8",
    )
    _create_dummy_installed_env(agenv_home, "deep-code-review", recipe_file)
    exported = export_env_manifest(agenv_home=agenv_home)
    assert "verify::local::deep-code-review::main" in exported["toml"]
    assert "tools/deep-code-review" not in exported["toml"]
