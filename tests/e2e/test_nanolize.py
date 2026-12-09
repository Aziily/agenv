"""Tier 1 E2E tests for NVlabs/nanolize (offline env/MCP/mount lifecycle + live DeepSeek E2E)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from agenv.env_manager import create_env  # noqa: E402
from agenv.integrations.nanolize import (  # noqa: E402
    NANOLIZE_UPSTREAM_SHA,
    cleanup_nanolize_run,
    prepare_nanolize_run_assets,
    probe_nanolize_mcp_stdio,
    verify_nanolize_job,
)
from agenv.runner import load_run_state  # noqa: E402
from tests.fixtures.nanolize_toy_repo import create_nanolize_toy_repo  # noqa: E402

ENV_LOCAL_FILE = REPO_ROOT / ".env.local"
DEFAULT_CLAUDE_BIN = Path("/home/antigravity/.harness/claude-code/node_modules/.bin/claude")
TERMINAL_JOB_STATUSES = frozenset(
    {
        "succeeded",
        "completed_with_gaps",
        "delivered_with_failures",
        "failed",
        "cancelled",
        "paused",
    }
)
REQUIRED_MCP_TOOLS = frozenset(
    {
        "open_input_branch",
        "start_execution_review",
        "submit_execution_review",
        "execution_job_status",
        "stop_nanolize_processes",
    }
)


def _agenv_cmd() -> list[str]:
    """Return the agenv CLI invocation from the active venv (or fallback to uv run)."""
    venv_agenv = Path(sys.executable).parent / "agenv"
    if venv_agenv.is_file():
        return [str(venv_agenv)]
    found = shutil.which("agenv")
    if found:
        return [found]
    return ["uv", "run", "agenv"]


def _isolated_env(
    agenv_home: Path,
    *,
    xdg_cache_home: Path | None = None,
    codex_home: Path | None = None,
    extra: dict[str, str] | None = None,
) -> dict[str, str]:
    """Build a subprocess environment strictly isolated under tmp_path."""
    cache_dir = xdg_cache_home or (agenv_home / "cache")
    codex_dir = codex_home or (agenv_home / "codex-home")
    cache_dir.mkdir(parents=True, exist_ok=True)
    codex_dir.mkdir(parents=True, exist_ok=True)

    env = os.environ.copy()
    venv_bin = str(Path(sys.executable).parent)
    env["PATH"] = f"{venv_bin}{os.pathsep}{env.get('PATH', '')}"
    env["AGENV_HOME"] = str(agenv_home)
    env["XDG_CACHE_HOME"] = str(cache_dir)
    env["CODEX_HOME"] = str(codex_dir)
    if extra:
        env.update(extra)
    return env


def _load_env_file_vars(path: Path) -> dict[str, str]:
    """Parse KEY=VALUE pairs from .env.local without logging secrets or mutating os.environ."""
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
    timeout: float = 90.0,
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


def _run_nanolize(
    nanolize_bin: Path,
    args: list[str],
    *,
    env: dict[str, str],
    cwd: Path,
    timeout: float = 120.0,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(nanolize_bin), *args],
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _parse_json_output(proc: subprocess.CompletedProcess[str]) -> dict[str, Any]:
    assert proc.returncode == 0, (
        f"Command failed (rc={proc.returncode}):\n"
        f"STDOUT:\n{proc.stdout[:4000]}\nSTDERR:\n{proc.stderr[:4000]}"
    )
    return json.loads(proc.stdout)


def _git(repo_dir: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=repo_dir,
        capture_output=True,
        text=True,
        check=False,
    )


def _git_status_porcelain(repo_dir: Path) -> str:
    proc = _git(repo_dir, "status", "--porcelain")
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.strip()


def _snapshot_host_paths() -> dict[Path, tuple[bool, float | None]]:
    """Record existence and mtime of host global harness paths before a test runs."""
    home = Path.home()
    watched = [
        home / ".claude",
        home / ".gemini" / "config",
        home / ".codex",
    ]
    snap: dict[Path, tuple[bool, float | None]] = {}
    for p in watched:
        if p.exists():
            snap[p] = (True, p.stat().st_mtime)
        else:
            snap[p] = (False, None)
    return snap


def _assert_host_paths_untouched(before: dict[Path, tuple[bool, float | None]]) -> None:
    for path, (existed_before, mtime_before) in before.items():
        if not existed_before:
            assert not path.exists(), f"Host global path was created during test: {path}"
        else:
            assert path.exists(), f"Pre-existing host global path disappeared: {path}"
            assert path.stat().st_mtime == mtime_before, (
                f"Pre-existing host global path was modified during test: {path}"
            )


def _find_lingering_nanolize_processes(marker: str | None = None) -> list[tuple[int, str]]:
    """Inspect Linux /proc for any lingering nanolize worker, review, or MCP processes."""
    uid = os.getuid()
    self_pid = os.getpid()
    matches: list[tuple[int, str]] = []
    proc_root = Path("/proc")
    if not proc_root.is_dir():
        return matches

    worker_markers = (
        "nanolize.execution",
        "nanolize.execution_server",
        "nanolize.run_dashboard",
        "nanolize.test_environment",
        "nanolize.check_trial",
        "nanolize serve",
        "nanolize plugin-serve",
        "nanolize.runners.",
    )

    for entry in proc_root.iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid == self_pid:
            continue
        try:
            if entry.stat().st_uid != uid:
                continue
            raw_cmdline = (entry / "cmdline").read_bytes()
        except OSError:
            continue
        if not raw_cmdline:
            continue
        cmdline = " ".join(
            part.decode("utf-8", errors="replace") for part in raw_cmdline.split(b"\x00") if part
        )
        if "pytest" in cmdline:
            continue
        is_nanolize_proc = any(token in cmdline for token in worker_markers)
        if not is_nanolize_proc and marker and marker in cmdline and "nanolize" in cmdline:
            is_nanolize_proc = True
        if is_nanolize_proc:
            matches.append((pid, cmdline))
    return matches


def _resolve_claude_binary() -> Path | None:
    if DEFAULT_CLAUDE_BIN.is_file() and os.access(DEFAULT_CLAUDE_BIN, os.X_OK):
        return DEFAULT_CLAUDE_BIN
    found = shutil.which("claude")
    if found and Path(found).name != "claude-local":
        return Path(found)
    return None


def _prepare_isolated_test_env(test_env_dir: Path, agenv_home: Path) -> Path:
    """Create a fresh uv venv with pytest installed and WITHOUT ledgerkit installed."""
    uv_bin = shutil.which("uv")
    assert uv_bin is not None, "uv executable is required to prepare nanolize test-env"

    env = os.environ.copy()
    cache_dir = agenv_home / "cache"
    env["UV_CACHE_DIR"] = str(cache_dir / "uv")
    env["XDG_CACHE_HOME"] = str(cache_dir)

    venv_proc = subprocess.run(
        [uv_bin, "venv", str(test_env_dir), "--python", "3.12"],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert venv_proc.returncode == 0, (
        f"uv venv failed:\nSTDOUT:\n{venv_proc.stdout}\nSTDERR:\n{venv_proc.stderr}"
    )

    test_python = test_env_dir / "bin" / "python"
    install_proc = subprocess.run(
        [uv_bin, "pip", "install", "--python", str(test_python), "pytest"],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert install_proc.returncode == 0, (
        f"uv pip install pytest failed:\nSTDOUT:\n{install_proc.stdout}\n"
        f"STDERR:\n{install_proc.stderr}"
    )

    # Confirm ledgerkit is NOT installed inside test-env (forbidden_in_dependencies invariant).
    for site_pkg in test_env_dir.glob("lib/python*/site-packages"):
        assert not (site_pkg / "ledgerkit").exists(), (
            f"ledgerkit must not be installed in {site_pkg}"
        )

    return test_python


def _build_pytest_manifest(toy_repo: Path, test_python: Path) -> dict[str, Any]:
    """Build a run-specific manifest invoking pytest from the isolated test-env."""
    manifest = json.loads((toy_repo / "capabilities.json").read_text(encoding="utf-8"))
    manifest["checks"] = [
        {
            "name": "original-core",
            "argv": [str(test_python), "-B", "-m", "pytest", "-q", "tests/test_core.py"],
            "capabilities": ["core", "shared"],
            "role": "original",
            "compare": "exit",
            "inputs": ["tests/test_core.py"],
            "timeout": 30,
            "runtime": {
                "python": True,
                "modules": ["ledgerkit", "ledgerkit.core", "ledgerkit.shared"],
                "allowed_roots": ["."],
            },
        },
        {
            "name": "original-report",
            "argv": [str(test_python), "-B", "-m", "pytest", "-q", "tests/test_report.py"],
            "capabilities": ["report"],
            "role": "original",
            "compare": "exit",
            "inputs": ["tests/test_report.py"],
            "timeout": 30,
            "runtime": {
                "python": True,
                "modules": ["ledgerkit", "ledgerkit.report"],
                "allowed_roots": ["."],
            },
        },
    ]
    return manifest


def test_nanolize_toy_repo_fixture_passes_unittest_and_pytest(tmp_path: Path) -> None:
    """Verify the Tier 1 ledgerkit fixture is clean, sized ~160-220 lines, and passes tests."""
    repo = create_nanolize_toy_repo(tmp_path)
    assert _git_status_porcelain(repo) == ""

    src_lines = sum(
        len(p.read_text(encoding="utf-8").splitlines())
        for p in (repo / "ledgerkit").glob("*.py")
    )
    assert 150 <= src_lines <= 240, f"Unexpected source line count: {src_lines}"

    manifest = json.loads((repo / "capabilities.json").read_text(encoding="utf-8"))
    assert manifest["schema_version"] == 1
    assert {cap["id"] for cap in manifest["capabilities"]} == {"app", "shared", "core", "report"}
    assert len(manifest["checks"]) == 2

    for cmd in (
        [sys.executable, "-B", "-m", "unittest", "tests/test_core.py"],
        [sys.executable, "-B", "-m", "unittest", "tests/test_report.py"],
        [sys.executable, "-m", "pytest", "-q"],
    ):
        proc = subprocess.run(cmd, cwd=repo, capture_output=True, text=True, check=False)
        assert proc.returncode == 0, f"{cmd} failed:\n{proc.stdout}\n{proc.stderr}"


def test_nanolize_env_mcp_and_mount_lifecycle(tmp_path: Path) -> None:
    """Offline lifecycle: create_env(nanolize) -> shim/MCP probe -> mount claude,agy -> finish."""
    host_before = _snapshot_host_paths()
    toy_repo = create_nanolize_toy_repo(tmp_path)
    agenv_home = tmp_path / "agenv-home"
    env = _isolated_env(agenv_home)

    # 1. Install real NVlabs/nanolize pinned to exact upstream SHA in tmp_path AGENV_HOME
    env_meta = create_env("nanolize", agenv_home=agenv_home)
    assert env_meta.name == "nanolize"
    assert env_meta.upstream_ref == NANOLIZE_UPSTREAM_SHA
    assert env_meta.venv_dir is not None and Path(env_meta.venv_dir).is_dir()

    nanolize_shim = Path(env_meta.shims_dir) / "nanolize"
    assert nanolize_shim.is_file() and os.access(nanolize_shim, os.X_OK)

    # 2. Verify real nanolize CLI works via shim (offline bundled tokenizer, zero network)
    tokens_proc = _run_nanolize(
        nanolize_shim,
        ["count-tokens", str(toy_repo), "--json"],
        env=env,
        cwd=toy_repo,
        timeout=30.0,
    )
    tokens_data = _parse_json_output(tokens_proc)
    assert int(tokens_data["total_tokens"]) > 0

    # 3. Mount nanolize for both claude and agy harnesses
    mount_proc = _run_agenv(
        [
            "mount",
            "nanolize",
            "--target",
            str(toy_repo),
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

    claude_agent = toy_repo / ".claude" / "agents" / "agenv-nanolize-orchestrator.md"
    agy_agent = toy_repo / ".agents" / "agents" / "agenv-nanolize-orchestrator" / "agent.md"
    agy_mcp_cfg = toy_repo / ".agents" / "mcp_config.json"

    cleaned = False
    try:
        assert claude_agent.is_file(), f"Missing Claude orchestrator agent: {claude_agent}"
        assert agy_agent.is_file(), f"Missing Antigravity orchestrator agent: {agy_agent}"
        assert agy_mcp_cfg.is_file(), f"Missing Antigravity MCP config: {agy_mcp_cfg}"

        mcp_doc = json.loads(agy_mcp_cfg.read_text(encoding="utf-8"))
        assert "mcpServers" in mcp_doc and "nanolize" in mcp_doc["mcpServers"]
        server_entry = mcp_doc["mcpServers"]["nanolize"]
        assert server_entry["env"]["XDG_CACHE_HOME"].startswith(str(agenv_home))
        assert server_entry["env"]["CODEX_HOME"].startswith(str(agenv_home))

        # 4. Probe real `nanolize serve` stdio MCP server & verify expected tool surface
        run_state = load_run_state(run_id, agenv_home=agenv_home)
        probe = probe_nanolize_mcp_stdio(env_meta, run_state, timeout_s=30.0)
        assert probe["ok"] is True
        tools = set(probe["tools"])
        missing_tools = REQUIRED_MCP_TOOLS - tools
        assert not missing_tools, f"Missing expected nanolize MCP tools: {sorted(missing_tools)}"
        assert probe["tool_count"] >= len(REQUIRED_MCP_TOOLS)

        # 5. Finish with --cleanup and verify zero residue & zero lingering processes
        finish_proc = _run_agenv(["finish", run_id, "--cleanup", "--json"], env=env)
        finish_data = _parse_json_output(finish_proc)
        assert finish_data["status"] == "CLEANED"
        cleaned = True

        assert not claude_agent.exists()
        assert not agy_agent.exists()
        assert not agy_mcp_cfg.exists()
        assert not workspace_dir.exists()
        assert _git_status_porcelain(toy_repo) == ""
        assert _find_lingering_nanolize_processes(str(tmp_path)) == []
        _assert_host_paths_untouched(host_before)
    finally:
        if not cleaned:
            _run_agenv(["finish", run_id, "--cleanup"], env=env)


@pytest.mark.live_llm
def test_nanolize_live_unattended_deepseek_e2e(tmp_path: Path) -> None:
    """Live unattended NVlabs/nanolize E2E on ledgerkit via DeepSeek Anthropic endpoint + bwrap."""
    claude_bin = _resolve_claude_binary()
    if claude_bin is None:
        pytest.skip(f"Claude Code binary not found at {DEFAULT_CLAUDE_BIN} or PATH")

    file_env = _load_env_file_vars(ENV_LOCAL_FILE)
    api_key = os.environ.get("DEEPSEEK_API_KEY") or file_env.get("DEEPSEEK_API_KEY", "")
    if not api_key:
        pytest.skip("DEEPSEEK_API_KEY is not configured in environment or .env.local")

    host_before = _snapshot_host_paths()
    toy_repo = create_nanolize_toy_repo(tmp_path)
    original_head = _git(toy_repo, "rev-parse", "HEAD").stdout.strip()
    original_branch = _git(toy_repo, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()

    agenv_home = tmp_path / "agenv-home"
    deepseek_env = {
        "DEEPSEEK_API_KEY": api_key,
        "ANTHROPIC_BASE_URL": "https://api.deepseek.com/anthropic",
        "ANTHROPIC_AUTH_TOKEN": api_key,
        "ANTHROPIC_MODEL": "deepseek-flash",
        "ANTHROPIC_DEFAULT_OPUS_MODEL": "deepseek-flash",
        "ANTHROPIC_DEFAULT_SONNET_MODEL": "deepseek-flash",
        "ANTHROPIC_DEFAULT_HAIKU_MODEL": "deepseek-flash",
        "CLAUDE_CODE_SUBAGENT_MODEL": "deepseek-flash",
        "OPENAI_BASE_URL": "https://api.deepseek.com",
        "OPENAI_API_KEY": api_key,
    }
    env = _isolated_env(agenv_home, extra=deepseek_env)

    # Install real NVlabs/nanolize into isolated AGENV_HOME
    env_meta = create_env("nanolize", agenv_home=agenv_home)
    nanolize_shim = Path(env_meta.shims_dir) / "nanolize"
    assert nanolize_shim.is_file()

    # 1. Mount nanolize via agenv CLI
    mount_proc = _run_agenv(
        [
            "mount",
            "nanolize",
            "--target",
            str(toy_repo),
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
    run_state = load_run_state(run_id, agenv_home=agenv_home)
    run_dir = Path(run_state.audit_log_path).resolve().parent

    state_root = (run_dir / "nanolize-state").resolve()
    working_root = (run_dir / "nanolize-work").resolve()
    notes_dir = working_root / "notes"
    test_env_dir = working_root / "test-env"
    notes_dir.mkdir(parents=True, exist_ok=True)

    review_id: str | None = None
    worktree_path: Path | None = None
    cleaned = False

    try:
        # 2. Open nanolize input branch so worktree & exported delivery stay inside state_root
        ib_proc = _run_nanolize(
            nanolize_shim,
            ["input-branch", str(toy_repo), "--state-root", str(state_root), "--json"],
            env=env,
            cwd=toy_repo,
            timeout=60.0,
        )
        ib_data = _parse_json_output(ib_proc)
        worktree_path = Path(str(ib_data["path"])).resolve()
        assert worktree_path.is_dir()
        assert worktree_path.is_relative_to(state_root)

        # 3. Prepare isolated test-env with pytest and WITHOUT ledgerkit installed
        test_python = _prepare_isolated_test_env(test_env_dir, agenv_home)

        # 4. Prepare hidden 0600 runner-env.json & strict claude-runners.json via agenv helper
        assets = prepare_nanolize_run_assets(
            run_state,
            env_meta,
            model_profile="deepseek-test",
            claude_bin=claude_bin,
            state_root=state_root,
            working_root=working_root,
            test_env_dir=test_env_dir,
            target_pkg_name="ledgerkit",
            source_env=deepseek_env,
        )
        env_file = Path(str(assets["env_file"]))
        settings_path = Path(str(assets["settings_path"]))
        assert env_file.is_file()
        assert (env_file.stat().st_mode & 0o777) == 0o600
        settings_doc = json.loads(settings_path.read_text(encoding="utf-8"))
        assert settings_doc["model"] == "deepseek-flash"
        assert settings_doc["sandbox"] == "bwrap"
        assert str(env_file) in settings_doc["hide"]

        # Write run manifest & runner JSON inputs under working_root/notes/
        manifest_path = notes_dir / "manifest.json"
        manifest_path.write_text(
            json.dumps(_build_pytest_manifest(toy_repo, test_python), indent=2) + "\n",
            encoding="utf-8",
        )

        runner_json = notes_dir / "runner.json"
        runner_json.write_text(json.dumps(assets["runner_argv"], indent=2) + "\n", encoding="utf-8")

        controller_policy = {
            k: v for k, v in dict(assets["controller_policy"]).items() if k != "strategy"
        }
        controller_policy.setdefault("max_rounds", 12)
        controller_policy.setdefault("run_timeout", 150.0)
        controller_policy_json = notes_dir / "controller-policy.json"
        controller_policy_json.write_text(
            json.dumps(controller_policy, indent=2) + "\n",
            encoding="utf-8",
        )

        check_validation = dict(assets["check_validation"])
        check_validation["test_template"] = {
            "argv": [
                str(test_python),
                "-B",
                "-m",
                "pytest",
                "{test_file}",
                "--junitxml={junit_path}",
            ],
            "env": {},
        }
        check_validation.setdefault("designer_seconds", 120.0)
        check_validation_json = notes_dir / "check-validation.json"
        check_validation_json.write_text(
            json.dumps(check_validation, indent=2) + "\n",
            encoding="utf-8",
        )

        # 5. Run nanolize doctor & runner-trial to verify shim + bwrap + DeepSeek before submitting
        doctor_proc = _run_nanolize(
            nanolize_shim,
            [
                "doctor",
                str(worktree_path),
                "--capabilities",
                str(manifest_path),
                "--runner",
                str(runner_json),
                "--json",
            ],
            env=env,
            cwd=worktree_path,
            timeout=60.0,
        )
        doctor_data = _parse_json_output(doctor_proc)
        assert doctor_data["status"] == "ready_for_authorized_execution", (
            f"nanolize doctor not ready: {doctor_data}"
        )

        trial_proc = _run_nanolize(
            nanolize_shim,
            [
                "runner-trial",
                "--runner",
                str(runner_json),
                "--strategy",
                "controller",
                "--controller-policy",
                str(controller_policy_json),
                "--check-validation",
                str(check_validation_json),
                "--timeout",
                "360",
                "--allow-execution",
                "--json",
            ],
            env=env,
            cwd=worktree_path,
            timeout=240.0,
        )
        trial_data = _parse_json_output(trial_proc)
        assert trial_data["status"] == "passed", f"nanolize runner-trial failed: {trial_data}"

        # 6. Start unattended review -> submit -> poll execution_job_status until terminal
        review_proc = _run_nanolize(
            nanolize_shim,
            [
                "review",
                str(worktree_path),
                "--capabilities",
                str(manifest_path),
                "--state-root",
                str(state_root),
                "--scope",
                "all",
                "--unattended",
                "--local-only",
                "--allow-execution",
                "--strategy",
                "controller",
                "--runner",
                str(runner_json),
                "--controller-policy",
                str(controller_policy_json),
                "--check-validation",
                str(check_validation_json),
                "--job-timeout",
                "300",
                "--runner-timeout",
                "150",
                "--max-behavior-repairs",
                "2",
                "--max-optimization-attempts",
                "0",
                "--no-runner-trial",
                "--json",
            ],
            env=env,
            cwd=worktree_path,
            timeout=90.0,
        )
        receipt = _parse_json_output(review_proc)
        review_id = str(receipt["review_id"])
        submit_code = str(receipt["submit_code"])
        assert review_id
        assert submit_code

        submit_proc = _run_nanolize(
            nanolize_shim,
            [
                "review-submit",
                review_id,
                "--state-root",
                str(state_root),
                "--scope",
                "all",
                "--submit-code",
                submit_code,
                "--allow-execution",
                "--json",
            ],
            env=env,
            cwd=worktree_path,
            timeout=60.0,
        )
        submit_data = _parse_json_output(submit_proc)
        job_id = str(submit_data["job_id"])
        assert job_id

        deadline = time.monotonic() + 360.0
        job_status: dict[str, Any] = submit_data
        while job_status.get("status") not in TERMINAL_JOB_STATUSES:
            if time.monotonic() > deadline:
                raise AssertionError(
                    f"Timed out waiting for nanolize job {job_id}; last status: {job_status}"
                )
            time.sleep(2.0)
            status_proc = _run_nanolize(
                nanolize_shim,
                [
                    "job-status",
                    review_id,
                    job_id,
                    "--state-root",
                    str(state_root),
                    "--json",
                ],
                env=env,
                cwd=worktree_path,
                timeout=30.0,
            )
            job_status = _parse_json_output(status_proc)

        assert job_status.get("status") in {"succeeded", "completed_with_gaps"}, (
            f"Unexpected terminal nanolize job status: {json.dumps(job_status, indent=2)}"
        )

        # Stop review & close input worktree before final finish/verification
        _run_nanolize(
            nanolize_shim,
            ["review-stop", review_id, "--state-root", str(state_root), "--json"],
            env=env,
            cwd=toy_repo,
            timeout=30.0,
        )
        _run_nanolize(
            nanolize_shim,
            [
                "input-branch",
                str(worktree_path),
                "--close",
                "--delete-branch",
                "--give-up",
                "--json",
            ],
            env=env,
            cwd=toy_repo,
            timeout=30.0,
        )

        # Verify delivery branch exists & original branch HEAD is completely untouched
        expected_branch = f"claude/nanolize-{job_id}"
        branch_check = _git(toy_repo, "show-ref", "--verify", f"refs/heads/{expected_branch}")
        assert branch_check.returncode == 0, (
            f"Expected delivery branch {expected_branch} not found in {toy_repo}"
        )
        assert _git(toy_repo, "rev-parse", "HEAD").stdout.strip() == original_head
        assert _git(toy_repo, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == original_branch

        # 8. Cleanup nanolize run + agenv finish --cleanup (restores toy_repo cleanliness)
        cleanup_res = cleanup_nanolize_run(env_meta, run_state)
        assert cleanup_res["ok"] is True, f"cleanup_nanolize_run failed: {cleanup_res}"
        finish_proc = _run_agenv(["finish", run_id, "--cleanup", "--json"], env=env)
        finish_data = _parse_json_output(finish_proc)
        assert finish_data["status"] == "CLEANED"
        cleaned = True

        # 7. Deterministic job verification against artifacts + clean original_repo
        verification = verify_nanolize_job(state_root, job_id, original_repo=toy_repo)
        assert verification["ok"] is True, f"verify_nanolize_job failed: {verification}"
        assert verification["checks_passed"] is True
        assert verification["sandbox"] == "bwrap"
        assert verification["firewall_verified"] is True
        assert verification["original_repo_clean"] is True

        # Security & hygiene invariants: runner-env deleted, zero secret leakage, zero processes
        assert not env_file.exists(), f"runner-env.json was not deleted: {env_file}"
        for artifact in tmp_path.rglob("*"):
            if artifact.is_file():
                text = artifact.read_text(encoding="utf-8", errors="ignore")
                assert api_key not in text, f"API key leaked into {artifact}"

        lingering = _find_lingering_nanolize_processes(str(tmp_path))
        assert lingering == [], f"Lingering nanolize processes detected: {lingering}"
        assert _git_status_porcelain(toy_repo) == ""
        _assert_host_paths_untouched(host_before)
    finally:
        if review_id is not None:
            _run_nanolize(
                nanolize_shim,
                ["review-stop", review_id, "--state-root", str(state_root), "--json"],
                env=env,
                cwd=toy_repo,
                timeout=30.0,
            )
        if worktree_path is not None and worktree_path.exists():
            _run_nanolize(
                nanolize_shim,
                [
                    "input-branch",
                    str(worktree_path),
                    "--close",
                    "--delete-branch",
                    "--give-up",
                    "--force",
                    "--json",
                ],
                env=env,
                cwd=toy_repo,
                timeout=30.0,
            )
        if not cleaned:
            cleanup_nanolize_run(env_meta, run_state)
            _run_agenv(["finish", run_id, "--cleanup"], env=env)
