"""Runtime isolation, worktree, hidden-path stripping, freeze/verify, and cleanup tests."""

from __future__ import annotations

import json
import os
import stat
import subprocess
from pathlib import Path

import pytest

from agenv.errors import AgenvError, RunStateError
from agenv.exec_env import (
    probe_isolation_runtime,
    resolve_effective_sandbox,
    run_isolated_command,
)
from agenv.fidelity import build_freeze_manifest, compute_sha256, verify_freeze_manifest
from agenv.paths import get_envs_dir, get_runs_dir
from agenv.runner import (
    create_run,
    exec_in_run,
    finish_run,
    freeze_run,
    inspect_run,
    load_run_state,
    resolve_allowed_git_root,
    save_run_state,
    verify_run,
)
from agenv.schema import (
    AgentMeta,
    FidelitySpec,
    IsolationSpec,
    Recipe,
    RoleSpec,
    RunStatus,
    RuntimeSpec,
    load_recipe,
)
from agenv.workspace import (
    capture_git_diff,
    cleanup_workspace,
    prepare_workspace,
    strip_hidden_paths,
)
from tests.helpers.git import git as _git


def _init_sample_repo(base_dir: Path, name: str = "sample-repo") -> Path:
    repo = base_dir / name
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Agenv Test")
    _git(repo, "config", "user.email", "test@agenv.local")

    (repo / "src").mkdir()
    (repo / "src" / "app.py").write_text("def value() -> int:\n    return 1\n", encoding="utf-8")
    (repo / "bench").mkdir()
    (repo / "bench" / "judge.py").write_text("EXPECTED = 2\n", encoding="utf-8")
    (repo / "tests").mkdir()
    (repo / "tests" / "test_contract.py").write_text(
        "from src.app import value\nassert value() == 2\n",
        encoding="utf-8",
    )
    (repo / "secret_notes").mkdir()
    (repo / "secret_notes" / "formulator.md").write_text(
        "CANARY_SECRET_DIR_CONTENT\n",
        encoding="utf-8",
    )
    (repo / "secret_file.txt").write_text("CANARY_SECRET_FILE_CONTENT\n", encoding="utf-8")

    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial commit")
    return repo


def _write_recipe_toml(
    recipe_dir: Path,
    *,
    name: str = "test-agent",
    workspace_mode: str = "git-worktree",
    sandbox: str = "native",
    readonly_paths: list[str] | None = None,
    hidden_paths: list[str] | None = None,
    hash_protected_globs: list[str] | None = None,
    verify_command: str = (
        "python3 -c 'import pathlib; assert pathlib.Path(\"src/app.py\").exists()'"
    ),
    cleanup_command: str = "",
    roles_toml: str = "",
) -> tuple[Recipe, Path]:
    recipe_dir.mkdir(parents=True, exist_ok=True)
    ro = json.dumps(readonly_paths or [])
    hid = json.dumps(hidden_paths or [])
    globs = json.dumps(hash_protected_globs or [])
    toml_text = f"""\
schema_version = "1.0"

[agent]
name = {json.dumps(name)}
version = "0.1.0"
description = "Test runtime isolation agent"
integration_mode = "native_subagent"

[runtime]
python = ">=3.11"
system_bins = ["git"]

[isolation]
workspace_mode = {json.dumps(workspace_mode)}
sandbox = {json.dumps(sandbox)}
readonly_paths = {ro}
hidden_paths = {hid}

[fidelity]
hash_protected_globs = {globs}
verify_command = {json.dumps(verify_command)}
cleanup_command = {json.dumps(cleanup_command)}

{roles_toml}
"""
    toml_path = recipe_dir / "agenv.toml"
    toml_path.write_text(toml_text, encoding="utf-8")
    return load_recipe(toml_path)


