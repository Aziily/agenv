"""Unit & E2E tests for `agenv run` orchestrator, platform metadata, and smart skill summaries."""

from __future__ import annotations

import json
import os
import stat
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from agenv.bootloader import _extract_oversized_skill_summary, render_boot_md
from agenv.cli import app
from agenv.errors import AgenvError
from agenv.lineage import list_registry, load_workflow_playbook, render_recipe_toml
from agenv.orchestrator import execute_agent_run, plan_agent_run
from agenv.profiles import add_profile, use_profile
from agenv.project import init_project_manifest
from agenv.runner import create_run
from agenv.schema import load_recipe

runner = CliRunner()


def _init_git_repo(repo_dir: Path) -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=repo_dir, check=True)
    subprocess.run(["git", "config", "user.email", "test@agenv.local"], cwd=repo_dir, check=True)
    subprocess.run(["git", "config", "user.name", "agenv test"], cwd=repo_dir, check=True)
    (repo_dir / "README.md").write_text("# demo repo\n", encoding="utf-8")
    (repo_dir / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (repo_dir / "tests").mkdir(exist_ok=True)
    (repo_dir / "tests" / "test_app.py").write_text(
        "import sys\nfrom pathlib import Path\n"
        "sys.path.insert(0, str(Path(__file__).resolve().parents[1]))\n"
        "from app import add\n\ndef test_add():\n    assert add(2, 3) == 5\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "."], cwd=repo_dir, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "initial"], cwd=repo_dir, check=True)


@pytest.mark.parametrize("harness", ["claude", "codex", "dsh", "agy"])
def test_plan_agent_run_all_four_harnesses_zero_side_effects(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    harness: str,
) -> None:
    agenv_home = tmp_path / "agenv-home"
    proj_dir = tmp_path / "proj"
    proj_dir.mkdir()
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))

    plan = plan_agent_run(
        "deep-code-review::reviewer",
        target_root=proj_dir,
        task="Review app.py for edge cases",
        harness=harness,
        sandbox="none",
        agenv_home=agenv_home,
    )
    assert plan["ok"] is True
    assert plan["dry_run"] is True
    assert plan["harness"] == harness
    assert plan["role"] == "reviewer"
    assert plan["readonly"] is True
    assert plan["isolated_env_vars"]["AGENV_HOME"] == str(agenv_home.resolve())
    assert not (agenv_home / "runs").exists()

    env_keys = set(plan["isolated_env_vars"].keys())
    if harness == "claude":
        assert "CLAUDE_CONFIG_DIR" in env_keys
    elif harness == "codex":
        assert "CODEX_HOME" in env_keys
    elif harness == "dsh":
        assert {"DSH_HOME", "DSH_AGENTS_HOME"} <= env_keys
    elif harness == "agy":
        assert "GEMINI_CLI_HOME" in env_keys


def test_plan_agent_run_inherits_project_and_active_profile_and_platform_guard(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agenv_home = tmp_path / "agenv-home"
    proj_dir = tmp_path / "proj"
    proj_dir.mkdir()
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))
    monkeypatch.setattr("agenv.paths.sys.platform", "darwin")

    add_profile(
        "local-vllm",
        provider="openai-compatible",
        base_url="http://127.0.0.1:8000/v1",
        api_key_env="VLLM_API_KEY",
        fast_model="vllm-small",
        balanced_model="vllm-mid",
        strong_model="vllm-large",
        agenv_home=agenv_home,
    )
    use_profile("local-vllm", agenv_home=agenv_home)
    init_project_manifest(
        proj_dir,
        harnesses=["claude"],
        sandbox="none",
        agenv_home=agenv_home,
    )

    plan = plan_agent_run(
        "nanolize::discover",
        target_root=proj_dir,
        agenv_home=agenv_home,
    )
    assert plan["model_profile"] == "local-vllm"
    assert plan["resolved_model"] == "vllm-mid"
    assert plan["isolated_env_vars"]["ANTHROPIC_BASE_URL"] == "http://127.0.0.1:8000/v1"
    assert plan["runtime_key_mappings"] == {"ANTHROPIC_AUTH_TOKEN": "$VLLM_API_KEY"}
    assert "VLLM_API_KEY" in plan["referenced_api_key_envs"]
    assert len(plan["platform_warnings"]) == 1
    assert plan["platform_warnings"][0]["name"] == "nanolize"

    # strict_platform fails closed on darwin for linux-only nanolize
    with pytest.raises(AgenvError, match="Platform mismatch"):
        plan_agent_run(
            "nanolize::discover",
            target_root=proj_dir,
            strict_platform=True,
            agenv_home=agenv_home,
        )


