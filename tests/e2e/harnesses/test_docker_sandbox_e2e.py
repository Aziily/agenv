"""Real live `sandbox="docker"` E2E isolation verification against python:3.12-slim.

Exercises BOTH `run_in_sandbox(..., sandbox="docker")` and
`exec_in_run(..., sandbox_override="docker")` against a real Docker container (no mocks) and proves:
  1. Writable workspace edits succeed and files are owned by host `uid:gid` (NOT root).
  2. Writes to `readonly_paths` (dir and file) fail with Read-only file system.
  3. Reading `hidden_paths` (dir and file) yields empty dir / 0-byte `/dev/null` (zero leak).
  4. Sibling 0600 secret files (`runner-env.json`, `agy_mcp_restore.json`) in `ws.parent`
     are NOT readable inside the container.
  5. Host `DEEPSEEK_API_KEY` is NOT leaked into container `os.environ`.
  6. `git-worktree` `.git` pointer and target repo `.git` work read-only (`HEAD` readable,
     writing `<ws>/.git` and `<target_repo>/.git/pwned` both fail with Read-only file system).
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from agenv.paths import get_runs_dir
from agenv.runner import create_run, exec_in_run, finish_run, inspect_run
from agenv.sandbox import DEFAULT_DOCKER_IMAGE, run_in_sandbox
from agenv.schema import Recipe, load_recipe
from tests.helpers.git import git as _git


def _docker_available() -> bool:
    """Return True iff the `docker` CLI is installed and the Docker daemon responds."""
    if shutil.which("docker") is None:
        return False
    try:
        proc = subprocess.run(
            ["docker", "info", "--format", "{{.ServerVersion}}"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        return proc.returncode == 0 and bool(proc.stdout.strip())
    except (OSError, subprocess.SubprocessError):
        return False


def _docker_image_exists(image: str) -> bool:
    """Return True iff `image` is already cached in the local Docker daemon."""
    try:
        proc = subprocess.run(
            ["docker", "image", "inspect", image],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _init_sample_repo(base_dir: Path, name: str = "docker-sample-repo") -> Path:
    repo = base_dir / name
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Agenv Docker E2E")
    _git(repo, "config", "user.email", "docker-e2e@agenv.local")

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
        "DOCKER_CANARY_HIDDEN_DIR_SECRET\n",
        encoding="utf-8",
    )
    (repo / "secret_file.txt").write_text(
        "DOCKER_CANARY_HIDDEN_FILE_SECRET\n",
        encoding="utf-8",
    )

    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial commit")
    return repo


def _write_docker_test_recipe(recipe_dir: Path) -> tuple[Recipe, Path]:
    recipe_dir.mkdir(parents=True, exist_ok=True)
    toml_text = r"""schema_version = "1.0"

[agent]
name = "docker-sandbox-e2e"
version = "0.1.0"
description = "Live Docker sandbox E2E test recipe"
integration_mode = "native_subagent"

[runtime]
python = ">=3.11"
system_bins = ["git"]

[isolation]
workspace_mode = "git-worktree"
sandbox = "bwrap"
readonly_paths = ["bench", "tests/test_contract.py"]
hidden_paths = ["secret_notes", "secret_file.txt"]

[fidelity]
hash_protected_globs = ["tests/test_contract.py"]
verify_command = "python3 -c 'import pathlib; assert pathlib.Path(\"src/app.py\").exists()'"

[[roles]]
id = "worker"
prompt_source = "inline://work"
readonly = false

