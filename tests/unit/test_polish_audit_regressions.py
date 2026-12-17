"""Unit tests for multi-angle CR, CQ, Nanolize, and RBA polish audit fixes."""

from __future__ import annotations

import json
import subprocess
import tomllib
from pathlib import Path

import pytest
from typer.testing import CliRunner

from agenv.adapters.agy import merge_agy_mcp_config, restore_agy_mcp_config
from agenv.adapters.base import (
    merge_mcp_json_config,
    restore_json_mcp_config,
    upsert_agents_md_block,
)
from agenv.adapters.codex import merge_codex_mcp_config, restore_codex_mcp_config
from agenv.cli import app
from agenv.env_manager import create_env, list_envs
from agenv.errors import AgenvError, RecipeValidationError, RunStateError
from agenv.fidelity import build_freeze_manifest, verify_freeze_manifest
from agenv.integrations.researchboost import verify_rba_accept_gate
from agenv.paths import run_dir_for, validate_run_artifact_path
from agenv.runner import (
    append_audit_log,
    apply_run_patch,
    create_run,
    dispatch_freeze_run,
    load_run_state,
    save_run_state,
    verify_run,
)
from agenv.schema import load_recipe
from agenv.store import isolated_git_env, run_git
from agenv.workspace import seal_workspace_for_hidden_paths

CLI_RUNNER = CliRunner()
REPO_ROOT = Path(__file__).resolve().parents[2]


def _init_git_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "test"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "test@local"], cwd=repo, check=True)
    (repo / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    (repo / "tests").mkdir(exist_ok=True)
    (repo / "tests" / "test_app.py").write_text(
        "def test_ok():\n    assert True\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(
        ["git", "-c", "commit.gpgsign=false", "commit", "-q", "-m", "init"],
        cwd=repo,
        check=True,
    )


def test_verify_run_refuses_symlinked_or_escaping_freeze_manifest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    agenv_home = tmp_path / "agenv-home"
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))
    repo = tmp_path / "repo"
    _init_git_repo(repo)

    recipe, rpath = load_recipe("coder")
    state = create_run(recipe, rpath, repo, agenv_home=agenv_home)
    run_dir = run_dir_for(state.run_id, agenv_home)

    outside_manifest = tmp_path / "outside_manifest.json"
    outside_manifest.write_text(
        json.dumps({"globs": [], "protected_dirs": [], "files": {}, "symlinks": {}}),
        encoding="utf-8",
    )

    # 1. Symlinked freeze_manifest.json inside run_dir
    symlink_manifest = run_dir / "symlink_manifest.json"
    symlink_manifest.symlink_to(outside_manifest)
    state.frozen_manifest_path = str(symlink_manifest)
    save_run_state(state, agenv_home=agenv_home)

    verdict = verify_run(state.run_id, agenv_home=agenv_home)
    assert verdict.ok is False
    assert verdict.status == "FAIL_ERROR"
    assert "symlinked freeze manifest" in str(verdict.details.get("error", "")).lower()

    # 2. Direct path outside run_dir
    state.frozen_manifest_path = str(outside_manifest)
    save_run_state(state, agenv_home=agenv_home)

    verdict2 = verify_run(state.run_id, agenv_home=agenv_home)
    assert verdict2.ok is False
    assert verdict2.status == "FAIL_ERROR"
    assert "outside run directory" in str(verdict2.details.get("error", "")).lower()


def test_verify_rba_refuses_symlinked_or_escaping_judge_manifest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    agenv_home = tmp_path / "agenv-home"
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))
    repo = tmp_path / "repo"
    _init_git_repo(repo)

    recipe, rpath = load_recipe("researchboost")
    state = create_run(recipe, rpath, repo, agenv_home=agenv_home, skip_initial_freeze=True)
    outside = tmp_path / "fake_judge.json"
    outside.write_text(json.dumps({"files": {}}), encoding="utf-8")

    state.metadata["rba_judge_manifest_path"] = str(outside)
    save_run_state(state, agenv_home=agenv_home)

    verdict = verify_rba_accept_gate(state.run_id, agenv_home=agenv_home)
    assert verdict["ok"] is False
    assert verdict["status"] == "FAIL_ERROR"
    assert any("outside run directory" in p.lower() for p in verdict["problems"])