def test_execute_agent_run_full_lifecycle_with_isolated_fake_harness(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agenv_home = tmp_path / "agenv-home"
    repo_dir = tmp_path / "repo"
    _init_git_repo(repo_dir)
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))

    # Create a fake executable `claude` harness in a local bin dir
    fake_bin_dir = tmp_path / "fake-bin"
    fake_bin_dir.mkdir()
    marker_file = tmp_path / "harness-observed.json"
    fake_claude = fake_bin_dir / "claude"
    fake_claude.write_text(
        f"""#!/bin/sh
python3 - <<'PY'
import json, os, pathlib
pathlib.Path({str(marker_file)!r}).write_text(json.dumps({{
    "cwd": os.getcwd(),
    "claude_config_dir": os.environ.get("CLAUDE_CONFIG_DIR", ""),
    "agenv_home": os.environ.get("AGENV_HOME", ""),
}}))
PY
echo "completed with token sk-1234567890abcdefghijklmnop"
exit 0
""",
        encoding="utf-8",
    )
    fake_claude.chmod(fake_claude.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{fake_bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")

    result = execute_agent_run(
        "deep-code-review::reviewer",
        target_root=repo_dir,
        task="Audit app.py",
        harness="claude",
        sandbox="none",
        agenv_home=agenv_home,
    )
    assert result["ok"] is True, result
    assert result["harness_returncode"] == 0
    assert result["verification"]["ok"] is True
    assert result["cleanup"]["status"] == "CLEANED"
    # Secret must be redacted from stdout_excerpt
    assert "sk-1234567890" not in result["stdout_excerpt"]

    # Confirm harness ran inside isolated workspace & isolated CLAUDE_CONFIG_DIR
    observed = json.loads(marker_file.read_text(encoding="utf-8"))
    assert str(agenv_home.resolve()) in observed["claude_config_dir"]
    assert observed["agenv_home"] == str(agenv_home.resolve())
    assert observed["cwd"] != str(repo_dir.resolve())

    # Confirm failing harness still triggers guaranteed cleanup and returns ok=False
    fake_claude.write_text("#!/bin/sh\necho boom >&2\nexit 1\n", encoding="utf-8")
    failed_res = execute_agent_run(
        "deep-code-review::reviewer",
        target_root=repo_dir,
        task="Audit app.py",
        harness="claude",
        sandbox="none",
        no_verify=True,
        agenv_home=agenv_home,
    )
    assert failed_res["ok"] is False
    assert failed_res["harness_returncode"] == 1
    assert failed_res["cleanup"]["status"] == "CLEANED"


def test_cli_run_dry_run_json(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    agenv_home = tmp_path / "agenv-home"
    proj_dir = tmp_path / "cli-run-proj"
    proj_dir.mkdir()
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))

    res = runner.invoke(
        app,
        [
            "run",
            "deep-code-review::reviewer",
            "--target",
            str(proj_dir),
            "--harness",
            "claude",
            "--sandbox",
            "none",
            "--dry-run",
            "--json",
        ],
    )
    assert res.exit_code == 0, res.output
    data = json.loads(res.output)
    assert data["ok"] is True
    assert data["dry_run"] is True
    assert data["coord"] == "verify::local::deep-code-review::main"


def test_oversized_skill_summary_extraction_and_boot_md(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agenv_home = tmp_path / "agenv-home"
    repo_dir = tmp_path / "repo"
    _init_git_repo(repo_dir)
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))

    # Build oversized Python skill (>4000 chars)
    big_py = '"""Upstream verification harness for kernel benchmarks."""\n\n'
    big_py += "class BenchmarkRunner:\n    '''Executes deterministic A-B-A timing gates.'''\n"
    big_py += "    pass\n\n"
    big_py += "def run_gate(workspace, timeout_s=60):\n    '''Run frozen judge checks.'''\n"
    big_py += "    return True\n\n"
    big_py += "# " + ("padding line for oversized test\n# " * 200)
    assert len(big_py) > 4000

    py_summary = _extract_oversized_skill_summary("upstream://bench/runner.py", big_py)
    assert "Upstream verification harness" in py_summary
    assert "class BenchmarkRunner" in py_summary
    assert "def run_gate(workspace, timeout_s)" in py_summary

    big_md = "# Architecture Overview\nCore pipeline notes.\n\n## Gate 1\nCheck hashes.\n"
    big_md += ("Details line.\n" * 400)
    md_summary = _extract_oversized_skill_summary("local://guide.md", big_md)
    assert "# Architecture Overview" in md_summary
    assert "## Gate 1" in md_summary

    big_toml = "[agent]\nname = 'demo'\n[isolation]\nsandbox = 'auto'\n" + ("# x\n" * 1500)
    toml_summary = _extract_oversized_skill_summary("local://sample.toml", big_toml)
    assert "`[agent]`" in toml_summary
    assert "`[isolation]`" in toml_summary

    # Verify render_boot_md emits Skill Summary for oversized skill card
    rdir = tmp_path / "big-skill-recipe"
    rdir.mkdir()
    (rdir / "big_skill.py").write_text(big_py, encoding="utf-8")
    (rdir / "agenv.toml").write_text(
        """schema_version = "1.1"
[agent]
name = "big-skill-demo"
version = "0.1.0"
description = "Demo oversized skill summary"
integration_mode = "native_subagent"

[isolation]
workspace_mode = "git-worktree"
sandbox = "none"

[[roles]]
id = "worker"
phase = 1
description = "Worker with big skill"
prompt_source = "inline://Follow the benchmark runner."
skill_sources = ["local://big_skill.py"]
allowed_tools = ["file_read"]
""",
        encoding="utf-8",
    )
    recipe, rpath = load_recipe(rdir / "agenv.toml")
    state = create_run(
        recipe,
        rpath,
        repo_dir,
        harness=["claude"],
        mode="bootloader",
        agenv_home=agenv_home,
    )
    boot_path = render_boot_md(recipe, state, recipe_dir=rdir, role_id="worker")
    boot_text = boot_path.read_text(encoding="utf-8")
    assert "##### Skill Summary (`local://big_skill.py`" in boot_text
    assert "class BenchmarkRunner" in boot_text
    assert "def run_gate(workspace, timeout_s)" in boot_text


