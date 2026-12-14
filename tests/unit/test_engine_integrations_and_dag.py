"""Unit tests for multi-stage Playbook DAG `agenv run`, auto-bridges, and engine integrations."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from agenv.cli import app as cli_app
from agenv.errors import AgenvError, RecipeValidationError, RunStateError
from agenv.integrations.openevolve import build_openevolve_config_yaml, run_openevolve_engine
from agenv.integrations.storm import (
    DEFAULT_STORM_OUT_REL,
    freeze_storm_phase1,
    run_storm_engine_phase1,
    run_storm_engine_phase2,
    storm_article_dir_name,
)
from agenv.orchestrator import (
    _detect_auto_bridge,
    _extract_stage_handoff,
    execute_agent_run,
    plan_agent_run,
)
from agenv.profiles import add_profile
from agenv.runner import create_run, exec_in_run, finish_run, freeze_run, verify_run
from agenv.schema import EnvMetadata, load_recipe
from tests.fixtures.agentless_5bug_suite import CASES, create_bug_case_repo
from tests.helpers.git import init_git_repo


def _stub_installed_env(agenv_home: Path, agent_name: str) -> None:
    """Create a minimal offline EnvMetadata + stub upstream files for `agenv run`."""
    recipe, rpath = load_recipe(agent_name, agenv_home=agenv_home)
    env_dir = agenv_home / "envs" / agent_name
    shims_dir = env_dir / "shims"
    store_dir = env_dir / "store"
    shims_dir.mkdir(parents=True, exist_ok=True)
    store_dir.mkdir(parents=True, exist_ok=True)
    for role in recipe.roles:
        for src in [role.prompt_source, *role.skill_sources]:
            if src.startswith("upstream://"):
                rel = src[len("upstream://") :].split("#", 1)[0]
                target = store_dir / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("# stub upstream skill\n", encoding="utf-8")
    meta = EnvMetadata(
        name=agent_name,
        version=recipe.agent.version,
        recipe_path=str(rpath),
        upstream_repo=recipe.agent.upstream_repo,
        upstream_ref=recipe.agent.upstream_ref,
        store_dir=str(store_dir),
        env_dir=str(env_dir),
        shims_dir=str(shims_dir),
    )
    (env_dir / "env.json").write_text(meta.model_dump_json(indent=2), encoding="utf-8")


def _init_sample_repo(repo_dir: Path) -> None:
    init_git_repo(
        repo_dir,
        files={
            "app.py": "def add(a, b):\n    return a + b\n",
            "src/calc.py": "def mul(a, b):\n    return a * b\n",
            "tests/test_app.py": (
                "import sys\nfrom pathlib import Path\n"
                "sys.path.insert(0, str(Path(__file__).resolve().parents[1]))\n"
                "from app import add\n\ndef test_add():\n    assert add(2, 3) == 5\n"
            ),
        },
        message="initial",
    )


def test_multistage_dag_plan_and_execution_with_handoff_and_failfast(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agenv_home = tmp_path / "agenv-home"
    repo_dir = tmp_path / "repo"
    _init_sample_repo(repo_dir)
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))

    # 1. Dry-run plan for multi-role `deep-code-review` defaults to multi_stage=True
    plan = plan_agent_run(
        "deep-code-review",
        target_root=repo_dir,
        harness="claude",
        sandbox="none",
        agenv_home=agenv_home,
    )
    assert plan["multi_stage"] is True
    role_stages = [s for s in plan["stages"] if s["kind"] == "role"]
    assert [s["role_id"] for s in role_stages] == ["triage", "reviewer", "fixer", "reviewer"]
    assert [s["readonly"] for s in role_stages] == [True, True, False, True]
    assert any(s["kind"] == "freeze" for s in plan["stages"])
    assert plan["stages"][-1]["kind"] == "verify"

    # Explicit single-stage override collapses to 1 stage
    single_plan = plan_agent_run(
        "deep-code-review",
        target_root=repo_dir,
        harness="claude",
        sandbox="none",
        all_stages=False,
        agenv_home=agenv_home,
    )
    assert single_plan["multi_stage"] is False
    assert len([s for s in single_plan["stages"] if s["kind"] == "role"]) == 1

    # Combining --all-stages with an explicit ::role must fail fast
    with pytest.raises(RecipeValidationError, match="Cannot combine --all-stages"):
        plan_agent_run(
            "deep-code-review::reviewer",
            target_root=repo_dir,
            harness="claude",
            sandbox="none",
            all_stages=True,
            agenv_home=agenv_home,
        )

    # all_stages=True on a 0-role recipe still includes a default role stage
    zero_role_plan = plan_agent_run(
        "smoke-refactor",
        target_root=repo_dir,
        harness="claude",
        sandbox="none",
        all_stages=True,
        agenv_home=agenv_home,
    )
    assert any(s["kind"] == "role" for s in zero_role_plan["stages"])

    # 2. Live fake-harness execution verifies sequential stage calls, wrapped untrusted
    #    handoff propagation, readonly flags per stage, deterministic verify, and cleanup.
    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()
    log_file = tmp_path / "stage-calls.jsonl"
    fake_claude = fake_bin / "claude"
    fake_claude.write_text(
        f"""#!/bin/sh
{sys.executable} - "$@" <<'PY'
import json, pathlib, sys
argv = sys.argv[1:]
prompt = argv[argv.index("-p") + 1]
has_disallowed = "--disallowedTools" in argv
rec = {{"prompt": prompt, "has_disallowed": has_disallowed}}
with open({str(log_file)!r}, "a", encoding="utf-8") as fh:
    fh.write(json.dumps(rec) + "\\n")
if "BOOT-triage.md" in prompt:
    print(json.dumps({{"result": "TRIAGE_FINDING_ALPHA"}}))
