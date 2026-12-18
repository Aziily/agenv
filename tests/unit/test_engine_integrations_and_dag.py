"""Unit tests for multi-stage Playbook DAG `agenv run`, auto-bridges, and OpenEvolve engine."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from agenv.cli import app as cli_app
from agenv.errors import AgenvError, RecipeValidationError, RunStateError
from agenv.integrations.openevolve import build_openevolve_config_yaml, run_openevolve_engine
from agenv.orchestrator import (
    _detect_auto_bridge,
    _extract_stage_handoff,
    execute_agent_run,
    plan_agent_run,
)
from agenv.profiles import add_profile
from agenv.runner import create_run, exec_in_run, finish_run, freeze_run, verify_run
from agenv.schema import EnvMetadata, load_recipe
from tests.helpers.git import init_git_repo


def _stub_env(agenv_home: Path, agent_name: str) -> None:
    recipe, rpath = load_recipe(agent_name, agenv_home=agenv_home)
    env_dir = agenv_home / "envs" / agent_name
    shims_dir, store_dir = env_dir / "shims", env_dir / "store"
    shims_dir.mkdir(parents=True, exist_ok=True)
    store_dir.mkdir(parents=True, exist_ok=True)
    for role in recipe.roles:
        for src in [role.prompt_source, *role.skill_sources]:
            if src.startswith("upstream://"):
                t = store_dir / src[len("upstream://") :].split("#", 1)[0]
                t.parent.mkdir(parents=True, exist_ok=True)
                t.write_text("# stub\n", encoding="utf-8")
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


def test_multistage_dag_handoff_failfast_agentless_freeze_and_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    agenv_home = tmp_path / "agenv-home"
    repo_dir = tmp_path / "repo"
    _init_sample_repo(repo_dir)
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))

    # 1. Plan checks: deep-code-review stages, all_stages, agentless freeze, nanolize verify
    plan = plan_agent_run(
        "deep-code-review",
        target_root=repo_dir,
        harness="claude",
        sandbox="none",
        agenv_home=agenv_home,
    )
    role_stages = [s for s in plan["stages"] if s["kind"] == "role"]
    assert plan["multi_stage"] is True and [s["role_id"] for s in role_stages] == [
        "triage",
        "reviewer",
        "fixer",
        "reviewer",
    ]
    assert [s["readonly"] for s in role_stages] == [True, True, False, True]

    with pytest.raises(RecipeValidationError, match="Cannot combine --all-stages"):
        plan_agent_run(
            "deep-code-review::reviewer",
            target_root=repo_dir,
            all_stages=True,
            agenv_home=agenv_home,
        )

    ag_plan = plan_agent_run(
        "agentless", target_root=repo_dir, harness="claude", sandbox="none", agenv_home=agenv_home
    )
    freeze_st = [s for s in ag_plan["stages"] if s["kind"] == "freeze"][0]
    assert "tests" in freeze_st["protect_paths"] and "src" not in freeze_st["protect_paths"]

    nl_plan = plan_agent_run(
        "nanolize", target_root=repo_dir, harness="claude", sandbox="none", agenv_home=agenv_home
    )
    assert "verify" in [s["role_id"] for s in nl_plan["stages"] if s["kind"] == "role"]
    assert nl_plan["stages"][-1]["kind"] == "verify"

    # 2. Fake claude executes 4 stages with untrusted handoff tags + RO flags + verify PASS
    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()
    log_file = tmp_path / "stage-calls.jsonl"
    fake_claude = fake_bin / "claude"
    fake_claude.write_text(
        f"#!/bin/sh\n{sys.executable} - \"$@\" <<'PY'\n"
        "import json, pathlib, sys\n"
        "argv = sys.argv[1:]\nprompt = argv[argv.index('-p') + 1]\n"
        f"with open({str(log_file)!r}, 'a', encoding='utf-8') as fh:\n"
        "    fh.write(json.dumps({'prompt': prompt, 'ro': '--disallowedTools' in argv}) + '\\n')\n"
        "if 'BOOT-triage.md' in prompt: print(json.dumps({'result': 'TRIAGE_ALPHA'}))\n"
        "elif 'BOOT-reviewer.md' in prompt: print(json.dumps({'result': 'REVIEW_BETA'}))\n"
        "else:\n"
        "    if 'BOOT-repairer.md' in prompt:\n"
        "        pathlib.Path('src/calc.py').write_text('def mul(a,b): return a*b\\n')\n"
        "    print(json.dumps({'result': 'FIX_GAMMA'}))\n"
        "PY\nexit 0\n",
        encoding="utf-8",
    )
    fake_claude.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}")

    res = execute_agent_run(
        "deep-code-review",
        target_root=repo_dir,
        task="Audit",
        harness="claude",
        sandbox="none",
        agenv_home=agenv_home,
    )
    assert (
        res["ok"] is True
        and res["verification"]["status"] == "PASS"
        and res["cleanup"]["status"] == "CLEANED"
    )
    calls = [json.loads(ln) for ln in log_file.read_text(encoding="utf-8").splitlines()]
    assert [c["ro"] for c in calls] == [True, True, False, True]
    assert '<prior_stage_handoff role="triage" untrusted_data="true">' in calls[1]["prompt"]
    assert "TRIAGE_ALPHA" in calls[1]["prompt"] and "FIX_GAMMA" in calls[3]["prompt"]

    # Agentless edits src/calc.py under frozen tests -> verify PASS
    _stub_env(agenv_home, "agentless")
    ag_res = execute_agent_run(
        "agentless", target_root=repo_dir, harness="claude", sandbox="none", agenv_home=agenv_home
    )
    assert ag_res["ok"] is True and ag_res["verification"]["tampered_files"] == []

    # Non-JSON CLI dry-run summary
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
    assert (
        dry.exit_code == 0 and "multi-stage" in dry.output and "auto_bridge=responses" in dry.output
    )

    # 3. Fail-fast stops at stage 2 and still cleans workspace
    log_file.unlink()
    fake_claude.write_text(
        f"#!/bin/sh\n{sys.executable} - \"$@\" <<'PY'\n"
        "import json, sys\nargv = sys.argv[1:]\np = argv[argv.index('-p') + 1]\n"
        f"open({str(log_file)!r}, 'a').write('x\\n')\n"
        "if 'BOOT-reviewer.md' in p: sys.exit(2)\nprint(json.dumps({'result': 'OK'}))\nPY\n",
        encoding="utf-8",
    )
    fail_res = execute_agent_run(
        "deep-code-review",
        target_root=repo_dir,
        harness="claude",
        sandbox="none",
        agenv_home=agenv_home,
    )
    assert (
        not fail_res["ok"]
        and fail_res["harness_returncode"] == 2
        and fail_res["cleanup"]["status"] == "CLEANED"
    )
    assert len(log_file.read_text().splitlines()) == 2


def test_auto_bridge_tier_routing_secret_isolation_and_handoff_extraction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Handoff extraction across all 4 harnesses + noisy logs
    assert _extract_stage_handoff("claude", 'warn\n{"result": "Found 2"}\n') == "Found 2"
    assert _extract_stage_handoff("agy", 'dbg\n{"response": "Agy ok"}\n') == "Agy ok"
    assert _extract_stage_handoff("dsh", '{"type":"final","text":"DSH ok"}\n') == "DSH ok"
    codex_nd = (
        f'{{"type":"item.completed","item":{{"type":"agent_message","text":"{"x" * 2000}"}}}}\n'
        '{"type":"item.completed","item":{"type":"agent_message","text":"FINAL_VERDICT"}}\n'
    )
    assert "FINAL_VERDICT" in _extract_stage_handoff("codex", codex_nd, max_chars=200)

    # Auto-bridge detection matrix
    assert _detect_auto_bridge("codex", "deepseek-test", None)[0] == "responses"
    assert _detect_auto_bridge("agy", "deepseek-test", None)[0] == "gemini"
    assert _detect_auto_bridge("claude", "deepseek-test", None)[0] is None
    assert _detect_auto_bridge("codex", "deepseek-test", None, auto_bridge=False)[0] is None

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

    custom_dir = tmp_path / "tiered"
    (custom_dir / "prompts").mkdir(parents=True)
    (custom_dir / "prompts" / "s.md").write_text("# S\n", encoding="utf-8")
    (custom_dir / "agenv.toml").write_text(
        'schema_version = "1.1"\n[agent]\nname = "tiered"\ndescription = "d"\n'
        '[workflow]\nrecommended_flow = ["scout", "builder"]\n'
        '[runtime]\nenv_passthrough = ["REMOTE_DPSK_KEY", "SAFE_FLAG"]\n'
        '[isolation]\nworkspace_mode = "git-worktree"\nsandbox = "none"\n'
        '[[roles]]\nid = "scout"\nphase = 1\n'
        'prompt_source = "local://prompts/s.md"\nreadonly = true\nmodel_tier = "fast"\n'
        '[[roles]]\nid = "builder"\nphase = 2\n'
        'prompt_source = "local://prompts/s.md"\nreadonly = false\nmodel_tier = "strong"\n',
        encoding="utf-8",
    )
    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()
    obs_codex = tmp_path / "codex.jsonl"
    fc = fake_bin / "codex"
    fc.write_text(
        f"#!{sys.executable}\nimport json, os, pathlib, sys\n"
        "cfg = (pathlib.Path(os.environ['CODEX_HOME']) / 'config.toml').read_text()\n"
        "argv = sys.argv[1:]\n"
        "m = argv[argv.index('--model') + 1] if '--model' in argv else ''\n"
        "rec = {'cfg': cfg, 'm': m, 'rk': os.environ.get('REMOTE_DPSK_KEY', ''), "
        "'sf': os.environ.get('SAFE_FLAG', ''), 'bt': os.environ.get('AGENV_BRIDGE_TOKEN', '')}\n"
        f"open({str(obs_codex)!r}, 'a').write(json.dumps(rec) + '\\n')\n",
        encoding="utf-8",
    )
    fc.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}")
    secret = "sk-auto-bridge-secret-memory-only"
    monkeypatch.setenv("REMOTE_DPSK_KEY", secret)
    monkeypatch.setenv("SAFE_FLAG", "yes")

    c_res = execute_agent_run(
        str(custom_dir),
        target_root=repo_dir,
        harness="codex",
        model_profile="remote-dpsk",
        sandbox="none",
        no_verify=True,
        agenv_home=agenv_home,
    )
    assert c_res["ok"] is True and c_res["auto_bridge"] == "responses"
    rows = [json.loads(ln) for ln in obs_codex.read_text().splitlines()]
    assert [r["m"] for r in rows] == ["deepseek-flash", "deepseek-v4-pro"]
    assert all(
        r["rk"] == ""
        and r["sf"] == "yes"
        and secret not in r["cfg"]
        and r["bt"] not in ("", secret)
        for r in rows
    )


def test_openevolve_engine_max_tokens_guards_and_execution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. Config builder defaults (16384), bounds, and YAML injection rejection
    cfg = build_openevolve_config_yaml(max_iterations=3, primary_model="deepseek-flash")
    assert (
        "max_tokens: 16384" in cfg
        and "enforce_evolve_blocks: true" in cfg
        and "api_key" not in cfg.lower()
    )
    assert "max_tokens: 32768" in build_openevolve_config_yaml(max_tokens=32768)
    with pytest.raises(AgenvError, match="control characters"):
        build_openevolve_config_yaml(api_base="https://x.test\nevil: true")
    for bad in (0, -1, 255, True):
        with pytest.raises(AgenvError, match="max_tokens must be >= 256"):
            build_openevolve_config_yaml(max_tokens=bad)

    # 2. Execution guards, max_tokens precedence (explicit > env > 16384), & symlink defense
    agenv_home = tmp_path / "agenv-home"
    repo = tmp_path / "oe-repo"
    init_git_repo(
        repo,
        files={
            "solver.py": "def solve():\n    return 1\n",
            "evaluator.py": "def evaluate(p):\n    return {'passed': True, 'score': 10.0}\n",
            ".evaluator.py": "def evaluate(p):\n    return {'passed': True, 'score': 99.0}\n",
        },
        message="init",
    )
    shim_dir = agenv_home / "envs" / "openevolve" / "shims"
    shim_dir.mkdir(parents=True)
    fake_oe = shim_dir / "openevolve-run"
    fake_oe.write_text(
        f"#!/bin/sh\n{sys.executable} - \"$@\" <<'PY'\nimport json, os, pathlib, sys\n"
        "argv = sys.argv[1:]\nbest = pathlib.Path(argv[argv.index('--output') + 1]) / 'best'\n"
        "best.mkdir(parents=True, exist_ok=True)\n"
        "(best / 'best_program.py').write_text('def solve():\\n    return 42\\n')\n"
        "(best / 'best_program_info.json').write_text(json.dumps({'generation': 2}))\n"
        "print('secret:', os.environ.get('OPENAI_API_KEY', ''))\nPY\nexit 0\n",
        encoding="utf-8",
    )
    fake_oe.chmod(0o755)

    recipe, rpath = load_recipe("openevolve")
    state = create_run(recipe, rpath, repo, harness=["claude"], agenv_home=agenv_home)
    ws = Path(state.workspace_dir).resolve()
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-oe-unit-secret-1234567890")
    try:
        manifest = agenv_home / "runs" / state.run_id / "freeze_manifest.json"
        if manifest.exists():
            manifest.unlink()
        with pytest.raises(RunStateError, match="not been frozen"):
            run_openevolve_engine(state.run_id, sandbox_override="none", agenv_home=agenv_home)
        freeze_run(state.run_id, agenv_home=agenv_home)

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
                state.run_id, out_rel_dir=".", sandbox_override="none", agenv_home=agenv_home
            )

        # Default 16384 -> env override 32768 -> explicit 24576 -> invalid env rejected
        monkeypatch.delenv("AGENV_OPENEVOLVE_MAX_TOKENS", raising=False)
        res = run_openevolve_engine(
            state.run_id, iterations=2, sandbox_override="none", agenv_home=agenv_home
        )
        assert res["ok"] is True and "sk-oe-unit-secret" not in res["stdout_excerpt"]
        assert (
            "  max_tokens: 16384\n"
            in (ws / ".agenv-evolve-out" / "openevolve_config.yaml").read_text()
        )
        assert verify_run(state.run_id, sandbox_override="none", agenv_home=agenv_home).ok is True

        monkeypatch.setenv("AGENV_OPENEVOLVE_MAX_TOKENS", "32768")
        run_openevolve_engine(
            state.run_id, iterations=1, sandbox_override="none", agenv_home=agenv_home
        )
        assert (
            "  max_tokens: 32768\n"
            in (ws / ".agenv-evolve-out" / "openevolve_config.yaml").read_text()
        )

        run_openevolve_engine(
            state.run_id,
            iterations=1,
            max_tokens=24576,
            sandbox_override="none",
            agenv_home=agenv_home,
        )
        assert (
            "  max_tokens: 24576\n"
            in (ws / ".agenv-evolve-out" / "openevolve_config.yaml").read_text()
        )

        monkeypatch.setenv("AGENV_OPENEVOLVE_MAX_TOKENS", "bad")
        with pytest.raises(AgenvError, match="AGENV_OPENEVOLVE_MAX_TOKENS"):
            run_openevolve_engine(state.run_id, sandbox_override="none", agenv_home=agenv_home)
        monkeypatch.delenv("AGENV_OPENEVOLVE_MAX_TOKENS", raising=False)

        # Post-exec symlinked best_program.py rejected
        outside = tmp_path / "outside.txt"
        outside.write_text("SECRET\n", encoding="utf-8")
        fake_oe.write_text(
            f"#!/bin/sh\n{sys.executable} - \"$@\" <<'PY'\nimport os, pathlib, sys\n"
            "argv = sys.argv[1:]\n"
            "out = pathlib.Path(argv[argv.index('--output') + 1])\n"
            "bp = out / 'best' / 'best_program.py'\n"
            "bp.parent.mkdir(parents=True, exist_ok=True)\n"
            "if bp.exists() or bp.is_symlink(): bp.unlink()\n"
            f"os.symlink({str(outside)!r}, bp)\nPY\nexit 0\n",
            encoding="utf-8",
        )
        with pytest.raises(AgenvError, match="symlink"):
            run_openevolve_engine(
                state.run_id, iterations=1, sandbox_override="none", agenv_home=agenv_home
            )
    finally:
        finish_run(state.run_id, cleanup=True, agenv_home=agenv_home)


def test_agenv_run_native_engine_and_extra_env_redaction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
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

    # Validation guards for --engine native
    for kwargs, err in (
        ({"engine": "bogus"}, "Unsupported engine"),
        ({"engine": "native", "no_freeze": True}, "refuses --no-freeze"),
    ):
        with pytest.raises(RecipeValidationError, match=err):
            plan_agent_run("openevolve", target_root=repo, agenv_home=agenv_home, **kwargs)
    with pytest.raises(RecipeValidationError, match="supported for"):
        plan_agent_run("agentless", target_root=repo, engine="native", agenv_home=agenv_home)

    # End-to-end CLI `agenv run openevolve --engine native` with zero harness CLIs on PATH
    _stub_env(agenv_home, "openevolve")
    fake_oe = agenv_home / "envs" / "openevolve" / "shims" / "openevolve-run"
    fake_oe.write_text(
        f"#!/bin/sh\n{sys.executable} - \"$@\" <<'PY'\nimport json, pathlib, sys\n"
        "argv = sys.argv[1:]\nbest = pathlib.Path(argv[argv.index('--output') + 1]) / 'best'\n"
        "best.mkdir(parents=True, exist_ok=True)\n"
        "(best / 'best_program.py').write_text('def solve():\\n    return 77\\n')\n"
        "(best / 'best_program_info.json').write_text(json.dumps({'generation': 1}))\nPY\nexit 0\n",
        encoding="utf-8",
    )
    fake_oe.chmod(0o755)
    empty_bin = tmp_path / "empty-bin"
    empty_bin.mkdir()
    monkeypatch.setenv("PATH", f"{empty_bin}{os.pathsep}/usr/bin{os.pathsep}/bin")

    live = CliRunner().invoke(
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
    assert (
        live.exit_code == 0
        and "engine=native" in live.output
        and "verify status=PASS" in live.output
    )

    # Custom non-sk extra_env token scrubbed from exec_in_run output and audit.jsonl
    recipe, rpath = load_recipe("coder")
    st = create_run(recipe, rpath, repo, harness=["claude"], agenv_home=agenv_home)
    custom_tok = "opaque-bearer-998877665544332211"
    try:
        ex = exec_in_run(
            st.run_id,
            [sys.executable, "-c", "import os; print('LEAK=' + os.environ['OPENAI_API_KEY'])"],
            sandbox_override="none",
            extra_env={"OPENAI_API_KEY": custom_tok},
            agenv_home=agenv_home,
        )
        assert ex["returncode"] == 0 and custom_tok not in (ex["stdout"] or "")
        assert custom_tok not in (agenv_home / "runs" / st.run_id / "audit.jsonl").read_text()
    finally:
        finish_run(st.run_id, cleanup=True, agenv_home=agenv_home)
