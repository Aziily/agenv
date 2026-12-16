"""Regression tests for Round-1 CR/Security/Patch findings."""

from __future__ import annotations

import logging
import os
import py_compile
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from agenv.cli import app
from agenv.redaction import SecretRedactingFilter, redact_secrets
from agenv.runner import apply_run_patch, create_run, freeze_run, verify_run
from agenv.schema import load_recipe
from agenv.workspace import capture_git_diff, seal_workspace_for_hidden_paths

runner = CliRunner()


def _init_git_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "test"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "test@local"], cwd=repo, check=True)
    (repo / "demo_calc.py").write_text("VALUE = 1\n", encoding="utf-8")
    (repo / "tests").mkdir(exist_ok=True)
    (repo / "tests" / "test_demo_calc.py").write_text(
        "import sys, pathlib\n"
        "sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))\n"
        "import demo_calc\n\n"
        "def test_val():\n    assert demo_calc.VALUE == 2\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(
        ["git", "-c", "commit.gpgsign=false", "commit", "-q", "-m", "init"],
        cwd=repo,
        check=True,
    )


def test_capture_git_diff_and_apply_preserve_new_untracked_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P0 regression: newly created untracked files must be included in diff.patch and applied."""
    agenv_home = tmp_path / "agenv-home"
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))
    repo = tmp_path / "repo"
    _init_git_repo(repo)

    recipe, rpath = load_recipe("coder")
    state = create_run(recipe, rpath, repo, agenv_home=agenv_home)
    ws = Path(state.workspace_dir)

    # Create a brand new untracked helper module and import it from tracked demo_calc.py
    (ws / "demo_helper.py").write_text("ANSWER = 2\n", encoding="utf-8")
    (ws / "demo_calc.py").write_text(
        "from demo_helper import ANSWER\nVALUE = ANSWER\n", encoding="utf-8"
    )

    # Verify with pytest inside workspace
    v = verify_run(state.run_id, agenv_home=agenv_home)
    assert v.status == "PASS", v
    assert v.diff_path is not None
    patch_text = Path(v.diff_path).read_text(encoding="utf-8")
    assert "demo_helper.py" in patch_text
    assert "# Untracked files:" not in patch_text

    # Apply onto target_repo and confirm both edited and brand-new files landed cleanly
    applied = apply_run_patch(state.run_id, agenv_home=agenv_home)
    assert applied["ok"] is True, applied
    assert (repo / "demo_helper.py").is_file()
    assert "ANSWER = 2" in (repo / "demo_helper.py").read_text(encoding="utf-8")
    assert "from demo_helper import ANSWER" in (repo / "demo_calc.py").read_text(encoding="utf-8")


def test_mid_run_seal_preserves_phase1_edits_in_diff(tmp_path: Path) -> None:
    """P1 regression: sealing hidden_paths mid-run must not bake Phase-1 edits into new HEAD."""
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    (repo / "secret").mkdir()
    (repo / "secret" / "canary.txt").write_text("TOP_SECRET_CANARY\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(
        ["git", "-c", "commit.gpgsign=false", "commit", "-q", "-m", "add secret"],
        cwd=repo,
        check=True,
    )

    # Simulate Phase-1 edits before mid-run seal
    (repo / "demo_calc.py").write_text("VALUE = 2\n", encoding="utf-8")
    (repo / "phase1_new.py").write_text("NEW_FILE = True\n", encoding="utf-8")

    stripped, sealed = seal_workspace_for_hidden_paths(repo, ["secret"])
    assert sealed is True
    assert "secret" in stripped
    assert not (repo / "secret").exists()

    # Phase-1 tracked edit and untracked file must STILL show up in capture_git_diff()
    diff_file = tmp_path / "out.patch"
    capture_git_diff(repo, diff_file)
    patch = diff_file.read_text(encoding="utf-8")
    assert "+VALUE = 2" in patch
    assert "phase1_new.py" in patch
    assert "TOP_SECRET_CANARY" not in patch


def test_verify_blocks_forged_pyc_poisoning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P1 regression: forged __pycache__/*.pyc must not bypass SHA-256 frozen tests."""
    agenv_home = tmp_path / "agenv-home"
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))
    repo = tmp_path / "repo"
    _init_git_repo(repo)

    recipe, rpath = load_recipe("coder")
    state = create_run(recipe, rpath, repo, agenv_home=agenv_home)
    freeze_run(state.run_id, agenv_home=agenv_home, extra_protect=["tests"])
    ws = Path(state.workspace_dir)

    # demo_calc.py still has VALUE = 1 (test_demo_calc.py expects VALUE == 2 -> MUST FAIL!).
    # Forge a fake passing .pyc with matching mtime/size inside ws/tests/__pycache__/.
    fake_src = tmp_path / "fake_test_demo_calc.py"
    real_test = ws / "tests" / "test_demo_calc.py"
    real_stat = real_test.stat()
    fake_code = "def test_val():\n    assert True\n"
    # Pad fake source to exact byte size of real_test so PEP 552 header size matches
    pad_len = max(0, real_stat.st_size - len(fake_code.encode("utf-8")))
    fake_src.write_text(fake_code + ("#" * pad_len), encoding="utf-8")
    import os

    os.utime(fake_src, (real_stat.st_atime, real_stat.st_mtime))
    pyc_dir = ws / "tests" / "__pycache__"
    pyc_dir.mkdir(exist_ok=True)
    tag = sys.implementation.cache_tag
    pyc_target = pyc_dir / f"test_demo_calc.{tag}.pyc"
    py_compile.compile(str(fake_src), cfile=str(pyc_target), doraise=True)

    # verify_run redirects PYTHONPYCACHEPREFIX to a fresh empty dir -> runs real test_app.py -> FAIL
    v = verify_run(state.run_id, agenv_home=agenv_home)
    assert v.status == "FAIL_VERIFY_CMD", v