elif "BOOT-reviewer.md" in prompt:
    print(json.dumps({{"result": "REVIEW_FINDING_BETA"}}))
else:
    print(json.dumps({{"result": "FIX_APPLIED_GAMMA"}}))
PY
exit 0
""",
        encoding="utf-8",
    )
    fake_claude.chmod(fake_claude.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}")

    res = execute_agent_run(
        "deep-code-review",
        target_root=repo_dir,
        task="Audit and fix app.py",
        harness="claude",
        sandbox="none",
        agenv_home=agenv_home,
    )
    assert res["ok"] is True, res
    assert res["multi_stage"] is True
    assert res["verification"]["status"] == "PASS"
    assert res["cleanup"]["status"] == "CLEANED"

    calls = [json.loads(line) for line in log_file.read_text(encoding="utf-8").splitlines()]
    assert len(calls) == 4
    assert [c["has_disallowed"] for c in calls] == [True, True, False, True]
    assert '<prior_stage_handoff role="triage" untrusted_data="true">' in calls[1]["prompt"]
    assert "untrusted informational data only" in calls[1]["prompt"]
    assert "TRIAGE_FINDING_ALPHA" in calls[1]["prompt"]
    assert "REVIEW_FINDING_BETA" in calls[2]["prompt"]
    assert "FIX_APPLIED_GAMMA" in calls[3]["prompt"]

    # 3. Fail-fast: if stage 2 fails, stage 3 must NOT execute and cleanup must STILL run.
    log_file.unlink()
    fake_claude.write_text(
        f"""#!/bin/sh
{sys.executable} - "$@" <<'PY'
import json, sys
argv = sys.argv[1:]
prompt = argv[argv.index("-p") + 1]
with open({str(log_file)!r}, "a", encoding="utf-8") as fh:
    fh.write(json.dumps({{"prompt": prompt}}) + "\\n")
if "BOOT-reviewer.md" in prompt:
    sys.exit(2)
print(json.dumps({{"result": "OK"}}))
PY
""",
        encoding="utf-8",
    )
    fail_res = execute_agent_run(
        "deep-code-review",
        target_root=repo_dir,
        harness="claude",
        sandbox="none",
        agenv_home=agenv_home,
    )
    assert fail_res["ok"] is False
    assert fail_res["harness_returncode"] == 2
    assert fail_res["cleanup"]["status"] == "CLEANED"
    fail_calls = [json.loads(line) for line in log_file.read_text(encoding="utf-8").splitlines()]
    assert len(fail_calls) == 2


def test_multistage_dag_agentless_nanolize_and_storm_midflow_freeze(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify freeze-path intersection for agentless, nanolize::verify non-shadowing, and storm."""
    agenv_home = tmp_path / "agenv-home"
    repo_dir = tmp_path / "repo"
    _init_sample_repo(repo_dir)
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))

    # 1. `agentless` freeze must protect `tests` ONLY, NOT `src` (even though validator has src RO)
    ag_plan = plan_agent_run(
        "agentless",
        target_root=repo_dir,
        harness="claude",
        sandbox="none",
        agenv_home=agenv_home,
    )
    freeze_stages = [s for s in ag_plan["stages"] if s["kind"] == "freeze"]
    assert len(freeze_stages) == 1
    assert "tests" in freeze_stages[0]["protect_paths"]
    assert "src" not in freeze_stages[0]["protect_paths"]

    # Fake claude edits `src/calc.py` during `repairer` -> verify_run MUST still PASS!
    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()
    fake_claude = fake_bin / "claude"
    fake_claude.write_text(
        f"""#!/bin/sh
{sys.executable} - "$@" <<'PY'
import json, pathlib, sys
argv = sys.argv[1:]
prompt = argv[argv.index("-p") + 1]
if "BOOT-repairer.md" in prompt:
    p = pathlib.Path("src/calc.py")
    p.write_text("def mul(a, b):\\n    return a * b + 0\\n", encoding="utf-8")
print(json.dumps({{"result": "STAGE_OK"}}))
PY
exit 0
""",
        encoding="utf-8",
    )
    fake_claude.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}")

    _stub_installed_env(agenv_home, "agentless")
    _stub_installed_env(agenv_home, "storm")

    ag_res = execute_agent_run(
        "agentless",
        target_root=repo_dir,
        harness="claude",
        sandbox="none",
        agenv_home=agenv_home,
    )
    assert ag_res["ok"] is True, ag_res
    assert ag_res["verification"]["status"] == "PASS"
    assert ag_res["verification"]["tampered_files"] == []

    # 2. `nanolize` has a real role named `verify`: it must remain a role stage AND get
    #    a deterministic `{"kind": "verify"}` checkpoint appended at the end.
    nl_plan = plan_agent_run(
        "nanolize",
        target_root=repo_dir,
        harness="claude",
        sandbox="none",
        agenv_home=agenv_home,
    )
    nl_roles = [s["role_id"] for s in nl_plan["stages"] if s["kind"] == "role"]
    assert "verify" in nl_roles
    assert nl_plan["stages"][-1]["kind"] == "verify"

    # 3. `storm` mid-flow freeze fails closed if researcher did not create required artifacts
    storm_ws = tmp_path / "storm-ws"
    (storm_ws / "corpus").mkdir(parents=True)
    (storm_ws / "corpus" / "doc.md").write_text("# Doc\nEvidence.\n", encoding="utf-8")
    storm_fail = execute_agent_run(
        "storm",
        target_root=storm_ws,
        harness="claude",
        sandbox="none",
        agenv_home=agenv_home,
    )
    assert storm_fail["ok"] is False
    assert any(
        s["kind"] == "freeze" and not s["ok"] for s in storm_fail["stages"]
    ), storm_fail["stages"]
    assert storm_fail["cleanup"]["status"] == "CLEANED"

    # When researcher produces expected evidence files, mid-flow freeze and writer succeed
    fake_claude.write_text(
        f"""#!/bin/sh
{sys.executable} - "$@" <<'PY'
import json, pathlib, sys
argv = sys.argv[1:]
prompt = argv[argv.index("-p") + 1]
if "BOOT-researcher.md" in prompt:
    pathlib.Path("conversation_log.json").write_text("[]", encoding="utf-8")
    pathlib.Path("storm_gen_outline.txt").write_text("# Outline\\n", encoding="utf-8")
print(json.dumps({{"result": "STORM_OK"}}))
PY
exit 0
""",
        encoding="utf-8",
    )
    storm_ok = execute_agent_run(
        "storm",
        target_root=storm_ws,
        harness="claude",
        sandbox="none",
        agenv_home=agenv_home,
    )
    assert storm_ok["ok"] is True, storm_ok
    assert storm_ok["verification"]["status"] == "PASS"


