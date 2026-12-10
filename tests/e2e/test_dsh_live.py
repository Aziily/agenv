"""Live DeepSeek API E2E test for DeepSeek Harness (`dsh-local`) + DshAdapter."""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from agenv.adapters.dsh import DshAdapter, build_dsh_headless_command  # noqa: E402
from agenv.runner import create_run, finish_run, verify_run  # noqa: E402
from agenv.schema import load_recipe  # noqa: E402
from tests.fixtures.smoke_repo import create_smoke_repo  # noqa: E402

DSH_LOCAL_BIN = Path("/home/antigravity/bin/dsh-local")
ENV_LOCAL_FILE = REPO_ROOT / ".env.local"


def _load_env_file_vars(path: Path) -> dict[str, str]:
    """Parse KEY=VALUE pairs from .env.local without printing or mutating os.environ."""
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


def _resolve_deepseek_api_key() -> str | None:
    key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if key:
        return key
    file_vars = _load_env_file_vars(ENV_LOCAL_FILE)
    file_key = file_vars.get("DEEPSEEK_API_KEY", "").strip()
    return file_key or None


def _git_status_porcelain(repo_dir: Path) -> str:
    proc = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=repo_dir,
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _assert_no_secret_in_tree(root: Path, secret: str) -> None:
    if not secret or not root.exists():
        return
    for path in root.rglob("*"):
        if path.is_symlink() or not path.is_file():
            continue
        try:
            raw = path.read_bytes()
        except OSError:
            continue
        assert secret.encode("utf-8") not in raw, f"Secret leaked into {path}"