def test_registry_playbook_and_toml_roundtrip_preserve_platform_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("agenv.paths.sys.platform", "darwin")
    entries = list_registry()
    nano = next(e for e in entries if e.agent_name == "nanolize")
    assert nano.platforms == ["linux"]
    assert nano.requires_linux_bwrap_internal is True
    assert nano.platform_supported is False
    assert "Linux" in nano.platform_notes

    pb = load_workflow_playbook("nanolize")
    assert pb["platforms"] == ["linux"]
    assert pb["platform_supported"] is False
    assert "Platform Compatibility Warning" in pb["markdown"]

    recipe, _ = load_recipe("nanolize")
    rendered = render_recipe_toml(recipe)
    assert 'platforms = ["linux"]' in rendered
    assert "requires_linux_bwrap_internal = true" in rendered


def test_orchestrator_env_allowlist_custom_key_mapping_sandbox_pin_and_dsh_codex(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agenv_home = tmp_path / "agenv-home"
    repo_dir = tmp_path / "repo"
    _init_git_repo(repo_dir)
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))
    # Set unrelated ambient secret AND ambient AGENV_SANDBOX=none to verify both are blocked
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "aws-super-secret-must-not-leak")
    monkeypatch.setenv("AGENV_SANDBOX", "none")

    add_profile(
        "sglang-local",
        provider="openai-compatible",
        base_url="http://127.0.0.1:30000/v1",
        api_key_env="SGLANG_LOCAL_TOKEN",
        fast_model="qwen-fast",
        balanced_model="qwen-mid",
        strong_model="qwen-strong",
        agenv_home=agenv_home,
    )

    fake_bin_dir = tmp_path / "fake-bin"
    fake_bin_dir.mkdir()
    monkeypatch.setenv("PATH", f"{fake_bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")

    # Fake codex binary recording env & args
    marker = tmp_path / "codex-obs.json"
    fake_codex = fake_bin_dir / "codex"
    fake_codex.write_text(
        f"""#!/bin/sh
python3 - "$@" <<'PY'
import json, os, pathlib, sys
pathlib.Path({str(marker)!r}).write_text(json.dumps({{
    "argv": sys.argv[1:],
    "openai_key": os.environ.get("OPENAI_API_KEY", ""),
    "openai_url": os.environ.get("OPENAI_BASE_URL", ""),
    "aws_key": os.environ.get("AWS_SECRET_ACCESS_KEY", ""),
    "agenv_sandbox": os.environ.get("AGENV_SANDBOX", ""),
    "xdg_config": os.environ.get("XDG_CONFIG_HOME", ""),
    "codex_home": os.environ.get("CODEX_HOME", ""),
}}))
PY
echo "leaked custom key: $SGLANG_LOCAL_TOKEN"
exit 0
""",
        encoding="utf-8",
    )
    fake_codex.chmod(fake_codex.stat().st_mode | stat.S_IXUSR)

    # Missing required SGLANG_LOCAL_TOKEN must fail fast before creating worktree
    monkeypatch.delenv("SGLANG_LOCAL_TOKEN", raising=False)
    with pytest.raises(AgenvError, match="SGLANG_LOCAL_TOKEN"):
        execute_agent_run(
            "deep-code-review::reviewer",
            target_root=repo_dir,
            harness="codex",
            model_profile="sglang-local",
            sandbox="auto",
            agenv_home=agenv_home,
        )
    assert list((agenv_home / "runs").iterdir()) == []

    # Now set a custom token (intentionally without sk- prefix to test extra_secrets redaction)
    custom_secret = "tok_custom_local_secret_987654321"
    monkeypatch.setenv("SGLANG_LOCAL_TOKEN", custom_secret)
    res = execute_agent_run(
        "deep-code-review::reviewer",
        target_root=repo_dir,
        harness="codex",
        model_profile="sglang-local",
        sandbox="auto",
        no_verify=True,
        agenv_home=agenv_home,
    )
    assert res["ok"] is True, res
    assert custom_secret not in res["stdout_excerpt"]

    obs = json.loads(marker.read_text(encoding="utf-8"))
    assert obs["openai_key"] == custom_secret
    assert obs["openai_url"] == "http://127.0.0.1:30000/v1"
    assert obs["aws_key"] == ""
    assert obs["agenv_sandbox"] == "auto"
    assert str(agenv_home.resolve()) in obs["xdg_config"]
    assert str(agenv_home.resolve()) in obs["codex_home"]

    # Fake dsh binary verifies run-scoped overlay (readonly -> default agenv-runner-ro)
    dsh_marker = tmp_path / "dsh-obs.json"
    fake_dsh = fake_bin_dir / "dsh"
    fake_dsh.write_text(
        f"""#!/bin/sh
python3 - "$@" <<'PY'
import json, os, pathlib, sys
overlay_idx = sys.argv.index("--patch") + 1
overlay_path = pathlib.Path(sys.argv[overlay_idx])
pathlib.Path({str(dsh_marker)!r}).write_text(json.dumps({{
    "overlay_path": str(overlay_path),
    "overlay_text": overlay_path.read_text(encoding="utf-8"),
    "dsh_home": os.environ.get("DSH_HOME", ""),
}}))
PY
exit 0
""",
        encoding="utf-8",
    )
    fake_dsh.chmod(fake_dsh.stat().st_mode | stat.S_IXUSR)

    dsh_res = execute_agent_run(
        "deep-code-review::reviewer",
        target_root=repo_dir,
        harness="dsh",
        model_profile="sglang-local",
        sandbox="none",
        no_verify=True,
        agenv_home=agenv_home,
    )
    assert dsh_res["ok"] is True, dsh_res
    dsh_obs = json.loads(dsh_marker.read_text(encoding="utf-8"))
    assert "dsh-runner.yml" in dsh_obs["overlay_path"]
    assert "default: agenv-runner-ro" in dsh_obs["overlay_text"]
    # Target repo itself was NOT mutated with untracked .dsh/ files
    assert not (repo_dir / ".dsh").exists()


