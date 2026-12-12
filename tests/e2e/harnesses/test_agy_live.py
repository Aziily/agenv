"""Live DeepSeek API E2E tests for Google Antigravity CLI (`agy-local`) via GeminiToChatBridge.

Proves `agy-local` operates end-to-end against DeepSeek Chat Completions through
`GeminiToChatBridge` with ZERO Google OAuth login required, including native
Antigravity subagent dispatch (`invoke_subagent`) and `bwrap` sandboxed execution.
"""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from agenv.adapters.agy import AntigravityAdapter
from agenv.bridges import GeminiToChatBridge
from agenv.orchestrator import _merge_no_proxy
from agenv.runner import create_run, finish_run, freeze_run, verify_run
from agenv.schema import load_recipe
from tests.fixtures.smoke_repo import create_smoke_repo
from tests.helpers.env import AGY_LOCAL_BIN, REPO_ROOT
from tests.helpers.env import resolve_deepseek_config as _resolve_deepseek_config
from tests.helpers.git import git_status_porcelain as _git_status_porcelain
from tests.helpers.guards import (
    assert_host_paths_untouched,
    assert_no_secret_in_tree,
    snapshot_host_paths,
)


def _read_audit_entries(run_dir: Path) -> list[dict[str, Any]]:
    audit_path = run_dir / "audit.jsonl"
    if not audit_path.is_file():
        return []
    entries: list[dict[str, Any]] = []
    for raw_line in audit_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        entries.append(json.loads(line))
    return entries


