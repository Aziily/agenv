"""Offline integration tests for NVlabs/nanolize recipe, runner shim, MCP stdio, and lifecycle."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from agenv.cli import app
from agenv.integrations import (
    NANOLIZE_UPSTREAM_SHA,
    cleanup_nanolize_run,
    install_runner_env_shim,
    prepare_nanolize_run_assets,
    probe_nanolize_mcp_stdio,
    verify_nanolize_job,
)
from agenv.schema import EnvMetadata, RunState, load_recipe
from tests.helpers.git import init_git_repo

runner = CliRunner()


def _init_git_repo(repo_dir: Path) -> Path:
    init_git_repo(
        repo_dir,
        files={"README.md": "# sample repo\n", "pkg.py": "def add(a, b):\n    return a + b\n"},
        message="initial",
    )
    return repo_dir


def _make_run_and_env(tmp_path: Path) -> tuple[RunState, EnvMetadata, Path]:
    agenv_home = tmp_path / "agenv-home"
    env_dir = agenv_home / "envs" / "nanolize"
    venv_dir, shims_dir = env_dir / ".venv", env_dir / "shims"
    (venv_dir / "bin").mkdir(parents=True, exist_ok=True)
    shims_dir.mkdir(parents=True, exist_ok=True)
    (venv_dir / "bin" / "python").symlink_to(sys.executable)

    target_repo = _init_git_repo(tmp_path / "target-repo")
    run_id = "nanolize-test-001"
    run_dir = agenv_home / "runs" / run_id
    ws_dir = run_dir / "workspace"
    ws_dir.mkdir(parents=True, exist_ok=True)

    recipe, recipe_path = load_recipe("nanolize")
    env_meta = EnvMetadata(
        name=recipe.agent.name,
        version=recipe.agent.version,
        recipe_path=str(recipe_path),
        upstream_repo=recipe.agent.upstream_repo,
        upstream_ref=recipe.agent.upstream_ref,
        store_dir=str(agenv_home / "store" / "nanolize"),
        env_dir=str(env_dir),
        venv_dir=str(venv_dir),
        shims_dir=str(shims_dir),
        shims=["nanolize"],
    )
    run_state = RunState(
        run_id=run_id,
        agent_name="nanolize",
        recipe_path=str(recipe_path),
        harness=["claude", "agy"],
        model_profile="deepseek-test",
        target_repo=str(target_repo),
        workspace_dir=str(ws_dir),
        workspace_mode="git-worktree",
        sandbox="native",
        audit_log_path=str(run_dir / "audit.jsonl"),
    )
    return run_state, env_meta, agenv_home


def test_nanolize_recipe_schema_and_sha() -> None:
    rec, path = load_recipe("nanolize")
    assert rec.schema_version == "1.0" and rec.agent.name == "nanolize"
    assert rec.agent.upstream_repo == "https://github.com/NVlabs/nanolize"
    assert rec.agent.upstream_ref == NANOLIZE_UPSTREAM_SHA and len(rec.agent.upstream_ref) == 40
    assert rec.agent.integration_mode == "mcp_orchestrated"
    assert rec.runtime.python == ">=3.11" and rec.runtime.system_bins == ["git"]
    assert rec.runtime.shims == ["nanolize"] and len(rec.runtime.install_steps) == 2
    for key in (
        "DEEPSEEK_API_KEY",
        "ANTHROPIC_BASE_URL",
        "ANTHROPIC_AUTH_TOKEN",
        "ANTHROPIC_MODEL",
        "ANTHROPIC_DEFAULT_OPUS_MODEL",
        "ANTHROPIC_DEFAULT_SONNET_MODEL",
        "ANTHROPIC_DEFAULT_HAIKU_MODEL",
        "CLAUDE_CODE_SUBAGENT_MODEL",
        "OPENAI_API_KEY",
        "OPENAI_BASE_URL",
    ):
        assert key in rec.runtime.env_passthrough

    assert rec.isolation.workspace_mode == "git-worktree" and rec.isolation.sandbox == "native"
    assert rec.isolation.gpu_passthrough is False
    assert rec.fidelity.cleanup_command == "nanolize stop --all" and rec.fidelity.preserve_roles
    assert rec.harness.capabilities == ["file_read", "file_write", "shell_exec", "search", "mcp"]
    assert rec.harness.isolate_parent_context is True and rec.harness.max_turns == 40

    assert len(rec.mcp) == 1 and rec.mcp[0].name == "nanolize"
    assert rec.mcp[0].command == "nanolize" and rec.mcp[0].args == ["serve"]
    assert rec.mcp[0].env == {
        "XDG_CACHE_HOME": "{agenv_home}/cache",
        "CODEX_HOME": "{run_dir}/codex-home",
    }
    assert set(rec.role_ids()) == {"orchestrator", "discover", "run", "verify"}
    assert rec.get_role("orchestrator").prompt_source == "local://prompts/orchestrator.md"
    for fn in ("discover.md", "run.md", "verify.md"):
        assert (path.parent / "prompts" / fn).is_file()

    orch_txt = (path.parent / "prompts" / "orchestrator.md").read_text(encoding="utf-8")
    for tool in (
        "open_input_branch",
        "start_execution_review",
        "submit_execution_review",
        "execution_job_status",
        "stop_nanolize_processes",
        "unattended=True",
    ):
        assert tool in orch_txt
    assert "firewall" in orch_txt.lower()


def test_install_runner_env_shim_injects_env_preserves_protected_and_zero_secret_in_argv(
    tmp_path: Path,
) -> None:
    shim = install_runner_env_shim(tmp_path / "env", python_bin=Path(sys.executable))
    assert shim == (tmp_path / "env").resolve() / "shims" / "agenv-nanolize-runner-env"
    assert stat.S_IMODE(shim.stat().st_mode) == 0o755

    secret_val = "sk-test-deepseek-unit-secret-99999"
    extra_bin = str(tmp_path / "extra-bin")
    env_file = tmp_path / "runner-env.json"
    env_file.write_text(
        json.dumps(
            {
                "ANTHROPIC_AUTH_TOKEN": secret_val,
                "ANTHROPIC_BASE_URL": "https://api.deepseek.com/anthropic",
                "AGENV_EXTRA_PATH": extra_bin,
                "NANOLIZE_PRIVATE_PATHS": "/evil/overwrite",
                "NANOLIZE_PRIVATE_PATHS_JSON": '["/evil/overwrite"]',
                "NANOLIZE_RUNNER_DEADLINE": "999999",
                "PYTHONPATH": "/evil/pythonpath",
                "PATH": "/evil/path",
            }
        ),
        encoding="utf-8",
    )
    os.chmod(env_file, 0o600)

    child_code = (
        "import json, os, sys; print(json.dumps({"
        "'token': os.environ.get('ANTHROPIC_AUTH_TOKEN'), "
        "'base_url': os.environ.get('ANTHROPIC_BASE_URL'), "
        "'private': os.environ.get('NANOLIZE_PRIVATE_PATHS'), "
        "'private_json': os.environ.get('NANOLIZE_PRIVATE_PATHS_JSON'), "
        "'deadline': os.environ.get('NANOLIZE_RUNNER_DEADLINE'), "
        "'pythonpath': os.environ.get('PYTHONPATH'), "
        "'path': os.environ.get('PATH'), 'argv': sys.argv}))"
    )
    argv = [str(shim), "--env-file", str(env_file), "--", sys.executable, "-P", "-c", child_code]
    assert all(secret_val not in part for part in argv)

    base_env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "NANOLIZE_PRIVATE_PATHS": "/orig/private",
        "NANOLIZE_PRIVATE_PATHS_JSON": '["/orig/private"]',
        "NANOLIZE_RUNNER_DEADLINE": "12345",
        "PYTHONPATH": "/orig/pythonpath",
    }
    out = json.loads(
        subprocess.run(argv, env=base_env, capture_output=True, text=True, check=True).stdout
    )
    assert out["token"] == secret_val and out["base_url"] == "https://api.deepseek.com/anthropic"
    assert out["private"] == "/orig/private" and out["private_json"] == '["/orig/private"]'
    assert out["deadline"] == "12345" and out["pythonpath"] == "/orig/pythonpath"
    assert out["path"].startswith(extra_bin + os.pathsep) and "/evil/path" not in out["path"]
    assert all(secret_val not in arg for arg in out["argv"])


def test_prepare_nanolize_run_assets_schema_and_bwrap_invariants(tmp_path: Path) -> None:
    run_state, env_meta, _ = _make_run_and_env(tmp_path)
    fake_claude_dir = tmp_path / "claude-pkg" / "node_modules" / ".bin"
    fake_claude_dir.mkdir(parents=True)
    fake_claude = fake_claude_dir / "claude"
    fake_claude.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    fake_claude.chmod(0o755)

    secret_val = "sk-deepseek-prepare-assets-secret-1234"
    assets = prepare_nanolize_run_assets(
        run_state,
        env_meta,
        model_profile="deepseek-test",
        claude_bin=fake_claude,
        target_pkg_name="sample_pkg",
        source_env={"DEEPSEEK_API_KEY": secret_val, "UNRELATED_HOST_VAR": "no-copy"},
    )
    env_file = Path(assets["env_file"])
    assert stat.S_IMODE(env_file.stat().st_mode) == 0o600
    env_payload = json.loads(env_file.read_text(encoding="utf-8"))
    assert env_payload["DEEPSEEK_API_KEY"] == secret_val
    assert env_payload["ANTHROPIC_AUTH_TOKEN"] == secret_val
    assert env_payload["ANTHROPIC_MODEL"] == "deepseek-flash"
    assert "UNRELATED_HOST_VAR" not in env_payload
    assert str(fake_claude_dir) in env_payload["AGENV_EXTRA_PATH"].split(os.pathsep)

    settings_path = Path(assets["settings_path"])
    settings_raw = settings_path.read_text(encoding="utf-8")
    assert secret_val not in settings_raw and secret_val not in json.dumps(assets)
    settings = json.loads(settings_raw)
    assert set(settings) <= {
        "model",
        "effort",
        "sandbox",
        "hide",
        "expose",
        "record_dir",
        "path",
        "author",
        "controller",
        "role",
    }
    assert settings["model"] == "deepseek-flash" and settings["effort"] is None
    assert settings["sandbox"] == "bwrap"

    hide_paths = [Path(p) for p in settings["hide"]]
    expose_paths = [Path(p) for p in settings["expose"]]
    for must_hide in (
        Path(run_state.target_repo).resolve(),
        Path(assets["working_root"]).resolve(),
        Path(assets["state_root"]).resolve() / "code-index",
        env_file.resolve(),
    ):
        assert must_hide in hide_paths
    for must_expose in (
        Path(env_meta.venv_dir).resolve(),
        Path(assets["test_env_dir"]).resolve(),
        fake_claude_dir.resolve(),
    ):
        assert must_expose in expose_paths
    for exp in expose_paths:
        assert exp not in {Path("/tmp"), Path("/"), Path.home()}
        assert all(hid != exp and not hid.is_relative_to(exp) for hid in hide_paths)

    assert settings["author"]["tools"] == "Bash,Read,Edit,Write"
    assert settings["author"]["forbidden_in_dependencies"] == ["sample_pkg"]
    assert settings["controller"]["tools"] == "Bash,Read"
    assert Path(settings["controller"]["prompt_prefix"][0]).is_file()
    assert settings["role"]["tools"] == "Bash,Read,Write"
    assert "-P" in assets["runner_argv"]
    assert assets["runner_argv"][-4:] == [
        "-m",
        "nanolize.runners.claude_author",
        "--settings",
        str(settings_path),
    ]
    assert assets["strategy"] == "controller" and "strategy" not in assets["controller_policy"]
    assert "nanolize.runners.claude_controller" in assets["controller_policy"]["runner_argv"]
    assert "nanolize.runners.claude_role" in assets["check_validation"]["runner_argv"]

    # Default model_profile sets model=None and never exposes /tmp
    assets_def = prepare_nanolize_run_assets(
        run_state,
        env_meta,
        model_profile="default",
        claude_bin=Path("/tmp/fake-claude"),
        source_env={},
    )
    def_settings = json.loads(Path(assets_def["settings_path"]).read_text(encoding="utf-8"))
    assert def_settings["model"] is None and "/tmp" not in def_settings["expose"]


def test_probe_nanolize_mcp_stdio_and_cleanup(tmp_path: Path) -> None:
    run_state, env_meta, agenv_home = _make_run_and_env(tmp_path)
    run_dir = Path(run_state.audit_log_path).parent
    marker_file = tmp_path / "stop_env_capture.json"

    fake_nanolize = Path(env_meta.shims_dir) / "nanolize"
    fake_nanolize.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        "cmd = sys.argv[1] if len(sys.argv) > 1 else ''\n"
        "if cmd == 'serve':\n"
        "    for line in sys.stdin:\n"
        "        msg = json.loads(line)\n"
        "        m = msg.get('method')\n"
        "        if m == 'initialize':\n"
        "            r = {'protocolVersion': '2024-11-05', 'capabilities': {}, "
        "'serverInfo': {'name': 'nanolize-mock', 'version': '1.0'}}\n"
        "            out = {'jsonrpc': '2.0', 'id': msg['id'], 'result': r}\n"
        "            sys.stdout.write(json.dumps(out) + '\\n')\n"
        "            sys.stdout.flush()\n"
        "        elif m == 'tools/list':\n"
        "            tools = [{'name': n} for n in ['open_input_branch', 'start_execution_review', "
        "'submit_execution_review', 'execution_job_status', 'stop_nanolize_processes']]\n"
        "            out = {'jsonrpc': '2.0', 'id': msg['id'], 'result': {'tools': tools}}\n"
        "            sys.stdout.write(json.dumps(out) + '\\n')\n"
        "            sys.stdout.flush()\n"
        "elif cmd == 'stop':\n"
        f"    with open({str(marker_file)!r}, 'w', encoding='utf-8') as fh:\n"
        "        json.dump({'args': sys.argv[1:], 'xdg': os.environ.get('XDG_CACHE_HOME'), "
        "'codex': os.environ.get('CODEX_HOME')}, fh)\n",
        encoding="utf-8",
    )
    fake_nanolize.chmod(0o755)

    probe = probe_nanolize_mcp_stdio(env_meta, run_state, timeout_s=10.0)
    assert probe["ok"] is True and probe["tool_count"] == 5
    assert {"open_input_branch", "start_execution_review"} <= set(probe["tools"])

    env_file = run_dir / "runner-env.json"
    env_file.write_text('{"DEEPSEEK_API_KEY": "sk-dummy"}\n', encoding="utf-8")
    cleanup = cleanup_nanolize_run(env_meta, run_state)
    assert cleanup["ok"] is True and cleanup["env_file_removed"] is True and not env_file.exists()
    assert cleanup["stop_executed"] is True and cleanup["stop_returncode"] == 0

    captured = json.loads(marker_file.read_text(encoding="utf-8"))
    assert captured["args"] == ["stop", "--all"]
    assert captured["xdg"] == str((agenv_home / "cache").resolve())
    assert captured["codex"] == str((run_dir / "codex-home").resolve())


def _write_job(
    state_root: Path, job_id: str, *, verification: dict, config: dict, baseline: dict
) -> None:
    d = state_root / "jobs" / "jobs" / job_id
    d.mkdir(parents=True, exist_ok=True)
    (d / "verification.json").write_text(json.dumps(verification), encoding="utf-8")
    (d / "config.json").write_text(json.dumps(config), encoding="utf-8")
    (d / "baseline-result.json").write_text(json.dumps(baseline), encoding="utf-8")


def test_verify_nanolize_job_passing_and_failing_cases(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "repo")
    state_root = tmp_path / "state"
    base_cmd = [
        "/shim/agenv-nanolize-runner-env",
        "--env-file",
        "/run/runner-env.json",
        "--",
        "/venv/bin/python",
        "-P",
        "-m",
    ]
    good_cfg = {
        "runner_argv": [*base_cmd, "nanolize.runners.claude_author", "--settings", "/run/s.json"],
        "strategy": {
            "name": "controller",
            "runner_argv": [
                *base_cmd,
                "nanolize.runners.claude_controller",
                "--settings",
                "/run/s.json",
                "{result_path}",
                "{schema_path}",
            ],
        },
        "check_validation": {
            "runner_argv": [
                *base_cmd,
                "nanolize.runners.claude_role",
                "--settings",
                "/run/s.json",
                "{result_path}",
                "{schema_path}",
            ],
        },
    }
    good_base = {
        "environment": {"check_sandbox": "bwrap"},
        "size_measurement": {"total_tokens": 1000},
    }
    good_ver = {
        "status": "checks_passed",
        "checks": [
            {
                "name": "pytest-core",
                "scope": "retained",
                "status": "passed",
                "current": {"status": "passed"},
            },
            {"name": "legacy-retired", "scope": "retired", "status": "not_run"},
        ],
        "actual_size": {"baseline_tokens": 1000, "total_tokens": 420},
    }

    _write_job(state_root, "job-pass", verification=good_ver, config=good_cfg, baseline=good_base)
    ok = verify_nanolize_job(state_root, "job-pass", original_repo=repo)
    assert ok["ok"] is True and ok["checks_passed"] is True and ok["retained_check_count"] == 1
    assert (
        ok["sandbox"] == "bwrap" and ok["reduction_pct"] == 58.0 and ok["firewall_verified"] is True
    )
    assert (
        len(ok["firewall_roles"]) == 3 and ok["original_repo_clean"] is True and ok["errors"] == []
    )

    # Failed check, non-bwrap sandbox, and bypassed firewall all fail closed
    _write_job(
        state_root,
        "job-fail-check",
        verification={
            **good_ver,
            "status": "regressed",
            "checks": [
                {
                    "name": "pytest-core",
                    "scope": "retained",
                    "status": "regressed",
                    "current": {"status": "failed"},
                }
            ],
        },
        config=good_cfg,
        baseline=good_base,
    )
    fc = verify_nanolize_job(state_root, "job-fail-check", original_repo=repo)
    assert fc["ok"] is False and fc["failed_checks"] == ["pytest-core"]

    _write_job(
        state_root,
        "job-no-bwrap",
        verification={**good_ver, "sandbox": "none"},
        config=good_cfg,
        baseline={"environment": {"check_sandbox": "none"}},
    )
    assert (
        verify_nanolize_job(state_root, "job-no-bwrap", original_repo=repo)["sandbox_ok"] is False
    )

    _write_job(
        state_root,
        "job-no-fw",
        verification=good_ver,
        config={"runner_argv": ["python3", "custom_bypass.py"]},
        baseline=good_base,
    )
    assert (
        verify_nanolize_job(state_root, "job-no-fw", original_repo=repo)["firewall_verified"]
        is False
    )

    # Untracked .claude/ & managed AGENTS.md ok; user/symlinked AGENTS.md & stray files fail
    (repo / ".claude" / "agents").mkdir(parents=True)
    (repo / ".claude" / "agents" / "agenv-runner.md").write_text("# runner\n", encoding="utf-8")
    assert (
        verify_nanolize_job(state_root, "job-pass", original_repo=repo)["original_repo_clean"]
        is True
    )

    agents_md = repo / "AGENTS.md"
    agents_md.write_text("<!-- BEGIN agenv -->\nManaged\n<!-- END agenv -->\n", encoding="utf-8")
    assert (
        verify_nanolize_job(state_root, "job-pass", original_repo=repo)["original_repo_clean"]
        is True
    )

    agents_md.write_text("# Custom user agents doc\n", encoding="utf-8")
    assert (
        verify_nanolize_job(state_root, "job-pass", original_repo=repo)["original_repo_clean"]
        is False
    )

    outside = tmp_path / "outside-agents.md"
    outside.write_text("<!-- BEGIN agenv -->\n", encoding="utf-8")
    agents_md.unlink()
    agents_md.symlink_to(outside)
    assert (
        verify_nanolize_job(state_root, "job-pass", original_repo=repo)["original_repo_clean"]
        is False
    )
    agents_md.unlink()

    (repo / "untracked.txt").write_text("dirty\n", encoding="utf-8")
    assert (
        verify_nanolize_job(state_root, "job-pass", original_repo=repo)["original_repo_clean"]
        is False
    )


def test_mount_nanolize_claude_agy_and_zero_residue_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    agenv_home = tmp_path / "agenv-home"
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))
    target_repo = _init_git_repo(tmp_path / "biz-repo")

    env_dir = agenv_home / "envs" / "nanolize"
    store_dir = agenv_home / "store" / "nanolize"
    shims_dir = env_dir / "shims"
    store_dir.mkdir(parents=True)
    shims_dir.mkdir(parents=True)
    shim = shims_dir / "nanolize"
    shim.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    shim.chmod(0o755)
    _, recipe_path = load_recipe("nanolize")
    meta = EnvMetadata(
        name="nanolize",
        version="1.0.0",
        recipe_path=str(recipe_path),
        upstream_repo="https://github.com/NVlabs/nanolize",
        upstream_ref=NANOLIZE_UPSTREAM_SHA,
        store_dir=str(store_dir),
        env_dir=str(env_dir),
        shims_dir=str(shims_dir),
        shims=["nanolize"],
    )
    (env_dir / "env.json").write_text(json.dumps(meta.model_dump(mode="json")), encoding="utf-8")

    # Pre-seed isolated test-env python so offline mount never runs `uv pip install pytest`
    run_id = "nanolize-mount-001"
    test_py = agenv_home / "runs" / run_id / "nanolize-work" / "test-env" / "bin" / "python"
    test_py.parent.mkdir(parents=True, exist_ok=True)
    test_py.symlink_to(sys.executable)

    mount_res = runner.invoke(
        app,
        [
            "mount",
            "nanolize",
            "--target",
            str(target_repo),
            "--run-id",
            run_id,
            "--harness",
            "claude,agy",
            "--model-profile",
            "deepseek-test",
            "--json",
        ],
    )
    assert mount_res.exit_code == 0, mount_res.output
    assert json.loads(mount_res.stdout)["run_id"] == run_id

    claude_agent = target_repo / ".claude" / "agents" / "agenv-nanolize-orchestrator.md"
    claude_txt = claude_agent.read_text(encoding="utf-8")
    assert "model: deepseek-flash" in claude_txt and "mcp__nanolize__*" in claude_txt

    srv = json.loads((agenv_home / "runs" / run_id / "mcp.json").read_text("utf-8"))["mcpServers"][
        "nanolize"
    ]
    assert srv["command"] == str(shim) and srv["args"] == ["serve"]
    assert srv["env"]["XDG_CACHE_HOME"] == str((agenv_home / "cache").resolve())
    assert srv["env"]["CODEX_HOME"] == str((agenv_home / "runs" / run_id / "codex-home").resolve())

    agy_agent = target_repo / ".agents" / "agents" / "agenv-nanolize-orchestrator" / "agent.md"
    agy_mcp = target_repo / ".agents" / "mcp_config.json"
    assert agy_agent.is_file()
    assert json.loads(agy_mcp.read_text("utf-8"))["mcpServers"]["nanolize"]["command"] == str(shim)

    fin = runner.invoke(app, ["finish", run_id, "--cleanup", "--json"])
    assert fin.exit_code == 0, fin.output
    finished = json.loads(fin.stdout)
    assert finished["ok"] is True and finished["status"] == "CLEANED"
    assert finished["workspace_cleaned"] is True and finished["cleanup_command_rc"] == 0
    assert not (target_repo / ".claude").exists() and not (target_repo / ".agents").exists()

    st = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=target_repo,
        capture_output=True,
        text=True,
        check=True,
    )
    assert st.stdout.strip() == ""