def test_git_worktree_prepare_diff_and_cleanup_clean(tmp_path: Path) -> None:
    repo = _init_sample_repo(tmp_path)
    run_dir = tmp_path / "run-1"

    ws, branch = prepare_workspace(repo, run_dir, "git-worktree", "wt-001")
    assert branch == "agenv-run/wt-001"
    assert ws.is_dir()
    assert (ws / "src" / "app.py").is_file()

    # Physically strip hidden paths and mutate production code; source repo must remain clean.
    stripped = strip_hidden_paths(ws, ["secret_notes", "secret_file.txt"])
    assert stripped == ["secret_notes", "secret_file.txt"]
    assert not (ws / "secret_notes").exists()
    assert not (ws / "secret_file.txt").exists()

    (ws / "src" / "app.py").write_text("def value() -> int:\n    return 2\n", encoding="utf-8")
    (ws / "new_helper.py").write_text("TOKEN = 'sk-secret1234567890abcd'\n", encoding="utf-8")

    # Diff excludes stripped hidden paths so `agenv apply` never deletes them from source repo.
    diff_file = capture_git_diff(
        ws,
        run_dir / "diff.patch",
        exclude_paths=["secret_notes", "secret_file.txt"],
    )
    assert diff_file is not None and diff_file.is_file()
    diff_text = diff_file.read_text(encoding="utf-8")
    assert "return 2" in diff_text
    assert "secret_notes" not in diff_text
    assert "secret_file.txt" not in diff_text
    assert "sk-secret1234567890abcd" not in diff_text

    # Original repo untouched.
    assert (repo / "src" / "app.py").read_text(encoding="utf-8") == (
        "def value() -> int:\n    return 1\n"
    )
    assert (repo / "secret_notes" / "formulator.md").is_file()
    assert (repo / "secret_file.txt").is_file()

    cleanup_workspace(repo, ws, "git-worktree", branch)
    assert not ws.exists()
    assert _git(repo, "status", "--porcelain").stdout.strip() == ""
    assert _git(repo, "branch", "--list", branch).stdout.strip() == ""


def test_workspace_ro_snapshot_and_dedicated_dir(tmp_path: Path) -> None:
    repo = _init_sample_repo(tmp_path)

    ro_dir = tmp_path / "run-ro"
    ws_ro, branch_ro = prepare_workspace(repo, ro_dir, "ro-snapshot", "ro-001")
    assert branch_ro is None
    assert (ws_ro / "src" / "app.py").is_file()
    cleanup_workspace(repo, ws_ro, "ro-snapshot", None)
    assert not ws_ro.exists()

    ded_dir = tmp_path / "run-ded"
    ws_ded, branch_ded = prepare_workspace(repo, ded_dir, "dedicated-dir", "ded-001")
    assert branch_ded is None
    assert ws_ded.is_dir()
    (ws_ded / "artifact.txt").write_text("hi\n", encoding="utf-8")
    cleanup_workspace(repo, ws_ded, "dedicated-dir", None)
    assert not ws_ded.exists()


def test_exec_env_resolve_probe_and_run_isolated_command(tmp_path: Path) -> None:
    assert resolve_effective_sandbox("native") == ("native", None)
    assert resolve_effective_sandbox("none") == ("none", None)
    with pytest.raises(AgenvError, match="Unsupported sandbox"):
        resolve_effective_sandbox("bwrap")
    with pytest.raises(AgenvError, match="Unsupported sandbox"):
        resolve_effective_sandbox("seatbelt")

    runtime = probe_isolation_runtime()
    assert runtime["mode"] == "native"
    assert runtime["recommended"] == "native"
    assert runtime["sha256_verify"] is True
    assert runtime["hidden_path_stripping"] is True
    assert runtime["native_harness_sandbox"] is True
    assert runtime["git_worktree"]["available"] is True

    proc = run_isolated_command(["echo", "isolated-ok"], workspace_dir=tmp_path)
    assert proc.returncode == 0
    assert proc.stdout.strip() == "isolated-ok"


