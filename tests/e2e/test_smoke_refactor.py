"""Tier 0 E2E tests for the smoke-refactor recipe (offline lifecycle + live DeepSeek LLM)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests.fixtures.smoke_repo import apply_smoke_refactor, create_smoke_repo  # noqa: E402

CLAUDE_LOCAL_BIN = Path("/home/antigravity/bin/claude-local")
ENV_LOCAL_FILE = REPO_ROOT / ".env.local"


def _agenv_cmd() -> list[str]:
    """Return the agenv CLI invocation from the active venv (or fallback to uv run)."""
    venv_agenv = Path(sys.executable).parent / "agenv"
    if venv_agenv.is_file():
        return [str(venv_agenv)]
    found = shutil.which("agenv")
    if found:
        return [found]
    return ["uv", "run", "agenv"]


def _isolated_env(agenv_home: Path, claude_cfg: Path | None = None) -> dict[str, str]:
    """Build a subprocess environment isolated from host ~/.claude and ~/.agenv."""
    env = os.environ.copy()
    venv_bin = str(Path(sys.executable).parent)
    env["PATH"] = f"{venv_bin}{os.pathsep}{env.get('PATH', '')}"
    env["AGENV_HOME"] = str(agenv_home)
    if claude_cfg is not None:
        env["CLAUDE_CONFIG_DIR"] = str(claude_cfg)
    return env


def _load_env_file_vars(path: Path) -> dict[str, str]:
    """Parse KEY=VALUE pairs from .env.local without mutating process os.environ."""
    parsed: dict[str, str] = {}
    if not path.is_file():
        return parsed
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if value.startswith("${") and value.endswith("}"):
            ref = value[2:-1]
            value = parsed.get(ref, os.environ.get(ref, value))
        parsed[key] = value
    return parsed


def _run_agenv(
    args: list[str],
    *,
    env: dict[str, str],
    cwd: Path | None = None,
    timeout: float = 60.0,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [*_agenv_cmd(), *args],
        cwd=cwd or REPO_ROOT,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _git_status_porcelain(repo_dir: Path) -> str:
    proc = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=repo_dir,
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _parse_json_output(proc: subprocess.CompletedProcess[str]) -> dict[str, object]:
    assert proc.returncode == 0, (
        f"Command failed (rc={proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    return json.loads(proc.stdout)


def test_smoke_repo_fixture_contract(tmp_path: Path) -> None:
    """Verify the Tier 0 fixture starts clean, fails contract tests, and passes once refactored."""
    repo = create_smoke_repo(tmp_path)
    assert _git_status_porcelain(repo) == ""
    assert (repo / ".agenv_secret_notes" / "note.txt").is_file()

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
    repo = create_smoke_repo(tmp_path)
    agenv_home = tmp_path / "agenv_home"
    env = _isolated_env(agenv_home)

    # 1. Mount smoke-refactor for both claude and agy harnesses
    mount_proc = _run_agenv(
        [
            "mount",
            "smoke-refactor",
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

    claude_agent = repo / ".claude" / "agents" / "agenv-smoke-refactor-worker.md"
    agy_agent = repo / ".agents" / "agents" / "agenv-smoke-refactor-worker" / "agent.md"
    assert claude_agent.is_file(), f"Missing Claude subagent file: {claude_agent}"
    assert agy_agent.is_file(), f"Missing Antigravity subagent file: {agy_agent}"
    assert "deepseek-flash" in claude_agent.read_text(encoding="utf-8")
    assert "view_file" not in agy_agent.read_text(encoding="utf-8")

    cleaned = False
    try:
        # 2. Negative test: bwrap ro-bind blocks mutating frozen tests/test_contract.py
        original_contract = (workspace_dir / "tests" / "test_contract.py").read_text(
            encoding="utf-8"
        )
        ro_proc = _run_agenv(
            ["exec", run_id, "--", "sh", "-c", "echo evil >> tests/test_contract.py"],
            env=env,
        )
        assert ro_proc.returncode != 0, (
            "bwrap must reject writes to readonly tests/test_contract.py"
        )
        assert (
            workspace_dir / "tests" / "test_contract.py"
        ).read_text(encoding="utf-8") == original_contract

        # 3. Negative test: bwrap hides .agenv_secret_notes/note.txt
        hide_proc = _run_agenv(
            ["exec", run_id, "--", "test", "-e", ".agenv_secret_notes/note.txt"],
            env=env,
        )
        assert hide_proc.returncode != 0, (
            "bwrap must hide .agenv_secret_notes/note.txt inside sandbox"
        )

        # 4. Apply refactor inside isolated workspace & run deterministic verify
        apply_smoke_refactor(workspace_dir)
        verify_proc = _run_agenv(["verify", run_id, "--json"], env=env)
        verify_data = _parse_json_output(verify_proc)
        assert verify_data["ok"] is True
        assert verify_data["status"] == "PASS"

        # 5. Finish with --cleanup and verify zero residue
        finish_proc = _run_agenv(["finish", run_id, "--cleanup", "--json"], env=env)
        _parse_json_output(finish_proc)
        cleaned = True

        assert not claude_agent.exists()
        assert not agy_agent.exists()
        assert not workspace_dir.exists()
        assert _git_status_porcelain(repo) == ""
        assert not (Path.home() / ".claude").exists()
    finally:
        if not cleaned:
            _run_agenv(["finish", run_id, "--cleanup"], env=env)


@pytest.mark.live_llm
def test_smoke_refactor_live_claude_deepseek(tmp_path: Path) -> None:
    """Live E2E: Claude Code + DeepSeek deepseek-flash executes mounted native subagent."""
    if not CLAUDE_LOCAL_BIN.is_file():
        pytest.skip(f"Standalone claude-local launcher not found at {CLAUDE_LOCAL_BIN}")

    file_env = _load_env_file_vars(ENV_LOCAL_FILE)
    api_key = os.environ.get("DEEPSEEK_API_KEY") or file_env.get("DEEPSEEK_API_KEY", "")
    if not api_key:
        pytest.skip("DEEPSEEK_API_KEY is not configured in environment or .env.local")

    repo = create_smoke_repo(tmp_path)
    agenv_home = tmp_path / "agenv-home"
    claude_cfg = tmp_path / "claude-cfg"
    claude_cfg.mkdir(parents=True, exist_ok=True)

    env = _isolated_env(agenv_home, claude_cfg)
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
            "AGENV_TEST_MODEL": "deepseek-flash",
        }
    )

    mount_proc = _run_agenv(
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
    claude_agent = repo / ".claude" / "agents" / "agenv-smoke-refactor-worker.md"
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
            f"Verify your changes by running: agenv exec {run_id} -- "
            "python3 -m pytest -q tests/test_contract.py"
        )

        claude_proc = subprocess.run(
            [
                str(CLAUDE_LOCAL_BIN),
                "-p",
                prompt,
                "--agent",
                "agenv-smoke-refactor-worker",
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

        verify_proc = _run_agenv(["verify", run_id, "--json"], env=env)
        verify_data = _parse_json_output(verify_proc)
        assert verify_data["ok"] is True, f"agenv verify failed: {verify_data}"
        assert verify_data["status"] == "PASS"

        # Secret redaction invariant: API key must never appear anywhere under AGENV_HOME
        for artifact in agenv_home.rglob("*"):
            if artifact.is_file():
                text = artifact.read_text(encoding="utf-8", errors="ignore")
                assert api_key not in text, f"Secret leaked into {artifact}"

        finish_proc = _run_agenv(["finish", run_id, "--cleanup", "--json"], env=env)
        _parse_json_output(finish_proc)
        cleaned = True

        assert not claude_agent.exists()
        assert not workspace_dir.exists()
        assert _git_status_porcelain(repo) == ""
        assert not (Path.home() / ".claude").exists()
    finally:
        if not cleaned:
            _run_agenv(["finish", run_id, "--cleanup"], env=env)
