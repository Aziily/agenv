"""Comprehensive runtime isolation, bwrap sandbox, freeze/verify, and cleanup tests."""

from __future__ import annotations

import json
import os
import stat
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from agenv.errors import AgenvError, RunStateError, SandboxError
from agenv.fidelity import build_freeze_manifest, compute_sha256, verify_freeze_manifest
from agenv.paths import get_envs_dir, get_runs_dir
from agenv.runner import (
    create_run,
    exec_in_run,
    finish_run,
    freeze_run,
    load_run_state,
    save_run_state,
    verify_run,
)
from agenv.sandbox import build_bwrap_command, build_docker_command, run_in_sandbox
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
from agenv.workspace import capture_git_diff, cleanup_workspace, prepare_workspace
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
    sandbox: str = "bwrap",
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
system_bins = ["git", "bwrap"]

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

    # Mutate workspace and add an untracked file; original repo must remain untouched.
    (ws / "src" / "app.py").write_text("def value() -> int:\n    return 2\n", encoding="utf-8")
    (ws / "new_helper.py").write_text("TOKEN = 'sk-secret1234567890abcd'\n", encoding="utf-8")

    assert _git(repo, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == "main"
    assert _git(repo, "status", "--porcelain").stdout.strip() == ""
    assert "return 1" in (repo / "src" / "app.py").read_text(encoding="utf-8")

    # Capture git diff with redaction and untracked summary.
    diff_path = capture_git_diff(ws, run_dir / "diff.patch")
    assert diff_path is not None and diff_path.is_file()
    diff_text = diff_path.read_text(encoding="utf-8")
    assert "+    return 2" in diff_text
    assert "new_helper.py" in diff_text

    # Cleanup must remove worktree and branch while leaving original repo completely clean.
    cleanup_workspace(repo, ws, "git-worktree", branch)
    assert not ws.exists()
    assert _git(repo, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == "main"
    assert _git(repo, "status", "--porcelain").stdout.strip() == ""
    branches = _git(repo, "branch", "--list", branch).stdout.strip()
    assert branches == ""
    worktrees = _git(repo, "worktree", "list", "--porcelain").stdout
    assert str(ws) not in worktrees


def test_workspace_ro_snapshot_and_dedicated_dir(tmp_path: Path) -> None:
    repo = _init_sample_repo(tmp_path)

    snap_ws, snap_branch = prepare_workspace(repo, tmp_path / "snap-run", "ro-snapshot", "s1")
    assert snap_branch is None
    assert (snap_ws / "src" / "app.py").is_file()
    cleanup_workspace(repo, snap_ws, "ro-snapshot", None)
    assert not snap_ws.exists()

    ded_ws, ded_branch = prepare_workspace(repo, tmp_path / "ded-run", "dedicated-dir", "d1")
    assert ded_branch is None
    assert ded_ws.is_dir()
    assert list(ded_ws.iterdir()) == []
    cleanup_workspace(repo, ded_ws, "dedicated-dir", None)
    assert not ded_ws.exists()

    # Non-git directory fails git-worktree mode cleanly.
    plain_dir = tmp_path / "not-a-git-repo"
    plain_dir.mkdir()
    with pytest.raises(AgenvError, match="not a git repository"):
        prepare_workspace(plain_dir, tmp_path / "bad-run", "git-worktree", "bad")


def test_bwrap_readonly_hidden_and_tmp_workspace_isolation(tmp_path: Path) -> None:
    # Ensure workspace is under /tmp (standard pytest tmp_path on Linux).
    assert str(tmp_path.resolve()).startswith("/tmp")

    ws = tmp_path / "ws"
    (ws / "bench").mkdir(parents=True)
    (ws / "bench" / "judge.py").write_text("EXPECTED = 2\n", encoding="utf-8")
    (ws / "contract.py").write_text("assert True\n", encoding="utf-8")
    (ws / "secret_dir").mkdir()
    (ws / "secret_dir" / "notes.md").write_text("TOP_SECRET_DIR\n", encoding="utf-8")
    (ws / "secret_file.txt").write_text("TOP_SECRET_FILE\n", encoding="utf-8")

    # Sibling file under /tmp outside workspace must be hidden by --tmpfs /tmp.
    sibling_tmp = tmp_path / "host_sibling_secret.txt"
    sibling_tmp.write_text("HOST_TMP_SECRET\n", encoding="utf-8")

    common = {
        "workspace_dir": ws,
        "sandbox": "bwrap",
        "readonly_paths": ["bench", "contract.py"],
        "hidden_paths": ["secret_dir", "secret_file.txt"],
    }

    # 1. Normal workspace writes work even though ws is under /tmp.
    rw_proc = run_in_sandbox(
        ["sh", "-c", "echo ok > writable.txt && cat writable.txt"],
        **common,
    )
    assert rw_proc.returncode == 0, rw_proc.stderr
    assert rw_proc.stdout.strip() == "ok"
    assert (ws / "writable.txt").read_text(encoding="utf-8").strip() == "ok"

    # 2. Writes to readonly directory must fail with Read-only file system.
    ro_dir_proc = run_in_sandbox(
        ["sh", "-c", "echo evil > bench/tamper.py"],
        **common,
    )
    assert ro_dir_proc.returncode != 0
    assert "Read-only file system" in ro_dir_proc.stderr
    assert not (ws / "bench" / "tamper.py").exists()

    # 3. Writes to readonly file must fail with Read-only file system.
    ro_file_proc = run_in_sandbox(
        ["sh", "-c", "echo evil >> contract.py"],
        **common,
    )
    assert ro_file_proc.returncode != 0
    assert "Read-only file system" in ro_file_proc.stderr
    assert (ws / "contract.py").read_text(encoding="utf-8") == "assert True\n"

    # 4. Hidden directory contents are completely invisible.
    hid_dir_proc = run_in_sandbox(
        ["test", "-e", "secret_dir/notes.md"],
        **common,
    )
    assert hid_dir_proc.returncode != 0

    # 5. Hidden file cannot be read and never leaks contents.
    hid_file_proc = run_in_sandbox(
        ["cat", "secret_file.txt"],
        **common,
    )
    assert "TOP_SECRET_FILE" not in hid_file_proc.stdout
    assert hid_file_proc.returncode != 0

    # 6. Unrelated /tmp files outside workspace are invisible.
    sibling_proc = run_in_sandbox(
        ["test", "-e", str(sibling_tmp)],
        **common,
    )
    assert sibling_proc.returncode != 0


def test_bwrap_git_worktree_ro_gitdir_visibility_and_write_protection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert str(tmp_path.resolve()).startswith("/tmp")
    repo = _init_sample_repo(tmp_path, name="target-repo")
    run_dir = tmp_path / "wt-run"
    ws, branch = prepare_workspace(repo, run_dir, "git-worktree", "wt-bwrap")

    try:
        # Modify a tracked file inside the worktree so git diff is non-empty.
        (ws / "src" / "app.py").write_text(
            "def value() -> int:\n    return 42\n",
            encoding="utf-8",
        )

        # 1. git status, git diff, and git log succeed inside bwrap even under /tmp!
        status_proc = run_in_sandbox(["git", "status"], workspace_dir=ws, sandbox="bwrap")
        assert status_proc.returncode == 0, status_proc.stderr
        assert "src/app.py" in status_proc.stdout

        diff_proc = run_in_sandbox(["git", "diff"], workspace_dir=ws, sandbox="bwrap")
        assert diff_proc.returncode == 0, diff_proc.stderr
        assert "+    return 42" in diff_proc.stdout

        log_proc = run_in_sandbox(["git", "log", "-n", "1"], workspace_dir=ws, sandbox="bwrap")
        assert log_proc.returncode == 0, log_proc.stderr
        assert "initial commit" in log_proc.stdout

        # 2. Target repo's .git MUST be strictly read-only (--ro-bind): writing fails!
        target_dot_git = (repo / ".git").resolve()
        pwn_path = target_dot_git / "pwned"
        write_proc = run_in_sandbox(
            ["sh", "-c", f"echo evil > '{pwn_path}'"],
            workspace_dir=ws,
            sandbox="bwrap",
        )
        assert write_proc.returncode != 0
        assert "Read-only file system" in write_proc.stderr
        assert not pwn_path.exists()

        # 3. Target repo's working tree files under /tmp remain hidden by --tmpfs /tmp!
        repo_leak = run_in_sandbox(
            ["test", "-e", str(repo / "src" / "app.py")],
            workspace_dir=ws,
            sandbox="bwrap",
        )
        assert repo_leak.returncode != 0

        # 4. Relative gitdir pointer also works cleanly.
        rel_gitdir = os.path.relpath(target_dot_git / "worktrees" / ws.name, ws)
        (ws / ".git").write_text(f"gitdir: {rel_gitdir}\n", encoding="utf-8")
        rel_diff = run_in_sandbox(["git", "diff"], workspace_dir=ws, sandbox="bwrap")
        assert rel_diff.returncode == 0, rel_diff.stderr
        assert "+    return 42" in rel_diff.stdout

        # 5. Symlink escape into a sensitive host dotdir is refused (never mounted).
        fake_home = tmp_path / "fake-home"
        fake_ssh = fake_home / ".ssh" / ".git"
        fake_ssh.mkdir(parents=True)
        (fake_ssh / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
        monkeypatch.setenv("HOME", str(fake_home))

        malicious_ws = tmp_path / "malicious-ws"
        malicious_ws.mkdir()
        (malicious_ws / ".git").write_text(f"gitdir: {fake_ssh}\n", encoding="utf-8")
        cmd = build_bwrap_command(
            ["true"],
            workspace_dir=malicious_ws,
            readonly_paths=[],
            hidden_paths=[],
        )
        assert str(fake_ssh) not in cmd
    finally:
        cleanup_workspace(repo, ws, "git-worktree", branch)


def test_bwrap_worktree_git_pinning_ws_dot_git_ro_and_exec_in_run(tmp_path: Path) -> None:
    agenv_home = tmp_path / "agenv-home"
    target_repo = _init_sample_repo(tmp_path, name="target-repo")
    unrelated_repo = _init_sample_repo(tmp_path, name="unrelated-repo")
    recipe, recipe_path = _write_recipe_toml(tmp_path / "recipe", name="git-pin-agent")

    state = create_run(recipe, recipe_path, target_repo, agenv_home=agenv_home, run_id="run-pin")
    ws = Path(state.workspace_dir)
    target_dot_git = (target_repo / ".git").resolve()
    unrelated_dot_git = (unrelated_repo / ".git").resolve()

    try:
        # 1. Legitimate git status succeeds inside exec_in_run (pinned to target_repo/.git).
        status_res = exec_in_run("run-pin", ["git", "status"], agenv_home=agenv_home)
        assert status_res["returncode"] == 0, status_res["stderr"]

        # 2. Attempting to overwrite <ws>/.git from inside bwrap fails with Read-only file system!
        original_dot_git_text = (ws / ".git").read_text(encoding="utf-8")
        tamper_res = exec_in_run(
            "run-pin",
            ["sh", "-c", f"echo 'gitdir: {unrelated_dot_git}' > .git"],
            agenv_home=agenv_home,
        )
        assert tamper_res["returncode"] != 0
        assert "Read-only file system" in tamper_res["stderr"]
        assert (ws / ".git").read_text(encoding="utf-8") == original_dot_git_text

        # 3. Overlapping extra_rw_paths refuses worktree .git ro-bind (no later --bind shadow).
        cmd_overlap = build_bwrap_command(
            ["true"],
            workspace_dir=ws,
            readonly_paths=[],
            hidden_paths=[],
            extra_rw_paths=[target_repo],
            allowed_git_root=target_dot_git,
        )
        assert str(target_dot_git) not in cmd_overlap

        # 4. Intermediate symlink ancestor is refused (has_symlink_ancestor check).
        sym_parent = tmp_path / "sym-parent"
        sym_parent.symlink_to(target_repo)
        (ws / ".git").write_text(
            f"gitdir: {sym_parent / '.git' / 'worktrees' / ws.name}\n",
            encoding="utf-8",
        )
        cmd_sym = build_bwrap_command(
            ["true"],
            workspace_dir=ws,
            readonly_paths=[],
            hidden_paths=[],
            allowed_git_root=target_dot_git,
        )
        assert str(target_dot_git) not in cmd_sym

        # 5. Overwriting <ws>/.git to point to /tmp/unrelated-repo/.git is REFUSED when
        # allowed_git_root is set AND via real exec_in_run!
        (ws / ".git").write_text(f"gitdir: {unrelated_dot_git}\n", encoding="utf-8")
        cmd_hijack = build_bwrap_command(
            ["true"],
            workspace_dir=ws,
            readonly_paths=[],
            hidden_paths=[],
            allowed_git_root=target_dot_git,
        )
        assert str(unrelated_dot_git) not in cmd_hijack

        hijack_exec = exec_in_run(
            "run-pin",
            ["test", "-e", str(unrelated_dot_git / "HEAD")],
            agenv_home=agenv_home,
        )
        assert hijack_exec["returncode"] != 0
    finally:
        # Restore valid pointer before cleanup_workspace runs git worktree remove.
        (ws / ".git").write_text(
            f"gitdir: {target_dot_git / 'worktrees' / ws.name}\n",
            encoding="utf-8",
        )
        finish_run("run-pin", agenv_home=agenv_home, cleanup=True)


def test_bwrap_overridden_home_still_protects_real_passwd_home(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_passwd_home = tmp_path / "real-passwd-home"
    (real_passwd_home / ".ssh").mkdir(parents=True)
    (real_passwd_home / ".ssh" / "id_rsa").write_text("REAL_SSH_PRIVATE_KEY\n", encoding="utf-8")
    (real_passwd_home / ".ssh" / ".git").mkdir(parents=True)
    (real_passwd_home / ".ssh" / ".git" / "HEAD").write_text(
        "ref: refs/heads/main\n", encoding="utf-8"
    )
    (real_passwd_home / ".claude").mkdir(parents=True)
    (real_passwd_home / ".claude" / "creds.json").write_text("REAL_CLAUDE_KEY\n", encoding="utf-8")
    (real_passwd_home / ".claude" / ".git").mkdir(parents=True)
    (real_passwd_home / ".claude" / ".git" / "HEAD").write_text(
        "ref: refs/heads/main\n", encoding="utf-8"
    )

    override_home = tmp_path / "override-home"
    (override_home / ".claude").mkdir(parents=True)
    (override_home / ".claude" / "override.json").write_text("OVERRIDE_KEY\n", encoding="utf-8")

    monkeypatch.setenv("HOME", str(override_home))
    monkeypatch.setattr(
        "agenv.sandbox.pwd.getpwuid",
        lambda _uid: SimpleNamespace(pw_dir=str(real_passwd_home)),
    )

    ws = tmp_path / "ws"
    ws.mkdir()

    # 1. Both real passwd home's .ssh/.claude and overridden $HOME's .claude are hidden via --tmpfs.
    cmd = build_bwrap_command(["true"], workspace_dir=ws, readonly_paths=[], hidden_paths=[])
    tmpfs_targets = [cmd[i + 1] for i in range(len(cmd) - 1) if cmd[i] == "--tmpfs"]
    assert str((real_passwd_home / ".ssh").resolve()) in tmpfs_targets
    assert str((real_passwd_home / ".claude").resolve()) in tmpfs_targets
    assert str((override_home / ".claude").resolve()) in tmpfs_targets

    # 2. Worktree .git pointing into real passwd home's .ssh/.git or .claude/.git is refused!
    for evil_gitdir in (real_passwd_home / ".ssh" / ".git", real_passwd_home / ".claude" / ".git"):
        (ws / ".git").write_text(f"gitdir: {evil_gitdir}\n", encoding="utf-8")
        cmd_evil = build_bwrap_command(
            ["true"],
            workspace_dir=ws,
            readonly_paths=[],
            hidden_paths=[],
        )
        assert str(evil_gitdir.resolve()) not in cmd_evil

    # 3. Real bwrap execution cannot read files under real passwd home's .ssh or .claude.
    ssh_key_path = str(real_passwd_home / ".ssh" / "id_rsa")
    claude_creds_path = str(real_passwd_home / ".claude" / "creds.json")
    probe = run_in_sandbox(
        [
            "python3",
            "-c",
            (
                "import pathlib\n"
                f"assert not pathlib.Path({ssh_key_path!r}).exists()\n"
                f"assert not pathlib.Path({claude_creds_path!r}).exists()\n"
                "print('PASSWD_HOME_PROTECTED')\n"
            ),
        ],
        workspace_dir=ws,
        sandbox="bwrap",
    )
    assert probe.returncode == 0, probe.stderr
    assert probe.stdout.strip() == "PASSWD_HOME_PROTECTED"


def test_docker_worktree_git_ro_binds_and_pinning_parity(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("agenv.sandbox.shutil.which", lambda name: f"/usr/bin/{name}")

    target_repo = _init_sample_repo(tmp_path, name="docker-target-repo")
    unrelated_repo = _init_sample_repo(tmp_path, name="docker-unrelated-repo")
    run_dir = tmp_path / "docker-wt-run"
    ws, branch = prepare_workspace(target_repo, run_dir, "git-worktree", "wt-docker")
    target_dot_git = (target_repo / ".git").resolve()
    unrelated_dot_git = (unrelated_repo / ".git").resolve()

    try:
        cmd = build_docker_command(
            ["git", "status"],
            workspace_dir=ws,
            readonly_paths=[],
            hidden_paths=[],
            allowed_git_root=target_dot_git,
        )
        target_git_mount = f"{target_dot_git}:{target_dot_git}:ro"
        ws_rw_mount = f"{ws.resolve()}:{ws.resolve()}:rw"
        ws_dot_git_mount = f"{(ws / '.git').resolve()}:{(ws / '.git').resolve()}:ro"

        assert target_git_mount in cmd
        assert ws_rw_mount in cmd
        assert ws_dot_git_mount in cmd
        assert cmd.index(target_git_mount) < cmd.index(ws_rw_mount) < cmd.index(ws_dot_git_mount)

        # Overwriting <ws>/.git to an unrelated repo is refused when allowed_git_root is pinned.
        (ws / ".git").write_text(f"gitdir: {unrelated_dot_git}\n", encoding="utf-8")
        cmd_hijack = build_docker_command(
            ["git", "status"],
            workspace_dir=ws,
            readonly_paths=[],
            hidden_paths=[],
            allowed_git_root=target_dot_git,
        )
        assert f"{unrelated_dot_git}:{unrelated_dot_git}:ro" not in cmd_hijack
        assert ws_dot_git_mount in cmd_hijack
    finally:
        (ws / ".git").write_text(
            f"gitdir: {target_dot_git / 'worktrees' / ws.name}\n",
            encoding="utf-8",
        )
        cleanup_workspace(target_repo, ws, "git-worktree", branch)


def test_bwrap_fail_closed_and_gpu_flags(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ws = tmp_path / "ws"
    (ws / "hidden_dir").mkdir(parents=True)

    # Normal build includes --unshare-pid; gpu_passthrough=True omits --unshare-pid.
    cmd_cpu = build_bwrap_command(
        ["true"],
        workspace_dir=ws,
        readonly_paths=[],
        hidden_paths=[],
        gpu_passthrough=False,
    )
    assert "--unshare-pid" in cmd_cpu

    cmd_gpu = build_bwrap_command(
        ["true"],
        workspace_dir=ws,
        readonly_paths=[],
        hidden_paths=[],
        gpu_passthrough=True,
    )
    assert "--unshare-pid" not in cmd_gpu

    # Refuses exposing /tmp or any parent of a hidden path.
    with pytest.raises(SandboxError, match="/tmp"):
        build_bwrap_command(
            ["true"],
            workspace_dir=ws,
            readonly_paths=[],
            hidden_paths=[],
            extra_expose_paths=["/tmp"],
        )

    with pytest.raises(SandboxError, match="parent of hidden path"):
        build_bwrap_command(
            ["true"],
            workspace_dir=ws,
            readonly_paths=[],
            hidden_paths=["hidden_dir"],
            extra_expose_paths=[str(ws)],
        )

    # Docker sandbox mode fails closed when the target image is unavailable locally
    # (or when the Docker daemon/binary is missing) and NEVER degrades to sandbox="none".
    with pytest.raises(SandboxError, match="Docker"):
        run_in_sandbox(
            ["true"],
            workspace_dir=ws,
            sandbox="docker",
            docker_image="agenv-nonexistent-image:0.0.0",
        )

    # Missing docker/bwrap binaries raise SandboxError and NEVER degrade to sandbox="none".
    monkeypatch.setattr("agenv.sandbox.shutil.which", lambda _name: None)
    with pytest.raises(SandboxError, match="Docker"):
        run_in_sandbox(["true"], workspace_dir=ws, sandbox="docker")
    with pytest.raises(SandboxError, match="bwrap"):
        run_in_sandbox(["true"], workspace_dir=ws, sandbox="bwrap")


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

    # --- Case 1: PASS (valid refactor + intact protected files + pre_verify_hook) ---
    state_pass = create_run(
        recipe,
        recipe_path,
        repo,
        agenv_home=agenv_home,
        run_id="run-pass",
    )
    assert state_pass.status == RunStatus.PREPARED
    manifest = freeze_run(
        "run-pass",
        agenv_home=agenv_home,
        extra_protect=["bench"],
        extra_hide=["secret_file.txt"],
    )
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
    # src/app.py still returns 1, so tests/test_contract.py fails AssertionError.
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

    # Run shim inside bwrap (even though AGENV_HOME is under /tmp!).
    out = exec_in_run(
        "run-exec",
        ["demo-shim", "hello"],
        agenv_home=agenv_home,
        role_id="optimizer",
    )
    assert out["returncode"] == 0, out["stderr"]
    assert out["stdout"].strip() == "SHIM_OK:hello"
    assert load_run_state("run-exec", agenv_home=agenv_home).status == RunStatus.RUNNING

    # Role-level readonly_paths blocks writing tests/test_contract.py.
    ro_out = exec_in_run(
        "run-exec",
        ["sh", "-c", "echo bad >> tests/test_contract.py"],
        agenv_home=agenv_home,
        role_id="optimizer",
    )
    assert ro_out["returncode"] != 0
    assert "Read-only file system" in ro_out["stderr"]

    # Role-level hidden_paths blocks reading secret_file.txt.
    hid_out = exec_in_run(
        "run-exec",
        ["cat", "secret_file.txt"],
        agenv_home=agenv_home,
        role_id="optimizer",
    )
    assert hid_out["returncode"] != 0
    assert "CANARY_SECRET_FILE_CONTENT" not in hid_out["stdout"]

    # Role with readonly=True blocks writing anywhere in workspace.
    auditor_out = exec_in_run(
        "run-exec",
        ["sh", "-c", "echo nope > src/app.py"],
        agenv_home=agenv_home,
        role_id="auditor",
    )
    assert auditor_out["returncode"] != 0
    assert "Read-only file system" in auditor_out["stderr"]

    # Unknown role raises RunStateError.
    with pytest.raises(RunStateError, match="not found"):
        exec_in_run("run-exec", ["true"], agenv_home=agenv_home, role_id="nonexistent")


def test_finish_run_kills_pid_cleans_files_and_worktree(tmp_path: Path) -> None:
    agenv_home = tmp_path / "agenv-home"
    repo = _init_sample_repo(tmp_path)
    cleanup_marker = tmp_path / "cleanup_ran.txt"

    # Prepare a shim invoked by cleanup_command to verify shims/ is on PATH during finish_run.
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

    # Simulate generated Claude & Agy native subagent files + MCP config.
    claude_agent = repo / ".claude" / "agents" / "agenv-cleanup-agent-worker.md"
    claude_agent.parent.mkdir(parents=True, exist_ok=True)
    claude_agent.write_text("# temp claude agent\n", encoding="utf-8")

    agy_agent = repo / ".agents" / "agents" / "agenv-cleanup-agent-worker" / "agent.md"
    agy_agent.parent.mkdir(parents=True, exist_ok=True)
    agy_agent.write_text("# temp agy agent\n", encoding="utf-8")

    mcp_cfg = get_runs_dir(agenv_home) / "run-clean" / "mcp.json"
    mcp_cfg.write_text("{}\n", encoding="utf-8")

    # Spawn a real background sleep process to verify SIGTERM/SIGKILL termination.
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

        # Verify background process is dead.
        with pytest.raises(ProcessLookupError):
            os.kill(bg_proc.pid, 0)

        # Verify generated files, MCP config, empty harness dirs, and worktree are all gone.
        assert not claude_agent.exists()
        assert not (repo / ".claude" / "agents").exists()
        assert not (repo / ".claude").exists()
        assert not agy_agent.exists()
        assert not (repo / ".agents" / "agents").exists()
        assert not (repo / ".agents").exists()
        assert not mcp_cfg.exists()
        assert not Path(state.workspace_dir).exists()

        # Target repo git status and branch are clean.
        assert _git(repo, "status", "--porcelain").stdout.strip() == ""
        assert _git(repo, "branch", "--list", state.worktree_branch or "").stdout.strip() == ""

        # State transitioned to CLEANED and rejects further exec/verify.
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

    # Unused imports smoke check on schema types
    recipe = Recipe(
        agent=AgentMeta(name="direct-check", description="desc"),
        runtime=RuntimeSpec(),
        isolation=IsolationSpec(),
        fidelity=FidelitySpec(),
        roles=[RoleSpec(id="w", prompt_source="inline://hi")],
    )
    assert recipe.agent.name == "direct-check"


def test_nested_hidden_paths_skipped_in_bwrap_and_docker(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws = tmp_path / "ws"
    (ws / "secret_dir" / "sub").mkdir(parents=True)
    (ws / "secret_dir" / "nested.txt").write_text("SECRET_1\n", encoding="utf-8")
    (ws / "secret_dir" / "sub" / "deep.txt").write_text("SECRET_2\n", encoding="utf-8")

    hidden = ["secret_dir", "secret_dir/nested.txt", "secret_dir/sub/deep.txt"]

    # 1. bwrap command only mounts --tmpfs on secret_dir, never --ro-bind /dev/null on children.
    bwrap_cmd = build_bwrap_command(
        ["true"],
        workspace_dir=ws,
        readonly_paths=[],
        hidden_paths=hidden,
    )
    assert str((ws / "secret_dir").resolve()) in bwrap_cmd
    assert str((ws / "secret_dir" / "nested.txt").resolve()) not in bwrap_cmd
    assert str((ws / "secret_dir" / "sub" / "deep.txt").resolve()) not in bwrap_cmd

    # Real bwrap execution sees secret_dir as completely empty (no ghost filenames created).
    proc = run_in_sandbox(
        ["python3", "-c", "import os; print(os.listdir('secret_dir'))"],
        workspace_dir=ws,
        sandbox="bwrap",
        hidden_paths=hidden,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "[]"

    # 2. Docker command also skips deeper children under already-hidden tmpfs directories.
    monkeypatch.setattr("agenv.sandbox.shutil.which", lambda name: f"/usr/bin/{name}")
    docker_cmd = build_docker_command(
        ["true"],
        workspace_dir=ws,
        readonly_paths=[],
        hidden_paths=hidden,
    )
    assert str((ws / "secret_dir").resolve()) in docker_cmd
    assert f"/dev/null:{(ws / 'secret_dir' / 'nested.txt').resolve()}:ro" not in docker_cmd
    assert f"/dev/null:{(ws / 'secret_dir' / 'sub' / 'deep.txt').resolve()}:ro" not in docker_cmd


def test_docker_user_flag_and_env_filtering_preserves_docker_cli_vars(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()

    monkeypatch.setattr("agenv.sandbox.shutil.which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setenv("DOCKER_HOST", "unix:///run/user/1000/docker.sock")
    monkeypatch.setenv("DOCKER_CONFIG", "/tmp/custom-docker-cfg")
    monkeypatch.setenv("DOCKER_TLS_VERIFY", "1")
    monkeypatch.setenv("DOCKER_CERT_PATH", "/tmp/custom-docker-certs")

    cmd = build_docker_command(["true"], workspace_dir=ws, readonly_paths=[], hidden_paths=[])
    assert "--user" in cmd
    assert cmd[cmd.index("--user") + 1] == f"{os.getuid()}:{os.getgid()}"

    captured: list[tuple[list[str], dict[str, str] | None]] = []

    def _fake_run(
        argv: list[str],
        **kwargs: object,
    ) -> subprocess.CompletedProcess[str]:
        env_arg = kwargs.get("env")
        captured.append((list(argv), dict(env_arg) if isinstance(env_arg, dict) else None))
        if argv[1:3] == ["info", "--format"]:
            return subprocess.CompletedProcess(argv, 0, "29.0.0\n", "")
        if argv[1:3] == ["image", "inspect"]:
            return subprocess.CompletedProcess(argv, 0, "[]\n", "")
        return subprocess.CompletedProcess(argv, 0, "OK\n", "")

    monkeypatch.setattr("agenv.sandbox.subprocess.run", _fake_run)

    caller_env = {
        "PATH": "/host/venv/bin:/usr/bin",
        "HOME": "/home/hostuser",
        "VIRTUAL_ENV": "/host/venv",
        "PYTHONPATH": "/host/src",
        "AGENV_RUN_ID": "run-docker-env",
        "CUSTOM_SAFE_VAR": "hello",
    }
    proc = run_in_sandbox(
        ["python3", "-c", "print('ok')"],
        workspace_dir=ws,
        sandbox="docker",
        env=caller_env,
    )
    assert proc.returncode == 0

    run_argv, run_sub_env = captured[-1]
    assert run_argv[1] == "run"
    # Extract all `-e KEY` pairs before the image name.
    forwarded_keys = [
        run_argv[idx + 1] for idx in range(len(run_argv) - 1) if run_argv[idx] == "-e"
    ]
    assert "AGENV_RUN_ID" in forwarded_keys
    assert "CUSTOM_SAFE_VAR" in forwarded_keys
    for forbidden_in_container in (
        "PATH",
        "HOME",
        "VIRTUAL_ENV",
        "PYTHONPATH",
        "DOCKER_HOST",
        "DOCKER_CONFIG",
        "DOCKER_TLS_VERIFY",
        "DOCKER_CERT_PATH",
    ):
        assert forbidden_in_container not in forwarded_keys

    # Docker CLI's own subprocess env MUST preserve DOCKER_* vars from os.environ.
    assert run_sub_env is not None
    assert run_sub_env["DOCKER_HOST"] == "unix:///run/user/1000/docker.sock"
    assert run_sub_env["DOCKER_CONFIG"] == "/tmp/custom-docker-cfg"
    assert run_sub_env["DOCKER_TLS_VERIFY"] == "1"
    assert run_sub_env["DOCKER_CERT_PATH"] == "/tmp/custom-docker-certs"


def test_worktree_of_worktree_resolve_allowed_git_root_and_exec_in_run(tmp_path: Path) -> None:
    from agenv.runner import resolve_allowed_git_root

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

        # Common .git must still be strictly read-only inside bwrap.
        pwn = (main_repo / ".git").resolve() / "pwned"
        ro_res = exec_in_run(
            "run-wtwt",
            ["sh", "-c", f"echo nope > '{pwn}'"],
            agenv_home=agenv_home,
        )
        assert ro_res["returncode"] != 0
        assert "Read-only file system" in ro_res["stderr"]
        assert not pwn.exists()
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

    # 1. Pre-existing .mcp.json with user's own server -> must be restored, NOT deleted!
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

    # 2. Newly-created .agents/mcp_config.json -> must be unlinked AND empty .agents/ pruned!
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

    # First finish_run restores both cleanly and prunes empty .agents/.
    summary = finish_run("run-mcp-finish", agenv_home=agenv_home, cleanup=True)
    assert summary["status"] == "CLEANED"
    assert str(new_agy_mcp) in summary["removed_files"]
    assert not new_agy_mcp.exists()
    assert not (repo / ".agents").exists()
    assert existing_mcp.is_file()
    restored_doc = json.loads(existing_mcp.read_text(encoding="utf-8"))
    assert restored_doc == {"mcpServers": {"user_srv": {"command": "echo", "args": ["keep"]}}}

    # Second finish_run call is idempotent and leaves user's .mcp.json intact.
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

    # Directory symlink inside protected dir is also rejected.
    (ws / "bench" / "link.py").unlink()
    outside_dir = tmp_path / "outside-dir"
    outside_dir.mkdir()
    (ws / "bench" / "symdir").symlink_to(outside_dir)

    with pytest.raises(TamperDetectedError, match="symlinks"):
        build_freeze_manifest(ws, globs=[], protected_dirs=["bench"])


def test_bwrap_and_docker_mask_sibling_mcp_restore_secret_backups(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import tempfile

    # Use a directory under /var/tmp (outside /tmp) so --tmpfs /tmp does NOT mask it;
    # this faithfully reproduces default AGENV_HOME=~/.agenv/runs/<run_id>/workspace.
    with tempfile.TemporaryDirectory(dir="/var/tmp", prefix="agenv-bwrap-secret-") as raw_root:
        run_dir = Path(raw_root) / "run-secret-mask"
        ws = run_dir / "workspace"
        ws.mkdir(parents=True)

        control_file = run_dir / "control.txt"
        control_file.write_text("UNMASKED_CONTROL", encoding="utf-8")

        secret_files = {
            "runner-env.json": '{"DEEPSEEK_API_KEY": "sk-runnersecret1234567890"}\n',
            "agy_mcp_restore.json": (
                '{"previous_servers": {"s": {"key": "sk-agysecret1234567890"}}}\n'
            ),
            "claude_mcp_restore.json": (
                '{"previous_servers": {"s": {"key": "sk-claudesecret1234567890"}}}\n'
            ),
            "codex_mcp_restore.json": '{"config_path": "/repo/.codex/config.toml"}\n',
            "codex_mcp_previous_sections.toml": 'API_KEY = "sk-codexsecret1234567890"\n',
        }
        created_paths: dict[str, Path] = {}
        for fname, content in secret_files.items():
            p = run_dir / fname
            p.write_text(content, encoding="utf-8")
            os.chmod(p, 0o600)
            created_paths[fname] = p

        # 1. build_bwrap_command() must mask every sibling secret file with --ro-bind /dev/null.
        bwrap_cmd = build_bwrap_command(
            ["true"],
            workspace_dir=ws,
            readonly_paths=[],
            hidden_paths=[],
        )
        for fname, secret_path in created_paths.items():
            found_mask = any(
                bwrap_cmd[i : i + 3] == ["--ro-bind", "/dev/null", str(secret_path)]
                for i in range(len(bwrap_cmd) - 2)
            )
            assert found_mask, f"Expected --ro-bind /dev/null for {fname} in bwrap_cmd: {bwrap_cmd}"

        # 2. Both bwrap and docker must refuse exposing any of these files in extra_expose_paths.
        for secret_path in created_paths.values():
            with pytest.raises(SandboxError, match="secret|hidden"):
                build_bwrap_command(
                    ["true"],
                    workspace_dir=ws,
                    readonly_paths=[],
                    hidden_paths=[],
                    extra_expose_paths=[str(secret_path)],
                )
            with pytest.raises(SandboxError, match="secret|hidden"):
                build_bwrap_command(
                    ["true"],
                    workspace_dir=ws,
                    readonly_paths=[],
                    hidden_paths=[],
                    extra_rw_paths=[secret_path],
                )

        # Also verify Docker refuses them (mocking docker binary lookup).
        monkeypatch.setattr(
            "agenv.sandbox.shutil.which",
            lambda name: "/usr/bin/docker" if name == "docker" else None,
        )
        for secret_path in created_paths.values():
            with pytest.raises(SandboxError, match="secret|hidden"):
                build_docker_command(
                    ["true"],
                    workspace_dir=ws,
                    readonly_paths=[],
                    hidden_paths=[],
                    extra_expose_paths=[str(secret_path)],
                )

        # Restore real shutil.which before executing real bwrap.
        monkeypatch.undo()

        # 3. Real bwrap execution: control sibling IS visible (proving /var/tmp is not masked
        # by --tmpfs /tmp), while every sibling secret file is overlaid with /dev/null (char
        # device returning 0 bytes or EACCES on nodev mounts — never the plaintext secret).
        check_script = (
            "import pathlib, stat, sys\n"
            "ctrl = pathlib.Path(sys.argv[1])\n"
            "assert ctrl.read_text() == 'UNMASKED_CONTROL'\n"
            "for raw in sys.argv[2:]:\n"
            "    p = pathlib.Path(raw)\n"
            "    assert stat.S_ISCHR(p.stat().st_mode), f'Not masked with /dev/null: {raw}'\n"
            "    try:\n"
            "        data = p.read_bytes()\n"
            "        assert data == b'', f'Secret leaked from {raw}: {data!r}'\n"
            "    except PermissionError:\n"
            "        pass\n"
            "print('ALL_MASKED_OK')\n"
        )
        proc = run_in_sandbox(
            [
                "python3",
                "-c",
                check_script,
                str(control_file),
                *(str(p) for p in created_paths.values()),
            ],
            workspace_dir=ws,
            sandbox="bwrap",
        )
        assert proc.returncode == 0, f"stdout={proc.stdout!r} stderr={proc.stderr!r}"
        assert "ALL_MASKED_OK" in proc.stdout


