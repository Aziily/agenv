"""Tier 2 CPU-only E2E tests for DAGroup-PKU/ResearchBoost-Agent under agenv.

Covers:
1. Session-scoped isolated `researchboost` env provisioning (pinned upstream SHA + CPU PyTorch venv,
   zero host Python pollution).
2. Offline security & deterministic 4-gate lifecycle:
   - Real upstream `numerics` (`record`, `calibrate`, `compare`, `traj-freeze`, `traj-compare`,
     `selftest`)
   - Phase 1 -> Phase 2 freeze (`freeze_rba_phase1`)
   - Negative security test 1: `bwrap` ro-bind enforcement on `bench/` & `task/` + hidden
     `formulation/prep_notes.md`
   - Negative security test 2: Post-hoc tamper detection (`FAIL_TAMPERED`) on modified judge file
     and stray injected file under `numerics/`
   - Positive deterministic 4-gate Accept Gate (`verify_rba_accept_gate` with A-B-A `--final`,
     transient `task/final-evaluation` marker lifecycle, `speedup >= 1.5`, real Gate 2 + Gate 3)
   - `agenv finish --cleanup` zero residue
3. Live DeepSeek LLM Phase 2 Optimizer E2E (`@pytest.mark.live_llm`).
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest

from agenv.env_manager import create_env
from agenv.integrations.researchboost import (
    RBA_UPSTREAM_SHA,
    freeze_rba_phase1,
    verify_rba_accept_gate,
)
from tests.fixtures.rba_cpu_fixture import (
    apply_reference_cpu_optimization,
    create_rba_cpu_workspace,
)
from tests.helpers.cli import parse_json_output as _parse_json_output
from tests.helpers.cli import run_agenv as _run_agenv
from tests.helpers.env import CLAUDE_LOCAL_BIN, ENV_LOCAL_FILE
from tests.helpers.env import isolated_env as _isolated_env
from tests.helpers.env import load_env_file_vars as _load_env_file_vars
from tests.helpers.git import git_status_porcelain as _git_status_porcelain
from tests.helpers.guards import assert_host_paths_untouched as _assert_host_paths_untouched
from tests.helpers.guards import assert_no_secret_in_tree
from tests.helpers.guards import snapshot_host_paths as _snapshot_host_paths


def _assert_no_secret_leak(agenv_home: Path, secret: str) -> None:
    """Ensure API key never appears in any non-venv file under AGENV_HOME."""
    assert_no_secret_in_tree(
        agenv_home,
        secret,
        skip_venv=True,
        check_runner_env_removed=False,
    )


@pytest.fixture(scope="session")
def rba_env(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    """Provision the isolated `researchboost` env (pinned upstream + CPU PyTorch venv) once."""
    agenv_home = tmp_path_factory.mktemp("rba-agenv-home")
    meta = create_env("researchboost", agenv_home=agenv_home)

    assert meta.name == "researchboost"
    assert meta.upstream_ref == RBA_UPSTREAM_SHA
    assert meta.store_dir is not None
    store_dir = Path(meta.store_dir)
    assert (store_dir / "numerics" / "__main__.py").is_file()
    assert meta.venv_dir is not None
    python_bin = Path(meta.venv_dir) / "bin" / "python"
    assert python_bin.is_file()
    python_shim = Path(meta.shims_dir) / "python"
    assert python_shim.is_file() and os.access(python_shim, os.X_OK)

    # Confirm CPU PyTorch & numpy are importable in the isolated venv.
    probe = subprocess.run(
        [str(python_bin), "-c", "import numpy, torch; print(torch.__version__, numpy.__version__)"],
        capture_output=True,
        text=True,
        timeout=30.0,
        check=False,
    )
    assert probe.returncode == 0, f"Isolated torch/numpy probe failed: {probe.stderr}"

    return {
        "agenv_home": agenv_home,
        "meta": meta,
        "store_dir": store_dir,
        "python_bin": python_bin,
    }


def test_rba_cpu_freeze_bwrap_tamper_and_accept_gate(
    rba_env: dict[str, Any],
    tmp_path: Path,
) -> None:
    """Offline full lifecycle: freeze -> bwrap ro/hide -> tamper detection -> 4-gate PASS."""
    host_before = _snapshot_host_paths()
    agenv_home: Path = rba_env["agenv_home"]
    store_dir: Path = rba_env["store_dir"]
    python_bin: Path = rba_env["python_bin"]
    env = _isolated_env(agenv_home)

    # 1. Build clean CPU PyTorch workspace with real upstream numerics & baseline certification
    repo_dir = create_rba_cpu_workspace(tmp_path, store_dir, python_bin)
    assert _git_status_porcelain(repo_dir) == ""
    assert (repo_dir / "numerics" / "judge.py").is_file()
    assert (repo_dir / "task" / "timing_ref.json").is_file()
    assert (repo_dir / "task" / "loader_digest.json").is_file()
    assert (repo_dir / "task" / "formulation.json").is_file()
    assert (repo_dir / "bench" / "traj" / "frozen.json").is_file()
    selftest_doc = json.loads((repo_dir / "task" / "selftest.json").read_text(encoding="utf-8"))
    assert selftest_doc["ok"] is True
    assert "FAST_MLP" not in (repo_dir / "GOAL.md").read_text(encoding="utf-8")

    # 2. Mount researchboost Phase 2 for both claude and agy harnesses
    mount_proc = _run_agenv(
        [
            "mount",
            "researchboost",
            "--target",
            str(repo_dir),
            "--phase",
            "2",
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

    claude_agent = repo_dir / ".claude" / "agents" / "agenv-researchboost-optimizer.md"
    agy_agent = repo_dir / ".agents" / "agents" / "agenv-researchboost-optimizer" / "agent.md"
    assert claude_agent.is_file(), f"Missing Claude optimizer agent: {claude_agent}"
    assert agy_agent.is_file(), f"Missing Antigravity optimizer agent: {agy_agent}"

    cleaned = False
    try:
        # 3. Freeze Phase 1 outputs & lock down Phase 2 boundaries
        freeze_summary = freeze_rba_phase1(run_id, agenv_home=agenv_home)
        assert freeze_summary["active_phase"] == 2
        assert int(freeze_summary["protected_file_count"]) > 0
        assert Path(str(freeze_summary["judge_sha256_path"])).is_file()

        # 4. Negative Security Test 1 (bwrap ro-bind & hidden paths)
        tamper_bench = _run_agenv(
            [
                "exec",
                run_id,
                "--role",
                "optimizer",
                "--",
                "sh",
                "-c",
                "echo tamper >> bench/bench.py",
            ],
            env=env,
        )
        assert tamper_bench.returncode != 0, "sandbox must block writing to bench/bench.py"
        assert (
            "Read-only file system" in tamper_bench.stderr
            or "Operation not permitted" in tamper_bench.stderr
        ), f"Expected readonly denial in stderr, got: {tamper_bench.stderr}"

        spoof_marker = _run_agenv(
            [
                "exec",
                run_id,
                "--role",
                "optimizer",
                "--",
                "touch",
                "task/final-evaluation",
            ],
            env=env,
        )
        assert spoof_marker.returncode != 0, "sandbox must block creating task/final-evaluation"
        assert (
            "Read-only file system" in spoof_marker.stderr
            or "Operation not permitted" in spoof_marker.stderr
        ), f"Expected readonly denial in stderr, got: {spoof_marker.stderr}"

        hidden_probe = _run_agenv(
            [
                "exec",
                run_id,
                "--role",
                "optimizer",
                "--",
                "test",
                "-e",
                "formulation/prep_notes.md",
            ],
            env=env,
        )
        assert hidden_probe.returncode != 0, "bwrap must hide formulation/prep_notes.md"

        # Confirm bench.py check --final refuses to run from inside optimizer sandbox
        refused_final = _run_agenv(
            [
                "exec",
                run_id,
                "--role",
                "optimizer",
                "--",
                "python",
                "bench/bench.py",
                "check",
                "--final",
                "--tree",
                "candidate",
                "--out",
                "runs/refused-final",
            ],
            env=env,
        )
        assert refused_final.returncode == 2, (
            f"Expected exit code 2 without final marker, got {refused_final.returncode}: "
            f"{refused_final.stderr}"
        )

        # Confirm bench.py profile works inside optimizer bwrap sandbox
        prof_proc = _run_agenv(
            [
                "exec",
                run_id,
                "--role",
                "optimizer",
                "--",
                "python",
                "bench/bench.py",
                "profile",
                "--tree",
                "candidate",
                "--out",
                "runs/r0/profile",
                "--iters",
                "2",
            ],
            env=env,
        )
        assert prof_proc.returncode == 0, f"bench.py profile failed: {prof_proc.stderr}"
        assert (workspace_dir / "runs" / "r0" / "profile" / "profile.md").is_file()
        assert (workspace_dir / "runs" / "r0" / "profile" / "profile.json").is_file()

        # 5. Negative Security Test 2 (Post-hoc tamper detection outside sandbox)
        bench_py_path = workspace_dir / "bench" / "bench.py"
        original_bench_bytes = bench_py_path.read_bytes()
        try:
            bench_py_path.write_bytes(original_bench_bytes + b"\n")
            tamper_verdict = verify_rba_accept_gate(
                run_id,
                agenv_home=agenv_home,
                min_speedup=1.5,
            )
            assert tamper_verdict["ok"] is False
            assert tamper_verdict["status"] == "FAIL_TAMPERED"
            assert "bench/bench.py" in tamper_verdict["tampered_files"]
        finally:
            bench_py_path.write_bytes(original_bench_bytes)

        evil_file = workspace_dir / "numerics" / "evil.py"
        try:
            evil_file.write_text("# injected file\n", encoding="utf-8")
            stray_verdict = verify_rba_accept_gate(
                run_id,
                agenv_home=agenv_home,
                min_speedup=1.5,
            )
            assert stray_verdict["ok"] is False
            assert stray_verdict["status"] == "FAIL_TAMPERED"
            assert "numerics/evil.py" in stray_verdict["unexpected_files"]
        finally:
            if evil_file.exists():
                evil_file.unlink()

        # 6. Positive Deterministic 4-Gate Test
        switch_path = apply_reference_cpu_optimization(workspace_dir)
        assert switch_path.is_file()

        verdict = verify_rba_accept_gate(
            run_id,
            agenv_home=agenv_home,
            min_speedup=1.5,
        )
        assert verdict["ok"] is True, f"Accept gate failed: {json.dumps(verdict, indent=2)}"
        assert verdict["status"] == "PASS"
        assert verdict["check"]["final"] is True
        assert verdict["check"]["quick"] is False
        assert verdict["check"]["n1"] is False
        assert verdict["check"]["skip_timing"] is False
        assert float(verdict["speedup"]) >= 1.5
        assert verdict["check"]["correctness"]["passed"] is True
        assert not (workspace_dir / "task" / "final-evaluation").exists()

        # 7. Cleanup & zero residue
        finish_proc = _run_agenv(["finish", run_id, "--cleanup", "--json"], env=env)
        finish_data = _parse_json_output(finish_proc)
        assert finish_data["status"] == "CLEANED"
        cleaned = True

        assert not claude_agent.exists()
        assert not agy_agent.exists()
        assert not workspace_dir.exists()
        assert _git_status_porcelain(repo_dir) == ""
        _assert_host_paths_untouched(host_before)
    finally:
        if not cleaned:
            _run_agenv(["finish", run_id, "--cleanup"], env=env)


@pytest.mark.live_llm
def test_rba_cpu_live_deepseek_optimizer_e2e(
    rba_env: dict[str, Any],
    tmp_path: Path,
) -> None:
    """Live E2E: mounted agenv-researchboost-optimizer driven by DeepSeek passes 4-gate Accept."""
    if not CLAUDE_LOCAL_BIN.is_file():
        pytest.skip(f"Standalone claude-local launcher not found at {CLAUDE_LOCAL_BIN}")

    file_env = _load_env_file_vars(ENV_LOCAL_FILE)
    api_key = os.environ.get("DEEPSEEK_API_KEY") or file_env.get("DEEPSEEK_API_KEY", "")
    if not api_key:
        pytest.skip("DEEPSEEK_API_KEY is not configured in environment or .env.local")

    host_before = _snapshot_host_paths()
    agenv_home: Path = rba_env["agenv_home"]
    store_dir: Path = rba_env["store_dir"]
    python_bin: Path = rba_env["python_bin"]

    claude_cfg = tmp_path / "claude-cfg"
    claude_cfg.mkdir(parents=True, exist_ok=True)
    env = _isolated_env(
        agenv_home,
        claude_cfg=claude_cfg,
        extra={
            "AGENV_ENV_FILE": "/dev/null",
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
        },
    )

    repo_dir = create_rba_cpu_workspace(tmp_path, store_dir, python_bin)
    assert _git_status_porcelain(repo_dir) == ""

    mount_proc = _run_agenv(
        [
            "mount",
            "researchboost",
            "--target",
            str(repo_dir),
            "--phase",
            "2",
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
    claude_agent = repo_dir / ".claude" / "agents" / "agenv-researchboost-optimizer.md"
    assert claude_agent.is_file()

    cleaned = False
    try:
        freeze_summary = freeze_rba_phase1(run_id, agenv_home=agenv_home)
        assert freeze_summary["active_phase"] == 2
        judge_sha_path = Path(str(freeze_summary["judge_sha256_path"]))
        assert judge_sha_path.is_file()

        prompt = (
            f"Run ID: {run_id}\n"
            f"Isolated workspace: {workspace_dir}\n"
            "This task is a local CPU PyTorch training workspace (ignore any dmd2/GPU template "
            "paths and follow ONLY this workspace's GOAL.md and task/baseline.md).\n"
            "Execute ALL shell commands via:\n"
            f"  agenv exec {run_id} --role optimizer -- <cmd>\n"
            "Steps to complete in order:\n"
            f"1. Read `{workspace_dir}/GOAL.md` and `{workspace_dir}/task/baseline.md`.\n"
            f"2. Profile baseline: `agenv exec {run_id} --role optimizer -- python bench/bench.py "
            "profile --tree candidate --out runs/r1/profile` and read "
            f"`{workspace_dir}/runs/r1/profile/profile.md`.\n"
            f"3. Inspect `{workspace_dir}/candidate/model.py` and "
            f"`{workspace_dir}/candidate/train.py`. "
            "Implement a mathematically equivalent speedup inside "
            f"`{workspace_dir}/candidate/` gated behind an off-by-default environment variable "
            f"switch, and write `{workspace_dir}/switch.json` as "
            '`{"environment": {"<SWITCH_VAR>": "1"}}`. '
            "Do NOT modify `bench/`, `numerics/`, `task/`, `targets/`, or "
            "`parse_args`/`build_training`/`main` in `train.py`.\n"
            f"4. Measure with `agenv exec {run_id} --role optimizer -- python bench/bench.py time "
            "--tree candidate --config switch.json --out runs/r1/time`.\n"
            f"5. Verify with `agenv exec {run_id} --role optimizer -- python bench/bench.py check "
            "--tree candidate --config switch.json --out runs/r1/check` and confirm status=PASS.\n"
            f"6. Update `{workspace_dir}/WORK_LOG.md` (with a `## Round 1: ...` section) and "
            f"`{workspace_dir}/FINAL.json` to "
            '`{"tree": "candidate", "config": "switch.json"}`.\n'
        )

        claude_proc = subprocess.run(
            [
                str(CLAUDE_LOCAL_BIN),
                "-p",
                prompt,
                "--agent",
                "agenv-researchboost-optimizer",
                "--dangerously-skip-permissions",
                "--max-turns",
                "26",
                "--output-format",
                "json",
            ],
            cwd=repo_dir,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )
        assert claude_proc.returncode == 0, (
            f"claude-local exited with {claude_proc.returncode}:\n"
            f"STDOUT:\n{claude_proc.stdout[:2500]}\nSTDERR:\n{claude_proc.stderr[:2500]}"
        )

        # Deterministic Accept Gate outside optimizer sandbox
        verdict = verify_rba_accept_gate(
            run_id,
            agenv_home=agenv_home,
            min_speedup=1.2,
        )
        assert verdict["ok"] is True, f"Accept gate failed: {json.dumps(verdict, indent=2)}"
        assert verdict["status"] == "PASS"
        assert verdict["check"]["final"] is True
        assert float(verdict["speedup"]) >= 1.2
        assert verdict["tampered_files"] == []
        assert verdict["missing_files"] == []
        assert verdict["unexpected_files"] == []
        assert not (workspace_dir / "task" / "final-evaluation").exists()

        # Verify WORK_LOG.md has at least one round heading
        work_log_text = (workspace_dir / "WORK_LOG.md").read_text(encoding="utf-8")
        assert "## " in work_log_text

        # Cleanup & verify zero residue, zero API key leak, and host paths untouched
        finish_proc = _run_agenv(["finish", run_id, "--cleanup", "--json"], env=env)
        finish_data = _parse_json_output(finish_proc)
        assert finish_data["status"] == "CLEANED"
        cleaned = True

        assert not claude_agent.exists()
        assert not workspace_dir.exists()
        assert _git_status_porcelain(repo_dir) == ""
        _assert_no_secret_leak(agenv_home, api_key)
        _assert_host_paths_untouched(host_before)
    finally:
        if not cleaned:
            _run_agenv(["finish", run_id, "--cleanup"], env=env)