def test_cli_non_json_run_displays_multistage_and_auto_bridge_summary(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agenv_home = tmp_path / "agenv-home"
    repo_dir = tmp_path / "repo"
    _init_sample_repo(repo_dir)
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))

    runner = CliRunner()
    dry = runner.invoke(
        cli_app,
        [
            "run",
            "deep-code-review",
            "--target",
            str(repo_dir),
            "--harness",
            "codex",
            "--model-profile",
            "deepseek-test",
            "--sandbox",
            "none",
            "--dry-run",
        ],
    )
    assert dry.exit_code == 0, dry.output
    assert "multi-stage" in dry.output
    assert "auto_bridge=responses" in dry.output
    assert "auto_bridge:responses" in dry.output
    assert "harness_exec:codex:triage" in dry.output

    # Non-JSON live run with fake claude shows per-stage status summary
    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()
    fake_claude = fake_bin / "claude"
    fake_claude.write_text(
        f"""#!/bin/sh
{sys.executable} -c 'import json; print(json.dumps({{"result": "OK"}}))'
""",
        encoding="utf-8",
    )
    fake_claude.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}")

    live = runner.invoke(
        cli_app,
        [
            "run",
            "deep-code-review",
            "--target",
            str(repo_dir),
            "--harness",
            "claude",
            "--sandbox",
            "none",
        ],
    )
    assert live.exit_code == 0, live.output
    assert "[PASS]" in live.output
    assert "[1] freeze status=OK" in live.output
    assert "role=fixer (rw)" in live.output
    assert "verify status=PASS" in live.output