def test_freeze_and_verify_tamper_detection_and_verify_cmd(tmp_path: Path) -> None:
    agenv_home = tmp_path / "agenv-home"
    repo = _init_sample_repo(tmp_path)
    recipe, recipe_path = _write_recipe_toml(
        tmp_path / "recipe",
        readonly_paths=["bench"],
        hidden_paths=["secret_notes"],
        hash_protected_globs=["tests/test_contract.py"],
        verify_command="PYTHONPATH=. python3 tests/test_contract.py",
    )

    # --- Case 1: PASS (valid refactor + intact protected files + stripped hidden_paths) ---
    state_pass = create_run(
        recipe,
        recipe_path,
        repo,
        agenv_home=agenv_home,
        run_id="run-pass",
    )
    assert state_pass.status == RunStatus.PREPARED
    # hidden_paths declared on recipe are stripped immediately upon worktree creation.
    assert not (Path(state_pass.workspace_dir) / "secret_notes").exists()
    # Original source repo retains secret_notes untouched.
    assert (repo / "secret_notes" / "formulator.md").is_file()

    manifest = freeze_run(
        "run-pass",
        agenv_home=agenv_home,
        extra_protect=["bench"],
        extra_hide=["secret_file.txt"],
    )
    assert not (Path(state_pass.workspace_dir) / "secret_file.txt").exists()
    assert "bench/judge.py" in manifest.files
    assert "tests/test_contract.py" in manifest.files
    assert manifest.files["bench/judge.py"] == compute_sha256(
        Path(state_pass.workspace_dir) / "bench" / "judge.py"
    )

    # Fix src/app.py so tests/test_contract.py passes.
    (Path(state_pass.workspace_dir) / "src" / "app.py").write_text(
        "def value() -> int:\n    return 2\n",
        encoding="utf-8",
    )
    hook_called: list[str] = []

    def _hook(run_state, ws_dir: Path) -> None:
        hook_called.append(f"{run_state.run_id}:{ws_dir.name}")

    res_pass = verify_run("run-pass", agenv_home=agenv_home, pre_verify_hook=_hook)
    assert res_pass.ok is True
    assert res_pass.status == "PASS"
    assert res_pass.verify_returncode == 0
    assert res_pass.diff_path is not None and Path(res_pass.diff_path).is_file()
    diff_content = Path(res_pass.diff_path).read_text(encoding="utf-8")
    assert "secret_notes" not in diff_content
    assert "secret_file.txt" not in diff_content
    assert hook_called == ["run-pass:workspace"]
    reloaded = load_run_state("run-pass", agenv_home=agenv_home)
    assert reloaded.status == RunStatus.COMPLETED
    assert reloaded.report_path is not None and Path(reloaded.report_path).is_file()

    # --- Case 2: FAIL_TAMPERED (1-byte modification to protected file) ---
    state_mod = create_run(recipe, recipe_path, repo, agenv_home=agenv_home, run_id="run-mod")
    freeze_run("run-mod", agenv_home=agenv_home)
    judge_file = Path(state_mod.workspace_dir) / "bench" / "judge.py"
    judge_file.write_text(judge_file.read_text(encoding="utf-8") + " ", encoding="utf-8")

    res_mod = verify_run("run-mod", agenv_home=agenv_home)
    assert res_mod.ok is False
    assert res_mod.status == "FAIL_TAMPERED"
    assert res_mod.tampered_files == ["bench/judge.py"]
    assert load_run_state("run-mod", agenv_home=agenv_home).status == RunStatus.FAILED

    # --- Case 3: FAIL_TAMPERED (unexpected new file inside protected directory) ---
    state_add = create_run(recipe, recipe_path, repo, agenv_home=agenv_home, run_id="run-add")
    freeze_run("run-add", agenv_home=agenv_home)
    (Path(state_add.workspace_dir) / "bench" / "injected.py").write_text(
        "SNEAKY = True\n",
        encoding="utf-8",
    )

    res_add = verify_run("run-add", agenv_home=agenv_home)
    assert res_add.ok is False
    assert res_add.status == "FAIL_TAMPERED"
    assert res_add.unexpected_files == ["bench/injected.py"]
    assert load_run_state("run-add", agenv_home=agenv_home).status == RunStatus.FAILED

    # --- Case 4: FAIL_TAMPERED (deleted protected file) ---
    state_del = create_run(recipe, recipe_path, repo, agenv_home=agenv_home, run_id="run-del")
    freeze_run("run-del", agenv_home=agenv_home)
    (Path(state_del.workspace_dir) / "tests" / "test_contract.py").unlink()

    res_del = verify_run("run-del", agenv_home=agenv_home)
    assert res_del.ok is False
    assert res_del.status == "FAIL_TAMPERED"
    assert res_del.missing_files == ["tests/test_contract.py"]
    assert load_run_state("run-del", agenv_home=agenv_home).status == RunStatus.FAILED

    # --- Case 5: FAIL_VERIFY_CMD (protected files intact, verify command fails) ---
    create_run(recipe, recipe_path, repo, agenv_home=agenv_home, run_id="run-fail-cmd")
    freeze_run("run-fail-cmd", agenv_home=agenv_home)
    res_fail = verify_run("run-fail-cmd", agenv_home=agenv_home)
    assert res_fail.ok is False
    assert res_fail.status == "FAIL_VERIFY_CMD"
    assert res_fail.verify_returncode != 0
    assert load_run_state("run-fail-cmd", agenv_home=agenv_home).status == RunStatus.FAILED