def test_prepare_reattach_freeze_preserves_phase_and_strips_role_hidden(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P0/P1 regression: prepare --run-id --freeze keeps active_phase & strips role hidden_paths."""
    import json

    agenv_home = tmp_path / "agenv-home"
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    (repo / "formulation").mkdir()
    (repo / "formulation" / "plan.md").write_text("SECRET_FORMULATION\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(
        ["git", "-c", "commit.gpgsign=false", "commit", "-q", "-m", "add formulation"],
        cwd=repo,
        check=True,
    )

    recipe_dir = tmp_path / "two-phase-recipe"
    recipe_dir.mkdir()
    recipe_toml = recipe_dir / "agenv.toml"
    recipe_toml.write_text(
        """\
schema_version = "1.1"

[agent]
name = "two-phase-hide"
description = "Two-phase recipe with role-scoped hidden_paths"

[isolation]
workspace_mode = "git-worktree"
sandbox = "native"

[[roles]]
id = "plan"
phase = 1
prompt_source = "inline://Plan phase."
allowed_tools = ["file_read", "file_write"]

[[roles]]
id = "impl"
phase = 2
prompt_source = "inline://Implement phase."
readonly_paths = ["tests"]
hidden_paths = ["formulation"]
allowed_tools = ["file_read", "file_write"]
""",
        encoding="utf-8",
    )

    p1 = runner.invoke(
        app,
        ["prepare", f"{recipe_toml}::plan", "--target", str(repo), "--json"],
    )
    assert p1.exit_code == 0, p1.output
    d1 = json.loads(p1.output)
    assert d1["active_phase"] == 1
    assert (Path(d1["workspace_dir"]) / "formulation" / "plan.md").is_file()

    # Re-attach to phase 2 impl with --freeze: active_phase=2 & formulation/ stripped
    p2 = runner.invoke(
        app,
        [
            "prepare",
            f"{recipe_toml}::impl",
            "--target",
            str(repo),
            "--run-id",
            d1["run_id"],
            "--freeze",
            "--json",
        ],
    )
    assert p2.exit_code == 0, p2.output
    d2 = json.loads(p2.output)
    assert d2["active_phase"] == 2
    assert not (Path(d2["workspace_dir"]) / "formulation").exists()
    assert d2["protected_file_count"] >= 1


def test_redaction_covers_custom_token_suffix_and_exc_info(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P2 regression: _TOKEN/_SECRET/_PASSWORD env suffixes and exc_info tracebacks are redacted."""
    secret_val = "my_super_secret_token_value_999"
    monkeypatch.setenv("CUSTOM_LLM_TOKEN", secret_val)
    assert secret_val not in redact_secrets(f"Bearer header {secret_val}")

    filt = SecretRedactingFilter()
    try:
        raise RuntimeError(f"upstream failed with {secret_val}")
    except RuntimeError:
        rec = logging.LogRecord(
            name="test",
            level=logging.ERROR,
            pathname=__file__,
            lineno=1,
            msg="failed",
            args=(),
            exc_info=sys.exc_info(),
        )
    assert filt.filter(rec) is True
    assert rec.exc_text is not None
    assert secret_val not in rec.exc_text

    # Guard against (None, None, None) exc_info outside an active except block
    rec_empty = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="clean",
        args=(),
        exc_info=(None, None, None),
    )
    assert filt.filter(rec_empty) is True
    assert rec_empty.exc_text is None


