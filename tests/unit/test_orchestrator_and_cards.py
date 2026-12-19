"""Unit tests for `agpkg run` orchestrator, platform metadata, and smart skill summaries."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

import pytest
from typer.testing import CliRunner

from agpkg.bootloader import _extract_oversized_skill_summary, render_boot_md
from agpkg.cli import app
from agpkg.errors import AgpkgError
from agpkg.lineage import list_registry, load_workflow_playbook, render_recipe_toml
from agpkg.orchestrator import _merge_no_proxy, execute_agent_run, plan_agent_run
from agpkg.profiles import add_profile, use_profile
from agpkg.project import init_project_manifest
from agpkg.runner import create_run
from agpkg.schema import load_recipe
from tests.helpers.git import init_git_repo

runner = CliRunner()


def _init_git_repo(repo_dir: Path) -> None:
    init_git_repo(
        repo_dir,
        files={
            "README.md": "# demo repo\n",
            "app.py": "def add(a, b):\n    return a + b\n",
            "tests/test_app.py": (
                "import sys\nfrom pathlib import Path\n"
                "sys.path.insert(0, str(Path(__file__).resolve().parents[1]))\n"
                "from app import add\n\ndef test_add():\n    assert add(2, 3) == 5\n"
            ),
        },
        message="initial",
    )


def test_plan_agent_run_all_harnesses_profile_inheritance_and_platform_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    agpkg_home = tmp_path / "agpkg-home"
    proj_dir = tmp_path / "proj"
    proj_dir.mkdir()
    monkeypatch.setenv("AGPKG_HOME", str(agpkg_home))
    monkeypatch.setattr("agpkg.paths.sys.platform", "darwin")

    # 1. All 4 harnesses plan cleanly with zero side effects and isolated harness homes
    expected_env = {
        "claude": {"CLAUDE_CONFIG_DIR"},
        "codex": {"CODEX_HOME"},
        "dsh": {"DSH_HOME", "DSH_AGENTS_HOME"},
        "agy": {"GEMINI_CLI_HOME"},
    }
    for h, keys in expected_env.items():
        plan = plan_agent_run(
            "deep-code-review::reviewer",
            target_root=proj_dir,
            task="Review",
            harness=h,
            sandbox="none",
            agpkg_home=agpkg_home,
        )
        assert plan["ok"] is True and plan["dry_run"] is True and plan["readonly"] is True
        assert keys <= set(plan["isolated_env_vars"])
    assert not (agpkg_home / "runs").exists()

    # 2. Project + active profile inheritance & strict_platform fail-closed on darwin
    add_profile(
        "local-vllm",
        provider="openai-compatible",
        base_url="http://127.0.0.1:8000/v1",
        api_key_env="VLLM_API_KEY",
        fast_model="vllm-small",
        balanced_model="vllm-mid",
        strong_model="vllm-large",
        agpkg_home=agpkg_home,
    )
    use_profile("local-vllm", agpkg_home=agpkg_home)
    init_project_manifest(proj_dir, harnesses=["claude"], sandbox="none", agpkg_home=agpkg_home)
    p = plan_agent_run("nanolize::discover", target_root=proj_dir, agpkg_home=agpkg_home)
    assert p["model_profile"] == "local-vllm" and p["resolved_model"] == "vllm-mid"
    assert p["runtime_key_mappings"] == {"ANTHROPIC_AUTH_TOKEN": "$VLLM_API_KEY"}
    assert len(p["platform_warnings"]) == 1
    with pytest.raises(AgpkgError, match="Platform mismatch"):
        plan_agent_run(
            "nanolize::discover", target_root=proj_dir, strict_platform=True, agpkg_home=agpkg_home
        )

    # 3. CLI `agpkg run --dry-run --json` & $HOME guard
    dry = runner.invoke(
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
    assert (
        dry.exit_code == 0
        and json.loads(dry.output)["coord"] == "verify::local::deep-code-review::main"
    )
    with pytest.raises(AgpkgError, match="Refusing to write"):
        plan_agent_run("deep-code-review::reviewer", target_root=Path.home(), agpkg_home=agpkg_home)


def test_execute_agent_run_lifecycle_timeout_env_allowlist_and_dsh_codex(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    agpkg_home = tmp_path / "agpkg-home"
    repo_dir = tmp_path / "repo"
    _init_git_repo(repo_dir)
    monkeypatch.setenv("AGPKG_HOME", str(agpkg_home))
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "aws-super-secret-must-not-leak")
    monkeypatch.setenv("AGPKG_SANDBOX", "none")

    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()
    monkeypatch.setenv("PATH", f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}")

    # 1. Full claude lifecycle: isolated cwd/CLAUDE_CONFIG_DIR, redaction, verify PASS, cleanup
    marker = tmp_path / "claude-obs.json"
    fc = fake_bin / "claude"
    fc.write_text(
        "#!/usr/bin/env python3\nimport json, os, pathlib\n"
        "rec = {'cwd': os.getcwd(), 'cfg': os.environ.get('CLAUDE_CONFIG_DIR', '')}\n"
        f"pathlib.Path({str(marker)!r}).write_text(json.dumps(rec))\n"
        "print('token sk-1234567890abcdefghijklmnop')\n",
        encoding="utf-8",
    )
    fc.chmod(0o755)
    res = execute_agent_run(
        "deep-code-review::reviewer",
        target_root=repo_dir,
        task="Audit",
        harness="claude",
        sandbox="none",
        agpkg_home=agpkg_home,
    )
    assert (
        res["ok"] is True
        and res["verification"]["ok"] is True
        and res["cleanup"]["status"] == "CLEANED"
    )
    assert "sk-1234567890" not in res["stdout_excerpt"]
    obs = json.loads(marker.read_text(encoding="utf-8"))
    assert str(agpkg_home.resolve()) in obs["cfg"] and obs["cwd"] != str(repo_dir.resolve())

    # 2. Timeout -> exit 124 + guaranteed cleanup; invalid timeout <= 0 rejected
    fc.write_text("#!/bin/sh\nsleep 5\n", encoding="utf-8")
    to_res = execute_agent_run(
        "deep-code-review::reviewer",
        target_root=repo_dir,
        harness="claude",
        sandbox="none",
        no_verify=True,
        timeout_s=0.15,
        agpkg_home=agpkg_home,
    )
    assert (
        not to_res["ok"]
        and to_res["harness_returncode"] == 124
        and to_res["cleanup"]["status"] == "CLEANED"
    )
    with pytest.raises(AgpkgError, match="Timeout must be > 0"):
        execute_agent_run(
            "deep-code-review::reviewer",
            target_root=repo_dir,
            timeout_s=0,
            dry_run=True,
            agpkg_home=agpkg_home,
        )

    # 3. Custom profile env allowlist + missing key fails fast + codex/dsh isolated execution
    add_profile(
        "sglang-local",
        provider="openai-compatible",
        base_url="http://127.0.0.1:30000/v1",
        api_key_env="SGLANG_LOCAL_TOKEN",
        fast_model="q-s",
        balanced_model="q-m",
        strong_model="q-l",
        agpkg_home=agpkg_home,
    )
    codex_m = tmp_path / "codex-obs.json"
    fk_codex = fake_bin / "codex"
    fk_codex.write_text(
        "#!/usr/bin/env python3\nimport json, os, pathlib\n"
        "rec = {'k': os.environ.get('OPENAI_API_KEY', ''), "
        "'aws': os.environ.get('AWS_SECRET_ACCESS_KEY', ''), "
        "'sb': os.environ.get('AGPKG_SANDBOX', '')}\n"
        f"pathlib.Path({str(codex_m)!r}).write_text(json.dumps(rec))\n"
        "print('leaked:', os.environ.get('SGLANG_LOCAL_TOKEN', ''))\n",
        encoding="utf-8",
    )
    fk_codex.chmod(0o755)
    monkeypatch.delenv("SGLANG_LOCAL_TOKEN", raising=False)
    with pytest.raises(AgpkgError, match="SGLANG_LOCAL_TOKEN"):
        execute_agent_run(
            "deep-code-review::reviewer",
            target_root=repo_dir,
            harness="codex",
            model_profile="sglang-local",
            sandbox="native",
            agpkg_home=agpkg_home,
        )

    custom_sec = "tok_custom_local_secret_987654321"
    monkeypatch.setenv("SGLANG_LOCAL_TOKEN", custom_sec)
    c_res = execute_agent_run(
        "deep-code-review::reviewer",
        target_root=repo_dir,
        harness="codex",
        model_profile="sglang-local",
        sandbox="native",
        no_verify=True,
        agpkg_home=agpkg_home,
    )
    assert c_res["ok"] is True and custom_sec not in c_res["stdout_excerpt"]
    c_obs = json.loads(codex_m.read_text(encoding="utf-8"))
    assert c_obs == {"k": custom_sec, "aws": "", "sb": "native"}

    dsh_m = tmp_path / "dsh-obs.json"
    fk_dsh = fake_bin / "dsh"
    fk_dsh.write_text(
        "#!/usr/bin/env python3\nimport json, pathlib, sys\n"
        "p = pathlib.Path(sys.argv[sys.argv.index('--patch') + 1])\n"
        f"pathlib.Path({str(dsh_m)!r}).write_text(json.dumps({{'txt': p.read_text()}}))\n",
        encoding="utf-8",
    )
    fk_dsh.chmod(stat.S_IRWXU)
    d_res = execute_agent_run(
        "deep-code-review::reviewer",
        target_root=repo_dir,
        harness="dsh",
        model_profile="sglang-local",
        sandbox="none",
        no_verify=True,
        agpkg_home=agpkg_home,
    )
    assert (
        d_res["ok"] is True and "default: agpkg-runner-ro" in json.loads(dsh_m.read_text())["txt"]
    )
    assert not (repo_dir / ".dsh").exists()


def test_loopback_no_proxy_sandbox_flags_and_provider_url_routing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _merge_no_proxy("", "") == "127.0.0.1,localhost,::1"
    assert (
        _merge_no_proxy("corp.local,CORP.LOCAL", "LOCALHOST,extra.io")
        == "corp.local,LOCALHOST,extra.io,127.0.0.1,::1"
    )
    assert _merge_no_proxy("*", "corp.local") == "*"

    agpkg_home = tmp_path / "agpkg-home"
    proj = tmp_path / "proj"
    proj.mkdir()
    monkeypatch.setenv("AGPKG_HOME", str(agpkg_home))
    monkeypatch.setenv("NO_PROXY", "internal.corp,localhost")
    monkeypatch.setenv("no_proxy", "extra.internal")
    add_profile(
        "bridge-lb",
        provider="openai-compatible",
        base_url="http://127.0.0.2:43123/v1",
        api_key_env="BRIDGE_KEY",
        fast_model="d-f",
        balanced_model="d-m",
        strong_model="d-s",
        agpkg_home=agpkg_home,
    )

    codex_rw = plan_agent_run(
        "deep-code-review::fixer",
        target_root=proj,
        harness="codex",
        model_profile="bridge-lb",
        sandbox="native",
        agpkg_home=agpkg_home,
    )
    assert (
        "workspace-write" in codex_rw["command"] and "danger-full-access" not in codex_rw["command"]
    )
    assert {"internal.corp", "extra.internal", "127.0.0.2", "127.0.0.1", "localhost", "::1"} <= set(
        codex_rw["isolated_env_vars"]["NO_PROXY"].split(",")
    )
    assert (
        "read-only"
        in plan_agent_run(
            "deep-code-review::reviewer",
            target_root=proj,
            harness="codex",
            model_profile="bridge-lb",
            sandbox="native",
            agpkg_home=agpkg_home,
        )["command"]
    )

    agy_ro = plan_agent_run(
        "deep-code-review::reviewer",
        target_root=proj,
        harness="agy",
        model_profile="bridge-lb",
        sandbox="none",
        agpkg_home=agpkg_home,
    )
    assert agy_ro["isolated_env_vars"]["GOOGLE_GEMINI_BASE_URL"] == "http://127.0.0.2:43123/v1"
    assert (
        "--mode" in agy_ro["command"] and "--dangerously-skip-permissions" not in agy_ro["command"]
    )
    assert (
        "--dangerously-skip-permissions"
        in plan_agent_run(
            "deep-code-review::fixer",
            target_root=proj,
            harness="agy",
            model_profile="bridge-lb",
            sandbox="none",
            agpkg_home=agpkg_home,
        )["command"]
    )

    claude_p = plan_agent_run(
        "deep-code-review::reviewer",
        target_root=proj,
        harness="claude",
        model_profile="bridge-lb",
        sandbox="none",
        agpkg_home=agpkg_home,
    )
    assert claude_p["isolated_env_vars"]["ANTHROPIC_DEFAULT_OPUS_MODEL"] == "d-s"
    assert "Edit,Write,NotebookEdit" in claude_p["command"]

    # Official DeepSeek URL skips DEEPSEEK_BASE_URL; custom proxy preserves it
    add_profile(
        "dpsk-off",
        provider="deepseek",
        base_url="HTTPS://API.DEEPSEEK.COM:443/v1/",
        api_key_env="DEEPSEEK_API_KEY",
        fast_model="f",
        balanced_model="f",
        strong_model="s",
        agpkg_home=agpkg_home,
    )
    add_profile(
        "dpsk-px",
        provider="deepseek",
        base_url="https://proxy.example.internal/v1",
        api_key_env="DEEPSEEK_API_KEY",
        fast_model="f",
        balanced_model="f",
        strong_model="s",
        agpkg_home=agpkg_home,
    )
    assert (
        "DEEPSEEK_BASE_URL"
        not in plan_agent_run(
            "deep-code-review::reviewer",
            target_root=proj,
            harness="dsh",
            model_profile="dpsk-off",
            sandbox="none",
            agpkg_home=agpkg_home,
        )["isolated_env_vars"]
    )
    assert (
        plan_agent_run(
            "deep-code-review::reviewer",
            target_root=proj,
            harness="dsh",
            model_profile="dpsk-px",
            sandbox="none",
            agpkg_home=agpkg_home,
        )["isolated_env_vars"]["DEEPSEEK_BASE_URL"]
        == "https://proxy.example.internal/v1"
    )


def test_oversized_skill_summary_and_platform_metadata_roundtrip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. Python / Markdown (fenced `#` ignored) / TOML summary extraction + BOOT.md embedding
    big_py = (
        '"""Harness."""\nclass BenchRunner:\n    pass\ndef run_gate(ws, t=60):\n    return True\n'
        + ("# pad\n" * 800)
    )
    py_sum = _extract_oversized_skill_summary("upstream://bench/runner.py", big_py)
    assert "class BenchRunner" in py_sum and "def run_gate(ws, t)" in py_sum

    md_sum = _extract_oversized_skill_summary(
        "local://doc.md", "# Real Title\n```bash\n# NOT A HEADING\n```\n## Sec 2\n"
    )
    assert "# Real Title" in md_sum and "## Sec 2" in md_sum and "NOT A HEADING" not in md_sum
    assert "`[isolation]`" in _extract_oversized_skill_summary(
        "local://s.toml", "[agent]\nname='a'\n[isolation]\n" + ("# x\n" * 1000)
    )

    agpkg_home = tmp_path / "agpkg-home"
    repo_dir = tmp_path / "repo"
    _init_git_repo(repo_dir)
    rdir = tmp_path / "big-r"
    rdir.mkdir()
    (rdir / "big.py").write_text(big_py, encoding="utf-8")
    (rdir / "agpkg.toml").write_text(
        'schema_version = "1.1"\n[agent]\nname = "big"\ndescription = "d"\n'
        '[isolation]\nworkspace_mode = "git-worktree"\nsandbox = "none"\n'
        '[[roles]]\nid = "w"\nprompt_source = "inline://Follow."\nskill_sources = ["local://big.py"]\n',
        encoding="utf-8",
    )
    rec, rpath = load_recipe(rdir / "agpkg.toml")
    st = create_run(
        rec, rpath, repo_dir, harness=["claude"], mode="bootloader", agpkg_home=agpkg_home
    )
    boot = render_boot_md(rec, st, recipe_dir=rdir, role_id="w").read_text(encoding="utf-8")
    assert "##### Skill Summary (`local://big.py`" in boot and "class BenchRunner" in boot

    # 2. Platform metadata preserved across registry, playbook, and TOML roundtrip
    monkeypatch.setattr("agpkg.paths.sys.platform", "darwin")
    nano = next(e for e in list_registry() if e.agent_name == "nanolize")
    assert nano.platforms == ["linux"] and nano.platform_supported is False
    assert "Platform Compatibility Warning" in load_workflow_playbook("nanolize")["markdown"]
    rendered = render_recipe_toml(load_recipe("nanolize")[0])
    assert (
        'platforms = ["linux"]' in rendered and "requires_linux_bwrap_internal = true" in rendered
    )