def test_orchestrator_timeout_decoding_and_markdown_fence_summary(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agenv_home = tmp_path / "agenv-home"
    repo_dir = tmp_path / "repo"
    _init_git_repo(repo_dir)
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))

    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    slow_claude = fake_bin / "claude"
    slow_claude.write_text("#!/bin/sh\necho starting\nsleep 5\n", encoding="utf-8")
    slow_claude.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}")

    res = execute_agent_run(
        "deep-code-review::reviewer",
        target_root=repo_dir,
        harness="claude",
        sandbox="none",
        no_verify=True,
        timeout_s=0.2,
        agenv_home=agenv_home,
    )
    assert res["ok"] is False
    assert res["harness_returncode"] == 124
    assert "timed out" in res["stderr_excerpt"]
    assert res["cleanup"]["status"] == "CLEANED"

    # Reject timeout <= 0 and $HOME target
    with pytest.raises(AgenvError, match="Timeout must be > 0"):
        execute_agent_run(
            "deep-code-review::reviewer",
            target_root=repo_dir,
            timeout_s=0,
            dry_run=True,
            agenv_home=agenv_home,
        )
    with pytest.raises(AgenvError, match="Refusing to write"):
        plan_agent_run("deep-code-review::reviewer", target_root=Path.home(), agenv_home=agenv_home)

    # Markdown summary ignores `#` comments inside fenced code blocks
    md_with_fence = (
        "# Real Title\nIntro.\n\n```bash\n# NOT A HEADING\necho hi\n```\n\n## Second Section\nBody."
    )
    summary = _extract_oversized_skill_summary("local://doc.md", md_with_fence)
    assert "# Real Title" in summary
    assert "## Second Section" in summary
    assert "NOT A HEADING" not in summary