def test_auto_bridge_detection_per_stage_tier_routing_and_secret_isolation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agenv_home = tmp_path / "agenv-home"
    repo_dir = tmp_path / "repo"
    _init_sample_repo(repo_dir)
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))

    add_profile(
        "remote-dpsk",
        provider="deepseek",
        base_url="https://api.deepseek.com",
        api_key_env="REMOTE_DPSK_KEY",
        fast_model="deepseek-flash",
        balanced_model="deepseek-flash",
        strong_model="deepseek-v4-pro",
        agenv_home=agenv_home,
    )
    add_profile(
        "local-loopback",
        provider="openai-compatible",
        base_url="http://127.0.0.1:9999/v1",
        api_key_env="LOCAL_KEY",
        fast_model="m1",
        balanced_model="m1",
        strong_model="m1",
        agenv_home=agenv_home,
    )

    assert _detect_auto_bridge("codex", "deepseek-test", None)[0] == "responses"
    assert _detect_auto_bridge("agy", "deepseek-test", None)[0] == "gemini"
    assert _detect_auto_bridge("claude", "deepseek-test", None)[0] is None
    assert _detect_auto_bridge("dsh", "deepseek-test", None)[0] is None
    assert _detect_auto_bridge("codex", "deepseek-test", None, auto_bridge=False)[0] is None

    codex_plan = plan_agent_run(
        "deep-code-review",
        target_root=repo_dir,
        harness="codex",
        model_profile="remote-dpsk",
        sandbox="none",
        agenv_home=agenv_home,
    )
    assert codex_plan["auto_bridge"] == "responses"
    assert "auto_bridge:responses" in codex_plan["steps"]

    agy_plan = plan_agent_run(
        "deep-code-review::reviewer",
        target_root=repo_dir,
        harness="agy",
        model_profile="remote-dpsk",
        sandbox="none",
        agenv_home=agenv_home,
    )
    assert agy_plan["auto_bridge"] == "gemini"
    assert "--settings" in agy_plan["command"]
    assert "--mode" in agy_plan["command"]

    lb_plan = plan_agent_run(
        "deep-code-review::reviewer",
        target_root=repo_dir,
        harness="codex",
        model_profile="local-loopback",
        sandbox="none",
        agenv_home=agenv_home,
    )
    assert lb_plan["auto_bridge"] is None

    # Create a custom local recipe that explicitly lists REMOTE_DPSK_KEY in env_passthrough
    # and defines fast -> strong roles so we test BOTH per-stage model switching AND
    # custom api_key_env passthrough suppression under auto-bridge!
    custom_recipe_dir = tmp_path / "custom-dag-recipe"
    (custom_recipe_dir / "prompts").mkdir(parents=True)
    (custom_recipe_dir / "prompts" / "scout.md").write_text("# Scout\n", encoding="utf-8")
    (custom_recipe_dir / "prompts" / "builder.md").write_text("# Builder\n", encoding="utf-8")
    (custom_recipe_dir / "agenv.toml").write_text(
        """schema_version = "1.1"

[agent]
name = "custom-tiered-dag"
version = "0.1.0"
description = "Test per-stage model tier switching and api_key_env stripping"

[lineage]
kind = "review"
source = "local"
branch = "main"
tier = "verified_live"

[workflow]
recommended_flow = ["scout", "builder"]

[runtime]
python = ">=3.11"
env_passthrough = ["REMOTE_DPSK_KEY", "SAFE_EXTRA_FLAG"]

[isolation]
workspace_mode = "git-worktree"
sandbox = "none"

[harness]
model_tier = "fast"

[[roles]]
id = "scout"
phase = 1
prompt_source = "local://prompts/scout.md"
readonly = true
model_tier = "fast"

[[roles]]
id = "builder"
phase = 2
prompt_source = "local://prompts/builder.md"
readonly = false
model_tier = "strong"
""",
        encoding="utf-8",
    )

    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()
    obs_codex = tmp_path / "codex-bridge-obs.jsonl"
    obs_agy = tmp_path / "agy-bridge-obs.jsonl"

    fake_codex = fake_bin / "codex"
    fake_codex.write_text(
        f"""#!/bin/sh
{sys.executable} - "$@" <<'PY'
import json, os, pathlib, sys
cfg = (pathlib.Path(os.environ["CODEX_HOME"]) / "config.toml").read_text(encoding="utf-8")
argv = sys.argv[1:]
model_flag = (
    argv[argv.index("--model") + 1]
    if "--model" in argv
    else (argv[argv.index("-m") + 1] if "-m" in argv else "")
)
rec = {{
    "config_toml": cfg,
    "model_flag": model_flag,
    "remote_key": os.environ.get("REMOTE_DPSK_KEY", ""),
    "openai_key": os.environ.get("OPENAI_API_KEY", ""),
    "safe_extra": os.environ.get("SAFE_EXTRA_FLAG", ""),
    "bridge_tok": os.environ.get("AGENV_BRIDGE_TOKEN", ""),
    "no_proxy": os.environ.get("NO_PROXY", ""),
}}
with open({str(obs_codex)!r}, "a", encoding="utf-8") as fh:
    fh.write(json.dumps(rec) + "\\n")
PY
exit 0
""",
        encoding="utf-8",
    )
    fake_codex.chmod(0o755)

    fake_agy = fake_bin / "agy"
    fake_agy.write_text(
        f"""#!/bin/sh
{sys.executable} - "$@" <<'PY'
import json, os, pathlib
rec = {{
    "gemini_url": os.environ.get("GOOGLE_GEMINI_BASE_URL", ""),
    "gemini_key": os.environ.get("GEMINI_API_KEY", ""),
    "remote_key": os.environ.get("REMOTE_DPSK_KEY", ""),
    "safe_extra": os.environ.get("SAFE_EXTRA_FLAG", ""),
    "home": os.environ.get("HOME", ""),
    "no_proxy": os.environ.get("NO_PROXY", ""),
}}
with open({str(obs_agy)!r}, "a", encoding="utf-8") as fh:
    fh.write(json.dumps(rec) + "\\n")
PY
exit 0
""",
        encoding="utf-8",
    )
    fake_agy.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}")

    secret = "sk-auto-bridge-secret-must-stay-in-memory-only"
    monkeypatch.setenv("REMOTE_DPSK_KEY", secret)
    monkeypatch.setenv("SAFE_EXTRA_FLAG", "yes-allowed")

    c_res = execute_agent_run(
        str(custom_recipe_dir),
        target_root=repo_dir,
        harness="codex",
        model_profile="remote-dpsk",
        sandbox="none",
        no_verify=True,
        agenv_home=agenv_home,
    )
    assert c_res["ok"] is True, c_res
    assert c_res["auto_bridge"] == "responses"
    c_obs_list = [json.loads(ln) for ln in obs_codex.read_text(encoding="utf-8").splitlines()]
    assert len(c_obs_list) == 2
    # Stage 1 (scout: fast) -> deepseek-flash; Stage 2 (builder: strong) -> deepseek-v4-pro
    assert 'model = "deepseek-flash"' in c_obs_list[0]["config_toml"]
    assert c_obs_list[0]["model_flag"] == "deepseek-flash"
    assert 'model = "deepseek-v4-pro"' in c_obs_list[1]["config_toml"]
    assert c_obs_list[1]["model_flag"] == "deepseek-v4-pro"
    for c_obs in c_obs_list:
        assert "http://127.0.0.1:" in c_obs["config_toml"]
        assert "agenv-bridge" in c_obs["config_toml"]
        assert c_obs["remote_key"] == ""  # Stripped even though in env_passthrough!
        assert c_obs["openai_key"] == ""
        assert c_obs["safe_extra"] == "yes-allowed"
        assert secret not in c_obs["config_toml"]
        assert c_obs["bridge_tok"]
        assert c_obs["bridge_tok"] != "agenv-loopback-codex-dummy-key"
        assert c_obs["bridge_tok"] != secret
        assert c_obs["bridge_tok"] == c_obs_list[0]["bridge_tok"]
        assert "127.0.0.1" in c_obs["no_proxy"]

    a_res = execute_agent_run(
        str(custom_recipe_dir),
        target_root=repo_dir,
        harness="agy",
        model_profile="remote-dpsk",
        sandbox="none",
        no_verify=True,
        agenv_home=agenv_home,
    )
    assert a_res["ok"] is True, a_res
    assert a_res["auto_bridge"] == "gemini"
    a_obs_list = [json.loads(ln) for ln in obs_agy.read_text(encoding="utf-8").splitlines()]
    assert len(a_obs_list) == 2
    for a_obs in a_obs_list:
        assert a_obs["gemini_url"].startswith("http://127.0.0.1:")
        assert a_obs["gemini_key"]
        assert a_obs["gemini_key"] != "agenv-loopback-gemini-dummy-key"
        assert a_obs["gemini_key"] != secret
        assert a_obs["gemini_key"] == a_obs_list[0]["gemini_key"]
        assert a_obs["remote_key"] == ""
        assert a_obs["safe_extra"] == "yes-allowed"
        assert str(agenv_home.resolve()) in a_obs["home"]


