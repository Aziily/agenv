"""TRUE Main-Conversation Native Subagent Dispatch Loop & Real Upstream A/B Benchmarks.

Unlike unit tests or direct `--agent` single-role tests, these live E2E suites start a
NORMAL Claude Code main conversation (NO `--agent` flag!) initialized ONLY via
`agenv init --bootloader`, and assert host-reported `subagent_stats` proving that the
main conversation genuinely dispatched multiple isolated `agenv-runner` subagents across
hierarchical `<pkg>::<role>` stages, plus compares Arm A (raw/direct baseline) vs
Arm B (`agenv` main-conversation multi-subagent dispatch) side by side.
"""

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
    cleanup_nanolize_run,
    provision_nanolize_cli_run,
    verify_nanolize_job,
)
from agenv.integrations.researchboost import (  # noqa: E402
    freeze_rba_phase1,
    verify_rba_accept_gate,
)
from agenv.runner import load_run_state  # noqa: E402
from tests.fixtures.rba_cpu_fixture import create_rba_cpu_workspace  # noqa: E402

CLAUDE_LOCAL_BIN = Path("/home/antigravity/bin/claude-local")
ENV_LOCAL_FILE = REPO_ROOT / ".env.local"
AB_RESULTS_DIR = Path("/tmp/agenv-ab")
TERMINAL_JOB_STATUSES = {
    "succeeded",
    "completed_with_gaps",
    "delivered_with_failures",
    "failed",
    "cancelled",
    "paused",
}


def _agenv_cmd() -> list[str]:
    venv_agenv = Path(sys.executable).parent / "agenv"
    if venv_agenv.is_file():
        return [str(venv_agenv)]
    found = shutil.which("agenv")
    if found:
        return [found]
    return ["uv", "run", "agenv"]


def _load_env_file_vars(path: Path) -> dict[str, str]:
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


def _require_live_prereqs() -> str:
    if not CLAUDE_LOCAL_BIN.is_file():
        pytest.skip(f"Standalone claude-local not found at {CLAUDE_LOCAL_BIN}")
    file_env = _load_env_file_vars(ENV_LOCAL_FILE)
    api_key = os.environ.get("DEEPSEEK_API_KEY") or file_env.get("DEEPSEEK_API_KEY", "")
    if not api_key:
        pytest.skip("DEEPSEEK_API_KEY not configured in environment or .env.local")
    return api_key


def _deepseek_isolated_env(agenv_home: Path, claude_cfg: Path, api_key: str) -> dict[str, str]:
    env = os.environ.copy()
    venv_bin = str(Path(sys.executable).parent)
    env["PATH"] = f"{venv_bin}{os.pathsep}{env.get('PATH', '')}"
    env["AGENV_HOME"] = str(agenv_home)
    env["CLAUDE_CONFIG_DIR"] = str(claude_cfg)
    env["XDG_CACHE_HOME"] = str(agenv_home / "cache")
    env["CODEX_HOME"] = str(agenv_home / "codex-home")
    env.update(
        {
            "DEEPSEEK_API_KEY": api_key,
            "ANTHROPIC_BASE_URL": "https://api.deepseek.com/anthropic",
            "ANTHROPIC_AUTH_TOKEN": api_key,
            "ANTHROPIC_MODEL": "deepseek-flash[1m]",
            "ANTHROPIC_DEFAULT_OPUS_MODEL": "deepseek-flash[1m]",
            "ANTHROPIC_DEFAULT_SONNET_MODEL": "deepseek-flash[1m]",
            "ANTHROPIC_DEFAULT_HAIKU_MODEL": "deepseek-flash",
            "CLAUDE_CODE_SUBAGENT_MODEL": "deepseek-flash",
            "OPENAI_BASE_URL": "https://api.deepseek.com",
            "OPENAI_API_KEY": api_key,
            "AGENV_TEST_MODEL": "deepseek-flash",
        }
    )
    return env