def test_orchestrator_researchboost_unfrozen_fails_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agenv_home = tmp_path / "agenv-home"
    repo_dir = tmp_path / "repo"
    _init_git_repo(repo_dir)
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))

    # Pretend researchboost env + store is installed so execute_agent_run reaches freeze/verify
    env_dir = agenv_home / "envs" / "researchboost"
    store_dir = agenv_home / "store" / "rba-dummy"
    (store_dir / "goal" / "templates").mkdir(parents=True)
    (store_dir / "goal" / "templates" / "FORMULATOR_BRIEF.md").write_text(
        "# Formulator brief\n",
        encoding="utf-8",
    )
    env_dir.mkdir(parents=True)
    (env_dir / "env.json").write_text(
        json.dumps(
            {
                "name": "researchboost",
                "version": "1.0.0",
                "recipe_path": "",
                "env_dir": str(env_dir),
                "venv_dir": "",
                "store_dir": str(store_dir),
                "shims_dir": "",
            }
        ),
        encoding="utf-8",
    )

    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    fake_claude = fake_bin / "claude"
    fake_claude.write_text("#!/bin/sh\necho ok\nexit 0\n", encoding="utf-8")
    fake_claude.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}")

    # With --no-freeze and no_verify=False, ResearchBoost MUST fail closed (never generic pass)
    res = execute_agent_run(
        "researchboost::formulator",
        target_root=repo_dir,
        harness="claude",
        sandbox="none",
        no_freeze=True,
        no_verify=False,
        agenv_home=agenv_home,
    )
    assert res["ok"] is False
    assert res["verification"]["status"] == "FAIL_ERROR"
    assert "not been frozen" in res["verification"]["detail"]