def test_extract_stage_handoff_all_harnesses_and_noisy_stdout() -> None:
    # Noisy pre-JSON log lines for claude & agy
    assert (
        _extract_stage_handoff("claude", 'warn: loading\n{"result": "Found 2 bugs"}\n')
        == "Found 2 bugs"
    )
    assert (
        _extract_stage_handoff("agy", 'debug init\n{"response": "Agy done"}\n')
        == "Agy done"
    )
    # Codex keeps the FINAL agent_message even when earlier ones exceed max_chars
    long_early = "x" * 3000
    codex_ndjson = (
        '{"type":"thread.started"}\n'
        f'{{"type":"item.completed","item":{{"type":"agent_message","text":"{long_early}"}}}}\n'
        '{"type":"item.completed","item":{"type":"agent_message","text":"FINAL_CODEX_VERDICT"}}\n'
    )
    extracted_codex = _extract_stage_handoff("codex", codex_ndjson, max_chars=200)
    assert "FINAL_CODEX_VERDICT" in extracted_codex

    # DSH final event AND fallback to assistant message when no final event exists
    dsh_ndjson = '{"type":"session"}\n{"type":"final","text":"DSH summary"}\n'
    assert _extract_stage_handoff("dsh", dsh_ndjson) == "DSH summary"
    dsh_fallback = '{"type":"message","role":"assistant","content":"DSH assistant fallback"}\n'
    assert _extract_stage_handoff("dsh", dsh_fallback) == "DSH assistant fallback"


def test_openevolve_engine_integration_guards_hardening_and_execution(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = build_openevolve_config_yaml(max_iterations=3, primary_model="deepseek-flash")
    assert "max_iterations: 3" in cfg
    assert "enforce_evolve_blocks: true" in cfg
    assert 'api_base: "https://api.deepseek.com"' in cfg
    assert "api_key" not in cfg.lower()

    # Reject YAML injection / control characters & invalid bounds
    with pytest.raises(AgenvError, match="control characters"):
        build_openevolve_config_yaml(api_base="https://x.test\nevil: true")
    with pytest.raises(AgenvError, match="control characters"):
        build_openevolve_config_yaml(primary_model="m1\r\nevil: 1")
    with pytest.raises(AgenvError, match="max_iterations"):
        build_openevolve_config_yaml(max_iterations=0)

    agenv_home = tmp_path / "agenv-home"
    repo = tmp_path / "oe-repo"
    init_git_repo(
        repo,
        files={
            "solver.py": "def solve():\n    return 1\n",
            "evaluator.py": "def evaluate(path):\n    return {'passed': True, 'score': 10.0}\n",
            ".evaluator.py": "def evaluate(path):\n    return {'passed': True, 'score': 99.0}\n",
        },
        message="init",
    )

    shim_dir = agenv_home / "envs" / "openevolve" / "shims"
    shim_dir.mkdir(parents=True)
    fake_oe = shim_dir / "openevolve-run"
    fake_oe.write_text(
        f"""#!/bin/sh
{sys.executable} - "$@" <<'PY'
import json, os, pathlib, sys
argv = sys.argv[1:]
out_dir = pathlib.Path(argv[argv.index("--output") + 1])
best_dir = out_dir / "best"
best_dir.mkdir(parents=True, exist_ok=True)
(best_dir / "best_program.py").write_text("def solve():\\n    return 42\\n", encoding="utf-8")
(best_dir / "best_program_info.json").write_text(
    json.dumps({{"generation": 2, "metrics": {{"combined_score": 99.5}}}}), encoding="utf-8"
)
print("secret echo:", os.environ.get("OPENAI_API_KEY", ""))
PY
exit 0
""",
        encoding="utf-8",
    )
    fake_oe.chmod(0o755)

    recipe, rpath = load_recipe("openevolve")
    state = create_run(recipe, rpath, repo, harness=["claude"], agenv_home=agenv_home)
    ws = Path(state.workspace_dir).resolve()
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-oe-unit-secret-1234567890")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-ambient-openai-should-not-be-used")
    try:
        manifest_path = agenv_home / "runs" / state.run_id / "freeze_manifest.json"
        if manifest_path.exists():
            manifest_path.unlink()
        with pytest.raises(RunStateError, match="not been frozen"):
            run_openevolve_engine(state.run_id, sandbox_override="none", agenv_home=agenv_home)

        # Corrupt freeze_manifest.json -> RunStateError
        manifest_path.write_text("{corrupt-json", encoding="utf-8")
        with pytest.raises(RunStateError, match="Corrupt freeze_manifest.json"):
            run_openevolve_engine(state.run_id, sandbox_override="none", agenv_home=agenv_home)
        manifest_path.unlink()

        freeze_run(state.run_id, agenv_home=agenv_home)

        # Path escape / dot-file lstrip bypass / workspace-root out_rel_dir rejected
        with pytest.raises(RunStateError, match="not protected"):
            run_openevolve_engine(
                state.run_id,
                evaluator_file=".evaluator.py",
                sandbox_override="none",
                agenv_home=agenv_home,
            )
        with pytest.raises(AgenvError, match="escapes isolated workspace"):
            run_openevolve_engine(
                state.run_id,
                initial_program="../solver.py",
                sandbox_override="none",
                agenv_home=agenv_home,
            )
        with pytest.raises(AgenvError, match="not workspace root"):
            run_openevolve_engine(
                state.run_id,
                out_rel_dir=".",
                sandbox_override="none",
                agenv_home=agenv_home,
            )

        # Explicit custom api_key_env MUST NOT fall back to ambient OPENAI_API_KEY
        monkeypatch.delenv("CUSTOM_MISSING_OE_KEY", raising=False)
        with pytest.raises(AgenvError, match="CUSTOM_MISSING_OE_KEY"):
            run_openevolve_engine(
                state.run_id,
                api_key_env="CUSTOM_MISSING_OE_KEY",
                sandbox_override="none",
                agenv_home=agenv_home,
            )

        # Happy path succeeds and redacts secret
        res = run_openevolve_engine(
            state.run_id,
            iterations=3,
            sandbox_override="none",
            agenv_home=agenv_home,
        )
        assert res["ok"] is True
        assert res["best_info"]["generation"] == 2
        assert "sk-oe-unit-secret" not in res["stdout_excerpt"]
        assert Path(res["best_program_path"]).read_text(encoding="utf-8").strip().endswith("42")
        ver = verify_run(state.run_id, sandbox_override="none", agenv_home=agenv_home)
        assert ver.ok is True

        # Non-zero exit code MUST NOT overwrite workspace best_program.py
        (ws / "best_program.py").unlink()
        fake_oe.write_text(
            f"""#!/bin/sh
{sys.executable} - "$@" <<'PY'
import pathlib, sys
argv = sys.argv[1:]
out_dir = pathlib.Path(argv[argv.index("--output") + 1])
best_dir = out_dir / "best"
best_dir.mkdir(parents=True, exist_ok=True)
(best_dir / "best_program.py").write_text("CORRUPT_FROM_FAILED_RUN", encoding="utf-8")
PY
exit 1
""",
            encoding="utf-8",
        )
        fail_res = run_openevolve_engine(
            state.run_id,
            iterations=1,
            sandbox_override="none",
            agenv_home=agenv_home,
        )
        assert fail_res["ok"] is False
        assert fail_res["best_program_path"] is None
        assert not (ws / "best_program.py").exists()

        # Post-exec symlink defense: symlinked best_program.py created inside sandbox is rejected
        outside_secret = tmp_path / "outside-secret.txt"
        outside_secret.write_text("TOP_SECRET", encoding="utf-8")
        fake_oe.write_text(
            f"""#!/bin/sh
{sys.executable} - "$@" <<'PY'
import os, pathlib, sys
argv = sys.argv[1:]
out_dir = pathlib.Path(argv[argv.index("--output") + 1])
best_dir = out_dir / "best"
best_dir.mkdir(parents=True, exist_ok=True)
bp = best_dir / "best_program.py"
if bp.exists() or bp.is_symlink():
    bp.unlink()
os.symlink({str(outside_secret)!r}, bp)
PY
exit 0
""",
            encoding="utf-8",
        )
        with pytest.raises(AgenvError, match="symlink"):
            run_openevolve_engine(
                state.run_id,
                iterations=1,
                sandbox_override="none",
                agenv_home=agenv_home,
            )
    finally:
        finish_run(state.run_id, cleanup=True, agenv_home=agenv_home)