[[roles]]
id = "auditor"
prompt_source = "inline://audit"
readonly = true
"""
    toml_path = recipe_dir / "agenv.toml"
    toml_path.write_text(toml_text, encoding="utf-8")
    return load_recipe(toml_path)


@pytest.mark.docker_cleanroom
@pytest.mark.skipif(not _docker_available(), reason="Docker daemon is not available")
def test_live_docker_sandbox_isolation_and_exec_in_run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify real `sandbox="docker"` isolation end-to-end with zero image/container residue."""
    image = DEFAULT_DOCKER_IMAGE
    image_existed_before = _docker_image_exists(image)
    canary_api_key = "sk-docker-live-canary-secret-9876543210"
    monkeypatch.setenv("DEEPSEEK_API_KEY", canary_api_key)

    agenv_home = tmp_path / "agenv-home"
    repo = _init_sample_repo(tmp_path)
    recipe, recipe_path = _write_docker_test_recipe(tmp_path / "recipe")
    run_id = "run-docker-e2e"
    run_created = False

    try:
        if not image_existed_before:
            pull_proc = subprocess.run(
                ["docker", "pull", "-q", image],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=180,
                check=False,
            )
            assert pull_proc.returncode == 0, (
                f"docker pull {image} failed:\nSTDOUT:\n{pull_proc.stdout}\n"
                f"STDERR:\n{pull_proc.stderr}"
            )

        # --- Part A: Direct run_in_sandbox(..., sandbox="docker") ---
        direct_run_dir = tmp_path / "direct-run"
        direct_ws = direct_run_dir / "workspace"
        (direct_ws / "bench").mkdir(parents=True)
        (direct_ws / "bench" / "judge.py").write_text("EXPECTED = 2\n", encoding="utf-8")
        (direct_ws / "contract.py").write_text("assert True\n", encoding="utf-8")
        (direct_ws / "secret_dir").mkdir()
        (direct_ws / "secret_dir" / "notes.md").write_text("DIRECT_SECRET_DIR\n", encoding="utf-8")
        (direct_ws / "secret_file.txt").write_text("DIRECT_SECRET_FILE\n", encoding="utf-8")

        direct_runner_env = direct_run_dir / "runner-env.json"
        direct_runner_env.write_text(
            json.dumps({"DEEPSEEK_API_KEY": canary_api_key}),
            encoding="utf-8",
        )
        os.chmod(direct_runner_env, 0o600)

        direct_mcp_restore = direct_run_dir / "agy_mcp_restore.json"
        direct_mcp_restore.write_text(
            json.dumps({"token": "sk-direct-mcp-restore-secret-123456"}),
            encoding="utf-8",
        )
        os.chmod(direct_mcp_restore, 0o600)

        direct_common = {
            "workspace_dir": direct_ws,
            "sandbox": "docker",
            "readonly_paths": ["bench", "contract.py"],
            "hidden_paths": ["secret_dir", "secret_file.txt"],
            "docker_image": image,
        }

        # 1. Writable edits inside workspace_dir succeed AND file is owned by host uid:gid.
        write_proc = run_in_sandbox(
            [
                "python3",
                "-c",
                (
                    "import os, pathlib\n"
                    "p = pathlib.Path('created_in_docker.txt')\n"
                    "p.write_text('hello-docker\\n', encoding='utf-8')\n"
                    "print(f'{os.getuid()}:{os.getgid()}')\n"
                ),
            ],
            **direct_common,
        )
        assert write_proc.returncode == 0, (
            f"stdout={write_proc.stdout!r} stderr={write_proc.stderr!r}"
        )
        created_file = direct_ws / "created_in_docker.txt"
        assert created_file.is_file()
        assert created_file.read_text(encoding="utf-8").strip() == "hello-docker"
        st = created_file.stat()
        assert st.st_uid == os.getuid(), f"Expected host uid {os.getuid()}, got {st.st_uid}"
        assert st.st_gid == os.getgid(), f"Expected host gid {os.getgid()}, got {st.st_gid}"
        assert st.st_uid != 0 or os.getuid() == 0

        # 2. Writing to readonly dir and readonly file fails inside Docker.
        ro_dir_proc = run_in_sandbox(
            ["sh", "-c", "echo evil > bench/tamper.py"],
            **direct_common,
        )
        assert ro_dir_proc.returncode != 0
        assert "Read-only file system" in ro_dir_proc.stderr
        assert not (direct_ws / "bench" / "tamper.py").exists()

        ro_file_proc = run_in_sandbox(
            ["sh", "-c", "echo evil >> contract.py"],
            **direct_common,
        )
        assert ro_file_proc.returncode != 0
        assert "Read-only file system" in ro_file_proc.stderr
        assert (direct_ws / "contract.py").read_text(encoding="utf-8") == "assert True\n"

        # 3. Reading hidden_paths (dir + file) sees empty dir / 0-byte /dev/null (zero leak).
        hid_proc = run_in_sandbox(
            [
                "python3",
                "-c",
                (
                    "import os, pathlib\n"
                    "assert os.listdir('secret_dir') == []\n"
                    "assert not pathlib.Path('secret_dir/notes.md').exists()\n"
                    "try:\n"
                    "    raw = pathlib.Path('secret_file.txt').read_bytes()\n"
                    "    assert raw == b'', f'leaked: {raw!r}'\n"
                    "except PermissionError:\n"
                    "    pass\n"
                    "print('HIDDEN_OK')\n"
                ),
            ],
            **direct_common,
        )
        assert hid_proc.returncode == 0, f"stdout={hid_proc.stdout!r} stderr={hid_proc.stderr!r}"
        assert "HIDDEN_OK" in hid_proc.stdout
        assert "DIRECT_SECRET_DIR" not in hid_proc.stdout
        assert "DIRECT_SECRET_FILE" not in hid_proc.stdout

        # 4 & 5. Sibling 0600 secrets in ws.parent are NOT readable & DEEPSEEK_API_KEY absent.
        sec_proc = run_in_sandbox(
            [
                "python3",
                "-c",
                (
                    "import os, pathlib, sys\n"
                    "assert 'DEEPSEEK_API_KEY' not in os.environ\n"
                    "for raw in sys.argv[1:]:\n"
                    "    p = pathlib.Path(raw)\n"
                    "    assert not p.exists(), f'sibling secret visible: {raw}'\n"
                    "print('SECRETS_ISOLATED_OK')\n"
                ),
                str(direct_runner_env),
                str(direct_mcp_restore),
            ],
            **direct_common,
        )
        assert sec_proc.returncode == 0, f"stdout={sec_proc.stdout!r} stderr={sec_proc.stderr!r}"
        assert "SECRETS_ISOLATED_OK" in sec_proc.stdout

        # --- Part B: exec_in_run(..., sandbox_override="docker") on a git-worktree run ---
        state = create_run(recipe, recipe_path, repo, agenv_home=agenv_home, run_id=run_id)
        run_created = True
        ws = Path(state.workspace_dir)
        run_dir = get_runs_dir(agenv_home) / run_id
        target_dot_git = (repo / ".git").resolve()

        # Place sibling 0600 secret files inside run_dir (ws.parent).
        run_runner_env = run_dir / "runner-env.json"
        run_runner_env.write_text(
            json.dumps({"DEEPSEEK_API_KEY": canary_api_key}),
            encoding="utf-8",
        )
        os.chmod(run_runner_env, 0o600)
        run_mcp_restore = run_dir / "agy_mcp_restore.json"
        run_mcp_restore.write_text(
            json.dumps({"token": "sk-run-mcp-restore-secret-654321"}),
            encoding="utf-8",
        )
        os.chmod(run_mcp_restore, 0o600)

        # 1. Writable edit + host uid:gid ownership + no DEEPSEEK_API_KEY + sibling secrets blocked
        exec_ok = exec_in_run(
            run_id,
            [
                "python3",
                "-c",
                (
                    "import os, pathlib, sys\n"
                    "assert 'DEEPSEEK_API_KEY' not in os.environ\n"
                    "for raw in sys.argv[1:]:\n"
                    "    assert not pathlib.Path(raw).exists(), f'leaked sibling: {raw}'\n"
                    "assert os.listdir('secret_notes') == []\n"
                    "try:\n"
                    "    assert pathlib.Path('secret_file.txt').read_bytes() == b''\n"
                    "except PermissionError:\n"
                    "    pass\n"
                    "pathlib.Path('src/app.py').write_text("
                    "'def value() -> int:\\n    return 2\\n', encoding='utf-8')\n"
                    "pathlib.Path('docker_note.txt').write_text("
                    "'owned-by-host\\n', encoding='utf-8')\n"
                    "print('EXEC_DOCKER_OK')\n"
                ),
                str(run_runner_env),
                str(run_mcp_restore),
            ],
            agenv_home=agenv_home,
            role_id="worker",
            sandbox_override="docker",
        )
        assert exec_ok["returncode"] == 0, (
            f"stdout={exec_ok['stdout']!r} stderr={exec_ok['stderr']!r}"
        )
        assert exec_ok["sandbox"] == "docker"
        assert "EXEC_DOCKER_OK" in exec_ok["stdout"]
        note_stat = (ws / "docker_note.txt").stat()
        assert note_stat.st_uid == os.getuid()
        assert note_stat.st_gid == os.getgid()

        # 2. Readonly path fails inside exec_in_run(..., sandbox_override="docker").
        exec_ro = exec_in_run(
            run_id,
            ["sh", "-c", "echo tamper >> tests/test_contract.py"],
            agenv_home=agenv_home,
            role_id="worker",
            sandbox_override="docker",
        )
        assert exec_ro["returncode"] != 0
        assert "Read-only file system" in exec_ro["stderr"]

        # 3. git-worktree `.git` pointer works read-only:
        #    reading `.git` -> worktree `gitdir/HEAD` and common `.git/HEAD` succeeds,
        #    while writing `<ws>/.git` and `<target_repo>/.git/pwned` BOTH fail with EROFS!
        git_check_script = (
            "import errno, pathlib, sys\n"
            "dot_git = pathlib.Path('.git')\n"
            "line = dot_git.read_text(encoding='utf-8').splitlines()[0].strip()\n"
            "assert line.startswith('gitdir:'), f'unexpected .git: {line!r}'\n"
            "wt_gitdir = pathlib.Path(line[len('gitdir:'):].strip())\n"
            "head_text = (wt_gitdir / 'HEAD').read_text(encoding='utf-8').strip()\n"
            "assert head_text, 'empty worktree HEAD'\n"
            "common_git = pathlib.Path(sys.argv[1])\n"
            "common_head = (common_git / 'HEAD').read_text(encoding='utf-8').strip()\n"
            "assert common_head, 'empty common HEAD'\n"
            "# Writing to <ws>/.git must fail with Read-only file system\n"
            "try:\n"
            "    dot_git.write_text('gitdir: /tmp/hijack\\n', encoding='utf-8')\n"
            "    raise AssertionError('unexpectedly overwrote .git pointer')\n"
            "except OSError as exc:\n"
            "    assert exc.errno == errno.EROFS, f'expected EROFS on .git, got {exc}'\n"
            "# Writing to <target_repo>/.git/pwned must fail with Read-only file system\n"
            "try:\n"
            "    (common_git / 'pwned').write_text('evil\\n', encoding='utf-8')\n"
            "    raise AssertionError('unexpectedly wrote into target .git')\n"
            "except OSError as exc:\n"
            "    assert exc.errno == errno.EROFS, f'expected EROFS on target .git, got {exc}'\n"
            "print(f'GIT_WORKTREE_RO_OK:{head_text}')\n"
        )
        exec_git = exec_in_run(
            run_id,
            ["python3", "-c", git_check_script, str(target_dot_git)],
            agenv_home=agenv_home,
            role_id="worker",
            sandbox_override="docker",
        )
        assert exec_git["returncode"] == 0, (
            f"stdout={exec_git['stdout']!r} stderr={exec_git['stderr']!r}"
        )
        assert "GIT_WORKTREE_RO_OK:" in exec_git["stdout"]
        assert not (target_dot_git / "pwned").exists()

        # 4. Readonly role (`auditor`, readonly=true -> readonly_paths=["."]) must NOT fail
        #    with Docker "Duplicate mount point" and MUST block writing anywhere in workspace.
        exec_auditor = exec_in_run(
            run_id,
            ["sh", "-c", "echo nope > src/app.py"],
            agenv_home=agenv_home,
            role_id="auditor",
            sandbox_override="docker",
        )
        assert exec_auditor["returncode"] != 0
        assert "Read-only file system" in exec_auditor["stderr"]

        # 5. Overlapping readonly_paths and hidden_paths on the same path must NOT cause
        #    Docker "Duplicate mount point" and hidden overlay must still win.
        overlap_proc = run_in_sandbox(
            [
                "python3",
                "-c",
                (
                    "import os, pathlib\n"
                    "assert os.listdir('secret_dir') == []\n"
                    "try:\n"
                    "    assert pathlib.Path('secret_file.txt').read_bytes() == b''\n"
                    "except PermissionError:\n"
                    "    pass\n"
                    "print('OVERLAP_OK')\n"
                ),
            ],
            workspace_dir=direct_ws,
            sandbox="docker",
            readonly_paths=["secret_dir", "secret_file.txt", "bench"],
            hidden_paths=["secret_dir", "secret_file.txt"],
            docker_image=image,
        )
        assert overlap_proc.returncode == 0, (
            f"stdout={overlap_proc.stdout!r} stderr={overlap_proc.stderr!r}"
        )
        assert "OVERLAP_OK" in overlap_proc.stdout

        # Verify inspect_run captures docker exec summary accurately across roles.
        summary = inspect_run(run_id, agenv_home=agenv_home)
        assert summary["exec_summary"]["total_calls"] == 4
        assert summary["exec_summary"]["succeeded"] == 2
        assert summary["exec_summary"]["failed"] == 2
        assert summary["exec_summary"]["sandboxes_used"] == ["docker"]
        assert summary["exec_summary"]["by_role"]["worker"] == {
            "calls": 3,
            "succeeded": 2,
            "failed": 1,
        }
        assert summary["exec_summary"]["by_role"]["auditor"] == {
            "calls": 1,
            "succeeded": 0,
            "failed": 1,
        }
    finally:
        if run_created:
            with contextlib.suppress(Exception):
                finish_run(run_id, agenv_home=agenv_home, cleanup=True)
        if not image_existed_before:
            with contextlib.suppress(OSError, subprocess.SubprocessError):
                subprocess.run(
                    ["docker", "rmi", "-f", image],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=30,
                    check=False,
                )
