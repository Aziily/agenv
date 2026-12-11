"""Offline unit and integration tests for NVlabs/nanolize recipe and helpers."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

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
        files={
            "README.md": "# sample repo\n",
            "pkg.py": "def add(a, b):\n    return a + b\n",
        },
        message="initial",
    )
    return repo_dir


def _make_run_and_env(tmp_path: Path) -> tuple[RunState, EnvMetadata, Path]:
    agenv_home = tmp_path / "agenv-home"
    env_dir = agenv_home / "envs" / "nanolize"
    venv_dir = env_dir / ".venv"
    shims_dir = env_dir / "shims"
    (venv_dir / "bin").mkdir(parents=True, exist_ok=True)
    shims_dir.mkdir(parents=True, exist_ok=True)
    venv_py = venv_dir / "bin" / "python"
    venv_py.symlink_to(sys.executable)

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
        sandbox="bwrap",
        audit_log_path=str(run_dir / "audit.jsonl"),
    )
    return run_state, env_meta, agenv_home


def test_nanolize_recipe_schema_and_sha() -> None:
    recipe, recipe_path = load_recipe("nanolize")

    assert recipe.schema_version == "1.0"
    assert recipe.agent.name == "nanolize"
    assert recipe.agent.version == "1.0.0"
    assert recipe.agent.upstream_repo == "https://github.com/NVlabs/nanolize"
    assert recipe.agent.upstream_ref == NANOLIZE_UPSTREAM_SHA
    assert len(recipe.agent.upstream_ref) == 40
    assert recipe.agent.integration_mode == "mcp_orchestrated"

    assert recipe.runtime.python == ">=3.11"
    assert recipe.runtime.system_bins == ["git", "bwrap"]
    assert recipe.runtime.install_steps == [
        "uv venv .venv --python 3.12",
        "uv pip install --python .venv/bin/python {store_dir}",
    ]
    assert recipe.runtime.shims == ["nanolize"]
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
        assert key in recipe.runtime.env_passthrough

    assert recipe.isolation.workspace_mode == "git-worktree"
    assert recipe.isolation.sandbox == "bwrap"
    assert recipe.isolation.gpu_passthrough is False

    assert recipe.fidelity.cleanup_command == "nanolize stop --all"
    assert recipe.fidelity.preserve_roles is True

    assert recipe.harness.capabilities == ["file_read", "file_write", "shell_exec", "search", "mcp"]
    assert recipe.harness.isolate_parent_context is True
    assert recipe.harness.model_tier == "balanced"
    assert recipe.harness.max_turns == 40

    assert len(recipe.mcp) == 1
    mcp_spec = recipe.mcp[0]
    assert mcp_spec.name == "nanolize"
    assert mcp_spec.command == "nanolize"
    assert mcp_spec.args == ["serve"]
    assert mcp_spec.env == {
        "XDG_CACHE_HOME": "{agenv_home}/cache",
        "CODEX_HOME": "{run_dir}/codex-home",
    }

    assert set(recipe.role_ids()) == {"orchestrator", "discover", "run", "verify"}
    role = recipe.get_role("orchestrator")
    assert role.id == "orchestrator"
    assert role.prompt_source == "local://prompts/orchestrator.md"
    assert role.allowed_tools == ["file_read", "file_write", "shell_exec", "search", "mcp"]
    for role_prompt in ("discover.md", "run.md", "verify.md"):
        assert (recipe_path.parent / "prompts" / role_prompt).is_file()

    prompt_file = recipe_path.parent / "prompts" / "orchestrator.md"
    prompt_text = prompt_file.read_text(encoding="utf-8")
    for tool in (
        "open_input_branch",
        "start_execution_review",
        "submit_execution_review",
        "execution_job_status",
        "stop_nanolize_processes",
    ):
        assert tool in prompt_text
    assert "unattended=True" in prompt_text
    assert "firewall" in prompt_text.lower()
    assert "auto-merge" in prompt_text.lower() or "merged" in prompt_text.lower()


def test_install_runner_env_shim_injects_env_preserves_protected_and_zero_secret_in_argv(
    tmp_path: Path,
) -> None:
    env_dir = tmp_path / "env"
    shim = install_runner_env_shim(env_dir, python_bin=Path(sys.executable))

    assert shim == env_dir.resolve() / "shims" / "agenv-nanolize-runner-env"
    assert shim.is_file()
    assert shim.name not in {"sh", "bash", "dash", "zsh", "fish"}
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
                # Attempt to clobber protected upstream vars — shim must ignore these:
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
        "import json, os, sys; "
        "print(json.dumps({"
        "'token': os.environ.get('ANTHROPIC_AUTH_TOKEN'), "
        "'base_url': os.environ.get('ANTHROPIC_BASE_URL'), "
        "'private': os.environ.get('NANOLIZE_PRIVATE_PATHS'), "
        "'private_json': os.environ.get('NANOLIZE_PRIVATE_PATHS_JSON'), "
        "'deadline': os.environ.get('NANOLIZE_RUNNER_DEADLINE'), "
        "'pythonpath': os.environ.get('PYTHONPATH'), "
        "'path': os.environ.get('PATH'), "
        "'argv': sys.argv"
        "}))"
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
    proc = subprocess.run(argv, env=base_env, capture_output=True, text=True, check=True)
    out = json.loads(proc.stdout)

    assert out["token"] == secret_val
    assert out["base_url"] == "https://api.deepseek.com/anthropic"
    assert out["private"] == "/orig/private"
    assert out["private_json"] == '["/orig/private"]'
    assert out["deadline"] == "12345"
    assert out["pythonpath"] == "/orig/pythonpath"
    assert out["path"].startswith(extra_bin + os.pathsep)
    assert "/evil/path" not in out["path"]
    assert all(secret_val not in arg for arg in out["argv"])


def test_prepare_nanolize_run_assets_schema_and_bwrap_invariants(tmp_path: Path) -> None:
    run_state, env_meta, _ = _make_run_and_env(tmp_path)

    fake_claude_dir = tmp_path / "claude-pkg" / "node_modules" / ".bin"
    fake_claude_dir.mkdir(parents=True, exist_ok=True)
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
        source_env={
            "DEEPSEEK_API_KEY": secret_val,
            "UNRELATED_HOST_VAR": "should-not-be-copied",
        },
    )

    for key in (
        "shim_path",
        "env_file",
        "settings_path",
        "state_root",
        "working_root",
        "runner_argv",
        "controller_policy",
        "check_validation",
    ):
        assert key in assets

    # Verify runner-env.json permissions and content.
    env_file = Path(assets["env_file"])
    assert env_file.is_file()
    assert stat.S_IMODE(env_file.stat().st_mode) == 0o600
    env_payload = json.loads(env_file.read_text(encoding="utf-8"))
    assert env_payload["DEEPSEEK_API_KEY"] == secret_val
    assert env_payload["ANTHROPIC_AUTH_TOKEN"] == secret_val
    assert env_payload["ANTHROPIC_BASE_URL"] == "https://api.deepseek.com/anthropic"
    assert env_payload["ANTHROPIC_MODEL"] == "deepseek-flash"
    assert "UNRELATED_HOST_VAR" not in env_payload
    assert str(fake_claude_dir) in env_payload["AGENV_EXTRA_PATH"].split(os.pathsep)

    # Zero secret in settings file or returned argvs.
    settings_path = Path(assets["settings_path"])
    settings_raw = settings_path.read_text(encoding="utf-8")
    assert secret_val not in settings_raw
    assert secret_val not in json.dumps(assets)

    settings = json.loads(settings_raw)
    allowed_top_keys = {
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
    assert set(settings).issubset(allowed_top_keys)
    assert settings["model"] == "deepseek-flash"
    assert settings["effort"] is None
    assert settings["sandbox"] == "bwrap"

    hide_paths = [Path(p) for p in settings["hide"]]
    expose_paths = [Path(p) for p in settings["expose"]]
    assert Path(run_state.target_repo).resolve() in hide_paths
    assert Path(assets["working_root"]).resolve() in hide_paths
    assert (Path(assets["state_root"]).resolve() / "code-index") in hide_paths
    assert env_file.resolve() in hide_paths

    # Expose invariants: includes venv, test_env, claude_bin.parent; never /tmp or hide parent.
    assert Path(env_meta.venv_dir).resolve() in expose_paths
    assert Path(assets["test_env_dir"]).resolve() in expose_paths
    assert fake_claude_dir.resolve() in expose_paths
    for exp in expose_paths:
        assert exp != Path("/tmp")
        assert exp != Path("/")
        assert exp != Path.home()
        for hid in hide_paths:
            assert hid != exp
            assert not hid.is_relative_to(exp), f"expose {exp} is an ancestor of hidden {hid}"

    # Validate author / controller / role blocks.
    assert settings["author"]["tools"] == "Bash,Read,Edit,Write"
    assert settings["author"]["attempts"] == 2
    assert settings["author"]["retry_pause"] == 5
    assert settings["author"]["forbidden_in_dependencies"] == ["sample_pkg"]
    assert settings["controller"]["tools"] == "Bash,Read"
    assert len(settings["controller"]["prompt_prefix"]) == 1
    assert Path(settings["controller"]["prompt_prefix"][0]).is_file()
    assert settings["role"]["tools"] == "Bash,Read,Write"
    assert settings["role"]["path"] == [str(Path(assets["test_env_dir"]) / "bin")]

    # Validate argv templates and upstream safe-start compatibility.
    assert assets["runner_argv"][-4:] == [
        "-m",
        "nanolize.runners.claude_author",
        "--settings",
        str(settings_path),
    ]
    assert "-P" in assets["runner_argv"]
    assert assets["strategy"] == "controller"
    assert "strategy" not in assets["controller_policy"]
    assert "nanolize.runners.claude_controller" in assets["controller_policy"]["runner_argv"]
    assert "{result_path}" in assets["controller_policy"]["runner_argv"]
    assert "{schema_path}" in assets["controller_policy"]["runner_argv"]
    assert "nanolize.runners.claude_role" in assets["check_validation"]["runner_argv"]

    # If the upstream research clone is present on the host, validate directly against upstream!
    upstream_src = Path("/tmp/agenv-research/nanolize/src")
    if upstream_src.is_dir():
        sys.path.insert(0, str(upstream_src))
        try:
            from nanolize import leaf_test_validity as upstream_ltv
            from nanolize import runners as upstream_runners
            from nanolize.runners import _claude_session as upstream_claude
            from nanolize.strategies import controller as upstream_controller

            loaded = upstream_claude.load(str(settings_path))
            assert loaded["model"] == "deepseek-flash"
            assert loaded["sandbox"] == "bwrap"
            norm_ctrl = upstream_controller.normalize_policy(assets["controller_policy"])
            assert norm_ctrl["runner_argv"] == assets["controller_policy"]["runner_argv"]
            norm_cv = upstream_ltv.validate_policy(assets["check_validation"])
            assert norm_cv["runner_argv"] == assets["check_validation"]["runner_argv"]
            for argv in (
                assets["runner_argv"],
                assets["controller_policy"]["runner_argv"],
                assets["check_validation"]["runner_argv"],
            ):
                info = upstream_runners.started_module(argv)
                assert info is not None
                assert info["safe"] is True
                assert info["module"].startswith("nanolize.runners.claude_")
                upstream_runners.require_safe_start(argv)
        finally:
            sys.path.remove(str(upstream_src))

    # Default model_profile sets model=None and never exposes /tmp when claude_bin is in /tmp.
    tmp_claude = Path("/tmp/fake-agenv-claude-bin")
    assets_default = prepare_nanolize_run_assets(
        run_state,
        env_meta,
        model_profile="default",
        claude_bin=tmp_claude,
        source_env={},
    )
    default_settings = json.loads(Path(assets_default["settings_path"]).read_text(encoding="utf-8"))
    assert default_settings["model"] is None
    assert "/tmp" not in default_settings["expose"]


def test_probe_nanolize_mcp_stdio_and_cleanup(tmp_path: Path) -> None:
    run_state, env_meta, agenv_home = _make_run_and_env(tmp_path)
    run_dir = Path(run_state.audit_log_path).parent

    # Install a mock `nanolize` shim supporting both `serve` (stdio MCP) and `stop --all`.
    marker_file = tmp_path / "stop_env_capture.json"
    fake_nanolize = Path(env_meta.shims_dir) / "nanolize"
    fake_nanolize.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        "cmd = sys.argv[1] if len(sys.argv) > 1 else ''\n"
        "if cmd == 'serve':\n"
        "    for line in sys.stdin:\n"
        "        msg = json.loads(line)\n"
        "        method = msg.get('method')\n"
        "        if method == 'initialize':\n"
        "            resp = {'jsonrpc': '2.0', 'id': msg['id'], 'result': {\n"
        "                'protocolVersion': '2024-11-05', 'capabilities': {},\n"
        "                'serverInfo': {'name': 'nanolize-mock', 'version': '1.0'}\n"
        "            }}\n"
        "            sys.stdout.write(json.dumps(resp) + '\\n')\n"
        "            sys.stdout.flush()\n"
        "        elif method == 'tools/list':\n"
        "            resp = {'jsonrpc': '2.0', 'id': msg['id'], 'result': {'tools': [\n"
        "                {'name': 'open_input_branch'},\n"
        "                {'name': 'start_execution_review'},\n"
        "                {'name': 'submit_execution_review'},\n"
        "                {'name': 'execution_job_status'},\n"
        "                {'name': 'stop_nanolize_processes'},\n"
        "            ]}}\n"
        "            sys.stdout.write(json.dumps(resp) + '\\n')\n"
        "            sys.stdout.flush()\n"
        "elif cmd == 'stop':\n"
        f"    with open({str(marker_file)!r}, 'w', encoding='utf-8') as fh:\n"
        "        json.dump({'args': sys.argv[1:], 'xdg': os.environ.get('XDG_CACHE_HOME'), "
        "'codex': os.environ.get('CODEX_HOME')}, fh)\n"
        "    print('stopped')\n",
        encoding="utf-8",
    )
    fake_nanolize.chmod(0o755)

    probe = probe_nanolize_mcp_stdio(env_meta, run_state, timeout_s=10.0)
    assert probe["ok"] is True
    assert probe["tool_count"] == 5
    assert "open_input_branch" in probe["tools"]
    assert "start_execution_review" in probe["tools"]

    # Prepare runner-env.json then verify cleanup removes it and runs isolated stop --all.
    env_file = run_dir / "runner-env.json"
    env_file.write_text('{"DEEPSEEK_API_KEY": "sk-dummy"}\n', encoding="utf-8")
    cleanup = cleanup_nanolize_run(env_meta, run_state)
    assert cleanup["ok"] is True
    assert cleanup["env_file_removed"] is True
    assert not env_file.exists()
    assert cleanup["stop_executed"] is True
    assert cleanup["stop_returncode"] == 0

    captured = json.loads(marker_file.read_text(encoding="utf-8"))
    assert captured["args"] == ["stop", "--all"]
    assert captured["xdg"] == str((agenv_home / "cache").resolve())
    assert captured["codex"] == str((run_dir / "codex-home").resolve())


def _write_job_fixture(
    state_root: Path,
    job_id: str,
    *,
    verification: dict,
    config: dict,
    baseline: dict,
) -> Path:
    job_dir = state_root / "jobs" / "jobs" / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / "verification.json").write_text(json.dumps(verification), encoding="utf-8")
    (job_dir / "config.json").write_text(json.dumps(config), encoding="utf-8")
    (job_dir / "baseline-result.json").write_text(json.dumps(baseline), encoding="utf-8")
    return job_dir


def test_verify_nanolize_job_passing_and_failing_cases(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "repo")
    state_root = tmp_path / "state"

    good_config = {
        "runner_argv": [
            "/shim/agenv-nanolize-runner-env",
            "--env-file",
            "/run/runner-env.json",
            "--",
            "/venv/bin/python",
            "-P",
            "-m",
            "nanolize.runners.claude_author",
            "--settings",
            "/run/claude-runners.json",
        ],
        "strategy": {
            "name": "controller",
            "runner_argv": [
                "/shim/agenv-nanolize-runner-env",
                "--env-file",
                "/run/runner-env.json",
                "--",
                "/venv/bin/python",
                "-P",
                "-m",
                "nanolize.runners.claude_controller",
                "--settings",
                "/run/claude-runners.json",
                "{result_path}",
                "{schema_path}",
            ],
        },
        "check_validation": {
            "runner_argv": [
                "/shim/agenv-nanolize-runner-env",
                "--env-file",
                "/run/runner-env.json",
                "--",
                "/venv/bin/python",
                "-P",
                "-m",
                "nanolize.runners.claude_role",
                "--settings",
                "/run/claude-runners.json",
                "{result_path}",
                "{schema_path}",
            ]
        },
    }
    good_baseline = {
        "environment": {"check_sandbox": "bwrap"},
        "size_measurement": {"total_tokens": 1000},
    }
    good_verification = {
        "status": "checks_passed",
        "checks": [
            {
                "name": "pytest-core",
                "scope": "retained",
                "status": "passed",
                "current": {"status": "passed"},
            },
            {
                "name": "legacy-retired",
                "scope": "retired",
                "status": "not_run",
            },
        ],
        "actual_size": {
            "baseline_tokens": 1000,
            "total_tokens": 420,
        },
    }

    # 1. Passing case
    _write_job_fixture(
        state_root,
        "job-pass",
        verification=good_verification,
        config=good_config,
        baseline=good_baseline,
    )
    res_ok = verify_nanolize_job(state_root, "job-pass", original_repo=repo)
    assert res_ok["ok"] is True
    assert res_ok["checks_passed"] is True
    assert res_ok["retained_check_count"] == 1
    assert res_ok["failed_checks"] == []
    assert res_ok["sandbox"] == "bwrap"
    assert res_ok["sandbox_ok"] is True
    assert res_ok["original_tokens"] == 1000
    assert res_ok["delivered_tokens"] == 420
    assert res_ok["reduction_pct"] == 58.0
    assert res_ok["firewall_verified"] is True
    assert len(res_ok["firewall_roles"]) == 3
    assert res_ok["original_repo_clean"] is True
    assert res_ok["errors"] == []

    # 2. Failed/tampered retained check
    bad_ver = {
        **good_verification,
        "status": "regressed",
        "checks": [
            {
                "name": "pytest-core",
                "scope": "retained",
                "status": "regressed",
                "current": {"status": "failed"},
            }
        ],
    }
    _write_job_fixture(
        state_root,
        "job-failed-check",
        verification=bad_ver,
        config=good_config,
        baseline=good_baseline,
    )
    res_fail_check = verify_nanolize_job(state_root, "job-failed-check", original_repo=repo)
    assert res_fail_check["ok"] is False
    assert res_fail_check["checks_passed"] is False
    assert res_fail_check["failed_checks"] == ["pytest-core"]

    # 3. Non-bwrap sandbox must be rejected
    _write_job_fixture(
        state_root,
        "job-no-bwrap",
        verification={**good_verification, "sandbox": "none"},
        config=good_config,
        baseline={"environment": {"check_sandbox": "none"}},
    )
    res_no_bwrap = verify_nanolize_job(state_root, "job-no-bwrap", original_repo=repo)
    assert res_no_bwrap["ok"] is False
    assert res_no_bwrap["sandbox_ok"] is False

    # 4. Missing upstream firewall role in config.json must be rejected
    _write_job_fixture(
        state_root,
        "job-no-firewall",
        verification=good_verification,
        config={"runner_argv": ["python3", "custom_bypass.py"]},
        baseline=good_baseline,
    )
    res_no_fw = verify_nanolize_job(state_root, "job-no-firewall", original_repo=repo)
    assert res_no_fw["ok"] is False
    assert res_no_fw["firewall_verified"] is False

    # 4b. Untracked .claude/ from `agenv init --bootloader` must NOT falsely flag dirty repo
    claude_runner = repo / ".claude" / "agents" / "agenv-runner.md"
    claude_runner.parent.mkdir(parents=True, exist_ok=True)
    claude_runner.write_text("# runner\n", encoding="utf-8")
    res_with_init = verify_nanolize_job(state_root, "job-pass", original_repo=repo)
    assert res_with_init["ok"] is True
    assert res_with_init["original_repo_clean"] is True

    # 4c. Untracked agenv-managed AGENTS.md (regular file with <!-- BEGIN agenv -->) is ignored
    agents_md = repo / "AGENTS.md"
    agents_md.write_text(
        "<!-- BEGIN agenv -->\nManaged instructions\n<!-- END agenv -->\n",
        encoding="utf-8",
    )
    res_with_agents_md = verify_nanolize_job(state_root, "job-pass", original_repo=repo)
    assert res_with_agents_md["ok"] is True
    assert res_with_agents_md["original_repo_clean"] is True

    # 4d. Untracked user AGENTS.md WITHOUT agenv marker IS flagged as dirty
    agents_md.write_text("# Custom user agents doc\n", encoding="utf-8")
    res_user_agents_md = verify_nanolize_job(state_root, "job-pass", original_repo=repo)
    assert res_user_agents_md["ok"] is False
    assert res_user_agents_md["original_repo_clean"] is False

    # 4e. Symlinked AGENTS.md is NEVER ignored even if target contains the marker
    marker_outside = tmp_path / "outside-agents.md"
    marker_outside.write_text("<!-- BEGIN agenv -->\n", encoding="utf-8")
    agents_md.unlink()
    agents_md.symlink_to(marker_outside)
    res_sym_agents_md = verify_nanolize_job(state_root, "job-pass", original_repo=repo)
    assert res_sym_agents_md["ok"] is False
    assert res_sym_agents_md["original_repo_clean"] is False
    agents_md.unlink()

    # 5. Dirty original repo must be flagged
    (repo / "untracked.txt").write_text("dirty\n", encoding="utf-8")
    res_dirty = verify_nanolize_job(state_root, "job-pass", original_repo=repo)
    assert res_dirty["ok"] is False
    assert res_dirty["original_repo_clean"] is False


def test_mount_nanolize_claude_agy_and_zero_residue_cleanup(tmp_path: Path, monkeypatch) -> None:
    agenv_home = tmp_path / "agenv-home"
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))
    target_repo = _init_git_repo(tmp_path / "biz-repo")

    # Pre-seed an isolated mock nanolize env so mount resolves the shim path cleanly.
    env_dir = agenv_home / "envs" / "nanolize"
    shims_dir = env_dir / "shims"
    shims_dir.mkdir(parents=True, exist_ok=True)
    nanolize_shim = shims_dir / "nanolize"
    nanolize_shim.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    nanolize_shim.chmod(0o755)
    _, recipe_path = load_recipe("nanolize")
    env_meta = EnvMetadata(
        name="nanolize",
        version="1.0.0",
        recipe_path=str(recipe_path),
        upstream_repo="https://github.com/NVlabs/nanolize",
        upstream_ref=NANOLIZE_UPSTREAM_SHA,
        env_dir=str(env_dir),
        shims_dir=str(shims_dir),
        shims=["nanolize"],
    )
    (env_dir / "env.json").write_text(
        json.dumps(env_meta.model_dump(mode="json")), encoding="utf-8"
    )

    mount_res = runner.invoke(
        app,
        [
            "mount",
            "nanolize",
            "--target",
            str(target_repo),
            "--harness",
            "claude,agy",
            "--model-profile",
            "deepseek-test",
            "--json",
        ],
    )
    assert mount_res.exit_code == 0, mount_res.output
    mounted = json.loads(mount_res.stdout)
    assert mounted["ok"] is True
    run_id = mounted["run_id"]

    # Check Claude native subagent & scoped MCP config.
    claude_agent = target_repo / ".claude" / "agents" / "agenv-nanolize-orchestrator.md"
    assert claude_agent.is_file()
    claude_text = claude_agent.read_text(encoding="utf-8")
    assert "model: deepseek-flash" in claude_text
    assert "mcp__nanolize__*" in claude_text

    run_mcp = agenv_home / "runs" / run_id / "mcp.json"
    assert run_mcp.is_file()
    run_mcp_doc = json.loads(run_mcp.read_text(encoding="utf-8"))
    srv = run_mcp_doc["mcpServers"]["nanolize"]
    assert srv["command"] == str(nanolize_shim)
    assert srv["args"] == ["serve"]
    assert srv["env"]["XDG_CACHE_HOME"] == str((agenv_home / "cache").resolve())
    assert srv["env"]["CODEX_HOME"] == str((agenv_home / "runs" / run_id / "codex-home").resolve())

    # Check Antigravity (agy) native subagent & project-scoped MCP config.
    agy_agent = target_repo / ".agents" / "agents" / "agenv-nanolize-orchestrator" / "agent.md"
    agy_mcp = target_repo / ".agents" / "mcp_config.json"
    assert agy_agent.is_file()
    assert agy_mcp.is_file()
    agy_mcp_doc = json.loads(agy_mcp.read_text(encoding="utf-8"))
    assert agy_mcp_doc["mcpServers"]["nanolize"]["command"] == str(nanolize_shim)

    # Finish with --cleanup and verify zero residue in target repo.
    finish_res = runner.invoke(app, ["finish", run_id, "--cleanup", "--json"])
    assert finish_res.exit_code == 0, finish_res.output
    finished = json.loads(finish_res.stdout)
    assert finished["ok"] is True
    assert finished["status"] == "CLEANED"
    assert finished["workspace_cleaned"] is True
    assert finished["cleanup_command_rc"] == 0

    assert not claude_agent.exists()
    assert not agy_agent.exists()
    assert not agy_mcp.exists()
    assert not (target_repo / ".claude").exists()
    assert not (target_repo / ".agents").exists()

    git_status = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=target_repo,
        capture_output=True,
        text=True,
        check=True,
    )
    assert git_status.stdout.strip() == ""