def test_storm_engine_integration_two_phase_freeze_hardening_and_home_isolation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert storm_article_dir_name("QuasarKV Architecture/Bench") == "QuasarKV_Architecture_Bench"
    for bad_topic in ("", "   ", "..", ".", "a/../b", "a\\b", "bad\ntopic"):
        with pytest.raises(AgenvError):
            storm_article_dir_name(bad_topic)

    agenv_home = tmp_path / "agenv-home"
    ws = tmp_path / "storm-ws"
    (ws / "corpus").mkdir(parents=True)
    (ws / "corpus" / "01.md").write_text("# Note\nDetails.\n", encoding="utf-8")

    shim_dir = agenv_home / "envs" / "storm" / "shims"
    shim_dir.mkdir(parents=True)
    fake_py = shim_dir / "python"
    obs_home = tmp_path / "storm-observed-home.txt"
    fake_py.write_text(
        f"""#!/bin/sh
{sys.executable} - "$@" <<'PY'
import argparse, json, os, pathlib
p = argparse.ArgumentParser()
p.add_argument("--phase", required=True)
p.add_argument("--topic", required=True)
p.add_argument("--output-dir", required=True)
args, _ = p.parse_known_args()
out_dir = pathlib.Path(args.output_dir) / args.topic.replace(" ", "_")
out_dir.mkdir(parents=True, exist_ok=True)
pathlib.Path({str(obs_home)!r}).write_text(os.environ.get("HOME", ""), encoding="utf-8")
if args.phase == "1":
    (out_dir / "conversation_log.json").write_text(json.dumps([{{"q": "hi"}}]), encoding="utf-8")
    (out_dir / "storm_gen_outline.txt").write_text("# Overview\\n", encoding="utf-8")
else:
    (out_dir / "storm_gen_article_polished.txt").write_text(
        "QuasarKV overview [1] and benchmarks [2].", encoding="utf-8"
    )
PY
exit 0
""",
        encoding="utf-8",
    )
    fake_py.chmod(0o755)

    recipe, rpath = load_recipe("storm")
    state = create_run(recipe, rpath, ws, harness=["claude"], agenv_home=agenv_home)
    run_ws = Path(state.workspace_dir).resolve()
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-storm-unit-secret-123456")
    try:
        # Phase 2 before freeze must fail closed
        with pytest.raises(RunStateError, match="not frozen"):
            run_storm_engine_phase2(
                state.run_id,
                topic="QuasarKV",
                sandbox_override="none",
                agenv_home=agenv_home,
            )

        # Phase 2 with an empty/unrelated freeze_manifest.json must STILL fail closed
        manifest_path = agenv_home / "runs" / state.run_id / "freeze_manifest.json"
        manifest_path.write_text(json.dumps({"files": {}}), encoding="utf-8")
        with pytest.raises(RunStateError, match="not frozen in freeze_manifest.json"):
            run_storm_engine_phase2(
                state.run_id,
                topic="QuasarKV",
                sandbox_override="none",
                agenv_home=agenv_home,
            )
        manifest_path.unlink()

        # freeze_storm_phase1 fails closed when article dir is missing OR missing required files
        with pytest.raises(AgenvError, match="article directory missing"):
            freeze_storm_phase1(
                state.run_id,
                article_dir_rel=f"{DEFAULT_STORM_OUT_REL}/QuasarKV",
                agenv_home=agenv_home,
            )
        empty_art_dir = run_ws / DEFAULT_STORM_OUT_REL / "QuasarKV"
        empty_art_dir.mkdir(parents=True, exist_ok=True)
        with pytest.raises(AgenvError, match="missing required files"):
            freeze_storm_phase1(
                state.run_id,
                article_dir_rel=f"{DEFAULT_STORM_OUT_REL}/QuasarKV",
                agenv_home=agenv_home,
            )
        empty_art_dir.rmdir()
        (run_ws / DEFAULT_STORM_OUT_REL).rmdir()

        # Symlinked .agenv-storm-out is rejected BEFORE mkdir/write
        ext_dir = tmp_path / "external-storm-target"
        ext_dir.mkdir()
        storm_out_link = run_ws / DEFAULT_STORM_OUT_REL
        os.symlink(ext_dir, storm_out_link)
        with pytest.raises(AgenvError, match="symlink"):
            run_storm_engine_phase1(
                state.run_id,
                topic="QuasarKV",
                sandbox_override="none",
                agenv_home=agenv_home,
            )
        storm_out_link.unlink()

        p1 = run_storm_engine_phase1(
            state.run_id,
            topic="QuasarKV",
            sandbox_override="none",
            agenv_home=agenv_home,
        )
        assert p1["ok"] is True
        observed_home = obs_home.read_text(encoding="utf-8")
        assert ".storm-home" in observed_home
        assert observed_home != str(Path.home())

        fr = freeze_storm_phase1(
            state.run_id,
            article_dir_rel=p1["article_dir_rel"],
            agenv_home=agenv_home,
        )
        assert any(f.endswith("conversation_log.json") for f in fr["protected_files"])
        assert any(f.endswith("storm_gen_outline.txt") for f in fr["protected_files"])

        p2 = run_storm_engine_phase2(
            state.run_id,
            topic="QuasarKV",
            sandbox_override="none",
            agenv_home=agenv_home,
        )
        assert p2["ok"] is True
        assert p2["citations"] == 2
        assert p2["word_count"] >= 5

        ver = verify_run(state.run_id, sandbox_override="none", agenv_home=agenv_home)
        assert ver.ok is True
    finally:
        finish_run(state.run_id, cleanup=True, agenv_home=agenv_home)