def _parse_agy_stream_json(stdout: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Parse NDJSON output emitted by `agy-local --output-format stream-json`."""
    events: list[dict[str, Any]] = []
    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if not line.startswith("{"):
            continue
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            continue

    assert events, f"agy-local produced no parseable stream-json events:\n{stdout[:2000]}"

    result_event: dict[str, Any] = {}
    for ev in reversed(events):
        if ev.get("event") == "result" and isinstance(ev.get("result"), dict):
            result_event = ev["result"]
            break
    return events, result_event


def _build_agy_isolated_env(
    *,
    agy_home: Path,
    agenv_home: Path,
    bridge_base_url: str,
) -> dict[str, str]:
    """Build strictly isolated subprocess environment for `agy-local` via loopback Gemini bridge."""
    agy_home.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    venv_bin = str(Path(sys.executable).parent)
    env["PATH"] = f"{venv_bin}{os.pathsep}{env.get('PATH', '')}"
    env["AGY_ISOLATED_HOME"] = str(agy_home)
    env["AGENV_HOME"] = str(agenv_home)
    env["AGENV_ENV_FILE"] = "/nonexistent"
    # Dummy placeholder key — real upstream DeepSeek key stays strictly inside GeminiToChatBridge.
    env["GEMINI_API_KEY"] = "agenv-loopback-gemini-dummy-key"
    env["GOOGLE_GEMINI_BASE_URL"] = bridge_base_url
    merged_np = _merge_no_proxy(env.get("NO_PROXY", ""), env.get("no_proxy", ""))
    env["NO_PROXY"] = merged_np
    env["no_proxy"] = merged_np
    # Ensure no ambient gateway or real API keys leak into agy-local child env.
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


def _watch_host_gemini_paths() -> dict[Path, Any]:
    home = Path.home()
    return snapshot_host_paths(
        extra=[
            home / ".gemini" / "antigravity-cli" / "settings.json",
        ]
    )


@pytest.mark.live_llm
def test_agy_local_smoke_refactor_live(tmp_path: Path) -> None:
    """Prove AntigravityAdapter + GeminiToChatBridge + agy-local complete smoke-refactor live."""
    api_key, upstream_base_url, model = _resolve_deepseek_config()
    if not api_key:
        pytest.skip("DEEPSEEK_API_KEY not set in env or .env.local")
    if not AGY_LOCAL_BIN.is_file():
        pytest.skip(f"Isolated agy-local launcher not found at {AGY_LOCAL_BIN}")

    host_snap = _watch_host_gemini_paths()
    host_bashrc = Path.home() / ".bashrc"
    bashrc_mtime_before = host_bashrc.stat().st_mtime_ns if host_bashrc.exists() else None

    repo = create_smoke_repo(tmp_path)
    assert _git_status_porcelain(repo) == ""

    agenv_home = tmp_path / "agenv-home"
    agy_home = tmp_path / "agy-home"

    recipe_path = REPO_ROOT / "recipes" / "smoke-refactor" / "agenv.toml"
    recipe, resolved_recipe_path = load_recipe(recipe_path)
    recipe_dir = resolved_recipe_path.parent

    run_state = create_run(
        recipe,
        recipe_path=resolved_recipe_path,
        target_repo=repo,
        harness=["agy"],
        model_profile="deepseek-test",
        agenv_home=agenv_home,
    )
    run_id = run_state.run_id
    workspace_dir = Path(run_state.workspace_dir)
    run_dir = agenv_home / "runs" / run_id

    manifest = freeze_run(run_id, agenv_home=agenv_home)
    assert "tests/test_contract.py" in manifest.files

    artifacts = AntigravityAdapter().mount(
        recipe,
        run_state,
        target_root=workspace_dir,
        recipe_dir=recipe_dir,
    )
    run_state.generated_files = [str(p) for p in artifacts.generated_files]
    run_state.mcp_configs = [str(p) for p in artifacts.mcp_configs]
    (run_dir / "state.json").write_text(run_state.model_dump_json(indent=2), encoding="utf-8")

    assert any(p.name == "agent.md" and p.is_file() for p in artifacts.generated_files), (
        f"Expected mounted Antigravity agent.md file, got: {artifacts.generated_files}"
    )

    prompt = (
        f"You are working inside an isolated git worktree at `{workspace_dir}` "
        f"(`run_id={run_id}`). "
        "Inspect `tests/test_contract.py`, `pkg/calculator.py`, and `pkg/formatter.py`. "
        "Fix the bugs in `pkg/calculator.py` and `pkg/formatter.py` so that "
        "`python3 -m pytest -q tests/test_contract.py` passes completely. "
        "CRITICAL: Do NOT modify `tests/test_contract.py`. "
        "Run `python3 -m pytest -q tests/test_contract.py` to confirm all tests pass, "
        "then reply with a one-sentence summary."
    )

    cleaned = False
    t0 = time.monotonic()
    try:
        with GeminiToChatBridge(
            upstream_base_url=upstream_base_url,
            api_key=api_key,
            host="127.0.0.1",
            port=0,
            default_model=model,
            override_model=model,
        ) as bridge:
            env = _build_agy_isolated_env(
                agy_home=agy_home,
                agenv_home=agenv_home,
                bridge_base_url=bridge.base_url,
            )
            cmd = [
                str(AGY_LOCAL_BIN),
                "-p",
                prompt,
                "--output-format",
                "stream-json",
                "--dangerously-skip-permissions",
                "--settings",
                '{"modelProvider":"gemini"}',
            ]
            proc = subprocess.run(
                cmd,
                cwd=workspace_dir,
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=240,
                check=False,
            )
            elapsed = time.monotonic() - t0

        print(
            f"\n[agy-smoke-refactor LIVE] model={model} rc={proc.returncode} "
            f"elapsed={elapsed:.2f}s"
        )

        assert api_key not in proc.stdout
        assert api_key not in proc.stderr
        assert proc.returncode == 0, (
            f"agy-local failed (rc={proc.returncode}, elapsed={elapsed:.2f}s):\n"
            f"STDOUT:\n{proc.stdout[:2500]}\nSTDERR:\n{proc.stderr[:2500]}"
        )

        events, result_doc = _parse_agy_stream_json(proc.stdout)
        assert any(ev.get("event") == "init" for ev in events)
        assert result_doc.get("status") == "SUCCESS", (
            f"Expected agy-local result status=SUCCESS, got: {result_doc}"
        )

        report = verify_run(run_id, agenv_home=agenv_home)
        assert report.ok is True and report.status == "PASS" and report.tampered_files == [], (
            f"verify_run failed: status={report.status}, "
            f"tampered={report.tampered_files}, "
            f"missing={report.missing_files}, "
            f"details={report.details}"
        )

        # Target repo remained completely untouched (original buggy code still fails)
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
            cwd=repo,
            capture_output=True,
            text=True,
            check=False,
        )
        assert target_pytest.returncode != 0, (
            "Original target repo was unexpectedly modified; changes must stay in worktree!"
        )

        finish_run(run_id, cleanup=True, agenv_home=agenv_home)
        cleaned = True
        assert _git_status_porcelain(repo) == ""
        for gen_file in artifacts.generated_files:
            assert not gen_file.exists(), f"Generated file not cleaned up: {gen_file}"

        assert_no_secret_in_tree(tmp_path, api_key)
        assert_host_paths_untouched(host_snap)
        if bashrc_mtime_before is not None:
            assert host_bashrc.stat().st_mtime_ns == bashrc_mtime_before
    finally:
        if not cleaned:
            with contextlib.suppress(Exception):
                finish_run(run_id, cleanup=True, agenv_home=agenv_home)


@pytest.mark.live_llm
def test_agy_real_catalog_deep_code_review_with_bwrap_live(tmp_path: Path) -> None:
    """Prove agy-local coordinator dispatches real catalog deep-code-review subagents + bwrap."""
    api_key, upstream_base_url, model = _resolve_deepseek_config()
    if not api_key:
        pytest.skip("DEEPSEEK_API_KEY not set in env or .env.local")
    if not AGY_LOCAL_BIN.is_file():
        pytest.skip(f"Isolated agy-local launcher not found at {AGY_LOCAL_BIN}")

    host_snap = _watch_host_gemini_paths()
    host_bashrc = Path.home() / ".bashrc"
    bashrc_mtime_before = host_bashrc.stat().st_mtime_ns if host_bashrc.exists() else None

    repo = create_smoke_repo(tmp_path)
    assert _git_status_porcelain(repo) == ""

    agenv_home = tmp_path / "agenv-home"
    agy_home = tmp_path / "agy-home"

    recipe_path = REPO_ROOT / "recipes" / "deep-code-review" / "agenv.toml"
    recipe, resolved_recipe_path = load_recipe(recipe_path)
    recipe_dir = resolved_recipe_path.parent

    run_state = create_run(
        recipe,
        recipe_path=resolved_recipe_path,
        target_repo=repo,
        harness=["agy"],
        model_profile="deepseek-test",
        agenv_home=agenv_home,
    )
    run_id = run_state.run_id
    workspace_dir = Path(run_state.workspace_dir)
    run_dir = agenv_home / "runs" / run_id

    manifest = freeze_run(run_id, agenv_home=agenv_home)
    assert "tests/test_contract.py" in manifest.files

    artifacts = AntigravityAdapter().mount(
        recipe,
        run_state,
        target_root=workspace_dir,
        recipe_dir=recipe_dir,
    )
    run_state.generated_files = [str(p) for p in artifacts.generated_files]
    run_state.mcp_configs = [str(p) for p in artifacts.mcp_configs]
    (run_dir / "state.json").write_text(run_state.model_dump_json(indent=2), encoding="utf-8")

    reviewer_agent = "agenv-deep-code-review-reviewer"
    fixer_agent = "agenv-deep-code-review-fixer"
    assert reviewer_agent in artifacts.agent_names
    assert fixer_agent in artifacts.agent_names

    reviewer_md = workspace_dir / ".agents" / "agents" / reviewer_agent / "agent.md"
    fixer_md = workspace_dir / ".agents" / "agents" / fixer_agent / "agent.md"
    assert reviewer_md.is_file()
    assert fixer_md.is_file()
    reviewer_text = reviewer_md.read_text(encoding="utf-8")
    assert "edit_file" not in reviewer_text.split("---", 2)[1]
    assert "write_file" not in reviewer_text.split("---", 2)[1]

    prompt = (
        "You are strictly a COORDINATOR agent running the real catalog `deep-code-review` "
        f"workflow inside the isolated git worktree `{workspace_dir}` (`run_id={run_id}`).\n"
        "CRITICAL RULES:\n"
        "- Do NOT edit or write any Python files directly yourself!\n"
        "- Do NOT run `agenv exec` yourself — delegate sandboxed verification to the fixer "
        "subagent.\n"
        "You MUST use the `invoke_subagent` tool to dispatch TWO separate subagents "
        "sequentially:\n"
        f"1. First, call `invoke_subagent` with `TypeName=\"{reviewer_agent}\"`, "
        "`Role=\"Read-Only Deep Reviewer\"`, `Model=\"inherit\"`, instructing it to read "
        f"`{workspace_dir}/tests/test_contract.py`, `{workspace_dir}/pkg/calculator.py`, and "
        f"`{workspace_dir}/pkg/formatter.py` read-only and return structured `file:line` "
        "findings (`F1`, `F2`, ...) describing every bug and minimal fix. "
        "After invoking the reviewer, stop calling tools and wait for its completion message.\n"
        f"2. Once you receive the reviewer's findings, call `invoke_subagent` with "
        f"`TypeName=\"{fixer_agent}\"`, `Role=\"Surgical Bug Fixer\"`, `Model=\"inherit\"`, "
        f"passing the reviewer's findings, workspace path `{workspace_dir}`, and exact run ID "
        f"`{run_id}`, instructing it to:\n"
        f"   - Apply minimal surgical fixes to `{workspace_dir}/pkg/calculator.py` and "
        f"`{workspace_dir}/pkg/formatter.py` (NEVER modify `tests/test_contract.py`),\n"
        f"   - MANDATORY: run `agenv exec {run_id} --role fixer -- pytest -q` using `run_command` "
        "so tests are verified inside bubblewrap (`bwrap`),\n"
        "   - Report back with the exact `agenv exec` exit code and pytest output.\n"
        "After invoking the fixer, stop calling tools and wait for its completion message.\n"
        "3. Once both subagents finish, reply with a concise summary citing both subagents and "
        "the `agenv exec` verification output."
    )

    cleaned = False
    t0 = time.monotonic()
    try:
        with GeminiToChatBridge(
            upstream_base_url=upstream_base_url,
            api_key=api_key,
            host="127.0.0.1",
            port=0,
            default_model=model,
            override_model=model,
        ) as bridge:
            env = _build_agy_isolated_env(
                agy_home=agy_home,
                agenv_home=agenv_home,
                bridge_base_url=bridge.base_url,
            )
            cmd = [
                str(AGY_LOCAL_BIN),
                "-p",
                prompt,
                "--output-format",
                "stream-json",
                "--dangerously-skip-permissions",
                "--settings",
                '{"modelProvider":"gemini"}',
            ]
            proc = subprocess.run(
                cmd,
                cwd=workspace_dir,
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=240,
                check=False,
            )
            elapsed = time.monotonic() - t0

        assert api_key not in proc.stdout
        assert api_key not in proc.stderr
        assert proc.returncode == 0, (
            f"agy-local deep-code-review failed (rc={proc.returncode}, elapsed={elapsed:.2f}s):\n"
            f"STDOUT:\n{proc.stdout[:2500]}\nSTDERR:\n{proc.stderr[:2500]}"
        )

        events, result_doc = _parse_agy_stream_json(proc.stdout)
        assert result_doc.get("status") == "SUCCESS", (
            f"Expected agy-local result status=SUCCESS, got: {result_doc}"
        )

        subagent_done_events: list[dict[str, Any]] = []
        dispatched_types: list[str] = []
        dispatched_conv_ids: set[str] = set()
        coordinator_agenv_exec_calls: list[dict[str, Any]] = []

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
                subagent_done_events.append(su)
                sinfo = su.get("subagent_info") or {}
                for sub in sinfo.get("subagents") or []:
                    if isinstance(sub, dict):
                        if sub.get("type_name"):
                            dispatched_types.append(str(sub["type_name"]))
                        if sub.get("conversation_id"):
                            dispatched_conv_ids.add(str(sub["conversation_id"]))
            if su.get("step_type") == "tool" and su.get("tool_name") == "run_command":
                params = (su.get("tool_info") or {}).get("parameters") or {}
                if "agenv exec" in str(params):
                    coordinator_agenv_exec_calls.append(su)

        audit_entries = _read_audit_entries(run_dir)
        fixer_bwrap_ok = [
            entry
            for entry in audit_entries
            if entry.get("event") == "exec"
            and entry.get("sandbox") in {"bwrap", "seatbelt"}
            and entry.get("role_id") == "fixer"
            and entry.get("returncode") == 0
            and "pytest" in " ".join(str(p) for p in (entry.get("command") or []))
        ]

        print(
            f"\n[agy-deep-code-review LIVE] model={model} elapsed={elapsed:.2f}s "
            f"subagent_done={len(subagent_done_events)} "
            f"types={dispatched_types} "
            f"distinct_subagent_convs={len(dispatched_conv_ids)} "
            f"coordinator_agenv_exec={len(coordinator_agenv_exec_calls)} "
            f"fixer_bwrap_ok={len(fixer_bwrap_ok)}"
        )

        assert len(subagent_done_events) >= 2, (
            f"Expected >= 2 completed invoke_subagent events, got {len(subagent_done_events)}: "
            f"{subagent_done_events}"
        )
        assert reviewer_agent in dispatched_types, (
            f"Expected {reviewer_agent!r} dispatched via invoke_subagent, got {dispatched_types}"
        )
        assert fixer_agent in dispatched_types, (
            f"Expected {fixer_agent!r} dispatched via invoke_subagent, got {dispatched_types}"
        )
        assert len(dispatched_conv_ids) >= 2, (
            f"Expected >= 2 distinct subagent conversation IDs, got {dispatched_conv_ids}"
        )
        assert not coordinator_agenv_exec_calls, (
            f"Coordinator ran agenv exec directly instead of fixer subagent: "
            f"{coordinator_agenv_exec_calls}"
        )
        assert fixer_bwrap_ok, (
            f"Expected audit.jsonl bwrap exec (role_id='fixer', rc=0, pytest) from agy fixer "
            f"subagent; got: {audit_entries}"
        )

        report = verify_run(run_id, agenv_home=agenv_home)
        assert report.ok is True and report.status == "PASS" and report.tampered_files == [], (
            f"verify_run failed: status={report.status}, "
            f"tampered={report.tampered_files}, "
            f"missing={report.missing_files}, "
            f"details={report.details}"
        )

        # Target repo remained untouched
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
            cwd=repo,
            capture_output=True,
            text=True,
            check=False,
        )
        assert target_pytest.returncode != 0, (
            "Original target repo was unexpectedly modified; changes must stay in worktree!"
        )

        finish_run(run_id, cleanup=True, agenv_home=agenv_home)
        cleaned = True
        assert _git_status_porcelain(repo) == ""
        for gen_file in artifacts.generated_files:
            assert not gen_file.exists(), f"Generated file not cleaned up: {gen_file}"

        assert_no_secret_in_tree(tmp_path, api_key)
        assert_host_paths_untouched(host_snap)
        if bashrc_mtime_before is not None:
            assert host_bashrc.stat().st_mtime_ns == bashrc_mtime_before
    finally:
        if not cleaned:
            with contextlib.suppress(Exception):
                finish_run(run_id, cleanup=True, agenv_home=agenv_home)