def test_orchestrator_loopback_no_proxy_darwin_seatbelt_and_agy_url(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from agenv.orchestrator import _merge_no_proxy

    # _merge_no_proxy unit edge cases (empty, lowercase-only, wildcard "*", case-insensitive dedupe)
    assert _merge_no_proxy("", "") == "127.0.0.1,localhost,::1"
    assert _merge_no_proxy("", "corp.local") == "corp.local,127.0.0.1,localhost,::1"
    assert _merge_no_proxy("corp.local,CORP.LOCAL", "LOCALHOST,extra.io") == (
        "corp.local,LOCALHOST,extra.io,127.0.0.1,::1"
    )
    assert _merge_no_proxy("*", "corp.local") == "*"
    assert _merge_no_proxy("corp.local", "*") == "*"

    agenv_home = tmp_path / "agenv-home"
    proj_dir = tmp_path / "proj"
    proj_dir.mkdir()
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))
    monkeypatch.setenv("NO_PROXY", "internal.corp,localhost")
    monkeypatch.setenv("no_proxy", "extra.internal")
    monkeypatch.setattr("agenv.paths.sys.platform", "darwin")
    monkeypatch.setattr(
        "agenv.orchestrator.resolve_effective_sandbox",
        lambda mode: ("none" if mode == "none" else "seatbelt", "mock"),
    )

    add_profile(
        "bridge-loopback",
        provider="openai-compatible",
        base_url="http://127.0.0.2:43123/v1",
        api_key_env="BRIDGE_KEY",
        fast_model="deepseek-flash",
        balanced_model="deepseek-mid",
        strong_model="deepseek-v4-pro",
        agenv_home=agenv_home,
    )

    # 1. Codex writable role on macOS under effective_sandbox=seatbelt avoids nested sandbox-exec
    codex_plan = plan_agent_run(
        "deep-code-review::fixer",
        target_root=proj_dir,
        harness="codex",
        model_profile="bridge-loopback",
        sandbox="seatbelt",
        agenv_home=agenv_home,
    )
    assert "danger-full-access" in codex_plan["command"]
    np_tokens = codex_plan["isolated_env_vars"]["NO_PROXY"].split(",")
    assert np_tokens.count("localhost") == 1
    assert {"internal.corp", "extra.internal", "127.0.0.2", "127.0.0.1", "localhost", "::1"} <= set(
        np_tokens
    )
    assert (
        codex_plan["isolated_env_vars"]["no_proxy"] == codex_plan["isolated_env_vars"]["NO_PROXY"]
    )

    # Negative paths: readonly on macOS stays read-only; sandbox="none" stays workspace-write;
    # macOS docker fallback & Linux both stay workspace-write.
    codex_ro = plan_agent_run(
        "deep-code-review::reviewer",
        target_root=proj_dir,
        harness="codex",
        model_profile="bridge-loopback",
        sandbox="seatbelt",
        agenv_home=agenv_home,
    )
    assert "read-only" in codex_ro["command"]

    codex_none = plan_agent_run(
        "deep-code-review::fixer",
        target_root=proj_dir,
        harness="codex",
        model_profile="bridge-loopback",
        sandbox="none",
        agenv_home=agenv_home,
    )
    assert "workspace-write" in codex_none["command"]
    assert "danger-full-access" not in codex_none["command"]

    monkeypatch.setattr(
        "agenv.orchestrator.resolve_effective_sandbox",
        lambda mode: ("docker", "mock fallback"),
    )
    codex_docker_fallback = plan_agent_run(
        "deep-code-review::fixer",
        target_root=proj_dir,
        harness="codex",
        model_profile="bridge-loopback",
        sandbox="auto",
        agenv_home=agenv_home,
    )
    assert codex_docker_fallback["effective_sandbox"] == "docker"
    assert "workspace-write" in codex_docker_fallback["command"]
    assert "danger-full-access" not in codex_docker_fallback["command"]

    monkeypatch.setattr("agenv.paths.sys.platform", "linux")
    monkeypatch.setattr(
        "agenv.orchestrator.resolve_effective_sandbox",
        lambda mode: ("bwrap", "mock linux"),
    )
    codex_linux = plan_agent_run(
        "deep-code-review::fixer",
        target_root=proj_dir,
        harness="codex",
        model_profile="bridge-loopback",
        sandbox="bwrap",
        agenv_home=agenv_home,
    )
    assert "workspace-write" in codex_linux["command"]
    assert "danger-full-access" not in codex_linux["command"]

    # Restore darwin + seatbelt for remaining assertions
    monkeypatch.setattr("agenv.paths.sys.platform", "darwin")
    monkeypatch.setattr(
        "agenv.orchestrator.resolve_effective_sandbox",
        lambda mode: ("none" if mode == "none" else "seatbelt", "mock"),
    )

    # 2. dsh writable role on macOS under seatbelt avoids nested sandbox-exec
    dsh_plan = plan_agent_run(
        "deep-code-review::fixer",
        target_root=proj_dir,
        harness="dsh",
        model_profile="bridge-loopback",
        sandbox="seatbelt",
        agenv_home=agenv_home,
    )
    assert "danger-full-access" in dsh_plan["command"]

    # 3. agy: HOME isolated to harness_home, GOOGLE_GEMINI_BASE_URL + --settings,
    #    and readonly roles enforce --mode plan (no --dangerously-skip-permissions).
    agy_ro = plan_agent_run(
        "deep-code-review::reviewer",
        target_root=proj_dir,
        harness="agy",
        model_profile="bridge-loopback",
        sandbox="none",
        agenv_home=agenv_home,
    )
    assert agy_ro["isolated_env_vars"]["HOME"] == agy_ro["isolated_env_vars"]["AGY_ISOLATED_HOME"]
    assert agy_ro["isolated_env_vars"]["GOOGLE_GEMINI_BASE_URL"] == "http://127.0.0.2:43123/v1"
    assert "--mode" in agy_ro["command"] and "plan" in agy_ro["command"]
    assert "--dangerously-skip-permissions" not in agy_ro["command"]
    assert "--settings" in agy_ro["command"]
    assert "--model" not in agy_ro["command"]

    agy_rw = plan_agent_run(
        "deep-code-review::fixer",
        target_root=proj_dir,
        harness="agy",
        model_profile="bridge-loopback",
        sandbox="none",
        agenv_home=agenv_home,
    )
    assert "--dangerously-skip-permissions" in agy_rw["command"]
    assert "--mode" not in agy_rw["command"]

    # 4. claude custom gateway maps OPUS/SONNET/HAIKU to profile tiers & NotebookEdit disallowed
    claude_plan = plan_agent_run(
        "deep-code-review::reviewer",
        target_root=proj_dir,
        harness="claude",
        model_profile="bridge-loopback",
        sandbox="none",
        agenv_home=agenv_home,
    )
    assert claude_plan["isolated_env_vars"]["ANTHROPIC_DEFAULT_OPUS_MODEL"] == "deepseek-v4-pro"
    assert claude_plan["isolated_env_vars"]["ANTHROPIC_DEFAULT_SONNET_MODEL"] == "deepseek-mid"
    assert claude_plan["isolated_env_vars"]["ANTHROPIC_DEFAULT_HAIKU_MODEL"] == "deepseek-flash"
    assert claude_plan["isolated_env_vars"]["CLAUDE_CODE_SUBAGENT_MODEL"] == "deepseek-v4-pro"
    assert claude_plan["runtime_key_mappings"] == {"ANTHROPIC_AUTH_TOKEN": "$BRIDGE_KEY"}
    assert "--dangerously-skip-permissions" in claude_plan["command"]
    assert "Edit,Write,NotebookEdit" in claude_plan["command"]

    # Official Anthropic custom profile uses ANTHROPIC_API_KEY (not ANTHROPIC_AUTH_TOKEN)
    add_profile(
        "anthropic-official",
        provider="anthropic",
        base_url="https://api.anthropic.com",
        api_key_env="OFFICIAL_ANTHROPIC_KEY",
        fast_model="claude-haiku",
        balanced_model="claude-sonnet",
        strong_model="claude-opus",
        agenv_home=agenv_home,
    )
    claude_official = plan_agent_run(
        "deep-code-review::reviewer",
        target_root=proj_dir,
        harness="claude",
        model_profile="anthropic-official",
        sandbox="none",
        agenv_home=agenv_home,
    )
    assert claude_official["runtime_key_mappings"] == {
        "ANTHROPIC_API_KEY": "$OFFICIAL_ANTHROPIC_KEY"
    }
    assert "NO_PROXY" not in claude_official["isolated_env_vars"]

    # 5. dsh skips DEEPSEEK_BASE_URL for official api.deepseek.com (case/port/path normalized)
    #    but preserves DEEPSEEK_BASE_URL for genuine custom proxies
    for idx, official_url in enumerate(
        (
            "https://api.deepseek.com",
            "HTTPS://API.DEEPSEEK.COM:443/v1/",
        )
    ):
        prof_name = f"dpsk-official-{idx}"
        add_profile(
            prof_name,
            provider="deepseek",
            base_url=official_url,
            api_key_env="DEEPSEEK_API_KEY",
            fast_model="deepseek-flash",
            balanced_model="deepseek-flash",
            strong_model="deepseek-v4-pro",
            agenv_home=agenv_home,
        )
        dsh_official = plan_agent_run(
            "deep-code-review::reviewer",
            target_root=proj_dir,
            harness="dsh",
            model_profile=prof_name,
            sandbox="none",
            agenv_home=agenv_home,
        )
        assert "DEEPSEEK_BASE_URL" not in dsh_official["isolated_env_vars"]
        assert "NO_PROXY" not in dsh_official["isolated_env_vars"]

    add_profile(
        "dpsk-proxy",
        provider="deepseek",
        base_url="https://proxy.example.internal/v1",
        api_key_env="DEEPSEEK_API_KEY",
        fast_model="deepseek-flash",
        balanced_model="deepseek-flash",
        strong_model="deepseek-v4-pro",
        agenv_home=agenv_home,
    )
    dsh_proxy = plan_agent_run(
        "deep-code-review::reviewer",
        target_root=proj_dir,
        harness="dsh",
        model_profile="dpsk-proxy",
        sandbox="none",
        agenv_home=agenv_home,
    )
    assert dsh_proxy["isolated_env_vars"]["DEEPSEEK_BASE_URL"] == (
        "https://proxy.example.internal/v1"
    )

    # 6. Runtime execute_agent_run test for claude custom gateway (ANTHROPIC_AUTH_TOKEN + redaction)
    #    vs official Anthropic (ANTHROPIC_API_KEY only)
    repo_dir = tmp_path / "claude-auth-repo"
    _init_git_repo(repo_dir)
    fake_bin = tmp_path / "fake-claude-bin"
    fake_bin.mkdir()
    obs_file = tmp_path / "claude-auth-obs.json"
    fake_claude = fake_bin / "claude"
    fake_claude.write_text(
        f"""#!/bin/sh
python3 - <<'PY'
import json, os, pathlib
pathlib.Path({str(obs_file)!r}).write_text(json.dumps({{
    "auth_token": os.environ.get("ANTHROPIC_AUTH_TOKEN", ""),
    "api_key": os.environ.get("ANTHROPIC_API_KEY", ""),
}}))
PY
echo "token=$ANTHROPIC_AUTH_TOKEN key=$ANTHROPIC_API_KEY"
exit 0
""",
        encoding="utf-8",
    )
    fake_claude.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}")

    gw_secret = "tok_gateway_secret_value_abc123"
    monkeypatch.setenv("BRIDGE_KEY", gw_secret)
    gw_res = execute_agent_run(
        "deep-code-review::reviewer",
        target_root=repo_dir,
        harness="claude",
        model_profile="bridge-loopback",
        sandbox="none",
        no_verify=True,
        agenv_home=agenv_home,
    )
    assert gw_res["ok"] is True
    assert gw_secret not in gw_res["stdout_excerpt"]
    gw_obs = json.loads(obs_file.read_text(encoding="utf-8"))
    assert gw_obs["auth_token"] == gw_secret
    assert gw_obs["api_key"] == ""

    official_secret = "tok_official_anthropic_xyz789"
    monkeypatch.setenv("OFFICIAL_ANTHROPIC_KEY", official_secret)
    off_res = execute_agent_run(
        "deep-code-review::reviewer",
        target_root=repo_dir,
        harness="claude",
        model_profile="anthropic-official",
        sandbox="none",
        no_verify=True,
        agenv_home=agenv_home,
    )
    assert off_res["ok"] is True
    assert official_secret not in off_res["stdout_excerpt"]
    off_obs = json.loads(obs_file.read_text(encoding="utf-8"))
    assert off_obs["api_key"] == official_secret
    assert off_obs["auth_token"] == ""