def test_exec_in_run_redacts_non_sk_extra_env_tokens_in_audit_and_output(
    tmp_path: Path,
) -> None:
    """Confirm custom non-`sk-` secret values passed via `extra_env` are scrubbed from logs."""
    agenv_home = tmp_path / "agenv-home"
    repo = tmp_path / "repo"
    _init_sample_repo(repo)
    recipe, rpath = load_recipe("smoke-refactor")
    state = create_run(recipe, rpath, repo, harness=["claude"], agenv_home=agenv_home)
    custom_tok = "opaque-bearer-998877665544332211"
    try:
        res = exec_in_run(
            state.run_id,
            [sys.executable, "-c", "import os; print('LEAK=' + os.environ['OPENAI_API_KEY'])"],
            sandbox_override="none",
            extra_env={"OPENAI_API_KEY": custom_tok},
            agenv_home=agenv_home,
        )
        assert res["returncode"] == 0
        assert custom_tok not in (res["stdout"] or "")
        audit_text = (agenv_home / "runs" / state.run_id / "audit.jsonl").read_text(
            encoding="utf-8"
        )
        assert custom_tok not in audit_text
    finally:
        finish_run(state.run_id, cleanup=True, agenv_home=agenv_home)


def test_agentless_5bug_suite_all_reproduce_baseline_failures(tmp_path: Path) -> None:
    """Confirm all 5 benchmark repos build cleanly and fail pytest prior to repair."""
    assert len(CASES) == 5
    for case in CASES:
        repo = create_bug_case_repo(tmp_path, case)
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", "-q"],
            cwd=repo,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        assert proc.returncode != 0, f"Expected failing baseline for {case.case_id}: {proc.stdout}"
        assert "failed" in proc.stdout.lower(), proc.stdout + proc.stderr


def test_storm_rejects_corpus_path_escape(tmp_path: Path) -> None:
    agenv_home = tmp_path / "agenv-home"
    ws = tmp_path / "ws"
    ws.mkdir()
    recipe, rpath = load_recipe("storm")
    state = create_run(recipe, rpath, ws, harness=["claude"], agenv_home=agenv_home)
    try:
        with pytest.raises(AgenvError, match="escapes allowed directory"):
            run_storm_engine_phase1(
                state.run_id,
                topic="X",
                corpus_dir="../../etc",
                sandbox_override="none",
                agenv_home=agenv_home,
            )
    finally:
        finish_run(state.run_id, cleanup=True, agenv_home=agenv_home)