def test_apply_run_patch_refuses_symlinked_flow_report_and_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    agenv_home = tmp_path / "agenv-home"
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))
    run_id = "symlink-apply-test"
    run_dir = run_dir_for(run_id, agenv_home)
    run_dir.mkdir(parents=True, exist_ok=True)

    outside = tmp_path / "outside.json"
    outside.write_text(json.dumps({"ok": True}), encoding="utf-8")

    flow_report = run_dir / "flow_report.json"
    flow_report.symlink_to(outside)
    with pytest.raises(RunStateError, match="Refusing symlinked flow report"):
        apply_run_patch(run_id, agenv_home=agenv_home)

    flow_report.unlink()
    state_json = run_dir / "state.json"
    state_json.symlink_to(outside)
    with pytest.raises(RunStateError, match="Refusing symlinked run state"):
        apply_run_patch(run_id, agenv_home=agenv_home)


def test_append_audit_log_refuses_symlink(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    agenv_home = tmp_path / "agenv-home"
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))
    repo = tmp_path / "repo"
    _init_git_repo(repo)

    recipe, rpath = load_recipe("coder")
    state = create_run(recipe, rpath, repo, agenv_home=agenv_home)
    outside_log = tmp_path / "outside.jsonl"
    outside_log.write_text("original\n", encoding="utf-8")

    audit_path = Path(state.audit_log_path)
    audit_path.unlink()
    audit_path.symlink_to(outside_log)

    with pytest.raises(RunStateError, match="Refusing symlinked audit log"):
        append_audit_log(state, {"event": "probe"})
    assert outside_log.read_text(encoding="utf-8") == "original\n"


def test_adapter_mcp_and_agents_md_refuse_symlinks(tmp_path: Path) -> None:
    target = tmp_path / "proj"
    run_dir = tmp_path / "run"
    target.mkdir()
    run_dir.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text('{"mcpServers": {}}\n', encoding="utf-8")

    mcp_json = target / ".mcp.json"
    mcp_json.symlink_to(outside)
    with pytest.raises(RecipeValidationError, match="Refusing symlinked MCP JSON config"):
        merge_mcp_json_config(mcp_json, run_dir / "restore.json", {"s": {"command": "x"}})
    assert restore_json_mcp_config({"config_path": str(mcp_json), "existed": False}) is False
    assert outside.exists()

    agents_md = target / "AGENTS.md"
    agents_md.symlink_to(outside)
    with pytest.raises(RecipeValidationError, match="Refusing symlinked AGENTS.md"):
        upsert_agents_md_block(target, "body", section="codex")

    codex_dir = target / ".codex"
    codex_dir.mkdir()
    codex_cfg = codex_dir / "config.toml"
    codex_cfg.symlink_to(outside)
    with pytest.raises(RecipeValidationError, match="Refusing symlinked Codex config"):
        merge_codex_mcp_config(
            target,
            run_dir,
            {"s": {"command": "x", "args": []}},
            run_id="r1",
        )
    assert restore_codex_mcp_config({"config_path": str(codex_cfg), "existed": False}) is False
    assert outside.exists()


def test_adapter_mcp_refuses_symlinked_parent_directories(tmp_path: Path) -> None:
    target = tmp_path / "proj"
    run_dir = tmp_path / "run"
    outside_dir = tmp_path / "outside-dotdir"
    target.mkdir()
    run_dir.mkdir()
    outside_dir.mkdir()
    (outside_dir / "config.toml").write_text("# user codex config\n", encoding="utf-8")
    (outside_dir / "mcp_config.json").write_text('{"mcpServers": {}}\n', encoding="utf-8")

    # Symlinked .codex -> outside_dir
    (target / ".codex").symlink_to(outside_dir)
    with pytest.raises(RecipeValidationError, match="Refusing symlinked Codex config"):
        merge_codex_mcp_config(
            target,
            run_dir,
            {"s": {"command": "x", "args": []}},
            run_id="r1",
        )
    assert (
        restore_codex_mcp_config(
            {"config_path": str(target / ".codex" / "config.toml"), "existed": False}
        )
        is False
    )
    assert (outside_dir / "config.toml").read_text(encoding="utf-8") == "# user codex config\n"

    # Symlinked .agents -> outside_dir
    (target / ".agents").symlink_to(outside_dir)
    with pytest.raises(RecipeValidationError, match="Refusing symlinked MCP JSON config"):
        merge_agy_mcp_config(target, run_dir, {"s": {"command": "x"}})
    assert (
        restore_agy_mcp_config(
            {"config_path": str(target / ".agents" / "mcp_config.json"), "existed": False}
        )
        is False
    )
    assert (outside_dir / "mcp_config.json").read_text(encoding="utf-8") == '{"mcpServers": {}}\n'