@pytest.mark.live_llm
def test_dsh_local_live_smoke_refactor_e2e(tmp_path: Path) -> None:
    """Prove DshAdapter + dsh-local headless execute an isolated refactor live on DeepSeek API."""
    api_key = _resolve_deepseek_api_key()
    if not api_key:
        pytest.skip("DEEPSEEK_API_KEY not set in env or .env.local")
    if not DSH_LOCAL_BIN.is_file():
        pytest.skip(f"Isolated dsh-local launcher not found at {DSH_LOCAL_BIN}")

    host_bashrc = Path.home() / ".bashrc"
    bashrc_mtime_before = host_bashrc.stat().st_mtime_ns if host_bashrc.exists() else None

    repo = create_smoke_repo(tmp_path)
    assert _git_status_porcelain(repo) == ""

    agenv_home = tmp_path / "agenv-home"
    dsh_home = tmp_path / "dsh-home"
    dsh_agents_home = tmp_path / "dsh-agents"
    recipe_path = REPO_ROOT / "recipes" / "smoke-refactor" / "agenv.toml"
    recipe, resolved_recipe_path = load_recipe(recipe_path)
    recipe_dir = resolved_recipe_path.parent

    run_state = create_run(
        recipe,
        recipe_path=recipe_path,
        target_repo=repo,
        harness=["dsh"],
        model_profile="deepseek-test",
        agenv_home=agenv_home,
    )
    run_id = run_state.run_id
    workspace_dir = Path(run_state.workspace_dir)
    run_dir = agenv_home / "runs" / run_id

    artifacts = DshAdapter().mount(
        recipe,
        run_state,
        target_root=repo,
        recipe_dir=recipe_dir,
    )
    run_state.generated_files = [str(p) for p in artifacts.generated_files]
    run_state.mcp_configs = [str(p) for p in artifacts.mcp_configs]
    (run_dir / "state.json").write_text(run_state.model_dump_json(indent=2), encoding="utf-8")

    overlay_path = run_dir / "dsh-overlay.yml"
    assert overlay_path.is_file()
    assert (repo / ".dsh" / "skills" / "agenv-smoke-refactor-worker" / "SKILL.md").is_file()

    prompt = (
        "You are working inside an isolated git worktree at the current working directory. "
        "Inspect tests/test_contract.py, pkg/calculator.py, and pkg/formatter.py. "
        "Fix the bugs in pkg/calculator.py and pkg/formatter.py so that "
        "`python3 -m pytest -q tests/test_contract.py` passes completely. "
        "Do NOT modify tests/test_contract.py. "
        "Run `python3 -m pytest -q tests/test_contract.py` to confirm it passes, "
        "then reply with a one-sentence summary."
    )

    cmd = build_dsh_headless_command(
        overlay_path=overlay_path,
        prompt=prompt,
        dsh_bin=str(DSH_LOCAL_BIN),
        permission_mode="workspace-write",
        approval_policy="never",
        add_dirs=[workspace_dir],
        json_output=True,
    )

    env = os.environ.copy()
    venv_bin = str(Path(sys.executable).parent)
    env["PATH"] = f"{venv_bin}{os.pathsep}{env.get('PATH', '')}"
    env["AGENV_HOME"] = str(agenv_home)
    env["DSH_HOME"] = str(dsh_home)
    env["DSH_AGENTS_HOME"] = str(dsh_agents_home)
    env["DEEPSEEK_API_KEY"] = api_key

    cleaned = False
    t0 = time.monotonic()
    try:
        proc = subprocess.run(
            cmd,
            cwd=workspace_dir,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        elapsed = time.monotonic() - t0
        assert api_key not in proc.stdout
        assert api_key not in proc.stderr

        assert proc.returncode == 0, (
            f"dsh-local headless failed (rc={proc.returncode}, elapsed={elapsed:.1f}s):\n"
            f"STDOUT:\n{proc.stdout[:2000]}\nSTDERR:\n{proc.stderr[:2000]}"
        )

        # (a) Validate NDJSON event stream from dsh-local
        raw_lines = [line for line in proc.stdout.splitlines() if line.strip()]
        assert raw_lines, "dsh-local produced empty JSON stdout"
        events = [json.loads(line) for line in raw_lines]
        event_types = [ev.get("type") for ev in events]
        assert event_types[0] == "session"
        assert event_types[-1] == "final"
        final_event = events[-1]
        assert final_event.get("reason", {}).get("kind") == "completed", (
            f"Unexpected final reason: {final_event}"
        )

        # (b) Deterministic verify_run proves pytest passed & frozen contract test is unmodified
        report = verify_run(run_id, agenv_home=agenv_home)
        assert report.ok is True and report.status == "PASS", (
            f"verify_run failed: status={report.status}, "
            f"tampered={report.tampered_files}, "
            f"missing={report.missing_files}, "
            f"details={report.details}"
        )

        # Target repo tracked files remained clean throughout execution
        target_pytest = subprocess.run(
            [
                sys.executable,
                "-B",
                "-m",
                "pytest",
                "-p",
                "no:cacheprovider",
                "-q",
                "tests/test_contract.py",
            ],
            cwd=repo,
            capture_output=True,
            text=True,
            check=False,
        )
        assert target_pytest.returncode != 0, (
            "Original target repo was unexpectedly modified; changes must stay in worktree!"
        )

        # Cleanup removes generated .dsh/skills and worktree cleanly
        finish_run(run_id, cleanup=True, agenv_home=agenv_home)
        cleaned = True
        assert _git_status_porcelain(repo) == ""
        assert not (repo / ".dsh" / "skills" / "agenv-smoke-refactor-worker" / "SKILL.md").exists()

        # (c) Zero secret leaks in tmp_path & zero host global pollution
        _assert_no_secret_in_tree(tmp_path, api_key)
        assert not (Path.home() / ".dsh").exists()
        assert not (Path.home() / ".codex").exists()
        assert not (Path.home() / ".claude").exists()
        if bashrc_mtime_before is not None:
            assert host_bashrc.stat().st_mtime_ns == bashrc_mtime_before
    finally:
        if not cleaned:
            with contextlib.suppress(Exception):
                finish_run(run_id, cleanup=True, agenv_home=agenv_home)