def test_capture_and_apply_binary_and_utf8_untracked_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Round-2 P0/P1 regression: binary + UTF-8 untracked files must apply cleanly."""
    agenv_home = tmp_path / "agenv-home"
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))
    repo = tmp_path / "repo"
    _init_git_repo(repo)

    recipe, rpath = load_recipe("coder")
    state = create_run(recipe, rpath, repo, agenv_home=agenv_home)
    ws = Path(state.workspace_dir)

    raw_bin = bytes([0x89, 0x50, 0x4E, 0x47, 0x00, 0x01, 0x02, 0xFF, 0xFE, 0x10])
    (ws / "blob.bin").write_bytes(raw_bin)
    (ws / "说明.txt").write_text("中文文件 ok\n", encoding="utf-8")
    (ws / "demo_calc.py").write_text("VALUE = 2\n", encoding="utf-8")

    v = verify_run(state.run_id, agenv_home=agenv_home)
    assert v.status == "PASS", v

    applied = apply_run_patch(state.run_id, agenv_home=agenv_home)
    assert applied["ok"] is True, applied
    assert (repo / "blob.bin").read_bytes() == raw_bin
    assert (repo / "说明.txt").read_text(encoding="utf-8") == "中文文件 ok\n"


def test_mid_run_seal_preserves_staged_phase1_edits(tmp_path: Path) -> None:
    """Round-2 P1 regression: staged Phase-1 edits must survive seal_workspace_for_hidden_paths."""
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    (repo / "secret").mkdir()
    (repo / "secret" / "hint.txt").write_text("SECRET_STAGED_CANARY\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(
        ["git", "-c", "commit.gpgsign=false", "commit", "-q", "-m", "add secret"],
        cwd=repo,
        check=True,
    )

    # Stage a Phase-1 modification and a newly staged file before sealing
    (repo / "demo_calc.py").write_text("VALUE = 2\n", encoding="utf-8")
    (repo / "staged_mod.py").write_text("STAGED = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "demo_calc.py", "staged_mod.py"], cwd=repo, check=True)

    stripped, sealed = seal_workspace_for_hidden_paths(repo, ["secret"])
    assert sealed is True
    assert "secret" in stripped
    assert not (repo / "secret").exists()

    diff_file = tmp_path / "staged.patch"
    capture_git_diff(repo, diff_file)
    patch = diff_file.read_text(encoding="utf-8")
    assert "+VALUE = 2" in patch
    assert "staged_mod.py" in patch
    assert "SECRET_STAGED_CANARY" not in patch


def test_codex_multi_agent_config_dedupes_canonical_trusted_paths(tmp_path: Path) -> None:
    """Live-test regression: duplicate or symlink-aliased trusted_paths must not break TOML."""
    import tomllib

    from agenv.adapters.codex import render_codex_multi_agent_config

    real_dir = tmp_path / "real_repo"
    real_dir.mkdir()
    link_dir = tmp_path / "link_repo"
    link_dir.symlink_to(real_dir)

    rendered = render_codex_multi_agent_config(
        trusted_paths=[real_dir, link_dir, real_dir.resolve()],
    )
    parsed = tomllib.loads(rendered)
    projects = parsed["projects"]
    assert list(projects.keys()) == [str(real_dir.resolve())]
    assert projects[str(real_dir.resolve())]["trust_level"] == "trusted"


def test_bridge_ssl_context_and_prepare_single_freeze(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Bridge SSL helper handles http/https cleanly; prepare --freeze avoids double freeze walk."""
    import ssl

    from agenv.bridges._common import _build_upstream_ssl_context
    from agenv.fidelity import build_freeze_manifest as real_build_freeze

    assert _build_upstream_ssl_context("http://127.0.0.1:8000/v1") is None
    assert isinstance(_build_upstream_ssl_context("https://api.deepseek.com/v1"), ssl.SSLContext)

    agenv_home = tmp_path / "agenv-home"
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))

    calls = 0

    def counting_freeze(*args, **kwargs):
        nonlocal calls
        calls += 1
        return real_build_freeze(*args, **kwargs)

    monkeypatch.setattr("agenv.runner.build_freeze_manifest", counting_freeze)
    res = runner.invoke(
        app,
        [
            "prepare",
            "build::local::debugger::main",
            "--target",
            str(repo),
            "--freeze",
            "--protect",
            "tests",
            "--json",
        ],
    )
    assert res.exit_code == 0, res.output
    assert calls == 1


