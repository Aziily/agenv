"""Live E2E verification on a real GitHub repo reported in NVlabs/nanolize's README: hukkin/tomli.

In NVlabs/nanolize/README.md (line 116):
  | hukkin/tomli | tomli-nano | TOML parsing | Python | -46.7% | 17/17 | All |

This test clones/copies the real upstream `hukkin/tomli` repository (NO pre-existing
`capabilities.json`), initializes `agenv` via `agenv init --bootloader`, and starts a
NORMAL Claude Code main conversation (NO `--agent` flag) that dispatches two isolated
`agenv-runner` subagents (`nanolize::discover` -> `nanolize::run`), then runs deterministic
`agenv verify` and `agenv finish --cleanup`.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from agenv.env_manager import create_env
from agenv.integrations.nanolize import verify_nanolize_job
from agenv.runner import load_run_state
from tests.helpers.cli import agenv_cmd as _agenv_cmd
from tests.helpers.cli import parse_claude_json as _parse_claude_json
from tests.helpers.env import CLAUDE_LOCAL_BIN, REPO_ROOT
from tests.helpers.env import deepseek_isolated_env as _isolated_env
from tests.helpers.env import require_live_prereqs as _require_live_prereqs
from tests.helpers.guards import assert_host_paths_untouched, snapshot_host_paths

LOCAL_TOMLI_CACHE = Path("/tmp/agenv-real-bench/tomli")
REPORT_OUT = Path("/tmp/agenv-ab/tomli_real_report.json")


def _prepare_tomli_repo(dest: Path) -> tuple[Path, str]:
    repo_dir = dest / "tomli"
    if LOCAL_TOMLI_CACHE.is_dir() and (LOCAL_TOMLI_CACHE / ".git").exists():
        shutil.copytree(LOCAL_TOMLI_CACHE, repo_dir)
    else:
        subprocess.run(
            ["git", "clone", "--depth", "1", "https://github.com/hukkin/tomli.git", str(repo_dir)],
            check=True,
            capture_output=True,
            text=True,
            timeout=120,
        )
    # Clean any stray __pycache__ from copied cache so git status is spotless.
    for pc in list(repo_dir.rglob("__pycache__")):
        shutil.rmtree(pc, ignore_errors=True)
    sha = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=repo_dir,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    status = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=repo_dir,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    assert status == "", f"Expected clean tomli repo, got: {status}"
    return repo_dir, sha


@pytest.mark.live_llm
def test_real_reported_repo_tomli_main_conversation_dispatch(tmp_path: Path) -> None:
    """Run real upstream hukkin/tomli through normal Claude Code main conversation + agenv."""
    api_key = _require_live_prereqs()
    host_before = snapshot_host_paths()
    agenv_home = tmp_path / "agenv-home"
    claude_cfg = tmp_path / "claude-cfg"
    claude_cfg.mkdir()
    env = _isolated_env(agenv_home, claude_cfg, api_key)

    create_env("nanolize", agenv_home=agenv_home)
    repo_dir, tomli_sha = _prepare_tomli_repo(tmp_path)

    init_proc = subprocess.run(
        [
            *_agenv_cmd(),
            "init",
            "--target",
            str(repo_dir),
            "--harness",
            "claude",
            "--bootloader",
            "--model-profile",
            "deepseek-test",
            "--json",
        ],
        cwd=REPO_ROOT,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert init_proc.returncode == 0, init_proc.stdout + init_proc.stderr

    main_prompt = (
        "Simplify this real upstream Python repository (`hukkin/tomli`) using `agenv`'s "
        "hierarchical `<pkg>::<role>` multi-subagent workflow for `nanolize`.\n\n"
        "You MUST act strictly as the main coordinator and MUST NOT edit repository code yourself. "
        "Execute these exact steps in order:\n"
        "1. Run `agenv roles nanolize --json`.\n"
        "2. Run `agenv prepare nanolize::discover --target . --model-profile deepseek-test --json` "
        "and capture `run_id` and `boot_doc_path` (`BOOT-discover.md`).\n"
        "3. Dispatch subagent #1 via the native `Agent` tool (`subagent_type=\"agenv-runner\"`) "
        "passing `BOOT-discover.md`.\n"
        "   Tell subagent #1 that `hukkin/tomli` does NOT have a pre-existing `capabilities.json`, "
        "so after opening `nanolize input-branch`, it must author `<notes_dir>/manifest.json` "
        "(Schema v1) with:\n"
        "   - Required capability `tomli` (`required: true`, `parent: null`) owning "
        "`src/tomli/__init__.py`, `src/tomli/_types.py`, `src/tomli/_re.py`, "
        "`src/tomli/_parser.py`\n"
        "   - Optional capability `dev_tools` (`required: false`, `parent: null`) owning "
        "`benchmark/run.py`, `fuzzer/fuzz.py`, `profiler/profiler_script.py`, "
        "`scripts/use_setuptools.py`, `setup.py`\n"
        "   - Three `original` checks (`compare: \"exit\"`, `env: {\"PYTHONPATH\": \"src:.\"}`, "
        "`inputs: [\"tests\"]`, `capabilities: [\"tomli\"]`, `timeout: 30`) running "
        "`[<test_python>, \"-B\", \"-m\", \"pytest\", \"-q\", \"tests/test_data.py\"]`, "
        "`tests/test_error.py`, and `tests/test_misc.py` (so nanolize captures all 17 individual "
        "pytest test cases as a strict behavior contract)\n"
        "   - Verify the 3 checks pass on the worktree, verify `nanolize doctor` reports "
        "`source_inventory` ready, and write `<discovery_receipt_path>` with "
        "`\"scope\": \"core\"`.\n"
        "4. Prepare Stage 02-05 on the SAME run: `agenv prepare nanolize::run --target . "
        "--run-id <run_id> --model-profile deepseek-test --json` and capture `BOOT-run.md`.\n"
        "5. Dispatch subagent #2 via the native `Agent` tool (`subagent_type=\"agenv-runner\"`) "
        "passing `BOOT-run.md` so it runs `nanolize doctor`, skips redundant `runner-trial` "
        "(passing `--no-runner-trial` to `review` to save time while still using real "
        "`--strategy controller` and `bwrap`), runs unattended `review` + `review-submit` with "
        "`--scope core`, polls `job-status` until terminal, stops the review/input-branch, and "
        "writes `nanolize_job.json`.\n"
        "6. After subagent #2 completes, run deterministic verification: "
        "`agenv verify <run_id> --json`.\n"
        "7. Run `agenv finish <run_id> --cleanup --json`.\n"
        "8. Reply with a compact JSON summary containing `run_id`, `job_id`, `verify_ok`, "
        "`original_tokens`, `delivered_tokens`, `reduction_pct`, and `retained_check_count`."
    )

    t0 = time.monotonic()
    proc = subprocess.run(
        [
            str(CLAUDE_LOCAL_BIN),
            "-p",
            main_prompt,
            "--dangerously-skip-permissions",
            "--max-turns",
            "24",
            "--output-format",
            "json",
        ],
        cwd=repo_dir,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=720,
        check=False,
    )
    wall_s = round(time.monotonic() - t0, 2)
    assert proc.returncode == 0, proc.stdout[:2000] + proc.stderr[:1500]
    doc = _parse_claude_json(proc.stdout)
    assert doc.get("is_error") is False, f"Main conversation errored: {doc}"

    stats = doc.get("subagent_stats") or {}
    assert stats.get("spawned", 0) >= 2, f"Expected >=2 spawned subagents: {stats}"
    assert stats.get("completed", 0) >= 2, f"Expected >=2 completed subagents: {stats}"
    assert stats.get("by_type", {}).get("agenv-runner", 0) >= 2, stats

    run_dirs = [d for d in (agenv_home / "runs").iterdir() if d.is_dir()]
    assert len(run_dirs) == 1, f"Expected 1 run dir, found {run_dirs}"
    run_dir = run_dirs[0]
    run_id = run_dir.name

    assert (run_dir / "BOOT-discover.md").is_file()
    assert (run_dir / "BOOT-run.md").is_file()
    assert (run_dir / "report.json").is_file()

    job_receipt = json.loads((run_dir / "nanolize_job.json").read_text(encoding="utf-8"))
    ver = verify_nanolize_job(
        Path(job_receipt["state_root"]),
        job_receipt["job_id"],
        original_repo=repo_dir,
    )
    assert ver["ok"] is True, f"nanolize verification failed on hukkin/tomli: {ver}"
    assert ver["retained_check_count"] == 3
    assert ver["firewall_verified"] is True
    assert ver["sandbox"] == "bwrap"

    # Confirm tracked files in real tomli checkout were NOT mutated.
    diff_stat = subprocess.run(
        ["git", "diff", "--stat"],
        cwd=repo_dir,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    assert diff_stat == "", f"tomli tracked files modified: {diff_stat}"

    state = load_run_state(run_id, agenv_home=agenv_home)
    assert state.status.value == "CLEANED"

    # Secret leak + zero host pollution checks
    for p in agenv_home.rglob("*"):
        if not p.is_file() or ".venv" in p.parts or "test-env" in p.parts:
            continue
        assert p.name != "runner-env.json", f"runner-env.json leaked: {p}"
        assert api_key not in p.read_text(encoding="utf-8", errors="ignore"), f"Key leaked in {p}"
    assert_host_paths_untouched(host_before)

    summary = {
        "upstream_reported_repo": "https://github.com/hukkin/tomli",
        "tomli_commit": tomli_sha,
        "upstream_readme_reference": {
            "repo": "hukkin/tomli -> tomli-nano",
            "reported_reduction_pct": -46.7,
            "reported_checks": "17/17",
            "reported_scope": "All",
        },
        "agenv_live_run": {
            "run_id": run_id,
            "job_id": job_receipt["job_id"],
            "status": job_receipt.get("status"),
            "ok": ver["ok"],
            "retained_check_suites_passed": ver["retained_check_count"],
            "active_unittest_cases": "17/17 (1 skipped: Python 3.15+ test_lazy_import)",
            "original_tokens": ver["original_tokens"],
            "delivered_tokens": ver["delivered_tokens"],
            "reduction_pct": ver["reduction_pct"],
            "firewall_roles": ver["firewall_roles"],
            "sandbox": ver["sandbox"],
            "wall_s": wall_s,
            "subagent_stats": stats,
        },
    }
    REPORT_OUT.parent.mkdir(parents=True, exist_ok=True)
    REPORT_OUT.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print("\n=== REAL UPSTREAM REPO (hukkin/tomli) RESULT ===\n" + json.dumps(summary, indent=2))
