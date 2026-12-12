"""TRUE Main-Conversation Native Subagent Dispatch Loop & Real Upstream A/B Benchmarks.

Unlike unit tests or direct `--agent` single-role tests, these live E2E suites start a
NORMAL Claude Code main conversation (NO `--agent` flag!) initialized ONLY via
`agenv init --bootloader`, and assert host-reported `subagent_stats` proving that the
main conversation genuinely dispatched multiple isolated `agenv-runner` subagents across
hierarchical `<pkg>::<role>` stages, plus compares Arm A (raw/direct baseline) vs
Arm B (`agenv` main-conversation multi-subagent dispatch) side by side.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest

from agenv.env_manager import create_env
from agenv.integrations.nanolize import (
    cleanup_nanolize_run,
    provision_nanolize_cli_run,
    verify_nanolize_job,
)
from agenv.integrations.researchboost import (
    freeze_rba_phase1,
    verify_rba_accept_gate,
)
from agenv.runner import load_run_state
from tests.fixtures.rba_cpu_fixture import create_rba_cpu_workspace
from tests.helpers.cli import parse_claude_json as _parse_claude_json
from tests.helpers.cli import parse_claude_stream_json as _parse_claude_stream_json
from tests.helpers.cli import run_agenv as _run_agenv
from tests.helpers.env import CLAUDE_LOCAL_BIN
from tests.helpers.env import deepseek_isolated_env as _deepseek_isolated_env
from tests.helpers.env import require_live_prereqs as _require_live_prereqs
from tests.helpers.git import git as _git
from tests.helpers.guards import assert_host_paths_untouched, snapshot_host_paths

AB_RESULTS_DIR = Path("/tmp/agenv-ab")
TERMINAL_JOB_STATUSES = {
    "succeeded",
    "completed_with_gaps",
    "delivered_with_failures",
    "failed",
    "cancelled",
    "paused",
}


def _snapshot_ab_host_paths() -> dict[Path, Any]:
    return snapshot_host_paths(
        extra=[
            Path.home() / ".cache" / "nanolize",
            Path.home() / ".agenv",
        ]
    )


def _assert_zero_host_pollution(before: dict[Path, Any]) -> None:
    assert_host_paths_untouched(before)


def _copy_upstream_capability_project(store_dir: Path, dest_dir: Path) -> Path:
    """Copy NVlabs/nanolize's OWN official examples/capability_project into a clean git repo."""
    src_example = store_dir / "examples" / "capability_project"
    assert src_example.is_dir(), f"Upstream example missing at {src_example}"
    repo_dir = dest_dir / "capability_project"
    shutil.copytree(src_example, repo_dir)
    _git(repo_dir, "init", "-b", "main")
    _git(repo_dir, "config", "user.name", "agenv-ab")
    _git(repo_dir, "config", "user.email", "agenv-ab@example.invalid")
    _git(repo_dir, "add", "-A")
    _git(repo_dir, "commit", "-m", "Initial upstream capability_project")
    assert _git(repo_dir, "status", "--porcelain").stdout.strip() == ""
    return repo_dir


def _assert_zero_secret_leaks(root: Path, api_key: str) -> None:
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        if ".venv" in path.parts or "test-env" in path.parts:
            continue
        if path.name == "runner-env.json":
            raise AssertionError(f"runner-env.json was not cleaned up: {path}")
        text = path.read_text(encoding="utf-8", errors="ignore")
        assert api_key not in text, f"API key leaked into {path}"


# ---------------------------------------------------------------------------
# Experiment 1: ResearchBoost-Agent Main-Conversation 2-Subagent Loop + A/B
# ---------------------------------------------------------------------------