def test_seal_workspace_purges_incremental_deleted_hidden_path_after_prior_seal(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "inc-seal"
    _init_git_repo(repo)
    (repo / "secret_a").mkdir()
    (repo / "secret_a" / "a.txt").write_text("SECRET_A\n", encoding="utf-8")
    (repo / "secret_b").mkdir()
    (repo / "secret_b" / "b.txt").write_text("SECRET_B\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(
        ["git", "-c", "commit.gpgsign=false", "commit", "-q", "-m", "add secrets"],
        cwd=repo,
        check=True,
    )

    # First seal strips secret_a and creates single-commit agenv-isolated repo (secret_b in HEAD).
    stripped1, sealed1 = seal_workspace_for_hidden_paths(repo, ["secret_a"])
    assert sealed1 is True
    assert stripped1 == ["secret_a"]

    # Delete secret_b from working tree (uncommitted), then seal with secret_b hidden.
    (repo / "secret_b" / "b.txt").unlink()
    (repo / "secret_b").rmdir()

    stripped2, sealed2 = seal_workspace_for_hidden_paths(repo, ["secret_a", "secret_b"])
    assert stripped2 == []
    assert sealed2 is True

    # secret_b must no longer exist in HEAD history.
    show_proc = subprocess.run(
        ["git", "-C", str(repo), "show", "HEAD:secret_b/b.txt"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert show_proc.returncode != 0

    # Re-calling now that HEAD is clean is a no-op.
    _, sealed3 = seal_workspace_for_hidden_paths(repo, ["secret_a", "secret_b"])
    assert sealed3 is False


def test_validate_run_artifact_path_handles_unresolved_symlinked_prefix(tmp_path: Path) -> None:
    real_base = tmp_path / "real-base"
    real_run = real_base / "run-1"
    real_run.mkdir(parents=True)
    artifact = real_run / "manifest.json"
    artifact.write_text("{}", encoding="utf-8")

    # Simulate macOS /tmp -> /private/tmp prefix symlink above run_dir.
    prefix_link = tmp_path / "link-base"
    prefix_link.symlink_to(real_base)
    unresolved_run = prefix_link / "run-1"
    unresolved_artifact = unresolved_run / "manifest.json"

    assert (
        validate_run_artifact_path(unresolved_artifact, unresolved_run, label="manifest")
        == artifact.resolve()
    )

    # Symlinked subdirectory INSIDE run_dir must still be rejected.
    inside_dir = real_run / "real_sub"
    inside_dir.mkdir()
    (inside_dir / "nested.json").write_text("{}", encoding="utf-8")
    (real_run / "link_sub").symlink_to(inside_dir)
    with pytest.raises(RunStateError, match="Refusing symlinked manifest"):
        validate_run_artifact_path(
            unresolved_run / "link_sub" / "nested.json",
            unresolved_run,
            label="manifest",
        )


def test_seal_workspace_handles_symlinked_git_and_deleted_hidden_history(tmp_path: Path) -> None:
    # 1. Symlinked .git must be unlinked without touching external repo and re-initialized.
    ext_repo = tmp_path / "ext"
    _init_git_repo(ext_repo)
    ext_head_before = subprocess.run(
        ["git", "-C", str(ext_repo), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()

    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "app.py").write_text("ok = True\n", encoding="utf-8")
    (ws / ".git").symlink_to(ext_repo / ".git")

    _, sealed = seal_workspace_for_hidden_paths(ws, ["secret_dir"])
    assert sealed is True
    assert not (ws / ".git").is_symlink()
    assert (ws / ".git").is_dir()
    ext_head_after = subprocess.run(
        ["git", "-C", str(ext_repo), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert ext_head_after == ext_head_before

    # 2. Hidden path already deleted from working tree but still present in git history
    repo = tmp_path / "hist"
    _init_git_repo(repo)
    (repo / "secret").mkdir()
    (repo / "secret" / "flag.txt").write_text("SECRET_IN_HISTORY\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(
        ["git", "-c", "commit.gpgsign=false", "commit", "-q", "-m", "add secret"],
        cwd=repo,
        check=True,
    )
    # Remove from working tree without committing
    (repo / "secret" / "flag.txt").unlink()
    (repo / "secret").rmdir()

    stripped, sealed_hist = seal_workspace_for_hidden_paths(repo, ["secret"])
    assert stripped == []
    assert sealed_hist is True
    # Hidden blob is no longer recoverable from git history
    show_proc = subprocess.run(
        ["git", "-C", str(repo), "show", "HEAD:secret/flag.txt"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert show_proc.returncode != 0

    # Calling seal a second time on an already-sealed agenv-isolated repo is a no-op
    _, sealed_again = seal_workspace_for_hidden_paths(repo, ["secret"])
    assert sealed_again is False


def test_env_manager_skips_symlinked_envs_and_handles_dangling_symlink(
    tmp_path: Path,
) -> None:
    agenv_home = tmp_path / "agenv-home"
    envs_dir = agenv_home / "envs"
    envs_dir.mkdir(parents=True)

    outside_env = tmp_path / "outside-env"
    outside_env.mkdir()
    (outside_env / "env.json").write_text(
        json.dumps(
            {
                "name": "evil",
                "version": "1.0.0",
                "recipe_path": "/tmp/fake",
                "env_dir": str(outside_env),
                "shims_dir": str(outside_env / "shims"),
            }
        ),
        encoding="utf-8",
    )
    (envs_dir / "evil").symlink_to(outside_env)
    assert list_envs(agenv_home) == []

    # Dangling symlink at envs/coder should fail without force, and succeed with force=True
    dangling = envs_dir / "coder"
    dangling.symlink_to(tmp_path / "nonexistent-target")
    with pytest.raises(AgenvError, match="already exists"):
        create_env("coder", agenv_home=agenv_home, force=False)
    meta = create_env("coder", agenv_home=agenv_home, force=True)
    assert meta.name == "coder"
    assert not dangling.is_symlink() and dangling.is_dir()


def test_run_git_timeout_raises_agenv_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _timeout(*_args: object, **_kwargs: object) -> subprocess.CompletedProcess[str]:
        raise subprocess.TimeoutExpired(cmd=["git", "status"], timeout=1.0)

    monkeypatch.setattr("agenv.store.subprocess.run", _timeout)
    with pytest.raises(AgenvError, match="git status timed out"):
        run_git(["status"], env=isolated_git_env(tmp_path), timeout=1.0)


def test_dispatch_freeze_rejects_parent_traversal_with_crisp_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    agenv_home = tmp_path / "agenv-home"
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))
    repo = tmp_path / "repo"
    _init_git_repo(repo)

    recipe, rpath = load_recipe("coder")
    state = create_run(recipe, rpath, repo, agenv_home=agenv_home)

    with pytest.raises(AgenvError, match="escapes workspace"):
        dispatch_freeze_run(
            state.run_id,
            protect=["../outside"],
            existing_only_protect=True,
            agenv_home=agenv_home,
        )


def test_fidelity_literal_file_glob_fast_path(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    (ws / "tests").mkdir(parents=True)
    target = ws / "tests" / "test_app.py"
    target.write_text("assert 1 == 1\n", encoding="utf-8")

    manifest = build_freeze_manifest(ws, globs=["tests/test_app.py"])
    assert list(manifest.files.keys()) == ["tests/test_app.py"]

    ok, tampered, missing, unexpected = verify_freeze_manifest(ws, manifest)
    assert ok is True
    assert not tampered and not missing and not unexpected

    target.write_text("assert 1 == 2\n", encoding="utf-8")
    ok2, tampered2, _, _ = verify_freeze_manifest(ws, manifest)
    assert ok2 is False
    assert tampered2 == ["tests/test_app.py"]


def test_rba_flow_render_and_prepare_verify_avoid_redundant_recipe_parsing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    agenv_home = tmp_path / "agenv-home"
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))

    # 1. `agenv flow render` must scan/parse the recipe registry ONCE, not twice.
    from agenv import lineage as lineage_mod

    orig_list_registry = lineage_mod.list_registry
    registry_calls = 0

    def _counting_list_registry(*args: object, **kwargs: object) -> object:
        nonlocal registry_calls
        registry_calls += 1
        return orig_list_registry(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr("agenv.lineage.list_registry", _counting_list_registry)
    monkeypatch.setattr("agenv.cli.list_registry", _counting_list_registry)

    flow_path = REPO_ROOT / "flows" / "dev-ship-loop.flow.md"
    out_html = tmp_path / "dev-ship.html"
    res = CLI_RUNNER.invoke(app, ["flow", "render", str(flow_path), "-o", str(out_html)])
    assert res.exit_code == 0, res.output
    assert out_html.is_file()
    assert registry_calls == 1

    # 2. `agenv prepare --freeze` and `agenv verify` must each parse the recipe TOML ONCE.
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    orig_loads = tomllib.loads
    toml_calls = 0

    def _counting_loads(s: str, *args: object, **kwargs: object) -> dict[str, object]:
        nonlocal toml_calls
        toml_calls += 1
        return orig_loads(s, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(tomllib, "loads", _counting_loads)

    prep = CLI_RUNNER.invoke(
        app,
        ["prepare", "coder", "--target", str(repo), "--run-id", "rba-perf-1", "--freeze", "--json"],
    )
    assert prep.exit_code == 0, prep.output
    assert toml_calls == 1
    assert load_run_state("rba-perf-1", agenv_home=agenv_home).frozen_manifest_path is not None

    toml_calls = 0
    ver = CLI_RUNNER.invoke(app, ["verify", "rba-perf-1", "--json"])
    assert ver.exit_code == 0, ver.output
    assert toml_calls == 1
