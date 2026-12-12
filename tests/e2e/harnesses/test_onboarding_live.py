"""TRUE cold-start 1-prompt user onboarding live E2E tests across ALL 4 harnesses.

Simulates a brand-new user starting from a 100% uninitialized git repository:
  - ZERO `.claude/`, `.dsh/`, `.codex/`, `.agents/`, ZERO `AGENTS.md`
  - ZERO `agenv` on `PATH` (only a prebuilt wheel `<wheel_path>` and `uv` are available!)

Covers all 4 supported harnesses live against DeepSeek (`deepseek-flash`):
  1. `test_one_prompt_cold_start_claude_live` — normal `claude-local` (NO `--agent`), Session 1
     cold-start install + quickstart + registry + playbook + prepare + native `Agent` dispatch +
     `bwrap` `agenv exec` + verify PASS + cleanup, plus Session 2 verifying native
     `agenv-runner-ro` & `agenv-runner` discovery (`by_type` recorded for both sessions).
  2. `test_one_prompt_cold_start_dsh_live` — bare `dsh-local headless` (NO `--patch`!) Session 1
     cold-start install + quickstart + registry + playbook + prepare + `bwrap` `agenv exec` +
     verify PASS + cleanup, plus Session 2 `dsh-local headless --patch .dsh/agenv-runner.yml`
     using the EXACT Session-1 generated bootloader (zero manual edits) to dispatch native
     `agenv-runner-ro` and `agenv-runner` subagents.
  3. `test_one_prompt_cold_start_codex_live` — `codex-local exec --json` via
     `ResponsesToChatBridge(override_model="deepseek-flash")` Session 1 cold-start install +
     quickstart + registry + playbook + prepare + `bwrap` `agenv exec` + verify PASS + cleanup,
     plus Session 2 with trusted workspace proving generated `.codex/agents/agenv-runner{,-ro}.toml`
     are discovered natively via `spawn_agent` / `wait_agent`.
  4. `test_one_prompt_cold_start_agy_live` — `agy-local` via
     `GeminiToChatBridge(override_model="deepseek-flash")` +
     `--settings '{"modelProvider":"gemini"}'` (ZERO Google OAuth!) Session 1 cold-start install +
     quickstart + registry + playbook + prepare + `bwrap` `agenv exec` + verify PASS + cleanup,
     plus Session 2 verifying native `invoke_subagent` dispatch of `agenv-runner-ro` and
     `agenv-runner`.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from agenv.adapters.codex import build_codex_exec_command, render_codex_multi_agent_config
from agenv.bridges import (
    GeminiToChatBridge,
    ResponsesToChatBridge,
    render_codex_bridge_config_toml,
)
from agenv.runner import finish_run, load_run_state
from tests.helpers.cli import parse_claude_json as _parse_claude_json
from tests.helpers.env import (
    AGY_LOCAL_BIN,
    CLAUDE_LOCAL_BIN,
    CODEX_LOCAL_BIN,
    DSH_LOCAL_BIN,
    NODE24_BIN,
    REPO_ROOT,
)
from tests.helpers.env import deepseek_isolated_env as _deepseek_isolated_env
from tests.helpers.env import require_live_prereqs as _require_live_prereqs
from tests.helpers.env import resolve_deepseek_config as _resolve_deepseek_config
from tests.helpers.git import git_env as _git_env
from tests.helpers.guards import (
    assert_host_paths_untouched,
    snapshot_host_paths,
)
from tests.helpers.guards import assert_no_secret_in_tree as _assert_zero_secret_leaks

_HOST_WATCH_EXTRA = (
    ".gemini/antigravity-cli",
    ".gemini/antigravity-cli/settings.json",
    ".cache/nanolize",
    ".agenv",
)


@pytest.fixture(scope="module")
def built_agenv_wheel(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Build a fresh agenv wheel once in a temp dir (never creating dist/ in the repo)."""
    dist_before = (REPO_ROOT / "dist").exists()
    wheel_dir = tmp_path_factory.mktemp("agenv_wheel")
    proc = subprocess.run(
        ["uv", "build", "--wheel", "--out-dir", str(wheel_dir)],
        cwd=REPO_ROOT,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert proc.returncode == 0, (
        f"uv build --wheel failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    wheels = sorted(wheel_dir.glob("agenv-*.whl"))
    assert len(wheels) == 1, f"Expected 1 wheel in {wheel_dir}, got {wheels}"
    if not dist_before:
        assert not (REPO_ROOT / "dist").exists(), "uv build unexpectedly created repo dist/"
    return wheels[0]


def _strip_agenv_from_path(raw_path: str) -> str:
    """Remove every PATH entry containing an executable `agenv` binary (true cold-start)."""
    kept: list[str] = []
    for entry in raw_path.split(os.pathsep):
        if not entry:
            continue
        cand = Path(entry) / "agenv"
        if cand.exists() and os.access(cand, os.X_OK):
            continue
        kept.append(entry)
    cleaned = os.pathsep.join(kept)
    assert shutil.which("agenv", path=cleaned) is None, (
        f"agenv still resolvable on stripped PATH: {shutil.which('agenv', path=cleaned)}"
    )
    assert shutil.which("uv", path=cleaned) is not None, "uv must remain resolvable on PATH"
    return cleaned


def _watch_host_dotfiles() -> tuple[dict[Path, tuple[bool, float | None]], int | None]:
    """Snapshot all guarded host dotfiles and ~/.bashrc mtime."""
    home = Path.home()
    snap = snapshot_host_paths(extra=[home / rel for rel in _HOST_WATCH_EXTRA])
    bashrc = home / ".bashrc"
    bashrc_mtime = bashrc.stat().st_mtime_ns if bashrc.exists() else None
    return snap, bashrc_mtime


def _assert_host_clean(
    snap: dict[Path, tuple[bool, float | None]],
    bashrc_mtime: int | None,
) -> None:
    """Verify zero host dotfile pollution and untouched ~/.bashrc."""
    assert_host_paths_untouched(snap)
    bashrc = Path.home() / ".bashrc"
    if bashrc_mtime is not None:
        assert bashrc.stat().st_mtime_ns == bashrc_mtime


def _create_fresh_project(root: Path) -> Path:
    """Create a 100% uninitialized git repo with a buggy math module and frozen contract test."""
    project = root / "fresh_project"
    (project / "app").mkdir(parents=True)
    (project / "tests").mkdir(parents=True)

    (project / "app" / "__init__.py").write_text("", encoding="utf-8")
    (project / "app" / "math_ops.py").write_text(
        '"""Simple math utilities with deliberate bugs for 1-prompt agenv onboarding test."""\n\n'
        "def clamp(value: float, low: float, high: float) -> float:\n"
        "    if low > high:\n"
        "        return value  # BUG: should raise ValueError\n"
        "    if value < low:\n"
        "        return high  # BUG: should return low\n"
        "    if value > high:\n"
        "        return high\n"
        "    return value\n\n\n"
        "def weighted_mean(values: list[float], weights: list[float]) -> float:\n"
        "    if not values or len(values) != len(weights):\n"
        '        raise ValueError("mismatched or empty inputs")\n'
        "    total_weight = sum(weights)\n"
        "    if total_weight <= 0:\n"
        '        raise ValueError("total weight must be positive")\n'
        "    # BUG: divides by len(values) instead of total_weight\n"
        "    return sum(v * w for v, w in zip(values, weights, strict=True)) / len(values)\n",
        encoding="utf-8",
    )
    (project / "tests" / "test_contract.py").write_text(
        "import sys\n"
        "from pathlib import Path\n\n"
        "import pytest\n\n"
        "sys.path.insert(0, str(Path(__file__).resolve().parents[1]))\n"
        "from app.math_ops import clamp, weighted_mean\n\n\n"
        "def test_clamp_bounds_and_validation() -> None:\n"
        "    assert clamp(-5.0, 0.0, 10.0) == 0.0\n"
        "    assert clamp(5.0, 0.0, 10.0) == 5.0\n"
        "    assert clamp(15.0, 0.0, 10.0) == 10.0\n"
        "    with pytest.raises(ValueError):\n"
        "        clamp(5.0, 10.0, 0.0)\n\n\n"
        "def test_weighted_mean() -> None:\n"
        "    assert weighted_mean([10.0, 20.0], [1.0, 3.0]) == pytest.approx(17.5)\n"
        "    with pytest.raises(ValueError):\n"
        "        weighted_mean([], [])\n"
        "    with pytest.raises(ValueError):\n"
        "        weighted_mean([1.0], [0.0])\n",
        encoding="utf-8",
    )

    genv = _git_env()
    subprocess.run(["git", "init", "-b", "main"], cwd=project, env=genv, check=True)
    subprocess.run(["git", "add", "."], cwd=project, env=genv, check=True)
    subprocess.run(
        ["git", "commit", "-m", "Initial buggy fresh_project"],
        cwd=project,
        env=genv,
        check=True,
    )
    # Confirm 100% uninitialized: zero harness directories or AGENTS.md
    for rel in (".claude", ".codex", ".dsh", ".agents", "AGENTS.md"):
        assert not (project / rel).exists(), f"Fresh project unexpectedly contains {rel}"
    return project


def _assert_target_repo_untouched(project: Path) -> None:
    """Confirm tracked source/test files in the target repo remain completely unmodified."""
    diff_proc = subprocess.run(
        ["git", "diff", "--stat"],
        cwd=project,
        env=_git_env(),
        capture_output=True,
        text=True,
        check=True,
    )
    assert diff_proc.stdout.strip() == "", f"Target project modified:\n{diff_proc.stdout}"
    # Original buggy code in target repo must still fail pytest
    target_pytest = subprocess.run(
        [
            sys.executable,
            "-B",
            "-m",
            "pytest",
            "-p",
            "no:cacheprovider",
            "-q",
            "tests/test_contract.py",
        ],
        cwd=project,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
    )
    assert target_pytest.returncode != 0, (
        "Original target repo was unexpectedly fixed; edits must stay inside isolated worktree!"
    )


def _read_audit_entries(run_dir: Path) -> list[dict[str, Any]]:
    audit_path = run_dir / "audit.jsonl"
    if not audit_path.is_file():
        return []
    entries: list[dict[str, Any]] = []
    for raw_line in audit_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if line:
            entries.append(json.loads(line))
    return entries


def _find_bwrap_pytest_pass(run_dir: Path) -> list[dict[str, Any]]:
    return [
        entry
        for entry in _read_audit_entries(run_dir)
        if entry.get("event") == "exec"
        and entry.get("sandbox") in {"bwrap", "seatbelt"}
        and entry.get("returncode") == 0
        and "pytest" in " ".join(str(p) for p in (entry.get("command") or []))
    ]


def _list_run_dirs(agenv_home: Path) -> list[Path]:
    runs_dir = agenv_home / "runs"
    if not runs_dir.is_dir():
        return []
    return sorted(p for p in runs_dir.iterdir() if p.is_dir())


def _cleanup_stray_runs(agenv_home: Path) -> None:
    for run_dir in _list_run_dirs(agenv_home):
        with contextlib.suppress(Exception):
            state = load_run_state(run_dir.name, agenv_home=agenv_home)
            if state.status != "CLEANED":
                finish_run(run_dir.name, cleanup=True, agenv_home=agenv_home)


def _assert_run_verified_and_cleaned(
    agenv_home: Path,
    run_dir: Path,
    *,
    require_bwrap: bool = True,
) -> tuple[str, dict[str, Any], list[dict[str, Any]]]:
    run_id = run_dir.name
    report_path = run_dir / "report.json"
    assert report_path.is_file(), f"Missing report.json in {run_dir}"
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["ok"] is True, f"Verify failed for {run_id}: {report}"
    assert report["status"] == "PASS", f"Verify status not PASS for {run_id}: {report}"
    assert report["tampered_files"] == [], f"Tampered files in {run_id}: {report}"

    state = load_run_state(run_id, agenv_home=agenv_home)
    assert state.status == "CLEANED", f"Expected CLEANED for {run_id}, got {state.status}"

    bwrap_ok = _find_bwrap_pytest_pass(run_dir)
    if require_bwrap:
        assert bwrap_ok, (
            f"Expected >=1 bwrap pytest rc=0 entry in {run_dir}/audit.jsonl; "
            f"got {_read_audit_entries(run_dir)}"
        )
    return run_id, report, bwrap_ok


def _inspect_claude_agent_calls(claude_cfg: Path) -> list[dict[str, Any]]:
    """Extract all native Agent tool_use calls from Claude Code session JSONL transcripts."""
    calls: list[dict[str, Any]] = []
    for jsonl_path in sorted(claude_cfg.rglob("*.jsonl")):
        try:
            lines = jsonl_path.read_text(encoding="utf-8", errors="ignore").splitlines()
        except OSError:
            continue
        for line in lines:
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            msg = rec.get("message")
            if not isinstance(msg, dict):
                continue
            content = msg.get("content")
            if not isinstance(content, list):
                continue
            for block in content:
                if isinstance(block, dict) and block.get("type") == "tool_use":
                    name = block.get("name", "")
                    if name in ("Agent", "Task"):
                        inp = block.get("input") or {}
                        calls.append(
                            {
                                "tool": name,
                                "subagent_type": inp.get("subagent_type"),
                                "description": inp.get("description"),
                            }
                        )
    return calls


def _collect_dsh_child_session_headers(dsh_home: Path) -> list[dict[str, Any]]:
    """Read durable SessionHeader lines for child subagent sessions persisted by dsh."""
    sessions_dir = dsh_home / "sessions"
    headers: list[dict[str, Any]] = []
    if not sessions_dir.is_dir():
        return headers

    for jsonl_path in sorted(sessions_dir.rglob("*.jsonl")):
        try:
            first_line = jsonl_path.read_text(encoding="utf-8").splitlines()[0]
            header = json.loads(first_line)
        except (OSError, IndexError, json.JSONDecodeError):
            continue
        if isinstance(header, dict) and header.get("origin") == "subagent":
            headers.append(header)

    zstd_paths = sorted(sessions_dir.rglob("*.jsonl.zstd"))
    if zstd_paths and NODE24_BIN.is_file():
        script = (
            "const fs = require('fs'), zlib = require('zlib');"
            "const out = [];"
            "for (const p of process.argv.slice(1)) {"
            "  try {"
            "    const txt = zlib.zstdDecompressSync(fs.readFileSync(p)).toString('utf8');"
            "    const first = txt.split('\\n', 1)[0];"
            "    if (first) out.push(JSON.parse(first));"
            "  } catch {}"
            "}"
            "process.stdout.write(JSON.stringify(out));"
        )
        proc = subprocess.run(
            [str(NODE24_BIN), "-e", script, *(str(p) for p in zstd_paths)],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
            timeout=15,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            with contextlib.suppress(json.JSONDecodeError):
                parsed = json.loads(proc.stdout)
                if isinstance(parsed, list):
                    for header in parsed:
                        if isinstance(header, dict) and header.get("origin") == "subagent":
                            headers.append(header)
    return headers


def _parse_agy_stream_json(stdout: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Parse NDJSON output emitted by `agy-local --output-format stream-json`."""
    events: list[dict[str, Any]] = []
    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if not line.startswith("{"):
            continue
        with contextlib.suppress(json.JSONDecodeError):
            events.append(json.loads(line))
    assert events, f"agy-local produced no parseable stream-json events:\n{stdout[:2000]}"
    result_event: dict[str, Any] = {}
    for ev in reversed(events):
        if ev.get("event") == "result" and isinstance(ev.get("result"), dict):
            result_event = ev["result"]
            break
    return events, result_event


def _extract_agy_subagent_dispatches(events: list[dict[str, Any]]) -> tuple[list[str], set[str]]:
    """Return (dispatched_type_names, distinct_conversation_ids) from agy stream-json events."""
    types: list[str] = []
    conv_ids: set[str] = set()
    for ev in events:
        if ev.get("event") != "step_update":
            continue
        su = ev.get("step_update")
        if not isinstance(su, dict):
            continue
        if (
            su.get("step_type") == "subagent"
            and su.get("tool_name") == "invoke_subagent"
            and su.get("state") == "DONE"
        ):
            sinfo = su.get("subagent_info") or {}
            for sub in sinfo.get("subagents") or []:
                if isinstance(sub, dict):
                    if sub.get("type_name"):
                        types.append(str(sub["type_name"]))
                    if sub.get("conversation_id"):
                        conv_ids.add(str(sub["conversation_id"]))
    return types, conv_ids


# ---------------------------------------------------------------------------
# 1. Claude Code — TRUE Cold-Start 1-Prompt + Session-2 Subagent Discovery
# ---------------------------------------------------------------------------


@pytest.mark.live_llm
def test_one_prompt_cold_start_claude_live(tmp_path: Path, built_agenv_wheel: Path) -> None:
    """TRUE cold-start 1-prompt Claude Code onboarding (NO agenv on PATH) + Session-2 check."""
    api_key = _require_live_prereqs()
    host_snap, bashrc_mtime = _watch_host_dotfiles()

    project = _create_fresh_project(tmp_path)
    agenv_home = tmp_path / "agenv-home"
    user_venv = tmp_path / "user-venv"
    uv_cache = tmp_path / "uv-cache"
    claude_cfg_s1 = tmp_path / "claude-cfg-s1"
    claude_cfg_s2 = tmp_path / "claude-cfg-s2"
    claude_cfg_s1.mkdir()
    claude_cfg_s2.mkdir()

    env_s1 = _deepseek_isolated_env(
        agenv_home,
        claude_cfg_s1,
        api_key,
        extra={"UV_CACHE_DIR": str(uv_cache), "AGENV_ENV_FILE": "/nonexistent"},
    )
    env_s1["PATH"] = _strip_agenv_from_path(env_s1["PATH"])

    venv_bin = user_venv / "bin"
    prompt_s1 = (
        "You are onboarding a brand-new user onto `agenv` in this 100% uninitialized repo. "
        "`agenv` is NOT installed on PATH yet! Strictly project-local — NEVER touch ~/.claude, "
        "~/.gemini, ~/.codex, ~/.dsh, ~/.agenv, or ~/.bashrc, and NEVER edit `app/math_ops.py` "
        "directly in the main conversation.\n"
        "Execute these exact steps in order:\n"
        f"1. Install `agenv` (and `pytest`) into a fresh venv `{user_venv}` from the wheel "
        f"`{built_agenv_wheel}`:\n"
        f"   `uv venv {user_venv} --python 3.12 && uv pip install --python "
        f"{user_venv}/bin/python {built_agenv_wheel} pytest`\n"
        f"2. Using `PATH=\"{venv_bin}:$PATH\"`, run:\n"
        f"   - `PATH=\"{venv_bin}:$PATH\" agenv quickstart --target . --harness claude "
        "--model-profile deepseek-test --json`\n"
        f"   - `PATH=\"{venv_bin}:$PATH\" agenv registry --json` (confirm 11 workflows including "
        "`smoke::local::smoke-refactor::main` and `review::local::deep-code-review::main`)\n"
        f"   - `PATH=\"{venv_bin}:$PATH\" agenv playbook review::local::deep-code-review::main "
        "--json`\n"
        f"3. Run `PATH=\"{venv_bin}:$PATH\" agenv prepare "
        "smoke::local::smoke-refactor::main@worker "
        "--target . --model-profile deepseek-test --json` and note `run_id`, `workspace_dir`, "
        "and `boot_doc_path`.\n"
        "4. Dispatch a native subagent via the `Agent` tool: try `subagent_type=\"agenv-runner\"` "
        "first passing `boot_doc_path`; if Claude Code rejects `agenv-runner` because "
        "`.claude/agents/agenv-runner.md` was just created mid-session, immediately retry with "
        "`subagent_type=\"general-purpose\"` passing the exact same `boot_doc_path`. Instruct the "
        "subagent to read `boot_doc_path`, fix `app/math_ops.py` strictly inside `workspace_dir` "
        "(NEVER touch `tests/test_contract.py` or the main repo), and run:\n"
        f"   `PATH=\"{venv_bin}:$PATH\" agenv exec <run_id> --role worker -- python3 -m pytest "
        "-q tests/test_contract.py`\n"
        "   to confirm tests pass inside `bwrap`.\n"
        "5. After the subagent completes, run:\n"
        f"   - `PATH=\"{venv_bin}:$PATH\" agenv verify <run_id> --json`\n"
        f"   - `PATH=\"{venv_bin}:$PATH\" agenv finish <run_id> --cleanup --json`\n"
        "6. Reply concisely with `run_id`, which `subagent_type` ran, and the verify verdict."
    )

    try:
        # --- Session 1: True cold-start ---
        t0 = time.monotonic()
        proc_s1 = subprocess.run(
            [
                str(CLAUDE_LOCAL_BIN),
                "-p",
                prompt_s1,
                "--dangerously-skip-permissions",
                "--max-turns",
                "22",
                "--output-format",
                "json",
            ],
            cwd=project,
            env=env_s1,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=240,
            check=False,
        )
        elapsed_s1 = round(time.monotonic() - t0, 2)

        assert api_key not in proc_s1.stdout and api_key not in proc_s1.stderr
        assert proc_s1.returncode == 0, (
            f"claude-local S1 failed (rc={proc_s1.returncode}, elapsed={elapsed_s1}s):\n"
            f"STDOUT:\n{proc_s1.stdout[:2500]}\nSTDERR:\n{proc_s1.stderr[:2500]}"
        )

        doc_s1 = _parse_claude_json(proc_s1.stdout)
        assert doc_s1.get("is_error") is False, f"Session 1 errored: {doc_s1}"
        stats_s1 = doc_s1.get("subagent_stats") or {}
        calls_s1 = _inspect_claude_agent_calls(claude_cfg_s1)

        assert (venv_bin / "agenv").is_file(), "Session 1 did not install agenv into user_venv"
        assert (project / ".claude" / "agents" / "agenv-runner.md").is_file()
        assert (project / ".claude" / "agents" / "agenv-runner-ro.md").is_file()
        assert (project / ".claude" / "skills" / "agenv" / "SKILL.md").is_file()

        runs_after_s1 = _list_run_dirs(agenv_home)
        assert len(runs_after_s1) >= 1, "Expected >=1 agenv run after Session 1"
        run1_id, report_s1, bwrap_s1 = _assert_run_verified_and_cleaned(
            agenv_home, runs_after_s1[-1], require_bwrap=True
        )
        assert isinstance(stats_s1, dict) and stats_s1.get("completed", 0) >= 1, (
            f"Expected >=1 completed native subagent in S1; stats={stats_s1}, calls={calls_s1}"
        )
        _assert_target_repo_untouched(project)

        # --- Session 2: Verify native agenv-runner-ro & agenv-runner discovery (zero edits!) ---
        env_s2 = _deepseek_isolated_env(
            agenv_home,
            claude_cfg_s2,
            api_key,
            extra={"UV_CACHE_DIR": str(uv_cache), "AGENV_ENV_FILE": "/nonexistent"},
        )
        env_s2["PATH"] = f"{venv_bin}{os.pathsep}{_strip_agenv_from_path(env_s2['PATH'])}"

        prompt_s2 = (
            "This project was already initialized with `agenv quickstart`. Strictly NEVER edit "
            "`app/math_ops.py` directly in the main conversation.\n"
            "Execute these exact steps:\n"
            "1. Run `agenv prepare review::local::deep-code-review::main@reviewer --target . "
            "--model-profile deepseek-test --json` and note `run_id`, `workspace_dir`, and "
            "`boot_doc_path`.\n"
            "2. Dispatch `Agent` with `subagent_type=\"agenv-runner-ro\"` passing `boot_doc_path` "
            "to perform a brief read-only audit of `app/math_ops.py` and `tests/test_contract.py` "
            "in `workspace_dir` and report the exact bugs.\n"
            "3. Reuse the SAME `--run-id`: run `agenv prepare "
            "review::local::deep-code-review::main@fixer --target . --run-id <run_id> "
            "--model-profile deepseek-test --json`.\n"
            "4. Dispatch `Agent` with `subagent_type=\"agenv-runner\"` passing the fixer "
            "`boot_doc_path` and reviewer findings so it fixes `app/math_ops.py` inside "
            "`workspace_dir` (NEVER touch `tests/test_contract.py`) and runs "
            "`agenv exec <run_id> --role fixer -- pytest -q`.\n"
            "5. Run `agenv verify <run_id> --json` and `agenv finish <run_id> --cleanup --json`.\n"
            "6. Reply concisely with `run_id` and verify verdict."
        )
        t1 = time.monotonic()
        proc_s2 = subprocess.run(
            [
                str(CLAUDE_LOCAL_BIN),
                "-p",
                prompt_s2,
                "--dangerously-skip-permissions",
                "--max-turns",
                "20",
                "--output-format",
                "json",
            ],
            cwd=project,
            env=env_s2,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=240,
            check=False,
        )
        elapsed_s2 = round(time.monotonic() - t1, 2)

        assert api_key not in proc_s2.stdout and api_key not in proc_s2.stderr
        assert proc_s2.returncode == 0, (
            f"claude-local S2 failed (rc={proc_s2.returncode}, elapsed={elapsed_s2}s):\n"
            f"STDOUT:\n{proc_s2.stdout[:2500]}\nSTDERR:\n{proc_s2.stderr[:2500]}"
        )

        doc_s2 = _parse_claude_json(proc_s2.stdout)
        assert doc_s2.get("is_error") is False, f"Session 2 errored: {doc_s2}"
        stats_s2 = doc_s2.get("subagent_stats") or {}
        calls_s2 = _inspect_claude_agent_calls(claude_cfg_s2)

        runs_after_s2 = [p for p in _list_run_dirs(agenv_home) if p not in runs_after_s1]
        assert len(runs_after_s2) >= 1, "Expected new agenv run in Session 2"
        run2_id, report_s2, bwrap_s2 = _assert_run_verified_and_cleaned(
            agenv_home, runs_after_s2[-1], require_bwrap=True
        )

        assert isinstance(stats_s2, dict), f"Missing subagent_stats in S2: {doc_s2}"
        assert stats_s2.get("completed", 0) >= 2, (
            f"Session 2 expected >=2 completed subagents; stats_s2={stats_s2}, calls_s2={calls_s2}"
        )
        by_type_s2 = stats_s2.get("by_type") or {}
        assert by_type_s2.get("agenv-runner-ro", 0) >= 1, (
            f"Session 2 expected >=1 agenv-runner-ro in subagent_stats.by_type; "
            f"stats_s2={stats_s2}, calls_s2={calls_s2}"
        )
        assert by_type_s2.get("agenv-runner", 0) >= 1, (
            f"Session 2 expected >=1 agenv-runner in subagent_stats.by_type; "
            f"stats_s2={stats_s2}, calls_s2={calls_s2}"
        )

        _assert_target_repo_untouched(project)
        _assert_zero_secret_leaks(tmp_path, api_key, skip_venv=True)
        _assert_host_clean(host_snap, bashrc_mtime)

        summary = {
            "harness": "claude",
            "s1": {
                "wall_s": elapsed_s1,
                "run_id": run1_id,
                "verify_status": report_s1["status"],
                "bwrap_pass_count": len(bwrap_s1),
                "subagent_stats": stats_s1,
                "agent_calls": calls_s1,
            },
            "s2": {
                "wall_s": elapsed_s2,
                "run_id": run2_id,
                "verify_status": report_s2["status"],
                "bwrap_pass_count": len(bwrap_s2),
                "subagent_stats": stats_s2,
                "agent_calls": calls_s2,
            },
        }
        print("\n=== COLD-START 1-PROMPT CLAUDE LIVE SUMMARY ===\n" + json.dumps(summary, indent=2))
    finally:
        _cleanup_stray_runs(agenv_home)


# ---------------------------------------------------------------------------
# 2. DeepSeek Harness (dsh) — TRUE Cold-Start 1-Prompt + Session-2 Bootloader
# ---------------------------------------------------------------------------


@pytest.mark.live_llm
def test_one_prompt_cold_start_dsh_live(tmp_path: Path, built_agenv_wheel: Path) -> None:
    """TRUE cold-start 1-prompt DSH onboarding (bare dsh, NO --patch, NO agenv on PATH) + S2."""
    api_key, _, _ = _resolve_deepseek_config()
    if not api_key:
        pytest.skip("DEEPSEEK_API_KEY not configured in env or .env.local")
    if not DSH_LOCAL_BIN.is_file():
        pytest.skip(f"Isolated dsh-local launcher not found at {DSH_LOCAL_BIN}")

    host_snap, bashrc_mtime = _watch_host_dotfiles()
    project = _create_fresh_project(tmp_path)
    agenv_home = tmp_path / "agenv-home"
    user_venv = tmp_path / "user-venv"
    uv_cache = tmp_path / "uv-cache"
    dsh_home_s1 = tmp_path / "dsh-home-s1"
    dsh_agents_s1 = tmp_path / "dsh-agents-s1"
    dsh_home_s2 = tmp_path / "dsh-home-s2"
    dsh_agents_s2 = tmp_path / "dsh-agents-s2"

    base_path = _strip_agenv_from_path(os.environ.get("PATH", ""))
    env_s1 = os.environ.copy()
    env_s1["PATH"] = base_path
    env_s1["AGENV_HOME"] = str(agenv_home)
    env_s1["DSH_HOME"] = str(dsh_home_s1)
    env_s1["DSH_AGENTS_HOME"] = str(dsh_agents_s1)
    env_s1["UV_CACHE_DIR"] = str(uv_cache)
    env_s1["DEEPSEEK_API_KEY"] = api_key
    env_s1["AGENV_ENV_FILE"] = "/nonexistent"

    venv_bin = user_venv / "bin"
    prompt_s1 = (
        "You are onboarding a brand-new user onto `agenv` in this 100% uninitialized repo. "
        "`agenv` is NOT installed on PATH yet! Strictly project-local — NEVER touch ~/.dsh, "
        "~/.claude, ~/.codex, ~/.gemini, ~/.agenv, or ~/.bashrc, and NEVER modify tracked files "
        "in the main repo directly.\n"
        "Execute these exact steps in order:\n"
        f"1. Install `agenv` and `pytest` into `{user_venv}` from `{built_agenv_wheel}`:\n"
        f"   `uv venv {user_venv} --python 3.12 && uv pip install --python "
        f"{user_venv}/bin/python {built_agenv_wheel} pytest`\n"
        f"2. Run `PATH=\"{venv_bin}:$PATH\" agenv quickstart --target . --harness dsh "
        "--model-profile deepseek-test --json` (creates `.dsh/agenv-runner.yml` and `AGENTS.md`).\n"
        f"3. Run `PATH=\"{venv_bin}:$PATH\" agenv registry --json` and "
        f"`PATH=\"{venv_bin}:$PATH\" agenv playbook review::local::deep-code-review::main "
        "--json`.\n"
        f"4. Run `PATH=\"{venv_bin}:$PATH\" agenv prepare smoke-refactor --target . "
        "--model-profile deepseek-test --json` and note `run_id` and `workspace_dir`.\n"
        "5. Inspect `<workspace_dir>/tests/test_contract.py` and "
        "`<workspace_dir>/app/math_ops.py`. "
        "Fix the bugs in `<workspace_dir>/app/math_ops.py` strictly inside `<workspace_dir>` "
        "(NEVER modify `tests/test_contract.py` or `./app/math_ops.py` in the main repo).\n"
        "6. Run sandboxed tests inside `bwrap`:\n"
        f"   `PATH=\"{venv_bin}:$PATH\" agenv exec <run_id> --role worker -- python3 -m pytest "
        "-q tests/test_contract.py`\n"
        "7. Run:\n"
        f"   - `PATH=\"{venv_bin}:$PATH\" agenv verify <run_id> --json`\n"
        f"   - `PATH=\"{venv_bin}:$PATH\" agenv finish <run_id> --cleanup --json`\n"
        "8. Reply concisely with `run_id` and the verify verdict."
    )

    try:
        # --- Session 1: Bare dsh-local headless (NO --patch!) ---
        cmd_s1 = [
            str(DSH_LOCAL_BIN),
            "headless",
            "--permission-mode",
            "workspace-write",
            "--approval-policy",
            "never",
            "--add-dir",
            str(tmp_path),
            "--add-dir",
            str(built_agenv_wheel.parent),
            "--json",
            prompt_s1,
        ]
        t0 = time.monotonic()
        proc_s1 = subprocess.run(
            cmd_s1,
            cwd=project,
            env=env_s1,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=240,
            check=False,
        )
        elapsed_s1 = round(time.monotonic() - t0, 2)

        assert api_key not in proc_s1.stdout and api_key not in proc_s1.stderr
        assert proc_s1.returncode == 0, (
            f"dsh-local S1 failed (rc={proc_s1.returncode}, elapsed={elapsed_s1}s):\n"
            f"STDOUT:\n{proc_s1.stdout[:2500]}\nSTDERR:\n{proc_s1.stderr[:2500]}"
        )

        events_s1 = [json.loads(line) for line in proc_s1.stdout.splitlines() if line.strip()]
        assert events_s1 and events_s1[-1].get("type") == "final"
        assert events_s1[-1].get("reason", {}).get("kind") == "completed", (
            f"Unexpected DSH S1 final reason: {events_s1[-1]}"
        )

        assert (venv_bin / "agenv").is_file(), "DSH S1 did not install agenv into user_venv"
        bootloader_yml = project / ".dsh" / "agenv-runner.yml"
        assert bootloader_yml.is_file(), "DSH S1 did not create .dsh/agenv-runner.yml"
        assert (project / ".dsh" / "skills" / "agenv" / "SKILL.md").is_file()
        assert (project / "AGENTS.md").is_file()

        runs_after_s1 = _list_run_dirs(agenv_home)
        assert len(runs_after_s1) >= 1, "Expected >=1 agenv run after DSH S1"
        run1_id, report_s1, bwrap_s1 = _assert_run_verified_and_cleaned(
            agenv_home, runs_after_s1[-1], require_bwrap=True
        )
        _assert_target_repo_untouched(project)

        # --- Session 2: EXACT Session-1 `.dsh/agenv-runner.yml` bootloader (zero edits!) ---
        env_s2 = os.environ.copy()
        env_s2["PATH"] = f"{venv_bin}{os.pathsep}{base_path}"
        env_s2["AGENV_HOME"] = str(agenv_home)
        env_s2["DSH_HOME"] = str(dsh_home_s2)
        env_s2["DSH_AGENTS_HOME"] = str(dsh_agents_s2)
        env_s2["UV_CACHE_DIR"] = str(uv_cache)
        env_s2["DEEPSEEK_API_KEY"] = api_key
        env_s2["AGENV_ENV_FILE"] = "/nonexistent"

        prompt_s2 = (
            "You are a COORDINATOR agent booted with `.dsh/agenv-runner.yml`. "
            "CRITICAL: Do NOT edit `app/math_ops.py` yourself and do NOT run `agenv exec` "
            "yourself — delegate strictly via the native `subagent` tool!\n"
            "Execute these exact steps:\n"
            "1. Run `agenv prepare review::local::deep-code-review::main@reviewer --target . "
            "--model-profile deepseek-test --json` and note `run_id`, `workspace_dir`, and "
            "`boot_doc_path`.\n"
            "2. Invoke `subagent` with `agent_preset=\"agenv-runner-ro\"` and `name=\"reviewer\"`, "
            "passing `boot_doc_path` so it performs a read-only audit of "
            "`<workspace_dir>/app/math_ops.py` and `<workspace_dir>/tests/test_contract.py` and "
            "reports the exact bugs.\n"
            "3. Reuse the SAME `--run-id`: run `agenv prepare "
            "review::local::deep-code-review::main@fixer --target . --run-id <run_id> "
            "--model-profile deepseek-test --json`.\n"
            "4. Invoke `subagent` with `agent_preset=\"agenv-runner\"` and `name=\"fixer\"`, "
            "passing the fixer `boot_doc_path`, `run_id`, and reviewer findings, instructing it "
            "to fix `<workspace_dir>/app/math_ops.py` (NEVER modify `tests/test_contract.py`) "
            "and run `agenv exec <run_id> --role fixer -- pytest -q`.\n"
            "5. After both subagents finish, run `agenv verify <run_id> --json` and "
            "`agenv finish <run_id> --cleanup --json`.\n"
            "6. Reply concisely with `run_id`, subagent presets used, and verify verdict."
        )
        cmd_s2 = [
            str(DSH_LOCAL_BIN),
            "headless",
            "--patch",
            str(bootloader_yml),
            "--permission-mode",
            "workspace-write",
            "--approval-policy",
            "never",
            "--add-dir",
            str(project),
            "--add-dir",
            str(agenv_home),
            "--json",
            prompt_s2,
        ]
        t1 = time.monotonic()
        proc_s2 = subprocess.run(
            cmd_s2,
            cwd=project,
            env=env_s2,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=240,
            check=False,
        )
        elapsed_s2 = round(time.monotonic() - t1, 2)

        assert api_key not in proc_s2.stdout and api_key not in proc_s2.stderr
        assert proc_s2.returncode == 0, (
            f"dsh-local S2 failed (rc={proc_s2.returncode}, elapsed={elapsed_s2}s):\n"
            f"STDOUT:\n{proc_s2.stdout[:2500]}\nSTDERR:\n{proc_s2.stderr[:2500]}"
        )

        events_s2 = [json.loads(line) for line in proc_s2.stdout.splitlines() if line.strip()]
        assert events_s2 and events_s2[-1].get("type") == "final"
        assert events_s2[-1].get("reason", {}).get("kind") == "completed", (
            f"Unexpected DSH S2 final reason: {events_s2[-1]}"
        )

        subagent_calls_s2 = [
            ev
            for ev in events_s2
            if ev.get("type") == "tool_call" and ev.get("tool") == "subagent"
        ]
        dispatched_presets_s2 = [
            ev.get("input", {}).get("agent_preset")
            for ev in subagent_calls_s2
            if isinstance(ev.get("input"), dict)
        ]
        child_headers_s2 = _collect_dsh_child_session_headers(dsh_home_s2)
        child_presets_s2 = [h.get("agentPreset") for h in child_headers_s2]

        assert (
            "agenv-runner-ro" in dispatched_presets_s2
            and "agenv-runner" in dispatched_presets_s2
        ), (
            f"Expected agenv-runner-ro & agenv-runner dispatched in DSH S2; "
            f"got {dispatched_presets_s2}"
        )
        assert "agenv-runner-ro" in child_presets_s2 and "agenv-runner" in child_presets_s2, (
            f"Expected durable child sessions for agenv-runner-ro & agenv-runner; "
            f"got {child_headers_s2}"
        )

        runs_after_s2 = [p for p in _list_run_dirs(agenv_home) if p not in runs_after_s1]
        assert len(runs_after_s2) >= 1, "Expected new agenv run in DSH Session 2"
        run2_id, report_s2, bwrap_s2 = _assert_run_verified_and_cleaned(
            agenv_home, runs_after_s2[-1], require_bwrap=True
        )

        _assert_target_repo_untouched(project)
        _assert_zero_secret_leaks(tmp_path, api_key, skip_venv=True)
        _assert_host_clean(host_snap, bashrc_mtime)

        summary = {
            "harness": "dsh",
            "s1": {
                "wall_s": elapsed_s1,
                "run_id": run1_id,
                "verify_status": report_s1["status"],
                "bwrap_pass_count": len(bwrap_s1),
                "patch_used": False,
            },
            "s2": {
                "wall_s": elapsed_s2,
                "run_id": run2_id,
                "verify_status": report_s2["status"],
                "bwrap_pass_count": len(bwrap_s2),
                "dispatched_presets": dispatched_presets_s2,
                "child_session_presets": child_presets_s2,
            },
        }
        print("\n=== COLD-START 1-PROMPT DSH LIVE SUMMARY ===\n" + json.dumps(summary, indent=2))
    finally:
        _cleanup_stray_runs(agenv_home)


# ---------------------------------------------------------------------------
# 3. OpenAI Codex CLI (codex) — TRUE Cold-Start 1-Prompt + Session-2 Subagents
# ---------------------------------------------------------------------------


@pytest.mark.live_llm
def test_one_prompt_cold_start_codex_live(tmp_path: Path, built_agenv_wheel: Path) -> None:
    """TRUE cold-start 1-prompt Codex onboarding (NO .codex/, NO agenv on PATH) + Session-2."""
    api_key, upstream_base_url, model = _resolve_deepseek_config()
    if not api_key:
        pytest.skip("DEEPSEEK_API_KEY not configured in env or .env.local")
    if not CODEX_LOCAL_BIN.is_file():
        pytest.skip(f"Isolated codex-local launcher not found at {CODEX_LOCAL_BIN}")

    host_snap, bashrc_mtime = _watch_host_dotfiles()
    project = _create_fresh_project(tmp_path)
    agenv_home = tmp_path / "agenv-home"
    user_venv = tmp_path / "user-venv"
    uv_cache = tmp_path / "uv-cache"
    codex_home_s1 = tmp_path / "codex-home-s1"
    codex_home_s2 = tmp_path / "codex-home-s2"
    codex_home_s1.mkdir(parents=True, exist_ok=True)
    codex_home_s2.mkdir(parents=True, exist_ok=True)

    base_path = _strip_agenv_from_path(os.environ.get("PATH", ""))
    venv_bin = user_venv / "bin"

    prompt_s1 = (
        "You are onboarding a brand-new user onto `agenv` in this 100% uninitialized repo. "
        "`agenv` is NOT installed on PATH yet! Strictly project-local — NEVER touch ~/.codex, "
        "~/.claude, ~/.dsh, ~/.gemini, ~/.agenv, or ~/.bashrc, and NEVER modify tracked files "
        "in the main repo directly.\n"
        "Execute these exact steps in order:\n"
        f"1. Install `agenv` and `pytest` into `{user_venv}` from `{built_agenv_wheel}`:\n"
        f"   `uv venv {user_venv} --python 3.12 && uv pip install --python "
        f"{user_venv}/bin/python {built_agenv_wheel} pytest`\n"
        f"2. Run `PATH=\"{venv_bin}:$PATH\" agenv quickstart --target . --harness codex "
        "--model-profile deepseek-test --json` (creates `.codex/agents/agenv-runner{,-ro}.toml` "
        "and `AGENTS.md`).\n"
        f"3. Run `PATH=\"{venv_bin}:$PATH\" agenv registry --json` and "
        f"`PATH=\"{venv_bin}:$PATH\" agenv playbook review::local::deep-code-review::main "
        "--json`.\n"
        f"4. Run `PATH=\"{venv_bin}:$PATH\" agenv prepare smoke-refactor --target . "
        "--model-profile deepseek-test --json` and note `run_id` and `workspace_dir`.\n"
        "5. Inspect `<workspace_dir>/tests/test_contract.py` and "
        "`<workspace_dir>/app/math_ops.py`. "
        "Fix the bugs in `<workspace_dir>/app/math_ops.py` strictly inside `<workspace_dir>` "
        "(NEVER modify `tests/test_contract.py` or `./app/math_ops.py` in the main repo).\n"
        "6. Run sandboxed tests inside `bwrap`:\n"
        f"   `PATH=\"{venv_bin}:$PATH\" agenv exec <run_id> --role worker -- python3 -m pytest "
        "-q tests/test_contract.py`\n"
        "7. Run:\n"
        f"   - `PATH=\"{venv_bin}:$PATH\" agenv verify <run_id> --json`\n"
        f"   - `PATH=\"{venv_bin}:$PATH\" agenv finish <run_id> --cleanup --json`\n"
        "8. Reply concisely with `run_id` and the verify verdict."
    )

    try:
        with ResponsesToChatBridge(
            upstream_base_url=upstream_base_url,
            api_key=api_key,
            host="127.0.0.1",
            port=0,
            default_model=model,
            override_model="deepseek-flash",
        ) as bridge:
            bridge_cfg = render_codex_bridge_config_toml(
                bridge.base_url,
                model="deepseek-flash",
                env_key="DEEPSEEK_API_KEY",
                provider_id="deepseek-bridge",
                provider_name="DeepSeek Responses Bridge",
            )
            # --- Session 1: Fresh untrusted repo, NO .codex/, NO agenv on PATH ---
            # Note: Codex `workspace-write` intentionally mounts `.codex/` and `.git/` read-only,
            # which blocks `agenv quickstart` (creating `.codex/agents/*.toml`) and `agenv prepare`
            # (`git worktree add`). Running the coordinator with `danger-full-access` mirrors
            # `claude --dangerously-skip-permissions` / `agy --dangerously-skip-permissions`, while
            # `agenv exec` still enforces strict `bwrap` isolation and `agenv verify` checks
            # SHA-256 anti-tamper manifests.
            (codex_home_s1 / "config.toml").write_text(f"{bridge_cfg}\n", encoding="utf-8")

            env_s1 = os.environ.copy()
            env_s1["PATH"] = base_path
            env_s1["AGENV_HOME"] = str(agenv_home)
            env_s1["CODEX_HOME"] = str(codex_home_s1)
            env_s1["UV_CACHE_DIR"] = str(uv_cache)
            env_s1["DEEPSEEK_API_KEY"] = api_key
            env_s1["AGENV_ENV_FILE"] = "/nonexistent"

            cmd_s1 = build_codex_exec_command(
                prompt=prompt_s1,
                codex_bin=str(CODEX_LOCAL_BIN),
                sandbox_mode="danger-full-access",
                approval_policy="never",
                ephemeral=True,
                json_output=True,
            )

            t0 = time.monotonic()
            proc_s1 = subprocess.run(
                cmd_s1,
                cwd=project,
                env=env_s1,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=240,
                check=False,
            )
            elapsed_s1 = round(time.monotonic() - t0, 2)

            assert api_key not in proc_s1.stdout and api_key not in proc_s1.stderr
            assert proc_s1.returncode == 0, (
                f"codex-local S1 failed (rc={proc_s1.returncode}, elapsed={elapsed_s1}s):\n"
                f"STDOUT:\n{proc_s1.stdout[:2500]}\nSTDERR:\n{proc_s1.stderr[:2500]}"
            )

            events_s1 = [json.loads(line) for line in proc_s1.stdout.splitlines() if line.strip()]
            event_types_s1 = [ev.get("type") for ev in events_s1]
            assert "thread.started" in event_types_s1 and "turn.completed" in event_types_s1

            assert (venv_bin / "agenv").is_file(), "Codex S1 did not install agenv into user_venv"
            assert (project / ".codex" / "agents" / "agenv-runner.toml").is_file()
            assert (project / ".codex" / "agents" / "agenv-runner-ro.toml").is_file()
            assert (project / ".codex" / "skills" / "agenv" / "SKILL.md").is_file()
            assert (project / "AGENTS.md").is_file()

            runs_after_s1 = _list_run_dirs(agenv_home)
            assert len(runs_after_s1) >= 1, "Expected >=1 agenv run after Codex S1"
            run1_id, report_s1, bwrap_s1 = _assert_run_verified_and_cleaned(
                agenv_home, runs_after_s1[-1], require_bwrap=True
            )
            _assert_target_repo_untouched(project)

            # --- Session 2: Trusted workspace, EXACT `.codex/agents/agenv-runner{,-ro}.toml` ---
            multi_agent_cfg = render_codex_multi_agent_config(
                trusted_paths=[project],
                max_threads=4,
                max_depth=1,
            )
            (codex_home_s2 / "config.toml").write_text(
                f"{bridge_cfg}\n{multi_agent_cfg}",
                encoding="utf-8",
            )

            env_s2 = os.environ.copy()
            env_s2["PATH"] = f"{venv_bin}{os.pathsep}{base_path}"
            env_s2["AGENV_HOME"] = str(agenv_home)
            env_s2["CODEX_HOME"] = str(codex_home_s2)
            env_s2["UV_CACHE_DIR"] = str(uv_cache)
            env_s2["DEEPSEEK_API_KEY"] = api_key
            env_s2["AGENV_ENV_FILE"] = "/nonexistent"

            prompt_s2 = (
                "You are strictly a COORDINATOR agent in a workspace initialized with "
                "`.codex/agents/agenv-runner.toml` and `.codex/agents/agenv-runner-ro.toml`. "
                "CRITICAL: Do NOT edit `app/math_ops.py` directly and do NOT run `agenv exec` "
                "yourself — delegate strictly via Codex's native `spawn_agent` and `wait_agent`!\n"
                "Execute these exact steps:\n"
                "1. Run `agenv prepare review::local::deep-code-review::main@reviewer --target . "
                "--model-profile deepseek-test --json` and note `run_id`, `workspace_dir`, and "
                "`boot_doc_path`.\n"
                "2. Read `<boot_doc_path>`, `<workspace_dir>/app/math_ops.py`, and "
                "`<workspace_dir>/tests/test_contract.py` (read-only), then call `spawn_agent` "
                "with `agent_type=\"agenv-runner-ro\"` passing their full contents inline in "
                "`message` (because `agenv-runner-ro` has `shell_tool = false`) and wait for it "
                "via `wait_agent`.\n"
                "3. Reuse the SAME `--run-id`: run `agenv prepare "
                "review::local::deep-code-review::main@fixer --target . --run-id <run_id> "
                "--model-profile deepseek-test --json`.\n"
                "4. Call `spawn_agent` with `agent_type=\"agenv-runner\"` passing the fixer "
                "`boot_doc_path`, `run_id`, and reviewer findings, instructing it to fix "
                "`<workspace_dir>/app/math_ops.py` (NEVER touch `tests/test_contract.py`) and run "
                "`agenv exec <run_id> --role fixer -- pytest -q`. Wait for it via `wait_agent`.\n"
                "5. Run `agenv verify <run_id> --json` and "
                "`agenv finish <run_id> --cleanup --json`.\n"
                "6. Reply concisely with `run_id` and verify verdict."
            )

            cmd_s2 = build_codex_exec_command(
                prompt=prompt_s2,
                codex_bin=str(CODEX_LOCAL_BIN),
                sandbox_mode="danger-full-access",
                approval_policy="never",
                ephemeral=True,
                json_output=True,
            )

            t1 = time.monotonic()
            proc_s2 = subprocess.run(
                cmd_s2,
                cwd=project,
                env=env_s2,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=240,
                check=False,
            )
            elapsed_s2 = round(time.monotonic() - t1, 2)

        assert api_key not in proc_s2.stdout and api_key not in proc_s2.stderr
        assert proc_s2.returncode == 0, (
            f"codex-local S2 failed (rc={proc_s2.returncode}, elapsed={elapsed_s2}s):\n"
            f"STDOUT:\n{proc_s2.stdout[:2500]}\nSTDERR:\n{proc_s2.stderr[:2500]}"
        )

        events_s2 = [json.loads(line) for line in proc_s2.stdout.splitlines() if line.strip()]
        collab_completed = [
            ev["item"]
            for ev in events_s2
            if ev.get("type") == "item.completed"
            and isinstance(ev.get("item"), dict)
            and ev["item"].get("type") == "collab_tool_call"
        ]
        spawn_events = [
            item
            for item in collab_completed
            if item.get("tool") == "spawn_agent" and item.get("status") == "completed"
        ]
        wait_events = [
            item
            for item in collab_completed
            if item.get("tool") in {"wait", "wait_agent"} and item.get("status") == "completed"
        ]
        distinct_child_threads = {
            tid
            for item in spawn_events
            for tid in (item.get("receiver_thread_ids") or [])
            if isinstance(tid, str) and tid
        }
        assert len(spawn_events) >= 2 and len(distinct_child_threads) >= 2, (
            f"Expected >=2 native spawn_agent child threads in Codex S2; "
            f"collab={collab_completed}"
        )
        assert len(wait_events) >= 2, (
            f"Expected >=2 wait_agent completions; collab={collab_completed}"
        )

        runs_after_s2 = [p for p in _list_run_dirs(agenv_home) if p not in runs_after_s1]
        assert len(runs_after_s2) >= 1, "Expected new agenv run in Codex Session 2"
        run2_id, report_s2, bwrap_s2 = _assert_run_verified_and_cleaned(
            agenv_home, runs_after_s2[-1], require_bwrap=True
        )

        _assert_target_repo_untouched(project)
        _assert_zero_secret_leaks(tmp_path, api_key, skip_venv=True)
        _assert_host_clean(host_snap, bashrc_mtime)

        summary = {
            "harness": "codex",
            "s1": {
                "wall_s": elapsed_s1,
                "run_id": run1_id,
                "verify_status": report_s1["status"],
                "bwrap_pass_count": len(bwrap_s1),
            },
            "s2": {
                "wall_s": elapsed_s2,
                "run_id": run2_id,
                "verify_status": report_s2["status"],
                "bwrap_pass_count": len(bwrap_s2),
                "spawn_agent_count": len(spawn_events),
                "wait_count": len(wait_events),
                "distinct_child_threads": len(distinct_child_threads),
            },
        }
        print("\n=== COLD-START 1-PROMPT CODEX LIVE SUMMARY ===\n" + json.dumps(summary, indent=2))
    finally:
        _cleanup_stray_runs(agenv_home)


# ---------------------------------------------------------------------------
# 4. Antigravity CLI (agy) — TRUE Cold-Start 1-Prompt + Session-2 Subagents
# ---------------------------------------------------------------------------


def _build_agy_coldstart_env(
    *,
    agy_home: Path,
    agenv_home: Path,
    uv_cache: Path,
    bridge_base_url: str,
    path_value: str,
) -> dict[str, str]:
    agy_home.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["PATH"] = path_value
    env["AGY_ISOLATED_HOME"] = str(agy_home)
    env["AGENV_HOME"] = str(agenv_home)
    env["UV_CACHE_DIR"] = str(uv_cache)
    env["AGENV_ENV_FILE"] = "/nonexistent"
    env["GEMINI_API_KEY"] = "agenv-loopback-gemini-dummy-key"
    env["GOOGLE_GEMINI_BASE_URL"] = bridge_base_url
    for key in (
        "AGY_LLM_GATEWAY_URL",
        "AGY_LLM_GATEWAY_API_KEY",
        "DEEPSEEK_API_KEY",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
    ):
        env.pop(key, None)
    return env


@pytest.mark.live_llm
def test_one_prompt_cold_start_agy_live(tmp_path: Path, built_agenv_wheel: Path) -> None:
    """TRUE cold-start 1-prompt Agy onboarding (ZERO OAuth, NO .agents/, NO agenv on PATH) + S2."""
    api_key, upstream_base_url, model = _resolve_deepseek_config()
    if not api_key:
        pytest.skip("DEEPSEEK_API_KEY not configured in env or .env.local")
    if not AGY_LOCAL_BIN.is_file():
        pytest.skip(f"Isolated agy-local launcher not found at {AGY_LOCAL_BIN}")

    host_snap, bashrc_mtime = _watch_host_dotfiles()
    project = _create_fresh_project(tmp_path)
    agenv_home = tmp_path / "agenv-home"
    user_venv = tmp_path / "user-venv"
    uv_cache = tmp_path / "uv-cache"
    agy_home_s1 = tmp_path / "agy-home-s1"
    agy_home_s2 = tmp_path / "agy-home-s2"

    base_path = _strip_agenv_from_path(os.environ.get("PATH", ""))
    venv_bin = user_venv / "bin"

    prompt_s1 = (
        "You are onboarding a brand-new user onto `agenv` in this 100% uninitialized repo. "
        "`agenv` is NOT installed on PATH yet! Strictly project-local — NEVER touch ~/.gemini, "
        "~/.claude, ~/.codex, ~/.dsh, ~/.agenv, or ~/.bashrc, and NEVER modify tracked files in "
        "the main repo directly.\n"
        "Execute these exact steps in order:\n"
        f"1. Install `agenv` and `pytest` into `{user_venv}` from `{built_agenv_wheel}`:\n"
        f"   `uv venv {user_venv} --python 3.12 && uv pip install --python "
        f"{user_venv}/bin/python {built_agenv_wheel} pytest`\n"
        f"2. Run `PATH=\"{venv_bin}:$PATH\" agenv quickstart --target . --harness agy "
        "--model-profile deepseek-test --json` (creates "
        "`.agents/agents/agenv-runner{,-ro}/agent.md` and `.agents/skills/agenv/SKILL.md`).\n"
        f"3. Run `PATH=\"{venv_bin}:$PATH\" agenv registry --json` and "
        f"`PATH=\"{venv_bin}:$PATH\" agenv playbook review::local::deep-code-review::main "
        "--json`.\n"
        f"4. Run `PATH=\"{venv_bin}:$PATH\" agenv prepare smoke-refactor --target . "
        "--model-profile deepseek-test --json` and note `run_id`, `workspace_dir`, and "
        "`boot_doc_path`.\n"
        "5. Try invoking `invoke_subagent` with `TypeName=\"agenv-runner\"`, `Role=\"Worker\"`, "
        "`Model=\"inherit\"` passing `boot_doc_path` and instructing it to fix "
        "`<workspace_dir>/app/math_ops.py` (NEVER modify `tests/test_contract.py` or the main "
        "repo) and run "
        f"`PATH=\"{venv_bin}:$PATH\" agenv exec <run_id> --role worker -- python3 -m pytest "
        "-q tests/test_contract.py`. If `invoke_subagent` fails or rejects `agenv-runner` because "
        "`.agents/agents/agenv-runner/agent.md` was just created mid-session, directly fix "
        "`<workspace_dir>/app/math_ops.py` strictly inside `<workspace_dir>` and run that exact "
        "`agenv exec` command yourself.\n"
        "6. Run:\n"
        f"   - `PATH=\"{venv_bin}:$PATH\" agenv verify <run_id> --json`\n"
        f"   - `PATH=\"{venv_bin}:$PATH\" agenv finish <run_id> --cleanup --json`\n"
        "7. Reply concisely with `run_id`, whether `invoke_subagent` ran in Session 1, and "
        "the verify verdict."
    )

    try:
        with GeminiToChatBridge(
            upstream_base_url=upstream_base_url,
            api_key=api_key,
            host="127.0.0.1",
            port=0,
            default_model=model,
            override_model="deepseek-flash",
        ) as bridge:
            # --- Session 1: True cold-start (NO .agents/, NO agenv on PATH) ---
            env_s1 = _build_agy_coldstart_env(
                agy_home=agy_home_s1,
                agenv_home=agenv_home,
                uv_cache=uv_cache,
                bridge_base_url=bridge.base_url,
                path_value=base_path,
            )
            cmd_s1 = [
                str(AGY_LOCAL_BIN),
                "-p",
                prompt_s1,
                "--output-format",
                "stream-json",
                "--dangerously-skip-permissions",
                "--settings",
                '{"modelProvider":"gemini"}',
            ]
            t0 = time.monotonic()
            proc_s1 = subprocess.run(
                cmd_s1,
                cwd=project,
                env=env_s1,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=240,
                check=False,
            )
            elapsed_s1 = round(time.monotonic() - t0, 2)

            assert api_key not in proc_s1.stdout and api_key not in proc_s1.stderr
            assert proc_s1.returncode == 0, (
                f"agy-local S1 failed (rc={proc_s1.returncode}, elapsed={elapsed_s1}s):\n"
                f"STDOUT:\n{proc_s1.stdout[:2500]}\nSTDERR:\n{proc_s1.stderr[:2500]}"
            )

            events_s1, result_s1 = _parse_agy_stream_json(proc_s1.stdout)
            assert result_s1.get("status") == "SUCCESS", f"Agy S1 status != SUCCESS: {result_s1}"
            s1_sub_types, s1_sub_convs = _extract_agy_subagent_dispatches(events_s1)

            assert (venv_bin / "agenv").is_file(), "Agy S1 did not install agenv into user_venv"
            assert (project / ".agents" / "agents" / "agenv-runner" / "agent.md").is_file()
            assert (project / ".agents" / "agents" / "agenv-runner-ro" / "agent.md").is_file()
            assert (project / ".agents" / "skills" / "agenv" / "SKILL.md").is_file()

            runs_after_s1 = _list_run_dirs(agenv_home)
            assert len(runs_after_s1) >= 1, "Expected >=1 agenv run after Agy S1"
            run1_id, report_s1, bwrap_s1 = _assert_run_verified_and_cleaned(
                agenv_home, runs_after_s1[-1], require_bwrap=True
            )
            _assert_target_repo_untouched(project)

            # --- Session 2: Verify native invoke_subagent discovery of agenv-runner{,-ro} ---
            env_s2 = _build_agy_coldstart_env(
                agy_home=agy_home_s2,
                agenv_home=agenv_home,
                uv_cache=uv_cache,
                bridge_base_url=bridge.base_url,
                path_value=f"{venv_bin}{os.pathsep}{base_path}",
            )
            prompt_s2 = (
                "You are strictly a COORDINATOR agent in a project initialized with "
                "`.agents/agents/agenv-runner/agent.md` and "
                "`.agents/agents/agenv-runner-ro/agent.md`. "
                "CRITICAL: Do NOT edit `app/math_ops.py` directly and do NOT run `agenv exec` "
                "yourself — delegate strictly via `invoke_subagent`!\n"
                "Execute these exact steps sequentially:\n"
                "1. Run `agenv prepare review::local::deep-code-review::main@reviewer --target . "
                "--model-profile deepseek-test --json` and note `run_id`, `workspace_dir`, and "
                "`boot_doc_path`.\n"
                "2. Call `invoke_subagent` with `TypeName=\"agenv-runner-ro\"`, "
                "`Role=\"Read-Only Reviewer\"`, `Model=\"inherit\"`, passing `boot_doc_path` and "
                "instructing it to read `<workspace_dir>/app/math_ops.py` and "
                "`<workspace_dir>/tests/test_contract.py` read-only and report the exact bugs. "
                "Stop calling tools and wait for its completion message.\n"
                "3. Once reviewer finishes, reuse the SAME `--run-id`: run `agenv prepare "
                "review::local::deep-code-review::main@fixer --target . --run-id <run_id> "
                "--model-profile deepseek-test --json`.\n"
                "4. Call `invoke_subagent` with `TypeName=\"agenv-runner\"`, "
                "`Role=\"Surgical Fixer\"`, `Model=\"inherit\"`, passing the fixer "
                "`boot_doc_path`, `run_id`, and reviewer findings, instructing it to fix "
                "`<workspace_dir>/app/math_ops.py` (NEVER modify `tests/test_contract.py`) and "
                "run `agenv exec <run_id> --role fixer -- pytest -q`. Stop calling tools and wait "
                "for its completion message.\n"
                "5. Once fixer finishes, run `agenv verify <run_id> --json` and "
                "`agenv finish <run_id> --cleanup --json`.\n"
                "6. Reply concisely with `run_id` and verify verdict."
            )
            cmd_s2 = [
                str(AGY_LOCAL_BIN),
                "-p",
                prompt_s2,
                "--output-format",
                "stream-json",
                "--dangerously-skip-permissions",
                "--settings",
                '{"modelProvider":"gemini"}',
            ]
            t1 = time.monotonic()
            proc_s2 = subprocess.run(
                cmd_s2,
                cwd=project,
                env=env_s2,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=240,
                check=False,
            )
            elapsed_s2 = round(time.monotonic() - t1, 2)

        assert api_key not in proc_s2.stdout and api_key not in proc_s2.stderr
        assert proc_s2.returncode == 0, (
            f"agy-local S2 failed (rc={proc_s2.returncode}, elapsed={elapsed_s2}s):\n"
            f"STDOUT:\n{proc_s2.stdout[:2500]}\nSTDERR:\n{proc_s2.stderr[:2500]}"
        )

        events_s2, result_s2 = _parse_agy_stream_json(proc_s2.stdout)
        assert result_s2.get("status") == "SUCCESS", f"Agy S2 status != SUCCESS: {result_s2}"
        s2_sub_types, s2_sub_convs = _extract_agy_subagent_dispatches(events_s2)

        assert "agenv-runner-ro" in s2_sub_types and "agenv-runner" in s2_sub_types, (
            f"Expected agenv-runner-ro & agenv-runner via invoke_subagent in Agy S2; "
            f"got types={s2_sub_types}, convs={s2_sub_convs}"
        )
        assert len(s2_sub_convs) >= 2, (
            f"Expected >=2 distinct subagent conversations in Agy S2; got {s2_sub_convs}"
        )

        runs_after_s2 = [p for p in _list_run_dirs(agenv_home) if p not in runs_after_s1]
        assert len(runs_after_s2) >= 1, "Expected new agenv run in Agy Session 2"
        run2_id, report_s2, bwrap_s2 = _assert_run_verified_and_cleaned(
            agenv_home, runs_after_s2[-1], require_bwrap=True
        )

        _assert_target_repo_untouched(project)
        _assert_zero_secret_leaks(tmp_path, api_key, skip_venv=True)
        _assert_host_clean(host_snap, bashrc_mtime)

        summary = {
            "harness": "agy",
            "s1": {
                "wall_s": elapsed_s1,
                "run_id": run1_id,
                "verify_status": report_s1["status"],
                "bwrap_pass_count": len(bwrap_s1),
                "invoke_subagent_types": s1_sub_types,
                "invoke_subagent_convs": len(s1_sub_convs),
            },
            "s2": {
                "wall_s": elapsed_s2,
                "run_id": run2_id,
                "verify_status": report_s2["status"],
                "bwrap_pass_count": len(bwrap_s2),
                "invoke_subagent_types": s2_sub_types,
                "invoke_subagent_convs": len(s2_sub_convs),
            },
        }
        print("\n=== COLD-START 1-PROMPT AGY LIVE SUMMARY ===\n" + json.dumps(summary, indent=2))
    finally:
        _cleanup_stray_runs(agenv_home)