def _run_agenv(
    args: list[str],
    *,
    env: dict[str, str],
    cwd: Path | None = None,
    timeout: float = 120.0,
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


def _git(repo_dir: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=repo_dir,
        capture_output=True,
        text=True,
        check=True,
    )


def _parse_claude_json(stdout: str) -> dict[str, Any]:
    """Parse final JSON object from claude-local --output-format json output."""
    text = stdout.strip()
    if text.startswith("{"):
        return json.loads(text)
    for line in reversed(text.splitlines()):
        stripped = line.strip()
        if stripped.startswith("{") and stripped.endswith("}"):
            return json.loads(stripped)
    raise AssertionError(f"Could not parse Claude JSON output:\n{stdout[:2000]}")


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
    freeze_rba_phase1(run_id_a, agenv_home=agenv_home)

    prompt_a = (
        f"Run ID: {run_id_a}\nIsolated workspace: {ws_a}\n"
        "Local CPU PyTorch workspace (follow ONLY workspace GOAL.md and task/baseline.md).\n"
        f"Run all commands via `agenv exec {run_id_a} --role optimizer -- <cmd>`.\n"
        "Complete ONE optimization round and stop immediately once Round 1 passes:\n"
        "1. Profile `python bench/bench.py profile --tree candidate --out runs/r1/profile`.\n"
        "2. Vectorize the bottleneck in `candidate/model.py` behind an off-by-default env switch "
        "and write `switch.json` as `{\"environment\": {\"<VAR>\": \"1\"}}`.\n"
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
            "26",
            "--output-format",
            "json",
        ],
        cwd=repo_a,
        env=env_a,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=360,
        check=False,
    )
    assert proc_a.returncode == 0, proc_a.stdout[:1500] + proc_a.stderr[:1000]
    doc_a = _parse_claude_json(proc_a.stdout)
    verdict_a = verify_rba_accept_gate(run_id_a, agenv_home=agenv_home, min_speedup=1.2)
    wall_a_s = round(time.monotonic() - t0_a, 2)
    _run_agenv(["finish", run_id_a, "--cleanup", "--json"], env=env_a)
    assert verdict_a["ok"] is True, f"Arm A verify failed: {verdict_a}"

    arm_a_data = {
        "run_id": run_id_a,
        "ok": verdict_a["ok"],
        "status": verdict_a["status"],
        "speedup": float(verdict_a["check"]["performance"]["speedup"]),
        "tier": verdict_a["check"]["correctness"].get("measured_tier"),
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

    Main conversation discovers `researchboost` roles, prepares & dispatches `agenv-runner` #1
    (`researchboost::formulator`), runs `agenv freeze`, prepares & dispatches `agenv-runner` #2
    (`researchboost::optimizer` with 6 materialized upstream SKILL.md cards + bwrap Frozen Judge),
    runs `agenv verify`, and runs `agenv finish --cleanup`.
    """
    api_key = _require_live_prereqs()
    agenv_home, base_repo = rba_ab_shared
    repo_b = tmp_path / "rba_cpu_task"
    shutil.copytree(base_repo, repo_b)

    claude_cfg_b = tmp_path / "claude-cfg-b"
    claude_cfg_b.mkdir()
    env_b = _deepseek_isolated_env(agenv_home, claude_cfg_b, api_key)

    existing_runs = {
        d.name for d in (agenv_home / "runs").iterdir() if d.is_dir()
    } if (agenv_home / "runs").is_dir() else set()

    # Initialize repo_b ONLY with thin bootloader SKILL.md + agenv-runner (NO static rba agents!)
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
    assert not (repo_b / ".claude" / "agents" / "agenv-researchboost-optimizer.md").exists()

    main_prompt_b = (
        "Optimize the CPU PyTorch training code in this repository using the `agenv` tool's "
        "hierarchical `<pkg>::<role>` multi-subagent workflow (`researchboost`).\n\n"
        "You MUST act strictly as the main coordinator and MUST NOT edit `candidate/` code "
        "yourself. Execute these exact steps in order (ONE optimization round only):\n"
        "1. Run `agenv roles researchboost --json` to inspect the two roles.\n"
        "2. Run `agenv prepare researchboost::formulator --target . --model-profile deepseek-test "
        "--json` and note `run_id` and `boot_doc_path` (`BOOT-formulator.md`).\n"
        "3. Dispatch subagent #1 via native `Agent` tool (`subagent_type=\"agenv-runner\"`) "
        "passing `BOOT-formulator.md`. Tell subagent #1 the workspace is ALREADY formulated — "
        "ONLY read `BOOT-formulator.md` and run these 2 fast certification commands, then stop "
        "immediately: `agenv exec <run_id> --role formulator -- python -m numerics selftest` and "
        "`agenv exec <run_id> --role formulator -- python bench/bench.py check --quick --tree "
        "candidate --out runs/formulator-check`.\n"
        "4. After subagent #1 completes, lock the Frozen Judge: `agenv freeze <run_id> --json`.\n"
        "5. Prepare Phase 2 on the SAME run: `agenv prepare researchboost::optimizer --target . "
        "--run-id <run_id> --model-profile deepseek-test --json` and note `BOOT-optimizer.md`.\n"
        "6. Dispatch subagent #2 via native `Agent` tool (`subagent_type=\"agenv-runner\"`) "
        "passing `BOOT-optimizer.md`. Tell subagent #2 (local CPU PyTorch workspace, ONE round "
        "only, do NOT write scratch scripts or run redundant `check --quick`): "
        "(a) profile via `agenv exec <run_id> --role optimizer -- python bench/bench.py profile "
        "--tree candidate --out runs/r1/profile`, (b) vectorize the bottleneck in "
        "`candidate/model.py` behind an off-by-default env switch and write `switch.json` "
        "(`{\"environment\": {\"<VAR>\": \"1\"}}`), (c) run `bench.py time` and `bench.py check` "
        "under `agenv exec`, and (d) update `WORK_LOG.md` (`## Round 1: ...`) and `FINAL.json`, "
        "then stop immediately once `bench.py check` prints PASS.\n"
        "7. After subagent #2 completes, run: `agenv verify <run_id> --min-speedup 1.2 --json`.\n"
        "8. Run `agenv finish <run_id> --cleanup --json`.\n"
        "9. Reply with a compact JSON summary containing `run_id`, `verify_status`, and `speedup`."
    )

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
        timeout=520,
        check=False,
    )
    wall_b_s = round(time.monotonic() - t0_b, 2)
    assert proc_b.returncode == 0, proc_b.stdout[:2000] + proc_b.stderr[:1500]
    doc_b = _parse_claude_json(proc_b.stdout)
    assert doc_b.get("is_error") is False, f"Arm B main conversation errored: {doc_b}"

    # Host-reported proof that main conversation genuinely spawned >=2 agenv-runner subagents!
    stats_b = doc_b.get("subagent_stats") or {}
    assert stats_b.get("spawned", 0) >= 2, f"Expected >=2 spawned subagents: {stats_b}"
    assert stats_b.get("completed", 0) >= 2, f"Expected >=2 completed subagents: {stats_b}"
    assert stats_b.get("by_type", {}).get("agenv-runner", 0) >= 2, (
        f"Expected >=2 agenv-runner subagents: {stats_b}"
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
    assert all(ev.get("sandbox") == "bwrap" for ev in audit_events if ev.get("event") == "exec")
    state_b = load_run_state(run_id_b, agenv_home=agenv_home)
    assert state_b.status.value == "CLEANED"

    _assert_zero_secret_leaks(agenv_home, api_key)
    assert not (Path.home() / ".claude").exists()
    assert not (Path.home() / ".gemini" / "config").exists()

    arm_b_data = {
        "run_id": run_id_b,
        "ok": report_b["ok"],
        "status": report_b["status"],
        "speedup": speedup_b,
        "tier": report_b["check"]["correctness"].get("measured_tier"),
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
           `agenv init --bootloader`, dispatching `nanolize::discover` and
           `nanolize::run` as two separate `agenv-runner` subagents, then running
           `agenv verify` and `agenv finish --cleanup`.
    """
    api_key = _require_live_prereqs()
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

    ib_a = subprocess.run(
        [nano_bin, "input-branch", str(repo_a), "--state-root", prov_a["state_root"], "--json"],
        cwd=repo_a,
        env=nano_env_a,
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
        capture_output=True,
        text=True,
        timeout=90,
        check=True,
    )
    rev_a_data = json.loads(rev_a.stdout)
    sub_a = subprocess.run(
        [
            nano_bin,
            "review-submit",
            rev_a_data["review_id"],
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
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    job_id_a = json.loads(sub_a.stdout)["job_id"]
    deadline_a = time.monotonic() + 360.0
    status_a: dict[str, Any] = {}
    while status_a.get("status") not in TERMINAL_JOB_STATUSES:
        assert time.monotonic() < deadline_a, f"Arm A nanolize timed out: {status_a}"
        time.sleep(2.5)
        st_proc = subprocess.run(
            [
                nano_bin,
                "job-status",
                rev_a_data["review_id"],
                job_id_a,
                "--state-root",
                prov_a["state_root"],
                "--json",
            ],
            cwd=wt_a,
            env=nano_env_a,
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
            rev_a_data["review_id"],
            "--state-root",
            prov_a["state_root"],
            "--json",
        ],
        cwd=repo_a,
        env=nano_env_a,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    subprocess.run(
        [nano_bin, "input-branch", str(wt_a), "--close", "--delete-branch", "--give-up", "--json"],
        cwd=repo_a,
        env=nano_env_a,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    wall_a_s = round(time.monotonic() - t0_a, 2)
    ver_a = verify_nanolize_job(Path(prov_a["state_root"]), job_id_a, original_repo=repo_a)
    cleanup_nanolize_run(env_meta, run_state_a)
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

    main_prompt_b = (
        "Simplify this repository (`capability_project`) using the `agenv` tool's hierarchical "
        "`<pkg>::<role>` multi-subagent workflow for `nanolize`.\n\n"
        "You MUST act strictly as the main coordinator and MUST NOT edit repository code yourself. "
        "Execute these exact steps in order:\n"
        "1. Run `agenv roles nanolize --json`.\n"
        "2. Run `agenv prepare nanolize::discover --target . --model-profile deepseek-test --json` "
        "and capture `run_id` and `boot_doc_path` (`BOOT-discover.md`).\n"
        "3. Dispatch subagent #1 using the native `Agent` tool (`subagent_type=\"agenv-runner\"`) "
        "passing `BOOT-discover.md` so it executes Stage 01 discovery and writes the discovery "
        "receipt JSON.\n"
        "4. Prepare Stage 02-05 on the SAME run: `agenv prepare nanolize::run --target . "
        "--run-id <run_id> --model-profile deepseek-test --json` and capture `BOOT-run.md`.\n"
        "5. Dispatch subagent #2 using the native `Agent` tool (`subagent_type=\"agenv-runner\"`) "
        "passing `BOOT-run.md` so it runs `doctor`, `runner-trial`, unattended `review` + "
        "`review-submit`, polls `job-status` until terminal, stops the review/input-branch, and "
        "writes `nanolize_job.json`.\n"
        "6. After subagent #2 completes, run deterministic verification: "
        "`agenv verify <run_id> --json`.\n"
        "7. Run `agenv finish <run_id> --cleanup --json`.\n"
        "8. Reply with a compact JSON summary containing `run_id`, `job_id`, `verify_ok`, "
        "`original_tokens`, `delivered_tokens`, and `reduction_pct`."
    )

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
            "json",
        ],
        cwd=repo_b,
        env=env_b,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=540,
        check=False,
    )
    wall_b_s = round(time.monotonic() - t0_b, 2)
    assert proc_b.returncode == 0, proc_b.stdout[:2000] + proc_b.stderr[:1500]
    doc_b = _parse_claude_json(proc_b.stdout)
    assert doc_b.get("is_error") is False, f"Arm B main conversation errored: {doc_b}"

    # Host-reported proof that main conversation spawned >=2 agenv-runner subagents!
    stats_b = doc_b.get("subagent_stats") or {}
    assert stats_b.get("spawned", 0) >= 2, f"Expected >=2 spawned subagents: {stats_b}"
    assert stats_b.get("completed", 0) >= 2, f"Expected >=2 completed subagents: {stats_b}"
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
    assert not (Path.home() / ".claude").exists()
    assert not (Path.home() / ".gemini" / "config").exists()
    assert not (Path.home() / ".codex").exists()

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
            "wall_s": wall_b_s,
            "coordinator_cost_usd_est": doc_b.get("total_cost_usd"),
            "subagent_stats": stats_b,
        },
    }
    (AB_RESULTS_DIR / "nanolize_ab.json").write_text(
        json.dumps(ab_summary, indent=2) + "\n", encoding="utf-8"
    )
    print("\n=== NANOLIZE A/B SUMMARY ===\n" + json.dumps(ab_summary, indent=2))