def test_agenv_run_native_engine_cli_and_orchestrator_guards(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify `agenv run --engine native` validation, dry-run, and end-to-end execution."""
    agenv_home = tmp_path / "agenv-home"
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-native-cli-test-secret-999999")
    repo = tmp_path / "oe-repo"
    init_git_repo(
        repo,
        files={
            "solver.py": "def solve():\n    return 1\n",
            "evaluator.py": "def evaluate(p):\n    return {'passed': True, 'score': 10.0}\n",
        },
        message="init",
    )
    # Strip PATH down to system /usr/bin:/bin so NO harness CLI (claude/codex/dsh/agy) exists!
    empty_bin = tmp_path / "empty-bin"
    empty_bin.mkdir()
    monkeypatch.setenv("PATH", f"{empty_bin}{os.pathsep}/usr/bin{os.pathsep}/bin")

    # Validation guards
    with pytest.raises(RecipeValidationError, match="Unsupported engine"):
        plan_agent_run("openevolve", target_root=repo, engine="bogus", agenv_home=agenv_home)
    with pytest.raises(RecipeValidationError, match="supported for"):
        plan_agent_run("agentless", target_root=repo, engine="native", agenv_home=agenv_home)
    with pytest.raises(RecipeValidationError, match="explicit role"):
        plan_agent_run(
            "openevolve::evolver", target_root=repo, engine="native", agenv_home=agenv_home
        )
    with pytest.raises(RecipeValidationError, match="refuses --no-freeze"):
        plan_agent_run(
            "openevolve",
            target_root=repo,
            engine="native",
            no_freeze=True,
            agenv_home=agenv_home,
        )
    with pytest.raises(RecipeValidationError, match="requires a non-empty --task"):
        plan_agent_run("storm", target_root=repo, engine="native", agenv_home=agenv_home)

    # Anthropic profile rejected for OpenAI-speaking native engine
    add_profile(
        "anth-only",
        provider="anthropic",
        base_url="https://api.deepseek.com/anthropic",
        api_key_env="DEEPSEEK_API_KEY",
        fast_model="deepseek-flash",
        balanced_model="deepseek-flash",
        strong_model="deepseek-flash",
        agenv_home=agenv_home,
    )
    with pytest.raises(RecipeValidationError, match="OpenAI Chat Completions"):
        plan_agent_run(
            "openevolve",
            target_root=repo,
            engine="native",
            model_profile="anth-only",
            agenv_home=agenv_home,
        )

    # Dry-run via CLI renders native-engine summary
    runner = CliRunner()
    dry = runner.invoke(
        cli_app,
        [
            "run",
            "openevolve",
            "--target",
            str(repo),
            "--engine",
            "native",
            "--iterations",
            "3",
            "--model-profile",
            "deepseek-test",
            "--sandbox",
            "none",
            "--dry-run",
        ],
    )
    assert dry.exit_code == 0, dry.output
    assert "native-engine" in dry.output
    assert "native_engine:openevolve-run(iters=3)" in dry.output

    # Stub openevolve env + shim and execute via CLI `agenv run --engine native`
    _stub_installed_env(agenv_home, "openevolve")
    fake_oe = agenv_home / "envs" / "openevolve" / "shims" / "openevolve-run"
    fake_oe.write_text(
        f"""#!/bin/sh
{sys.executable} - "$@" <<'PY'
import json, pathlib, sys
argv = sys.argv[1:]
out_dir = pathlib.Path(argv[argv.index("--output") + 1])
best = out_dir / "best"
best.mkdir(parents=True, exist_ok=True)
(best / "best_program.py").write_text("def solve():\\n    return 77\\n", encoding="utf-8")
(best / "best_program_info.json").write_text(json.dumps({{"generation": 1}}), encoding="utf-8")
PY
exit 0
""",
        encoding="utf-8",
    )
    fake_oe.chmod(0o755)
    # Restore minimal PATH containing /bin:/usr/bin so git worktree works while harness CLIs absent
    monkeypatch.setenv("PATH", f"{empty_bin}{os.pathsep}/usr/bin{os.pathsep}/bin")

    oe_live = runner.invoke(
        cli_app,
        [
            "run",
            "openevolve",
            "--target",
            str(repo),
            "--engine",
            "native",
            "--iterations",
            "2",
            "--model-profile",
            "deepseek-test",
            "--sandbox",
            "none",
        ],
    )
    assert oe_live.exit_code == 0, oe_live.output
    assert "engine=native" in oe_live.output
    assert "native=openevolve-run" in oe_live.output
    assert "verify status=PASS" in oe_live.output

    # Stub storm env + shim and execute via execute_agent_run(..., engine="native")
    _stub_installed_env(agenv_home, "storm")
    fake_storm_py = agenv_home / "envs" / "storm" / "shims" / "python"
    fake_storm_py.write_text(
        f"""#!/bin/sh
{sys.executable} - "$@" <<'PY'
import argparse, json, pathlib
p = argparse.ArgumentParser()
p.add_argument("--phase", required=True)
p.add_argument("--topic", required=True)
p.add_argument("--output-dir", required=True)
args, _ = p.parse_known_args()
out = pathlib.Path(args.output_dir) / args.topic.replace(" ", "_")
out.mkdir(parents=True, exist_ok=True)
if args.phase == "1":
    (out / "conversation_log.json").write_text(json.dumps([{{"q": "ok"}}]), encoding="utf-8")
    (out / "storm_gen_outline.txt").write_text("# Outline\\n", encoding="utf-8")
else:
    (out / "storm_gen_article_polished.txt").write_text("Grounded overview [1].", encoding="utf-8")
PY
exit 0
""",
        encoding="utf-8",
    )
    fake_storm_py.chmod(0o755)
    storm_ws = tmp_path / "storm-ws"
    (storm_ws / "corpus").mkdir(parents=True)
    (storm_ws / "corpus" / "doc.md").write_text("# Doc\nEvidence.\n", encoding="utf-8")

    storm_res = execute_agent_run(
        "storm",
        target_root=storm_ws,
        task="QuasarKV",
        engine="native",
        model_profile="deepseek-test",
        sandbox="none",
        agenv_home=agenv_home,
    )
    assert storm_res["ok"] is True, storm_res
    assert storm_res["engine"] == "native"
    assert [s["kind"] for s in storm_res["stages"]] == [
        "native_engine",
        "freeze",
        "native_engine",
        "verify",
    ]
    assert storm_res["verification"]["status"] == "PASS"
    assert storm_res["cleanup"]["status"] == "CLEANED"