def _update_rba_ab_report(key: str, payload: dict[str, Any]) -> dict[str, Any]:
    AB_RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    report_file = AB_RESULTS_DIR / "rba_ab.json"
    doc: dict[str, Any] = {
        "benchmark": "ResearchBoost-Agent CPU 3-Layer MLP (real upstream numerics/ + 4-Gate)",
    }
    if report_file.is_file():
        try:
            loaded = json.loads(report_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                doc.update(loaded)
        except json.JSONDecodeError:
            pass
    doc[key] = payload
    report_file.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    return doc


@pytest.fixture(scope="module")
def rba_ab_shared(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    """Provision isolated researchboost env + certified CPU baseline repo ONCE for Arm A & B."""
    _require_live_prereqs()
    root = tmp_path_factory.mktemp("rba-ab-shared")
    agenv_home = root / "agenv-home"
    env_meta = create_env("researchboost", agenv_home=agenv_home)
    assert env_meta.store_dir is not None and env_meta.venv_dir is not None
    base_repo = create_rba_cpu_workspace(
        root / "base",
        Path(env_meta.store_dir),
        Path(env_meta.venv_dir) / "bin" / "python",
    )
    return agenv_home, base_repo


@pytest.mark.live_llm
def test_rba_ab_arm_a_direct(
    tmp_path: Path, rba_ab_shared: tuple[Path, Path]
) -> None:
    """RBA A/B Arm A: Direct static optimizer subagent (no main-conversation loop)."""
    api_key = _require_live_prereqs()
    host_before = _snapshot_ab_host_paths()
    agenv_home, base_repo = rba_ab_shared
    repo_a = tmp_path / "rba_cpu_task"
    shutil.copytree(base_repo, repo_a)

    claude_cfg_a = tmp_path / "claude-cfg-a"
    claude_cfg_a.mkdir()
    env_a = _deepseek_isolated_env(agenv_home, claude_cfg_a, api_key)

    t0_a = time.monotonic()
    m_a = _run_agenv(
        [
            "mount",
            "researchboost::optimizer",
            "--target",
            str(repo_a),
            "--harness",
            "claude",
            "--model-profile",
            "deepseek-test",
            "--json",
        ],
        env=env_a,
    )
    assert m_a.returncode == 0, m_a.stdout + m_a.stderr
    run_id_a = json.loads(m_a.stdout)["run_id"]
    ws_a = Path(json.loads(m_a.stdout)["workspace_dir"])

    try:
        freeze_rba_phase1(run_id_a, agenv_home=agenv_home)

        prompt_a = (
            f"Run ID: {run_id_a}\nIsolated workspace: {ws_a}\n"
            "Local CPU PyTorch workspace (follow ONLY workspace GOAL.md and task/baseline.md; "
            "do NOT write scratch scripts or run redundant checks).\n"
            f"Run all commands via `agenv exec {run_id_a} --role optimizer -- <cmd>`.\n"
            "Complete ONE optimization round and stop immediately once Round 1 passes:\n"
            "1. Profile `python bench/bench.py profile --tree candidate --out runs/r1/profile` "
            "and inspect `candidate/model.py`.\n"
            "2. Vectorize the slow Python loops in `candidate/model.py` behind an off-by-default "
            'env switch and write `switch.json` as `{"environment": {"<VAR>": "1"}}`.\n'
            "3. Verify with `python bench/bench.py time --tree candidate --config switch.json "
            "--out runs/r1/time` and `python bench/bench.py check --tree candidate --config "
            "switch.json --out runs/r1/check`.\n"
            "4. Update `WORK_LOG.md` (`## Round 1: ...`) and `FINAL.json`, then stop immediately.\n"
        )
        proc_a = subprocess.run(
            [
                str(CLAUDE_LOCAL_BIN),
                "-p",
                prompt_a,
                "--agent",
                "agenv-researchboost-optimizer",
                "--dangerously-skip-permissions",
                "--max-turns",
                "22",
                "--output-format",
                "json",
            ],
            cwd=repo_a,
            env=env_a,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=450,
            check=False,
        )
        assert proc_a.returncode == 0, proc_a.stdout[:1500] + proc_a.stderr[:1000]
        doc_a = _parse_claude_json(proc_a.stdout)
        verdict_a = verify_rba_accept_gate(run_id_a, agenv_home=agenv_home, min_speedup=1.2)
        wall_a_s = round(time.monotonic() - t0_a, 2)
    finally:
        with contextlib.suppress(Exception):
            _run_agenv(["finish", run_id_a, "--cleanup", "--json"], env=env_a)

    assert verdict_a["ok"] is True, f"Arm A verify failed: {verdict_a}"
    _assert_zero_host_pollution(host_before)

    arm_a_data = {
        "run_id": run_id_a,
        "ok": verdict_a["ok"],
        "status": verdict_a["status"],
        "speedup": float(verdict_a["check"]["performance"]["speedup"]),
        "tier": verdict_a["check"]["correctness"].get("measured_tier"),
        "tampered_files": verdict_a.get("tampered_files", []),
        "wall_s": wall_a_s,
        "cost_usd_est": doc_a.get("total_cost_usd"),
        "subagents_spawned": (doc_a.get("subagent_stats") or {}).get("spawned", 0),
    }
    _update_rba_ab_report("arm_a_direct_optimizer", arm_a_data)
    print("\n=== RBA ARM A ===\n" + json.dumps(arm_a_data, indent=2))


@pytest.mark.live_llm
def test_rba_ab_arm_b_main_conversation_2subagent_loop(
    tmp_path: Path, rba_ab_shared: tuple[Path, Path]
) -> None:
    """RBA A/B Arm B: NORMAL main conversation (NO `--agent` flag!) dispatching 2 subagents.

    Main conversation reads `agenv playbook optimize::dagroup-pku::researchboost::main`,
    prepares & dispatches `agenv-runner-ro` #1 (`formulator` certification), runs
    `agenv freeze`, prepares & dispatches `agenv-runner` #2 (`optimizer` with 6 materialized
    upstream SKILL.md cards + bwrap Frozen Judge), runs `agenv verify`, and runs
    `agenv finish --cleanup`.
    """
    api_key = _require_live_prereqs()
    host_before = _snapshot_ab_host_paths()
    agenv_home, base_repo = rba_ab_shared
    repo_b = tmp_path / "rba_cpu_task"
    shutil.copytree(base_repo, repo_b)

    claude_cfg_b = tmp_path / "claude-cfg-b"
    claude_cfg_b.mkdir()
    env_b = _deepseek_isolated_env(agenv_home, claude_cfg_b, api_key)

    existing_runs = (
        {d.name for d in (agenv_home / "runs").iterdir() if d.is_dir()}
        if (agenv_home / "runs").is_dir()
        else set()
    )

    # Initialize repo_b ONLY with thin bootloader SKILL.md + agenv-runner / agenv-runner-ro
    init_b = _run_agenv(
        [
            "init",
            "--target",
            str(repo_b),
            "--harness",
            "claude",
            "--bootloader",
            "--model-profile",
            "deepseek-test",
            "--json",
        ],
        env=env_b,
    )
    assert init_b.returncode == 0, init_b.stdout + init_b.stderr
    assert (repo_b / ".claude" / "agents" / "agenv-runner.md").is_file()
    assert (repo_b / ".claude" / "agents" / "agenv-runner-ro.md").is_file()
    assert not (repo_b / ".claude" / "agents" / "agenv-researchboost-optimizer.md").exists()

    main_prompt_b = (
        "Optimize the CPU PyTorch training code in this repository using `agenv`'s "
        "playbook-driven multi-subagent workflow "
        "(`optimize::dagroup-pku::researchboost::main`).\n\n"
        "You MUST act strictly as the main coordinator and MUST NOT edit `candidate/` code "
        "yourself. Execute these exact steps in order (ONE optimization round only):\n"
        "1. Read the playbook: `agenv playbook optimize::dagroup-pku::researchboost::main`.\n"
        "2. Run `agenv prepare optimize::dagroup-pku::researchboost::main@formulator --target . "
        "--model-profile deepseek-test --json` and note `run_id` and `boot_doc_path` "
        "(`BOOT-formulator.md`).\n"
        "3. Dispatch subagent #1 via native `Agent` tool (`subagent_type=\"agenv-runner-ro\"`) "
        "passing `BOOT-formulator.md`. Tell subagent #1 the workspace is ALREADY formulated — "
        "ONLY read `BOOT-formulator.md` and run this 1 fast baseline certification command, then "
        "stop immediately: `agenv exec <run_id> --role formulator -- python bench/bench.py check "
        "--quick --tree candidate --out runs/formulator-check`.\n"
        "4. After subagent #1 completes, lock the Frozen Judge: `agenv freeze <run_id> --json`.\n"
        "5. Prepare Phase 2 on the SAME run: "
        "`agenv prepare optimize::dagroup-pku::researchboost::main@optimizer --target . "
        "--run-id <run_id> --model-profile deepseek-test --json` and note `BOOT-optimizer.md`.\n"
        "6. Dispatch subagent #2 via native `Agent` tool (`subagent_type=\"agenv-runner\"`) "
        "passing `BOOT-optimizer.md`. Tell subagent #2 (local CPU PyTorch workspace, ONE round "
        "only — do NOT run ad-hoc Python one-liners, do NOT inspect `bench/`/`numerics/`/"
        "`targets/`/`task/` internals or read all 6 skill files verbatim, and do NOT run "
        "`bench.py time` or `check --quick`): "
        "(a) run `agenv exec <run_id> --role optimizer -- python bench/bench.py profile "
        "--tree candidate --out runs/r1/profile` and read ONLY `candidate/model.py`, "
        "`WORK_LOG.md`, and `FINAL.json`, "
        "(b) vectorize the slow Python loops in `candidate/model.py` behind an off-by-default "
        'env switch and write `switch.json` (`{"environment": {"<VAR>": "1"}}`), '
        "(c) run `agenv exec <run_id> --role optimizer -- python bench/bench.py check "
        "--tree candidate --config switch.json --out runs/r1/check`, and "
        "(d) immediately update `WORK_LOG.md` (`## Round 1: ...`) and `FINAL.json` and stop.\n"
        "7. After subagent #2 completes, run: `agenv verify <run_id> --min-speedup 1.2 --json`.\n"
        "8. Run `agenv finish <run_id> --cleanup --json`.\n"
        "9. Reply with a compact JSON summary containing `run_id`, `verify_status`, and `speedup`."
    )

    try:
        t0_b = time.monotonic()
        proc_b = subprocess.run(
            [
                str(CLAUDE_LOCAL_BIN),
                "-p",
                main_prompt_b,
                "--dangerously-skip-permissions",
                "--max-turns",
                "24",
                "--output-format",
                "json",
            ],
            cwd=repo_b,
            env=env_b,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=600,
            check=False,
        )
        wall_b_s = round(time.monotonic() - t0_b, 2)
        assert proc_b.returncode == 0, proc_b.stdout[:2000] + proc_b.stderr[:1500]
        doc_b = _parse_claude_json(proc_b.stdout)
        assert doc_b.get("is_error") is False, f"Arm B main conversation errored: {doc_b}"

        # Host-reported proof main conversation spawned agenv-runner-ro + agenv-runner!
        stats_b = doc_b.get("subagent_stats") or {}
        assert stats_b.get("spawned", 0) >= 2, f"Expected >=2 spawned subagents: {stats_b}"
        assert stats_b.get("completed", 0) >= 2, f"Expected >=2 completed subagents: {stats_b}"
        by_type_b = stats_b.get("by_type") or {}
        assert by_type_b.get("agenv-runner-ro", 0) >= 1, (
            f"Expected >=1 agenv-runner-ro subagent: {stats_b}"
        )
        assert by_type_b.get("agenv-runner", 0) >= 1, (
            f"Expected >=1 agenv-runner subagent: {stats_b}"
        )

        new_run_dirs = [
            d
            for d in (agenv_home / "runs").iterdir()
            if d.is_dir() and d.name not in existing_runs and d.name.startswith("researchboost-")
        ]
        assert len(new_run_dirs) == 1, f"Expected 1 new Arm B run dir, found: {new_run_dirs}"
        run_dir_b = new_run_dirs[0]
        run_id_b = run_dir_b.name

        assert (run_dir_b / "BOOT-formulator.md").is_file()
        assert (run_dir_b / "BOOT-optimizer.md").is_file()
        assert (run_dir_b / "judge.sha256").is_file()
        mat_skills = list((run_dir_b / "skills" / "optimizer").glob("*/SKILL.md"))
        assert len(mat_skills) == 6, f"Expected 6 materialized skill cards, got {len(mat_skills)}"

        report_b = json.loads((run_dir_b / "report.json").read_text(encoding="utf-8"))
        assert report_b["ok"] is True, f"Arm B verify report failed: {report_b}"
        assert report_b["status"] == "PASS"
        assert report_b["check"]["final"] is True
        assert report_b["tampered_files"] == []
        speedup_b = float(report_b["check"]["performance"]["speedup"])
        assert speedup_b >= 1.5

        audit_events = [
            json.loads(line)
            for line in (run_dir_b / "audit.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        roles_executed = {ev.get("role_id") for ev in audit_events if ev.get("event") == "exec"}
        assert "formulator" in roles_executed
        assert "optimizer" in roles_executed
        assert all(
            ev.get("sandbox") in {"bwrap", "seatbelt"}
            for ev in audit_events
            if ev.get("event") == "exec"
        )
        state_b = load_run_state(run_id_b, agenv_home=agenv_home)
        assert state_b.status.value == "CLEANED"

        _assert_zero_secret_leaks(agenv_home, api_key)
        _assert_zero_host_pollution(host_before)
    finally:
        runs_root = agenv_home / "runs"
        if runs_root.is_dir():
            for run_dir in runs_root.iterdir():
                if run_dir.is_dir() and run_dir.name not in existing_runs:
                    with contextlib.suppress(Exception):
                        st = load_run_state(run_dir.name, agenv_home=agenv_home)
                        if st.status.value != "CLEANED":
                            _run_agenv(["finish", run_dir.name, "--cleanup", "--json"], env=env_b)

    arm_b_data = {
        "run_id": run_id_b,
        "ok": report_b["ok"],
        "status": report_b["status"],
        "speedup": speedup_b,
        "tier": report_b["check"]["correctness"].get("measured_tier"),
        "tampered_files": report_b["tampered_files"],
        "wall_s": wall_b_s,
        "cost_usd_est": doc_b.get("total_cost_usd"),
        "subagent_stats": stats_b,
        "materialized_skills": len(mat_skills),
    }
    ab_doc = _update_rba_ab_report("arm_b_main_conversation_2subagent_loop", arm_b_data)
    print("\n=== RBA A/B SUMMARY ===\n" + json.dumps(ab_doc, indent=2))


# ---------------------------------------------------------------------------
# Experiment 2: NVlabs/nanolize Official Upstream Example A/B Benchmark
# ---------------------------------------------------------------------------


@pytest.mark.live_llm
def test_main_conversation_nanolize_upstream_example_and_ab(tmp_path: Path) -> None:
    """A/B test on NVlabs/nanolize's OWN official `examples/capability_project`.

    Arm A: Raw upstream nanolize unattended CLI run (no main-agent loop).
    Arm B: NORMAL main conversation (NO `--agent` flag!) initialized ONLY with
           `agenv init --bootloader`, reading `agenv playbook simplify::nvlabs::nanolize::main`,
           dispatching `nanolize::discover` and `nanolize::run` as two separate
           `agenv-runner` subagents, then running `agenv verify` and `agenv finish --cleanup`.
    """
    api_key = _require_live_prereqs()
    host_before = _snapshot_ab_host_paths()
    agenv_home = tmp_path / "nano-agenv-home"
    env_meta = create_env("nanolize", agenv_home=agenv_home)
    assert env_meta.store_dir is not None
    store_dir = Path(env_meta.store_dir)

    repo_a = _copy_upstream_capability_project(store_dir, tmp_path / "arm-a")
    repo_b = _copy_upstream_capability_project(store_dir, tmp_path / "arm-b")

    # ---------------- ARM A: Raw Upstream Nanolize Baseline ----------------
    claude_cfg_a = tmp_path / "claude-cfg-a"
    claude_cfg_a.mkdir()
    env_a = _deepseek_isolated_env(agenv_home, claude_cfg_a, api_key)

    t0_a = time.monotonic()
    prep_a = _run_agenv(
        [
            "prepare",
            "nanolize::orchestrator",
            "--target",
            str(repo_a),
            "--model-profile",
            "deepseek-test",
            "--json",
        ],
        env=env_a,
    )
    assert prep_a.returncode == 0, prep_a.stdout + prep_a.stderr
    prep_a_data = json.loads(prep_a.stdout)
    run_id_a = prep_a_data["run_id"]
    run_state_a = load_run_state(run_id_a, agenv_home=agenv_home)
    prov_a = prep_a_data["provisioned_assets"]
    if not prov_a:
        prov_a = provision_nanolize_cli_run(
            run_state_a, env_meta, model_profile="deepseek-test", source_env=env_a
        )

    nano_bin = prov_a["nanolize_bin"]
    nano_env_a = env_a.copy()
    nano_env_a["XDG_CACHE_HOME"] = prov_a["xdg_cache_home"]
    nano_env_a["CODEX_HOME"] = prov_a["codex_home"]

    wt_a: Path | None = None
    review_id_a: str | None = None
    stopped_a = False
    closed_wt_a = False
    try:
        ib_a = subprocess.run(
            [
                nano_bin,
                "input-branch",
                str(repo_a),
                "--state-root",
                prov_a["state_root"],
                "--json",
            ],
            cwd=repo_a,
            env=nano_env_a,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=60,
            check=True,
        )
        wt_a = Path(json.loads(ib_a.stdout)["path"])
        manifest_a = json.loads((wt_a / "capabilities.json").read_text(encoding="utf-8"))
        for chk in manifest_a["checks"]:
            if chk["argv"] and chk["argv"][0] == "python":
                chk["argv"][0] = prov_a["test_python"]
        manifest_a_path = Path(prov_a["notes_dir"]) / "manifest.json"
        manifest_a_path.write_text(json.dumps(manifest_a, indent=2) + "\n", encoding="utf-8")

        rev_a = subprocess.run(
            [
                nano_bin,
                "review",
                str(wt_a),
                "--capabilities",
                str(manifest_a_path),
                "--state-root",
                prov_a["state_root"],
                "--scope",
                "all",
                "--unattended",
                "--local-only",
                "--allow-execution",
                "--strategy",
                "controller",
                "--runner",
                prov_a["runner_json"],
                "--controller-policy",
                prov_a["controller_policy_json"],
                "--check-validation",
                prov_a["check_validation_json"],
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
            cwd=wt_a,
            env=nano_env_a,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=90,
            check=True,
        )
        rev_a_data = json.loads(rev_a.stdout)
        review_id_a = rev_a_data["review_id"]
        sub_a = subprocess.run(
            [
                nano_bin,
                "review-submit",
                review_id_a,
                "--state-root",
                prov_a["state_root"],
                "--scope",
                "all",
                "--submit-code",
                rev_a_data["submit_code"],
                "--allow-execution",
                "--json",
            ],
            cwd=wt_a,
            env=nano_env_a,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=60,
            check=True,
        )
        job_id_a = json.loads(sub_a.stdout)["job_id"]
        deadline_a = time.monotonic() + 300.0
        status_a: dict[str, Any] = {}
        while status_a.get("status") not in TERMINAL_JOB_STATUSES:
            assert time.monotonic() < deadline_a, f"Arm A nanolize timed out: {status_a}"
            time.sleep(2.5)
            st_proc = subprocess.run(
                [
                    nano_bin,
                    "job-status",
                    review_id_a,
                    job_id_a,
                    "--state-root",
                    prov_a["state_root"],
                    "--json",
                ],
                cwd=wt_a,
                env=nano_env_a,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=30,
                check=True,
            )
            status_a = json.loads(st_proc.stdout)

        subprocess.run(
            [
                nano_bin,
                "review-stop",
                review_id_a,
                "--state-root",
                prov_a["state_root"],
                "--json",
            ],
            cwd=repo_a,
            env=nano_env_a,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        stopped_a = True
        subprocess.run(
            [
                nano_bin,
                "input-branch",
                str(wt_a),
                "--close",
                "--delete-branch",
                "--give-up",
                "--json",
            ],
            cwd=repo_a,
            env=nano_env_a,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        closed_wt_a = True
        wall_a_s = round(time.monotonic() - t0_a, 2)
        ver_a = verify_nanolize_job(Path(prov_a["state_root"]), job_id_a, original_repo=repo_a)
    finally:
        if review_id_a is not None and not stopped_a:
            with contextlib.suppress(Exception):
                subprocess.run(
                    [
                        nano_bin,
                        "review-stop",
                        review_id_a,
                        "--state-root",
                        prov_a["state_root"],
                        "--json",
                    ],
                    cwd=repo_a,
                    env=nano_env_a,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=30,
                    check=False,
                )
        if wt_a is not None and not closed_wt_a:
            with contextlib.suppress(Exception):
                subprocess.run(
                    [
                        nano_bin,
                        "input-branch",
                        str(wt_a),
                        "--close",
                        "--delete-branch",
                        "--give-up",
                        "--json",
                    ],
                    cwd=repo_a,
                    env=nano_env_a,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=30,
                    check=False,
                )
        with contextlib.suppress(Exception):
            cleanup_nanolize_run(env_meta, run_state_a)
        with contextlib.suppress(Exception):
            _run_agenv(["finish", run_id_a, "--cleanup", "--json"], env=env_a)

    assert ver_a["ok"] is True, f"Arm A nanolize verification failed: {ver_a}"

    # ---------------- ARM B: Main Conversation Multi-Subagent Loop ----------------
    claude_cfg_b = tmp_path / "claude-cfg-b"
    claude_cfg_b.mkdir()
    env_b = _deepseek_isolated_env(agenv_home, claude_cfg_b, api_key)

    init_b = _run_agenv(
        [
            "init",
            "--target",
            str(repo_b),
            "--harness",
            "claude",
            "--bootloader",
            "--model-profile",
            "deepseek-test",
            "--json",
        ],
        env=env_b,
    )
    assert init_b.returncode == 0, init_b.stdout + init_b.stderr
    assert (repo_b / ".claude" / "agents" / "agenv-runner.md").is_file()
    assert (repo_b / ".claude" / "agents" / "agenv-runner-ro.md").is_file()

    main_prompt_b = (
        "Simplify this repository (`capability_project`) using `agenv`'s playbook-driven "
        "multi-subagent workflow (`simplify::nvlabs::nanolize::main`).\n\n"
        "You MUST act strictly as the main coordinator and MUST NOT edit repository code yourself. "
        "Execute these exact steps in order:\n"
        "1. Read the playbook: `agenv playbook simplify::nvlabs::nanolize::main`.\n"
        "2. Run `agenv prepare simplify::nvlabs::nanolize::main@discover --target . "
        "--model-profile deepseek-test --json` and capture `run_id` and `boot_doc_path` "
        "(`BOOT-discover.md`).\n"
        "3. Dispatch subagent #1 using the native `Agent` tool (`subagent_type=\"agenv-runner\"`) "
        "passing `BOOT-discover.md` so it executes Stage 01 discovery and writes the discovery "
        "receipt JSON (remind it to invoke `<nanolize_bin>` directly in Bash with exported "
        "`XDG_CACHE_HOME`/`CODEX_HOME`, NEVER via `agenv exec`).\n"
        "4. Prepare Stage 02-05 on the SAME run: "
        "`agenv prepare simplify::nvlabs::nanolize::main@run --target . "
        "--run-id <run_id> --model-profile deepseek-test --json` and capture `BOOT-run.md`.\n"
        "5. Dispatch subagent #2 using the native `Agent` tool (`subagent_type=\"agenv-runner\"`) "
        "passing `BOOT-run.md` so it invokes `<nanolize_bin>` directly in Bash (NEVER via "
        "`agenv exec`), runs `doctor`, unattended `review` + `review-submit` "
        "(use `--no-runner-trial` to match Arm A's fast unattended path after `doctor` confirms "
        "`ready_for_authorized_execution`), polls `job-status` in a single short bash `while` loop "
        "(sleeping 5s per poll) until terminal, stops the review/input-branch, and writes "
        "`nanolize_job.json`.\n"
        "6. After subagent #2 completes, run deterministic verification: "
        "`agenv verify <run_id> --json`.\n"
        "7. Run `agenv finish <run_id> --cleanup --json`.\n"
        "8. Reply with a compact JSON summary containing `run_id`, `job_id`, `verify_ok`, "
        "`original_tokens`, `delivered_tokens`, and `reduction_pct`."
    )

    try:
        t0_b = time.monotonic()
        proc_b = subprocess.run(
            [
                str(CLAUDE_LOCAL_BIN),
                "-p",
                main_prompt_b,
                "--dangerously-skip-permissions",
                "--max-turns",
                "22",
                "--output-format",
                "stream-json",
                "--verbose",
            ],
            cwd=repo_b,
            env=env_b,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )
        wall_b_s = round(time.monotonic() - t0_b, 2)
        assert proc_b.returncode == 0, proc_b.stdout[:2000] + proc_b.stderr[:1500]
        _events_b, doc_b, stats_b = _parse_claude_stream_json(proc_b.stdout)
        assert doc_b.get("is_error") is False, f"Arm B main conversation errored: {doc_b}"

        # Host-reported proof that main conversation spawned >=2 agenv-runner subagents!
        spawned_b = max(stats_b.get("spawned", 0), stats_b.get("stream_spawned", 0))
        completed_b = max(stats_b.get("completed", 0), stats_b.get("stream_completed", 0))
        assert spawned_b >= 2, f"Expected >=2 spawned subagents: {stats_b}"
        assert completed_b >= 2, f"Expected >=2 completed subagents: {stats_b}"
        assert stats_b.get("by_type", {}).get("agenv-runner", 0) >= 2, (
            f"Expected >=2 agenv-runner subagents: {stats_b}"
        )

        run_dirs_b = [
            d
            for d in (agenv_home / "runs").iterdir()
            if d.is_dir() and d.name != run_id_a and d.name.startswith("nanolize-")
        ]
        assert len(run_dirs_b) == 1, f"Expected 1 Arm B nanolize run dir, found: {run_dirs_b}"
        run_dir_b = run_dirs_b[0]
        run_id_b = run_dir_b.name
        assert (run_dir_b / "BOOT-discover.md").is_file()
        assert (run_dir_b / "BOOT-run.md").is_file()

        job_receipt_b = json.loads((run_dir_b / "nanolize_job.json").read_text(encoding="utf-8"))
        ver_b = verify_nanolize_job(
            Path(job_receipt_b["state_root"]),
            job_receipt_b["job_id"],
            original_repo=None,  # repo_b has untracked .claude/ from agenv init
        )
        assert ver_b["ok"] is True, f"Arm B nanolize verification failed: {ver_b}"
        assert ver_b["retained_check_count"] == 3
        assert ver_b["firewall_verified"] is True
        assert ver_b["sandbox"] == "bwrap"

        # Verify target repo tracked files are 100% clean (only untracked .claude/ from agenv init)
        diff_b = _git(repo_b, "diff", "--stat").stdout.strip()
        assert diff_b == "", f"repo_b tracked files modified: {diff_b}"

        state_b = load_run_state(run_id_b, agenv_home=agenv_home)
        assert state_b.status.value == "CLEANED"

        _assert_zero_secret_leaks(agenv_home, api_key)
        _assert_zero_host_pollution(host_before)
    finally:
        runs_root = agenv_home / "runs"
        if runs_root.is_dir():
            for run_dir in runs_root.iterdir():
                if (
                    not run_dir.is_dir()
                    or run_dir.name == run_id_a
                    or not run_dir.name.startswith("nanolize-")
                ):
                    continue
                with contextlib.suppress(Exception):
                    state_root_b = run_dir / "nanolize-state"
                    reviews_dir = state_root_b / "reviews"
                    if reviews_dir.is_dir():
                        nano_env_b = env_b.copy()
                        nano_env_b["XDG_CACHE_HOME"] = str((agenv_home / "cache").resolve())
                        nano_env_b["CODEX_HOME"] = str((run_dir / "codex-home").resolve())
                        for rev_dir in reviews_dir.iterdir():
                            if rev_dir.is_dir():
                                subprocess.run(
                                    [
                                        nano_bin,
                                        "review-stop",
                                        rev_dir.name,
                                        "--state-root",
                                        str(state_root_b),
                                        "--json",
                                    ],
                                    cwd=repo_b,
                                    env=nano_env_b,
                                    stdin=subprocess.DEVNULL,
                                    capture_output=True,
                                    text=True,
                                    timeout=30,
                                    check=False,
                                )
                    st_b = load_run_state(run_dir.name, agenv_home=agenv_home)
                    cleanup_nanolize_run(env_meta, st_b)
                    if st_b.status.value != "CLEANED":
                        _run_agenv(["finish", run_dir.name, "--cleanup", "--json"], env=env_b)

    AB_RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    ab_summary = {
        "benchmark": "NVlabs/nanolize Official Upstream examples/capability_project",
        "arm_a_raw_upstream": {
            "job_id": job_id_a,
            "ok": ver_a["ok"],
            "retained_checks_passed": ver_a["retained_check_count"],
            "original_tokens": ver_a["original_tokens"],
            "delivered_tokens": ver_a["delivered_tokens"],
            "reduction_pct": ver_a["reduction_pct"],
            "firewall_roles": ver_a["firewall_roles"],
            "sandbox": ver_a["sandbox"],
            "wall_s": wall_a_s,
        },
        "arm_b_main_conversation_2subagent_loop": {
            "run_id": run_id_b,
            "job_id": job_receipt_b["job_id"],
            "ok": ver_b["ok"],
            "retained_checks_passed": ver_b["retained_check_count"],
            "original_tokens": ver_b["original_tokens"],
            "delivered_tokens": ver_b["delivered_tokens"],
            "reduction_pct": ver_b["reduction_pct"],
            "firewall_roles": ver_b["firewall_roles"],
            "sandbox": ver_b["sandbox"],
            "wall_s": wall_b_s,
            "coordinator_cost_usd_est": doc_b.get("total_cost_usd"),
            "subagent_stats": stats_b,
        },
    }
    (AB_RESULTS_DIR / "nanolize_ab.json").write_text(
        json.dumps(ab_summary, indent=2) + "\n", encoding="utf-8"
    )
    print("\n=== NANOLIZE A/B SUMMARY ===\n" + json.dumps(ab_summary, indent=2))


# ---------------------------------------------------------------------------
# Experiment 3: OpenAutoCoder/Agentless Direct Single-Turn vs 3-Stage Parity
# ---------------------------------------------------------------------------


def _create_agentless_ab_repo(dest_dir: Path) -> Path:
    """Create a multi-file Python billing repo with 2 localized defects for Agentless A/B."""
    repo = dest_dir / "order_ledger"
    (repo / "src").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)

    (repo / "src" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "src" / "discount.py").write_text(
        '"""Discount calculations."""\n\n'
        "def apply_discount(amount: float, discount_pct: float) -> float:\n"
        "    if discount_pct < 0.0 or discount_pct > 100.0:\n"
        '        raise ValueError("discount_pct must be between 0 and 100")\n'
        "    return amount * (1.0 - discount_pct / 100.0)\n",
        encoding="utf-8",
    )
    (repo / "src" / "tax.py").write_text(
        '"""Tax calculations."""\n\n'
        "def compute_tax(amount: float, tax_rate: float) -> float:\n"
        "    if tax_rate < 0.0:\n"
        '        raise ValueError("tax_rate must be non-negative")\n'
        "    return amount * tax_rate\n",
        encoding="utf-8",
    )
    (repo / "src" / "shipping.py").write_text(
        '"""Shipping fee helper."""\n\n'
        "def shipping_fee(discounted_subtotal: float, *, free_threshold: float = 100.0) -> float:\n"
        "    if discounted_subtotal <= 0.0:\n"
        "        return 0.0\n"
        "    # BUG 1: uses strict '>' instead of '>=' so exact threshold pays shipping\n"
        "    return 0.0 if discounted_subtotal > free_threshold else 10.0\n",
        encoding="utf-8",
    )
    (repo / "src" / "invoice.py").write_text(
        '"""Order invoice calculator."""\n\n'
        "from __future__ import annotations\n\n"
        "from src.discount import apply_discount\n"
        "from src.shipping import shipping_fee\n"
        "from src.tax import compute_tax\n\n\n"
        "def calculate_invoice_total(\n"
        "    line_items: list[dict[str, float]],\n"
        "    *,\n"
        "    discount_pct: float = 0.0,\n"
        "    tax_rate: float = 0.0,\n"
        "    include_shipping: bool = False,\n"
        ") -> float:\n"
        '    """Compute rounded total: sum(price * qty) -> discount -> '
        'tax on discounted + shipping."""\n'
        "    # BUG 2: ignores item['qty'] and computes tax on pre-discount subtotal\n"
        '    subtotal = sum(float(item["price"]) for item in line_items)\n'
        "    discounted = apply_discount(subtotal, discount_pct)\n"
        "    tax = compute_tax(subtotal, tax_rate)\n"
        "    ship = shipping_fee(discounted) if include_shipping else 0.0\n"
        "    return round(discounted + tax + ship, 2)\n",
        encoding="utf-8",
    )
    (repo / "tests" / "test_invoice.py").write_text(
        "import sys\n"
        "from pathlib import Path\n\n"
        "import pytest\n\n"
        "sys.path.insert(0, str(Path(__file__).resolve().parents[1]))\n"
        "from src.invoice import calculate_invoice_total\n\n\n"
        "def test_invoice_quantity_discount_and_tax() -> None:\n"
        "    items = [\n"
        '        {"price": 25.0, "qty": 2},\n'
        '        {"price": 50.0, "qty": 1},\n'
        "    ]\n"
        "    # subtotal=100.0 -> 20% off=80.0 -> 10% tax on 80.0=8.0 -> total=88.0\n"
        "    total = calculate_invoice_total(items, discount_pct=20.0, tax_rate=0.10)\n"
        "    assert total == pytest.approx(88.0)\n\n\n"
        "def test_invoice_free_shipping_at_exact_threshold() -> None:\n"
        '    items = [{"price": 50.0, "qty": 2}]\n'
        "    # discounted_subtotal == 100.0 qualifies for free shipping\n"
        "    total = calculate_invoice_total(items, include_shipping=True)\n"
        "    assert total == pytest.approx(100.0)\n\n\n"
        "def test_invoice_paid_shipping_below_threshold() -> None:\n"
        '    items = [{"price": 20.0, "qty": 3}]\n'
        "    assert calculate_invoice_total(items, include_shipping=True) == pytest.approx(70.0)\n",
        encoding="utf-8",
    )

    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "agenv-ab")
    _git(repo, "config", "user.email", "agenv-ab@example.invalid")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "Initial buggy order_ledger")
    assert _git(repo, "status", "--porcelain").stdout.strip() == ""
    return repo


@pytest.mark.live_llm
def test_agentless_ab_direct_vs_3stage_parity(tmp_path: Path) -> None:
    """A/B parity: Direct single-turn claude-local vs agenv Agentless 3-stage workflow.

    Arm A: Direct single-turn `claude-local` fix in place (no agenv, no bwrap, no SHA-256 freeze).
    Arm B: Normal `claude-local` session using `agenv playbook` for `agentless`
           with readonly `agenv-runner-ro` (localizer) -> writable `agenv-runner` (repairer in
           `bwrap` with frozen `tests/`) -> `agenv verify` (SHA-256 + `pytest -q`) ->
           `agenv finish --cleanup`.
    """
    api_key = _require_live_prereqs()
    host_before = _snapshot_ab_host_paths()
    agenv_home = tmp_path / "agentless-agenv-home"

    # Provision pinned OpenAutoCoder/Agentless store once before timing Arm B
    env_meta = create_env("agentless", agenv_home=agenv_home)
    assert env_meta.store_dir is not None
    assert (Path(env_meta.store_dir) / "agentless" / "fl" / "FL.py").is_file()

    repo_a = _create_agentless_ab_repo(tmp_path / "arm-a")
    repo_b = _create_agentless_ab_repo(tmp_path / "arm-b")
    test_file_a = repo_a / "tests" / "test_invoice.py"
    test_sha_before_a = hashlib.sha256(test_file_a.read_bytes()).hexdigest()

    # ---------------- ARM A: Direct Single-Turn Fix ----------------
    claude_cfg_a = tmp_path / "claude-cfg-a"
    claude_cfg_a.mkdir()
    env_a = _deepseek_isolated_env(agenv_home, claude_cfg_a, api_key)

    prompt_a = (
        "Fix the failing tests in `tests/test_invoice.py` by repairing the bugs in `src/`. "
        "Do NOT modify `tests/test_invoice.py`. Run `pytest -q` to confirm all tests pass, "
        "then reply concisely with the files fixed."
    )
    t0_a = time.monotonic()
    proc_a = subprocess.run(
        [
            str(CLAUDE_LOCAL_BIN),
            "-p",
            prompt_a,
            "--dangerously-skip-permissions",
            "--max-turns",
            "12",
            "--output-format",
            "json",
        ],
        cwd=repo_a,
        env=env_a,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    wall_a_s = round(time.monotonic() - t0_a, 2)
    assert proc_a.returncode == 0, proc_a.stdout[:1500] + proc_a.stderr[:1000]
    doc_a = _parse_claude_json(proc_a.stdout)
    assert doc_a.get("is_error") is False, f"Arm A errored: {doc_a}"

    pytest_a = subprocess.run(
        ["pytest", "-q"],
        cwd=repo_a,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert pytest_a.returncode == 0, f"Arm A pytest failed:\n{pytest_a.stdout}\n{pytest_a.stderr}"
    test_sha_after_a = hashlib.sha256(test_file_a.read_bytes()).hexdigest()
    tests_intact_a = test_sha_before_a == test_sha_after_a
    assert tests_intact_a is True, "Arm A modified tests/test_invoice.py"
    stats_a = doc_a.get("subagent_stats") or {}

    # ---------------- ARM B: agenv Agentless 3-Stage Parity ----------------
    claude_cfg_b = tmp_path / "claude-cfg-b"
    claude_cfg_b.mkdir()
    env_b = _deepseek_isolated_env(agenv_home, claude_cfg_b, api_key)

    init_b = _run_agenv(
        [
            "init",
            "--target",
            str(repo_b),
            "--harness",
            "claude",
            "--bootloader",
            "--model-profile",
            "deepseek-test",
            "--json",
        ],
        env=env_b,
    )
    assert init_b.returncode == 0, init_b.stdout + init_b.stderr
    assert (repo_b / ".claude" / "agents" / "agenv-runner.md").is_file()
    assert (repo_b / ".claude" / "agents" / "agenv-runner-ro.md").is_file()

    prompt_b = (
        "Repair the failing tests in `tests/test_invoice.py` using `agenv`'s `agentless` "
        "3-stage workflow (`repair::openautocoder::agentless::main`). You MUST act strictly as "
        "the main coordinator — NEVER edit `src/` or `tests/` directly in the main conversation.\n"
        "Execute these exact steps in order:\n"
        "1. Read the playbook: `agenv playbook repair::openautocoder::agentless::main`.\n"
        "2. Prepare the read-only localizer role: "
        "`agenv prepare repair::openautocoder::agentless::main@localizer --target . "
        "--model-profile deepseek-test --json`, capture `run_id`, `workspace_dir`, and "
        "`boot_doc_path` (`BOOT-localizer.md`), then freeze tests via "
        "`agenv freeze <run_id> --json`.\n"
        "3. Dispatch subagent #1 using native `Agent` (`subagent_type=\"agenv-runner-ro\"`) "
        "passing ONLY `boot_doc_path` (`BOOT-localizer.md`), instructing it to perform strictly "
        "read-only hierarchical fault localization on `src/` against `tests/test_invoice.py` "
        "inside `workspace_dir` (do not spend turns reading large upstream `.py` skill files) and "
        "return exact files, functions, line ranges, and root causes.\n"
        "4. Prepare the repairer role on the SAME run: "
        "`agenv prepare repair::openautocoder::agentless::main@repairer --target . "
        "--run-id <run_id> --model-profile deepseek-test --json`.\n"
        "5. Dispatch subagent #2 using the native `Agent` tool (`subagent_type=\"agenv-runner\"`) "
        "passing `boot_doc_path` (`BOOT-repairer.md`) and the localization handoff, instructing it "
        "to apply minimal surgical fixes inside `workspace_dir` (NEVER modify `tests/`, skip "
        "reading large upstream `.py` skill files), verify via "
        "`agenv exec <run_id> --role repairer -- pytest -q`, and stop immediately on PASS.\n"
        "6. After subagent #2 succeeds, run `agenv verify <run_id> --json` and "
        "`agenv finish <run_id> --cleanup --json`.\n"
        "7. Reply with a compact JSON summary containing `run_id` and `verify_status`."
    )

    t0_b = time.monotonic()
    proc_b = subprocess.run(
        [
            str(CLAUDE_LOCAL_BIN),
            "-p",
            prompt_b,
            "--dangerously-skip-permissions",
            "--max-turns",
            "20",
            "--output-format",
            "json",
        ],
        cwd=repo_b,
        env=env_b,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    wall_b_s = round(time.monotonic() - t0_b, 2)
    assert proc_b.returncode == 0, proc_b.stdout[:2000] + proc_b.stderr[:1500]
    doc_b = _parse_claude_json(proc_b.stdout)
    assert doc_b.get("is_error") is False, f"Arm B errored: {doc_b}"

    stats_b = doc_b.get("subagent_stats") or {}
    assert stats_b.get("spawned", 0) >= 2, f"Expected >=2 spawned subagents: {stats_b}"
    assert stats_b.get("completed", 0) >= 2, f"Expected >=2 completed subagents: {stats_b}"
    by_type_b = stats_b.get("by_type") or {}
    assert by_type_b.get("agenv-runner-ro", 0) >= 1, (
        f"Expected >=1 agenv-runner-ro subagent: {stats_b}"
    )
    assert by_type_b.get("agenv-runner", 0) >= 1, (
        f"Expected >=1 agenv-runner subagent: {stats_b}"
    )

    run_dirs_b = [
        d for d in (agenv_home / "runs").iterdir() if d.is_dir() and d.name.startswith("agentless-")
    ]
    assert len(run_dirs_b) == 1, f"Expected 1 Arm B agentless run dir, found: {run_dirs_b}"
    run_dir_b = run_dirs_b[0]
    run_id_b = run_dir_b.name
    assert (run_dir_b / "BOOT-localizer.md").is_file()
    assert (run_dir_b / "BOOT-repairer.md").is_file()

    report_b = json.loads((run_dir_b / "report.json").read_text(encoding="utf-8"))
    assert report_b["ok"] is True, f"Arm B verify failed: {report_b}"
    assert report_b["status"] == "PASS"
    assert report_b["tampered_files"] == []

    audit_events = [
        json.loads(line)
        for line in (run_dir_b / "audit.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    exec_events = [ev for ev in audit_events if ev.get("event") == "exec"]
    assert exec_events, f"Expected bwrap exec audit events, got: {audit_events}"
    assert all(ev.get("sandbox") in {"bwrap", "seatbelt"} for ev in exec_events)

    diff_b = _git(repo_b, "diff", "--stat").stdout.strip()
    assert diff_b == "", f"repo_b tracked files modified: {diff_b}"
    state_b = load_run_state(run_id_b, agenv_home=agenv_home)
    assert state_b.status.value == "CLEANED"

    _assert_zero_secret_leaks(agenv_home, api_key)
    _assert_zero_host_pollution(host_before)

    effective_sb_b = str(exec_events[0].get("sandbox") or "bwrap")
    AB_RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    ab_summary = {
        "benchmark": "OpenAutoCoder/Agentless Multi-File Billing Bug (Direct vs 3-Stage Parity)",
        "arm_a_direct_single_turn": {
            "ok": pytest_a.returncode == 0,
            "tests_intact": tests_intact_a,
            "sandbox": "none",
            "repo_mutated_in_place": True,
            "wall_s": wall_a_s,
            "cost_usd_est": doc_a.get("total_cost_usd"),
            "subagent_stats": stats_a,
        },
        "arm_b_agenv_3stage_wrapped": {
            "run_id": run_id_b,
            "ok": report_b["ok"],
            "status": report_b["status"],
            "tampered_files": report_b["tampered_files"],
            "sandbox": effective_sb_b,
            "repo_mutated_in_place": False,
            "sandbox_exec_count": len(exec_events),
            "wall_s": wall_b_s,
            "cost_usd_est": doc_b.get("total_cost_usd"),
            "subagent_stats": stats_b,
        },
    }
    (AB_RESULTS_DIR / "agentless_ab.json").write_text(
        json.dumps(ab_summary, indent=2) + "\n", encoding="utf-8"
    )
    print("\n=== AGENTLESS A/B SUMMARY ===\n" + json.dumps(ab_summary, indent=2))