def test_exec_role_isolation_and_shims_path(tmp_path: Path) -> None:
    agenv_home = tmp_path / "agenv-home"
    repo = _init_sample_repo(tmp_path)
    roles_toml = """\
[[roles]]
id = "optimizer"
prompt_source = "inline://optimize"
readonly = false
readonly_paths = ["tests/test_contract.py"]
hidden_paths = ["secret_file.txt"]

[[roles]]
id = "auditor"
prompt_source = "inline://audit"
readonly = true
"""
    recipe, recipe_path = _write_recipe_toml(
        tmp_path / "recipe",
        name="shimmed-agent",
        readonly_paths=["bench"],
        hidden_paths=["secret_notes"],
        roles_toml=roles_toml,
    )

    # Create a fake shim under $AGENV_HOME/envs/shimmed-agent/shims/demo-shim
    shims_dir = get_envs_dir(agenv_home) / "shimmed-agent" / "shims"
    shims_dir.mkdir(parents=True)
    shim_script = shims_dir / "demo-shim"
    shim_script.write_text("#!/bin/sh\necho SHIM_OK:$1\n", encoding="utf-8")
    shim_script.chmod(shim_script.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    create_run(recipe, recipe_path, repo, agenv_home=agenv_home, run_id="run-exec")

    out = exec_in_run(
        "run-exec",
        ["demo-shim", "hello"],
        agenv_home=agenv_home,
        role_id="optimizer",
    )
    assert out["returncode"] == 0, out["stderr"]
    assert out["stdout"].strip() == "SHIM_OK:hello"
    assert out["sandbox"] == "native"
    assert load_run_state("run-exec", agenv_home=agenv_home).status == RunStatus.RUNNING

    # Unknown role raises RunStateError.
    with pytest.raises(RunStateError, match="not found"):
        exec_in_run("run-exec", ["true"], agenv_home=agenv_home, role_id="nonexistent")


def test_finish_run_kills_pid_cleans_files_and_worktree(tmp_path: Path) -> None:
    agenv_home = tmp_path / "agenv-home"
    repo = _init_sample_repo(tmp_path)
    cleanup_marker = tmp_path / "cleanup_ran.txt"

    shims_dir = get_envs_dir(agenv_home) / "cleanup-agent" / "shims"
    shims_dir.mkdir(parents=True)
    cleanup_shim = shims_dir / "stop-bg"
    cleanup_shim.write_text(
        f"#!/bin/sh\necho cleaned > '{cleanup_marker}'\n",
        encoding="utf-8",
    )
    cleanup_shim.chmod(cleanup_shim.stat().st_mode | stat.S_IXUSR)

    recipe, recipe_path = _write_recipe_toml(
        tmp_path / "recipe",
        name="cleanup-agent",
        cleanup_command="stop-bg",
    )
    state = create_run(recipe, recipe_path, repo, agenv_home=agenv_home, run_id="run-clean")

    claude_agent = repo / ".claude" / "agents" / "agenv-cleanup-agent-worker.md"
    claude_agent.parent.mkdir(parents=True, exist_ok=True)
    claude_agent.write_text("# temp claude agent\n", encoding="utf-8")

    agy_agent = repo / ".agents" / "agents" / "agenv-cleanup-agent-worker" / "agent.md"
    agy_agent.parent.mkdir(parents=True, exist_ok=True)
    agy_agent.write_text("# temp agy agent\n", encoding="utf-8")

    mcp_cfg = get_runs_dir(agenv_home) / "run-clean" / "mcp.json"
    mcp_cfg.write_text("{}\n", encoding="utf-8")

    bg_proc = subprocess.Popen(["sleep", "60"])
    try:
        state.background_pids = [bg_proc.pid]
        state.generated_files = [str(claude_agent), str(agy_agent)]
        state.mcp_configs = [str(mcp_cfg)]
        save_run_state(state, agenv_home=agenv_home)

        summary = finish_run("run-clean", agenv_home=agenv_home, cleanup=True)
        assert summary["status"] == "CLEANED"
        assert bg_proc.pid in summary["killed_pids"]
        assert summary["cleanup_command_rc"] == 0
        assert summary["workspace_cleaned"] is True
        assert cleanup_marker.read_text(encoding="utf-8").strip() == "cleaned"

        with pytest.raises(ProcessLookupError):
            os.kill(bg_proc.pid, 0)

        assert not claude_agent.exists()
        assert not (repo / ".claude" / "agents").exists()
        assert not (repo / ".claude").exists()
        assert not agy_agent.exists()
        assert not (repo / ".agents" / "agents").exists()
        assert not (repo / ".agents").exists()
        assert not mcp_cfg.exists()
        assert not Path(state.workspace_dir).exists()

        assert _git(repo, "status", "--porcelain").stdout.strip() == ""
        assert _git(repo, "branch", "--list", state.worktree_branch or "").stdout.strip() == ""

        final_state = load_run_state("run-clean", agenv_home=agenv_home)
        assert final_state.status == RunStatus.CLEANED
        with pytest.raises(RunStateError, match="cleaned"):
            exec_in_run("run-clean", ["true"], agenv_home=agenv_home)
        with pytest.raises(RunStateError, match="cleaned"):
            verify_run("run-clean", agenv_home=agenv_home)
    finally:
        if bg_proc.poll() is None:
            bg_proc.kill()
            bg_proc.wait(timeout=5)


def test_secret_redaction_in_audit_state_and_report(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_secret = "sk-deepseeksecret9876543210xyz"
    monkeypatch.setenv("DEEPSEEK_API_KEY", fake_secret)

    agenv_home = tmp_path / "agenv-home"
    repo = _init_sample_repo(tmp_path)
    recipe, recipe_path = _write_recipe_toml(
        tmp_path / "recipe",
        name="redact-agent",
        verify_command=f"echo verify_leaked={fake_secret}",
    )

    state = create_run(recipe, recipe_path, repo, agenv_home=agenv_home, run_id="run-redact")
    state.metadata["debug_note"] = f"Authorization: Bearer {fake_secret}"
    save_run_state(state, agenv_home=agenv_home)

    exec_res = exec_in_run(
        "run-redact",
        ["sh", "-c", f"echo stdout_token={fake_secret}; echo stderr_token={fake_secret} >&2"],
        agenv_home=agenv_home,
    )
    assert fake_secret not in exec_res["stdout"]
    assert fake_secret not in exec_res["stderr"]

    verify_res = verify_run("run-redact", agenv_home=agenv_home)
    assert verify_res.ok is True
    assert fake_secret not in verify_res.verify_stdout

    run_dir = get_runs_dir(agenv_home) / "run-redact"
    state_raw = (run_dir / "state.json").read_text(encoding="utf-8")
    audit_raw = (run_dir / "audit.jsonl").read_text(encoding="utf-8")
    report_raw = (run_dir / "report.json").read_text(encoding="utf-8")

    for label, content in [
        ("state.json", state_raw),
        ("audit.jsonl", audit_raw),
        ("report.json", report_raw),
    ]:
        assert fake_secret not in content, f"Secret leaked into {label}!"
        assert "[REDACTED" in content, f"Expected redaction marker in {label}"


def test_build_and_verify_freeze_manifest_direct(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    (ws / "numerics").mkdir(parents=True)
    (ws / "numerics" / "judge.py").write_text("v = 1\n", encoding="utf-8")
    (ws / "bench").mkdir()
    (ws / "bench" / "bench.py").write_text("b = 1\n", encoding="utf-8")

    manifest = build_freeze_manifest(ws, globs=["bench/*.py"], protected_dirs=["numerics"])
    assert sorted(manifest.files) == ["bench/bench.py", "numerics/judge.py"]

    ok, tampered, missing, unexpected = verify_freeze_manifest(ws, manifest)
    assert (ok, tampered, missing, unexpected) == (True, [], [], [])

    assert AgentMeta(name="a", description="test").name == "a"
    assert RuntimeSpec().python == ">=3.11"
    assert IsolationSpec().sandbox == "native"
    assert FidelitySpec().preserve_roles is True
    assert RoleSpec(id="r", prompt_source="inline://x").id == "r"


def test_worktree_of_worktree_resolve_allowed_git_root_and_exec_in_run(tmp_path: Path) -> None:
    main_repo = _init_sample_repo(tmp_path, name="main-repo")
    wt_target = tmp_path / "wt-target"
    _git(main_repo, "worktree", "add", "-b", "feature-wt", str(wt_target), "HEAD")
    assert (wt_target / ".git").is_file()

    common_git = resolve_allowed_git_root(wt_target)
    assert common_git == (main_repo / ".git").resolve()

    agenv_home = tmp_path / "agenv-home"
    recipe, recipe_path = _write_recipe_toml(tmp_path / "recipe", name="wt-of-wt-agent")
    create_run(recipe, recipe_path, wt_target, agenv_home=agenv_home, run_id="run-wtwt")
    try:
        res = exec_in_run("run-wtwt", ["git", "status"], agenv_home=agenv_home)
        assert res["returncode"] == 0, res["stderr"]
    finally:
        finish_run("run-wtwt", agenv_home=agenv_home, cleanup=True)
        _git(main_repo, "worktree", "remove", "--force", str(wt_target))


def test_finish_run_restores_mcp_manifests_idempotently_and_prunes_empty_dirs(
    tmp_path: Path,
) -> None:
    from agenv.adapters.base import merge_mcp_json_config

    agenv_home = tmp_path / "agenv-home"
    repo = _init_sample_repo(tmp_path)
    recipe, recipe_path = _write_recipe_toml(tmp_path / "recipe", name="mcp-finish-agent")
    state = create_run(recipe, recipe_path, repo, agenv_home=agenv_home, run_id="run-mcp-finish")
    run_dir = get_runs_dir(agenv_home) / "run-mcp-finish"

    existing_mcp = repo / ".mcp.json"
    existing_mcp.write_text(
        json.dumps({"mcpServers": {"user_srv": {"command": "echo", "args": ["keep"]}}}),
        encoding="utf-8",
    )
    _, manifest_existing, created_existing = merge_mcp_json_config(
        existing_mcp,
        run_dir / "claude_mcp_restore.json",
        {"agenv_srv": {"command": "demo", "args": ["serve"]}},
    )
    assert created_existing is False

    new_agy_mcp = repo / ".agents" / "mcp_config.json"
    _, manifest_new, created_new = merge_mcp_json_config(
        new_agy_mcp,
        run_dir / "agy_mcp_restore.json",
        {"agenv_srv": {"command": "demo", "args": ["serve"]}},
    )
    assert created_new is True
    assert new_agy_mcp.is_file()

    state.metadata["mcp_restore_manifests"] = [manifest_existing, manifest_new]
    save_run_state(state, agenv_home=agenv_home)

    summary = finish_run("run-mcp-finish", agenv_home=agenv_home, cleanup=True)
    assert summary["status"] == "CLEANED"
    assert str(new_agy_mcp) in summary["removed_files"]
    assert not new_agy_mcp.exists()
    assert not (repo / ".agents").exists()
    assert existing_mcp.is_file()
    restored_doc = json.loads(existing_mcp.read_text(encoding="utf-8"))
    assert restored_doc == {"mcpServers": {"user_srv": {"command": "echo", "args": ["keep"]}}}

    summary_again = finish_run("run-mcp-finish", agenv_home=agenv_home, cleanup=True)
    assert summary_again["status"] == "CLEANED"
    assert json.loads(existing_mcp.read_text(encoding="utf-8")) == restored_doc


def test_build_freeze_manifest_rejects_preexisting_symlinks(tmp_path: Path) -> None:
    from agenv.errors import TamperDetectedError

    ws = tmp_path / "ws"
    (ws / "bench").mkdir(parents=True)
    (ws / "bench" / "judge.py").write_text("EXPECTED = 1\n", encoding="utf-8")
    outside = tmp_path / "outside.py"
    outside.write_text("X = 2\n", encoding="utf-8")
    (ws / "bench" / "link.py").symlink_to(outside)

    with pytest.raises(TamperDetectedError, match="symlinks"):
        build_freeze_manifest(ws, globs=["bench/**"], protected_dirs=["bench"])

    (ws / "bench" / "link.py").unlink()
    outside_dir = tmp_path / "outside-dir"
    outside_dir.mkdir()
    (ws / "bench" / "symdir").symlink_to(outside_dir)

    with pytest.raises(TamperDetectedError, match="symlinks"):
        build_freeze_manifest(ws, globs=[], protected_dirs=["bench"])


def test_schema_isolation_sandbox_modes() -> None:
    from pydantic import ValidationError

    assert IsolationSpec().sandbox == "native"
    for mode in ("native", "none"):
        spec = IsolationSpec(sandbox=mode)
        assert spec.sandbox == mode
    for legacy_mode in ("bwrap", "seatbelt", "docker", "auto"):
        with pytest.raises(ValidationError):
            IsolationSpec(sandbox=legacy_mode)


def test_exec_in_run_sandbox_override_env_and_inspect_run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agenv_home = tmp_path / "agenv-home"
    repo = _init_sample_repo(tmp_path, name="inspect-repo")
    roles_toml = """\
[[roles]]
id = "optimizer"
prompt_source = "inline://opt"
readonly = false

[[roles]]
id = "auditor"
prompt_source = "inline://aud"
readonly = true
"""
    recipe, recipe_path = _write_recipe_toml(
        tmp_path / "recipe",
        name="inspect-agent",
        readonly_paths=["bench"],
        hash_protected_globs=["tests/test_contract.py"],
        verify_command="python3 -c 'import pathlib; assert pathlib.Path(\"src/app.py\").exists()'",
        roles_toml=roles_toml,
    )

    state = create_run(recipe, recipe_path, repo, agenv_home=agenv_home, run_id="run-inspect")
    state.generated_files = [str(repo / ".claude" / "agents" / "demo.md")]
    state.mcp_configs = [str(get_runs_dir(agenv_home) / "run-inspect" / "mcp.json")]
    save_run_state(state, agenv_home=agenv_home)

    res_native = exec_in_run(
        "run-inspect",
        ["echo", "ok"],
        agenv_home=agenv_home,
        role_id="optimizer",
        sandbox_override="native",
    )
    assert res_native["returncode"] == 0
    assert res_native["sandbox"] == "native"

    monkeypatch.setenv("AGENV_SANDBOX", "none")
    res_env = exec_in_run(
        "run-inspect",
        ["echo", "env-override"],
        agenv_home=agenv_home,
        role_id="optimizer",
    )
    assert res_env["returncode"] == 0
    assert res_env["sandbox"] == "none"
    assert res_env["sandbox_requested"] == "none"

    monkeypatch.setenv("AGENV_SANDBOX", "not-a-sandbox")
    res_fail = exec_in_run(
        "run-inspect",
        ["sh", "-c", "exit 7"],
        agenv_home=agenv_home,
        role_id="auditor",
    )
    assert res_fail["returncode"] == 7
    assert res_fail["sandbox"] == "native"

    monkeypatch.delenv("AGENV_SANDBOX", raising=False)

    pre_summary = inspect_run("run-inspect", agenv_home=agenv_home)
    assert pre_summary["run_id"] == "run-inspect"
    assert pre_summary["agent_name"] == "inspect-agent"
    assert pre_summary["status"] == "RUNNING"
    assert pre_summary["workspace_mode"] == "git-worktree"
    assert pre_summary["workspace_dir"] == state.workspace_dir
    assert pre_summary["protected_files_count"] == 2
    assert pre_summary["generated_files_count"] == 1
    assert pre_summary["mcp_configs_count"] == 1
    assert pre_summary["verification"] is None
    assert pre_summary["exec_summary"] == {
        "total_calls": 3,
        "succeeded": 2,
        "failed": 1,
        "by_role": {
            "optimizer": {"calls": 2, "succeeded": 2, "failed": 0},
            "auditor": {"calls": 1, "succeeded": 0, "failed": 1},
        },
        "sandboxes_used": ["native", "none"],
    }

    verify_res = verify_run("run-inspect", agenv_home=agenv_home)
    assert verify_res.ok is True
    post_summary = inspect_run("run-inspect", agenv_home=agenv_home)
    assert post_summary["status"] == "COMPLETED"
    assert post_summary["verification"] == {
        "status": "PASS",
        "ok": True,
        "tampered_files_count": 0,
        "verify_returncode": 0,
    }

    judge = Path(state.workspace_dir) / "bench" / "judge.py"
    judge.write_text("TAMPERED = True\n", encoding="utf-8")
    tamper_res = verify_run("run-inspect", agenv_home=agenv_home)
    assert tamper_res.status == "FAIL_TAMPERED"
    tamper_summary = inspect_run("run-inspect", agenv_home=agenv_home)
    assert tamper_summary["status"] == "FAILED"
    assert tamper_summary["verification"] == {
        "status": "FAIL_TAMPERED",
        "ok": False,
        "tampered_files_count": 1,
        "verify_returncode": None,
    }

    finish_run("run-inspect", agenv_home=agenv_home, cleanup=True)