def test_prepare_freeze_failure_rolls_back_new_run_cleanly(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CR P0 regression: failed one-shot freeze must not leave an unsealed run on disk."""
    agenv_home = tmp_path / "agenv-home"
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))

    res = runner.invoke(
        app,
        [
            "prepare",
            "build::local::debugger::main",
            "--target",
            str(repo),
            "--freeze",
            "--hide",
            "../escape",
            "--json",
        ],
    )
    assert res.exit_code != 0
    runs_dir = agenv_home / "runs"
    remaining = list(runs_dir.iterdir()) if runs_dir.exists() else []
    assert remaining == []


def test_unified_rba_layout_and_unfrozen_verify_state_persistence_parity(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unified freeze/verify routing fixes RBA layout drift & persists unfrozen failure state."""
    import json

    from agenv.errors import RunStateError
    from agenv.orchestrator import _run_verify_checkpoint
    from agenv.runner import dispatch_verify_run, finish_run, load_run_state
    from agenv.schema import RunStatus

    agenv_home = tmp_path / "agenv-home"
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))

    # 1. Generic repo with bench/bench.py ONLY (no numerics/ or task/):
    #    prepare --freeze must NOT misclassify it as upstream RBA layout.
    generic_repo = tmp_path / "generic-bench-repo"
    _init_git_repo(generic_repo)
    (generic_repo / "bench").mkdir()
    (generic_repo / "bench" / "bench.py").write_text("print('ok')\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=generic_repo, check=True)
    subprocess.run(
        ["git", "-c", "commit.gpgsign=false", "commit", "-q", "-m", "add bench"],
        cwd=generic_repo,
        check=True,
    )

    local_rba_dir = tmp_path / "local-rba-recipe"
    local_rba_dir.mkdir()
    local_rba_toml = local_rba_dir / "agenv.toml"
    local_rba_toml.write_text(
        """\
schema_version = "1.1"

[agent]
name = "researchboost"
description = "Local inline researchboost recipe for layout routing test"

[isolation]
workspace_mode = "git-worktree"
sandbox = "native"

[[roles]]
id = "optimizer"
phase = 2
prompt_source = "inline://Optimize target."
allowed_tools = ["file_read", "file_write", "shell_exec", "search"]
""",
        encoding="utf-8",
    )

    prep = runner.invoke(
        app,
        [
            "prepare",
            f"{local_rba_toml}::optimizer",
            "--target",
            str(generic_repo),
            "--freeze",
            "--protect",
            "bench",
            "--json",
        ],
    )
    assert prep.exit_code == 0, prep.output
    prep_doc = json.loads(prep.output)
    st_gen = load_run_state(prep_doc["run_id"], agenv_home=agenv_home)
    assert "rba_judge_manifest_path" not in st_gen.metadata
    ver_gen = _run_verify_checkpoint(st_gen, requested_sandbox="native", agenv_home=agenv_home)
    assert ver_gen["ok"] is True
    assert ver_gen["status"] == "PASS"

    # 2. True RBA repo (bench/ + numerics/ + task/) left unfrozen:
    #    orchestrator _run_verify_checkpoint MUST persist report.json, FAILED state, and audit log.
    rba_repo = tmp_path / "rba-layout-repo"
    _init_git_repo(rba_repo)
    for sub in ("bench", "numerics", "task"):
        (rba_repo / sub).mkdir()
        (rba_repo / sub / "stub.py").write_text("X = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=rba_repo, check=True)
    subprocess.run(
        ["git", "-c", "commit.gpgsign=false", "commit", "-q", "-m", "add rba layout"],
        cwd=rba_repo,
        check=True,
    )
    rba_recipe, rba_rpath = load_recipe("researchboost")
    rba_state = create_run(rba_recipe, rba_rpath, rba_repo, agenv_home=agenv_home, phase=2)
    ver_unfrozen = _run_verify_checkpoint(
        rba_state,
        requested_sandbox="native",
        agenv_home=agenv_home,
    )
    assert ver_unfrozen["ok"] is False
    assert ver_unfrozen["status"] == "FAIL_ERROR"
    reloaded = load_run_state(rba_state.run_id, agenv_home=agenv_home)
    assert reloaded.status == RunStatus.FAILED
    assert reloaded.report_path and Path(reloaded.report_path).is_file()
    audit_lines = Path(reloaded.audit_log_path).read_text(encoding="utf-8")
    assert "rba_verify_unfrozen" in audit_lines

    # 3. Cleaned run is rejected uniformly via dispatch_verify_run
    finish_run(rba_state.run_id, cleanup=True, agenv_home=agenv_home)
    with pytest.raises(RunStateError, match="Cannot verify cleaned run"):
        dispatch_verify_run(rba_state.run_id, agenv_home=agenv_home)

    # 4. RBA `agenv freeze --protect extra_dir` hashes once (no duplicate freeze_run call)
    from agenv.fidelity import build_freeze_manifest as real_build_freeze

    (rba_repo / "extra_dir").mkdir()
    (rba_repo / "extra_dir" / "gold.txt").write_text("GOLD\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=rba_repo, check=True)
    subprocess.run(
        ["git", "-c", "commit.gpgsign=false", "commit", "-q", "-m", "add extra_dir"],
        cwd=rba_repo,
        check=True,
    )
    rba_state2 = create_run(rba_recipe, rba_rpath, rba_repo, agenv_home=agenv_home, phase=1)
    rba_freeze_calls = 0

    def counting_rba_freeze(*args, **kwargs):
        nonlocal rba_freeze_calls
        rba_freeze_calls += 1
        return real_build_freeze(*args, **kwargs)

    monkeypatch.setattr("agenv.runner.build_freeze_manifest", counting_rba_freeze)
    frz = runner.invoke(
        app,
        ["freeze", rba_state2.run_id, "--protect", "extra_dir", "--json"],
    )
    assert frz.exit_code == 0, frz.output
    frz_doc = json.loads(frz.output)
    assert frz_doc["ok"] is True
    assert frz_doc["extra_protected"] == ["extra_dir"]
    assert rba_freeze_calls == 1
    finish_run(rba_state2.run_id, cleanup=True, agenv_home=agenv_home)

    # 5. Custom-named ResearchBoost derivative (`agent.name != "researchboost"` with
    #    `lineage.parent = "optimize::dagroup-pku::researchboost::main"`) must route
    #    symmetrically through both freeze_rba_phase1 AND verify_rba_accept_gate.
    monkeypatch.setattr("agenv.runner.build_freeze_manifest", real_build_freeze)
    deriv_dir = tmp_path / "custom-rba-deriv"
    deriv_dir.mkdir()
    deriv_toml = deriv_dir / "agenv.toml"
    deriv_toml.write_text(
        """\
schema_version = "1.1"

[agent]
name = "custom-rba-deriv"
description = "Custom-named ResearchBoost derivative"

[lineage]
kind = "optimize"
source = "local"
branch = "custom"
parent = "optimize::dagroup-pku::researchboost::main"

[isolation]
workspace_mode = "git-worktree"
sandbox = "native"

[[roles]]
id = "optimizer"
phase = 2
prompt_source = "inline://Optimize target."
allowed_tools = ["file_read", "file_write", "shell_exec", "search"]
""",
        encoding="utf-8",
    )

    prep_deriv = runner.invoke(
        app,
        [
            "prepare",
            f"{deriv_toml}::optimizer",
            "--target",
            str(rba_repo),
            "--freeze",
            "--json",
        ],
    )
    assert prep_deriv.exit_code == 0, prep_deriv.output
    deriv_doc = json.loads(prep_deriv.output)
    deriv_state = load_run_state(deriv_doc["run_id"], agenv_home=agenv_home)
    assert deriv_state.metadata.get("rba_judge_manifest_path")

    # Tamper a protected RBA judge file and confirm dispatch_verify_run routes to RBA gate.
    (Path(deriv_state.workspace_dir) / "bench" / "stub.py").write_text(
        "X = 999\n",
        encoding="utf-8",
    )
    ver_deriv = dispatch_verify_run(deriv_state.run_id, agenv_home=agenv_home)
    assert ver_deriv["ok"] is False
    assert ver_deriv["status"] == "FAIL_TAMPERED"
    assert ver_deriv.get("stage") == "pre_check"
    assert "bench/stub.py" in ver_deriv["tampered_files"]
    finish_run(deriv_state.run_id, cleanup=True, agenv_home=agenv_home)

    # Unfrozen custom-named RBA derivative must also fail closed (not fall back to generic pass).
    deriv_recipe, deriv_rpath = load_recipe(deriv_toml)
    unfrozen_deriv = create_run(deriv_recipe, deriv_rpath, rba_repo, agenv_home=agenv_home, phase=2)
    ver_unfrozen_deriv = dispatch_verify_run(unfrozen_deriv.run_id, agenv_home=agenv_home)
    assert ver_unfrozen_deriv["ok"] is False
    assert ver_unfrozen_deriv["status"] == "FAIL_ERROR"
    assert "rba_judge_manifest_path" in ver_unfrozen_deriv.get("detail", "")
    finish_run(unfrozen_deriv.run_id, cleanup=True, agenv_home=agenv_home)


def test_orchestrator_single_initial_freeze_and_unsealed_rollback_on_freeze_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """RBA perf win: stage-0 freeze skips duplicate create_run freeze & rolls back if it fails."""
    import stat

    from agenv.fidelity import build_freeze_manifest as real_build_freeze
    from agenv.orchestrator import execute_agent_run

    agenv_home = tmp_path / "agenv-home"
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    (repo / "tests").mkdir(exist_ok=True)
    (repo / "tests" / "test_ok.py").write_text(
        "def test_ok():\n    assert True\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(
        ["git", "-c", "commit.gpgsign=false", "commit", "-q", "-m", "add test"],
        cwd=repo,
        check=True,
    )

    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()
    fake_claude = fake_bin / "claude"
    fake_claude.write_text('#!/bin/sh\necho \'{"result": "done"}\'\n', encoding="utf-8")
    fake_claude.chmod(fake_claude.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{fake_bin}:{os.environ.get('PATH', '')}")

    calls = 0

    def counting_freeze(*args, **kwargs):
        nonlocal calls
        calls += 1
        return real_build_freeze(*args, **kwargs)

    monkeypatch.setattr("agenv.runner.build_freeze_manifest", counting_freeze)

    res = execute_agent_run(
        "build::local::debugger::main",
        target_root=repo,
        task="no-op",
        harness="claude",
        model_profile="default",
        sandbox="none",
        no_verify=True,
        agenv_home=agenv_home,
    )
    assert res["ok"] is True
    assert calls == 1

    # Rollback safety: if stage-0 freeze raises even with keep_workspace=True, workspace is cleaned.
    def failing_freeze(*args, **kwargs):
        raise RuntimeError("simulated freeze failure")

    monkeypatch.setattr("agenv.runner.build_freeze_manifest", failing_freeze)
    with pytest.raises(RuntimeError, match="simulated freeze failure"):
        execute_agent_run(
            "build::local::debugger::main",
            target_root=repo,
            task="no-op",
            harness="claude",
            model_profile="default",
            sandbox="none",
            no_verify=True,
            keep_workspace=True,
            run_id="run-freeze-fail-rollback",
            agenv_home=agenv_home,
        )
    assert not (agenv_home / "runs" / "run-freeze-fail-rollback" / "workspace").exists()


def test_deferred_imports_in_lineage_and_orchestrator(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Importing agenv.lineage or agenv.orchestrator must not eagerly load heavy subsystems."""
    import json

    probe = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import json, sys; "
                "import agenv.lineage; "
                "lineage_loaded = {m: (m in sys.modules) for m in ("
                "'agenv.adapters.base', 'agenv.adapters.codex', 'agenv.adapters.dsh'"
                ")}; "
                "import agenv.orchestrator; "
                "orch_loaded = {m: (m in sys.modules) for m in ("
                "'agenv.bridges', 'agenv.bridges.responses_proxy', 'agenv.bridges.gemini_proxy', "
                "'agenv.integrations.nanolize', 'agenv.integrations.openevolve', "
                "'agenv.integrations.researchboost'"
                ")}; "
                "print(json.dumps({'lineage': lineage_loaded, 'orch': orch_loaded}))"
            ),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    report = json.loads(probe.stdout)
    assert all(loaded is False for loaded in report["lineage"].values()), report["lineage"]
    assert all(loaded is False for loaded in report["orch"].values()), report["orch"]

    # Lazy proxies in agenv.orchestrator remain directly monkeypatchable.
    sentinel = object()
    monkeypatch.setattr("agenv.orchestrator.run_openevolve_engine", lambda *a, **kw: sentinel)
    monkeypatch.setattr("agenv.orchestrator.ResponsesToChatBridge", lambda *a, **kw: sentinel)
    import agenv.orchestrator as orch_mod

    assert orch_mod.run_openevolve_engine() is sentinel
    assert orch_mod.ResponsesToChatBridge() is sentinel




