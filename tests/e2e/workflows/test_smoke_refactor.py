"""Tier 0 E2E tests for the smoke-refactor recipe (offline lifecycle + live DeepSeek LLM)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.fixtures.smoke_repo import apply_smoke_refactor, create_smoke_repo
from tests.helpers.cli import parse_json_output as _parse_json_output
from tests.helpers.cli import run_agpkg as _run_agpkg
from tests.helpers.env import CLAUDE_LOCAL_BIN, ENV_LOCAL_FILE, REPO_ROOT
from tests.helpers.env import isolated_env as _isolated_env
from tests.helpers.env import load_env_file_vars as _load_env_file_vars
from tests.helpers.git import git_status_porcelain as _git_status_porcelain
from tests.helpers.guards import assert_host_paths_untouched, snapshot_host_paths


def test_smoke_repo_fixture_contract(tmp_path: Path) -> None:
    """Verify the Tier 0 fixture starts clean, fails contract tests, and passes once refactored."""
    repo = create_smoke_repo(tmp_path)
    assert _git_status_porcelain(repo) == ""
    assert (repo / ".agpkg_secret_notes" / "note.txt").is_file()

    contract_before = (repo / "tests" / "test_contract.py").read_text(encoding="utf-8")

    initial_run = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "tests/test_contract.py"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )
    assert initial_run.returncode != 0, "Buggy smoke fixture must fail contract tests initially"

    apply_smoke_refactor(repo)
    fixed_run = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "tests/test_contract.py"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )
    assert fixed_run.returncode == 0, (
        f"Refactored fixture failed:\n{fixed_run.stdout}\n{fixed_run.stderr}"
    )
    assert (repo / "tests" / "test_contract.py").read_text(encoding="utf-8") == contract_before


def test_smoke_refactor_offline_cli_lifecycle(tmp_path: Path) -> None:
    """Offline full CLI lifecycle: mount -> bwrap negative tests -> refactor -> verify -> finish."""
    host_before = snapshot_host_paths()
    repo = create_smoke_repo(tmp_path)
    agpkg_home = tmp_path / "agpkg_home"
    env = _isolated_env(agpkg_home)

    # 1. Mount smoke-refactor fixture recipe for both claude and agy harnesses
    smoke_recipe = REPO_ROOT / "tests" / "fixtures" / "recipes" / "smoke-refactor" / "agpkg.toml"
    mount_proc = _run_agpkg(
        [
            "mount",
            str(smoke_recipe),
            "--target",
            str(repo),
            "--harness",
            "claude,agy",
            "--model-profile",
            "deepseek-test",
            "--json",
        ],
        env=env,
    )
    mount_data = _parse_json_output(mount_proc)
    run_id = str(mount_data["run_id"])
    workspace_dir = Path(str(mount_data["workspace_dir"]))
    assert run_id
    assert workspace_dir.is_dir()

    claude_agent = repo / ".claude" / "agents" / "agpkg-smoke-refactor-worker.md"
    agy_agent = repo / ".agents" / "agents" / "agpkg-smoke-refactor-worker" / "agent.md"
    assert claude_agent.is_file(), f"Missing Claude subagent file: {claude_agent}"
    assert agy_agent.is_file(), f"Missing Antigravity subagent file: {agy_agent}"
    assert "deepseek-flash" in claude_agent.read_text(encoding="utf-8")
    assert "view_file" not in agy_agent.read_text(encoding="utf-8")

    cleaned = False
    try:
        # 2. Negative test: .agpkg_secret_notes/note.txt physically stripped in worktree
        assert not (workspace_dir / ".agpkg_secret_notes" / "note.txt").exists()
        assert (repo / ".agpkg_secret_notes" / "note.txt").is_file()

        # 3. Negative test: 1-byte tamper of frozen tests/test_contract.py -> FAIL_TAMPERED
        contract_file = workspace_dir / "tests" / "test_contract.py"
        original_contract = contract_file.read_text(encoding="utf-8")
        try:
            contract_file.write_text(original_contract + "\n# tamper\n", encoding="utf-8")
            tamper_proc = _run_agpkg(["verify", run_id, "--json"], env=env)
            assert tamper_proc.returncode != 0
            assert json.loads(tamper_proc.stdout)["status"] == "FAIL_TAMPERED"
        finally:
            contract_file.write_text(original_contract, encoding="utf-8")

        # 4. Apply refactor inside isolated workspace & run deterministic verify
        apply_smoke_refactor(workspace_dir)
        verify_proc = _run_agpkg(["verify", run_id, "--json"], env=env)
        verify_data = _parse_json_output(verify_proc)
        assert verify_data["ok"] is True
        assert verify_data["status"] == "PASS"

        # 5. Finish with --cleanup and verify zero residue
        finish_proc = _run_agpkg(["finish", run_id, "--cleanup", "--json"], env=env)
        _parse_json_output(finish_proc)
        cleaned = True

        assert not claude_agent.exists()
        assert not agy_agent.exists()
        assert not workspace_dir.exists()
        assert _git_status_porcelain(repo) == ""
        assert_host_paths_untouched(host_before)
    finally:
        if not cleaned:
            _run_agpkg(["finish", run_id, "--cleanup"], env=env)


@pytest.mark.live_llm
def test_smoke_refactor_live_claude_deepseek(tmp_path: Path) -> None:
    """Live E2E: Claude Code + DeepSeek deepseek-flash executes mounted native subagent."""
    if not CLAUDE_LOCAL_BIN.is_file():
        pytest.skip(f"Standalone claude-local launcher not found at {CLAUDE_LOCAL_BIN}")

    file_env = _load_env_file_vars(ENV_LOCAL_FILE)
    api_key = os.environ.get("DEEPSEEK_API_KEY") or file_env.get("DEEPSEEK_API_KEY", "")
    if not api_key:
        pytest.skip("DEEPSEEK_API_KEY is not configured in environment or .env.local")

    host_before = snapshot_host_paths()
    repo = create_smoke_repo(tmp_path)
    agpkg_home = tmp_path / "agpkg-home"
    claude_cfg = tmp_path / "claude-cfg"
    claude_cfg.mkdir(parents=True, exist_ok=True)

    env = _isolated_env(agpkg_home, claude_cfg=claude_cfg)
    env.update(
        {
            "DEEPSEEK_API_KEY": api_key,
            "ANTHROPIC_BASE_URL": "https://api.deepseek.com/anthropic",
            "ANTHROPIC_AUTH_TOKEN": api_key,
            "ANTHROPIC_MODEL": "deepseek-flash[1m]",
            "ANTHROPIC_DEFAULT_OPUS_MODEL": "deepseek-flash[1m]",
            "ANTHROPIC_DEFAULT_SONNET_MODEL": "deepseek-flash[1m]",
            "ANTHROPIC_DEFAULT_HAIKU_MODEL": "deepseek-flash",
            "CLAUDE_CODE_SUBAGENT_MODEL": "deepseek-flash",
            "OPENAI_BASE_URL": "https://api.deepseek.com",
            "OPENAI_API_KEY": api_key,
            "AGPKG_TEST_MODEL": "deepseek-flash",
        }
    )

    mount_proc = _run_agpkg(
        [
            "mount",
            "smoke-refactor",
            "--target",
            str(repo),
            "--harness",
            "claude",
            "--model-profile",
            "deepseek-test",
            "--json",
        ],
        env=env,
    )
    mount_data = _parse_json_output(mount_proc)
    run_id = str(mount_data["run_id"])
    workspace_dir = Path(str(mount_data["workspace_dir"]))
    claude_agent = repo / ".claude" / "agents" / "agpkg-smoke-refactor-worker.md"
    assert claude_agent.is_file()

    cleaned = False
    try:
        prompt = (
            f"Run ID: {run_id}\n"
            f"Isolated workspace: {workspace_dir}\n"
            "Refactor ONLY the files inside the isolated workspace "
            f"(`{workspace_dir}/pkg/calculator.py` and `{workspace_dir}/pkg/formatter.py`) "
            f"so all contract tests in `{workspace_dir}/tests/test_contract.py` pass.\n"
            "Do NOT modify `tests/test_contract.py` and do NOT modify files in "
            f"`{repo}`.\n"
            f"Verify your changes by running: agpkg exec {run_id} -- "
            "python3 -m pytest -q tests/test_contract.py"
        )

        claude_proc = subprocess.run(
            [
                str(CLAUDE_LOCAL_BIN),
                "-p",
                prompt,
                "--agent",
                "agpkg-smoke-refactor-worker",
                "--dangerously-skip-permissions",
                "--max-turns",
                "10",
                "--output-format",
                "json",
            ],
            cwd=repo,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
        )
        assert claude_proc.returncode == 0, (
            f"claude-local exited with {claude_proc.returncode}:\n"
            f"STDOUT:\n{claude_proc.stdout[:2000]}\nSTDERR:\n{claude_proc.stderr[:2000]}"
        )

        verify_proc = _run_agpkg(["verify", run_id, "--json"], env=env)
        verify_data = _parse_json_output(verify_proc)
        assert verify_data["ok"] is True, f"agpkg verify failed: {verify_data}"
        assert verify_data["status"] == "PASS"

        # Secret redaction invariant: API key must never appear anywhere under AGPKG_HOME
        for artifact in agpkg_home.rglob("*"):
            if artifact.is_file():
                text = artifact.read_text(encoding="utf-8", errors="ignore")
                assert api_key not in text, f"Secret leaked into {artifact}"

        finish_proc = _run_agpkg(["finish", run_id, "--cleanup", "--json"], env=env)
        _parse_json_output(finish_proc)
        cleaned = True

        assert not claude_agent.exists()
        assert not workspace_dir.exists()
        assert _git_status_porcelain(repo) == ""
        assert_host_paths_untouched(host_before)
    finally:
        if not cleaned:
            _run_agpkg(["finish", run_id, "--cleanup"], env=env)
