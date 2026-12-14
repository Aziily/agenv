"""Live DeepSeek API E2E tests for DeepSeek Harness (`dsh-local`) + DshAdapter."""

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

from agenv.adapters.dsh import (
    DshAdapter,
    build_dsh_headless_command,
    render_cordis_overlay_yaml,
)
from agenv.runner import create_run, finish_run, freeze_run, verify_run
from agenv.schema import load_recipe
from tests.fixtures.multi_role_fixture import build_multi_role_fixture
from tests.fixtures.smoke_repo import create_smoke_repo
from tests.helpers.env import DSH_LOCAL_BIN, NODE24_BIN, REPO_ROOT
from tests.helpers.env import resolve_deepseek_api_key as _resolve_deepseek_api_key
from tests.helpers.git import git_status_porcelain as _git_status_porcelain
from tests.helpers.guards import (
    assert_host_paths_untouched as _assert_host_paths_untouched,
)
from tests.helpers.guards import (
    assert_no_secret_in_tree as _assert_no_secret_in_tree,
)
from tests.helpers.guards import (
    snapshot_host_paths as _snapshot_host_paths,
)


@pytest.mark.live_llm
def test_dsh_local_live_smoke_refactor_e2e(tmp_path: Path) -> None:
    """Prove DshAdapter + dsh-local headless execute an isolated refactor live on DeepSeek API."""
    api_key = _resolve_deepseek_api_key()
    if not api_key:
        pytest.skip("DEEPSEEK_API_KEY not set in env or .env.local")
    if not DSH_LOCAL_BIN.is_file():
        pytest.skip(f"Isolated dsh-local launcher not found at {DSH_LOCAL_BIN}")

    host_before = _snapshot_host_paths()
    host_bashrc = Path.home() / ".bashrc"
    bashrc_mtime_before = host_bashrc.stat().st_mtime_ns if host_bashrc.exists() else None

    repo = create_smoke_repo(tmp_path)
    assert _git_status_porcelain(repo) == ""

    agenv_home = tmp_path / "agenv-home"
    dsh_home = tmp_path / "dsh-home"
    dsh_agents_home = tmp_path / "dsh-agents"
    recipe_path = REPO_ROOT / "recipes" / "smoke-refactor" / "agenv.toml"
    recipe, resolved_recipe_path = load_recipe(recipe_path)
    recipe_dir = resolved_recipe_path.parent

    run_state = create_run(
        recipe,
        recipe_path=recipe_path,
        target_repo=repo,
        harness=["dsh"],
        model_profile="deepseek-test",
        agenv_home=agenv_home,
    )
    run_id = run_state.run_id
    workspace_dir = Path(run_state.workspace_dir)
    run_dir = agenv_home / "runs" / run_id

    artifacts = DshAdapter().mount(
        recipe,
        run_state,
        target_root=repo,
        recipe_dir=recipe_dir,
    )
    run_state.generated_files = [str(p) for p in artifacts.generated_files]
    run_state.mcp_configs = [str(p) for p in artifacts.mcp_configs]
    (run_dir / "state.json").write_text(run_state.model_dump_json(indent=2), encoding="utf-8")

    overlay_path = run_dir / "dsh-overlay.yml"
    assert overlay_path.is_file()
    assert (repo / ".dsh" / "skills" / "agenv-smoke-refactor-worker" / "SKILL.md").is_file()

    prompt = (
        "You are working inside an isolated git worktree at the current working directory. "
        "Inspect tests/test_contract.py, pkg/calculator.py, and pkg/formatter.py. "
        "Fix the bugs in pkg/calculator.py and pkg/formatter.py so that "
        "`python3 -m pytest -q tests/test_contract.py` passes completely. "
        "Do NOT modify tests/test_contract.py. "
        "Run `python3 -m pytest -q tests/test_contract.py` to confirm it passes, "
        "then reply with a one-sentence summary."
    )

    cmd = build_dsh_headless_command(
        overlay_path=overlay_path,
        prompt=prompt,
        dsh_bin=str(DSH_LOCAL_BIN),
        permission_mode="workspace-write",
        approval_policy="never",
        add_dirs=[workspace_dir],
        json_output=True,
    )

    env = os.environ.copy()
    venv_bin = str(Path(sys.executable).parent)
    env["PATH"] = f"{venv_bin}{os.pathsep}{env.get('PATH', '')}"
    env["AGENV_HOME"] = str(agenv_home)
    env["DSH_HOME"] = str(dsh_home)
    env["DSH_AGENTS_HOME"] = str(dsh_agents_home)
    env["DEEPSEEK_API_KEY"] = api_key

    cleaned = False
    t0 = time.monotonic()
    try:
        proc = subprocess.run(
            cmd,
            cwd=workspace_dir,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        elapsed = time.monotonic() - t0
        assert api_key not in proc.stdout
        assert api_key not in proc.stderr

        assert proc.returncode == 0, (
            f"dsh-local headless failed (rc={proc.returncode}, elapsed={elapsed:.1f}s):\n"
            f"STDOUT:\n{proc.stdout[:2000]}\nSTDERR:\n{proc.stderr[:2000]}"
        )

        # (a) Validate NDJSON event stream from dsh-local
        raw_lines = [line for line in proc.stdout.splitlines() if line.strip()]
        assert raw_lines, "dsh-local produced empty JSON stdout"
        events = [json.loads(line) for line in raw_lines]
        event_types = [ev.get("type") for ev in events]
        assert event_types[0] == "session"
        assert event_types[-1] == "final"
        final_event = events[-1]
        assert final_event.get("reason", {}).get("kind") == "completed", (
            f"Unexpected final reason: {final_event}"
        )

        # (b) Deterministic verify_run proves pytest passed & frozen contract test is unmodified
        report = verify_run(run_id, agenv_home=agenv_home)
        assert report.ok is True and report.status == "PASS", (
            f"verify_run failed: status={report.status}, "
            f"tampered={report.tampered_files}, "
            f"missing={report.missing_files}, "
            f"details={report.details}"
        )

        # Target repo tracked files remained clean throughout execution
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

        # Cleanup removes generated .dsh/skills and worktree cleanly
        finish_run(run_id, cleanup=True, agenv_home=agenv_home)
        cleaned = True
        assert _git_status_porcelain(repo) == ""
        assert not (repo / ".dsh" / "skills" / "agenv-smoke-refactor-worker" / "SKILL.md").exists()

        # (c) Zero secret leaks in tmp_path & zero host global pollution
        _assert_no_secret_in_tree(tmp_path, api_key)
        _assert_host_paths_untouched(host_before)
        if bashrc_mtime_before is not None:
            assert host_bashrc.stat().st_mtime_ns == bashrc_mtime_before
    finally:
        if not cleaned:
            with contextlib.suppress(Exception):
                finish_run(run_id, cleanup=True, agenv_home=agenv_home)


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
            capture_output=True,
            text=True,
            check=False,
            timeout=15,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            try:
                parsed = json.loads(proc.stdout)
                if isinstance(parsed, list):
                    for header in parsed:
                        if isinstance(header, dict) and header.get("origin") == "subagent":
                            headers.append(header)
            except json.JSONDecodeError:
                pass
    return headers


@pytest.mark.live_llm
def test_dsh_local_native_multi_subagent_dispatch_e2e(tmp_path: Path) -> None:
    """Prove a single `dsh-local headless` coordinator natively spawns reviewer + fixer presets."""
    api_key = _resolve_deepseek_api_key()
    if not api_key:
        pytest.skip("DEEPSEEK_API_KEY not set in env or .env.local")
    if not DSH_LOCAL_BIN.is_file():
        pytest.skip(f"Isolated dsh-local launcher not found at {DSH_LOCAL_BIN}")

    host_before = _snapshot_host_paths()
    host_bashrc = Path.home() / ".bashrc"
    bashrc_mtime_before = host_bashrc.stat().st_mtime_ns if host_bashrc.exists() else None

    repo = create_smoke_repo(tmp_path)
    assert _git_status_porcelain(repo) == ""

    agenv_home = tmp_path / "agenv-home"
    dsh_home = tmp_path / "dsh-home"
    dsh_agents_home = tmp_path / "dsh-agents"
    recipe_dir = tmp_path / "multi-role-recipe"
    recipe, recipe_path = build_multi_role_fixture(recipe_dir, harness="dsh")

    run_state = create_run(
        recipe,
        recipe_path=recipe_path,
        target_repo=repo,
        harness=["dsh"],
        model_profile="deepseek-test",
        agenv_home=agenv_home,
    )
    run_id = run_state.run_id
    workspace_dir = Path(run_state.workspace_dir)
    run_dir = agenv_home / "runs" / run_id

    artifacts = DshAdapter().mount(
        recipe,
        run_state,
        target_root=repo,
        recipe_dir=recipe_dir,
    )
    run_state.generated_files = [str(p) for p in artifacts.generated_files]
    run_state.mcp_configs = [str(p) for p in artifacts.mcp_configs]
    (run_dir / "state.json").write_text(run_state.model_dump_json(indent=2), encoding="utf-8")

    reviewer_preset = "agenv-multi-role-demo-reviewer"
    fixer_preset = "agenv-multi-role-demo-fixer"
    assert artifacts.agent_names == [reviewer_preset, fixer_preset]

    overlay_path = run_dir / "dsh-overlay.yml"
    assert overlay_path.is_file()
    overlay_text = overlay_path.read_text(encoding="utf-8")
    assert "agent-preset-registry" in overlay_text
    assert reviewer_preset in overlay_text
    assert fixer_preset in overlay_text

    prompt = (
        "You are strictly a COORDINATOR agent working in an isolated git worktree at the current "
        "working directory. Do NOT edit or write any source files yourself!\n"
        "You MUST delegate ALL code inspection and bug fixing to two separate native subagents "
        "using the `subagent` tool with their exact `agent_preset` values:\n"
        f"1. First, invoke `subagent` with `agent_preset=\"{reviewer_preset}\"` and "
        "`name=\"reviewer\"`, instructing it to inspect `tests/test_contract.py`, "
        "`pkg/calculator.py`, and `pkg/formatter.py` in the current working directory and report "
        "every bug and required fix without modifying any files. Wait for the reviewer subagent "
        "to finish and return its findings.\n"
        f"2. Second, once you receive the reviewer's findings, invoke `subagent` with "
        f"`agent_preset=\"{fixer_preset}\"` and `name=\"fixer\"`, passing the reviewer's findings "
        "and instructing it to fix `pkg/calculator.py` and `pkg/formatter.py` (NEVER modifying "
        "`tests/test_contract.py`) and run `python3 -m pytest -q tests/test_contract.py` to "
        "confirm all tests pass. Wait for the fixer subagent to finish.\n"
        "3. Finally, reply with a concise two-sentence summary referencing both the reviewer and "
        "fixer outcomes."
    )

    cmd = build_dsh_headless_command(
        overlay_path=overlay_path,
        prompt=prompt,
        dsh_bin=str(DSH_LOCAL_BIN),
        permission_mode="workspace-write",
        approval_policy="never",
        add_dirs=[workspace_dir],
        json_output=True,
    )

    env = os.environ.copy()
    venv_bin = str(Path(sys.executable).parent)
    env["PATH"] = f"{venv_bin}{os.pathsep}{env.get('PATH', '')}"
    env["AGENV_HOME"] = str(agenv_home)
    env["DSH_HOME"] = str(dsh_home)
    env["DSH_AGENTS_HOME"] = str(dsh_agents_home)
    env["DEEPSEEK_API_KEY"] = api_key

    cleaned = False
    t0 = time.monotonic()
    try:
        proc = subprocess.run(
            cmd,
            cwd=workspace_dir,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
        )
        elapsed = time.monotonic() - t0
        assert api_key not in proc.stdout
        assert api_key not in proc.stderr

        assert proc.returncode == 0, (
            f"dsh-local headless multi-subagent failed (rc={proc.returncode}, "
            f"elapsed={elapsed:.2f}s):\n"
            f"STDOUT:\n{proc.stdout[:2500]}\nSTDERR:\n{proc.stderr[:2500]}"
        )

        raw_lines = [line for line in proc.stdout.splitlines() if line.strip()]
        assert raw_lines, "dsh-local produced empty JSON stdout"
        events = [json.loads(line) for line in raw_lines]
        assert events[0].get("type") == "session"
        assert events[-1].get("type") == "final"
        assert events[-1].get("reason", {}).get("kind") == "completed", (
            f"Unexpected final reason: {events[-1]}"
        )

        subagent_calls = [
            ev
            for ev in events
            if ev.get("type") == "tool_call" and ev.get("tool") == "subagent"
        ]
        tool_results_by_id = {
            ev.get("callId"): ev for ev in events if ev.get("type") == "tool_result"
        }

        dispatched_presets = [
            ev.get("input", {}).get("agent_preset")
            for ev in subagent_calls
            if isinstance(ev.get("input"), dict)
        ]
        completed_subagent_results = [
            tool_results_by_id[ev["callId"]]
            for ev in subagent_calls
            if ev.get("callId") in tool_results_by_id
            and tool_results_by_id[ev["callId"]].get("status") == "completed"
        ]

        coordinator_file_edits = [
            ev
            for ev in events
            if ev.get("type") == "tool_call" and ev.get("tool") in {"write", "edit", "apply_patch"}
        ]

        child_headers = _collect_dsh_child_session_headers(dsh_home)
        child_header_presets = [h.get("agentPreset") for h in child_headers]

        print(
            f"\n[dsh-multi-subagent] elapsed={elapsed:.2f}s "
            f"subagent_calls={len(subagent_calls)} "
            f"dispatched_presets={dispatched_presets} "
            f"child_session_headers={len(child_headers)} ({child_header_presets}) "
            f"coordinator_direct_edits={len(coordinator_file_edits)}"
        )

        assert len(subagent_calls) >= 2, (
            f"Expected >= 2 native `subagent` tool calls, got {len(subagent_calls)}: "
            f"{subagent_calls}"
        )
        assert reviewer_preset in dispatched_presets, (
            f"Expected readonly reviewer preset {reviewer_preset!r} to be dispatched; "
            f"got {dispatched_presets}"
        )
        assert fixer_preset in dispatched_presets, (
            f"Expected writable fixer preset {fixer_preset!r} to be dispatched; "
            f"got {dispatched_presets}"
        )
        assert len(completed_subagent_results) >= 2, (
            f"Expected >= 2 completed `subagent` tool_result activations, got "
            f"{completed_subagent_results}"
        )
        assert not coordinator_file_edits, (
            f"Coordinator edited files directly instead of delegating: {coordinator_file_edits}"
        )
        assert reviewer_preset in child_header_presets and fixer_preset in child_header_presets, (
            f"Expected durable child SessionHeaders for both presets in {dsh_home}/sessions; "
            f"got {child_headers}"
        )

        report = verify_run(run_id, agenv_home=agenv_home)
        assert report.ok is True and report.status == "PASS" and report.tampered_files == [], (
            f"verify_run failed: status={report.status}, "
            f"tampered={report.tampered_files}, "
            f"missing={report.missing_files}, "
            f"details={report.details}"
        )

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

        _assert_no_secret_in_tree(tmp_path, api_key)
        _assert_host_paths_untouched(host_before)
        if bashrc_mtime_before is not None:
            assert host_bashrc.stat().st_mtime_ns == bashrc_mtime_before
    finally:
        if not cleaned:
            with contextlib.suppress(Exception):
                finish_run(run_id, cleanup=True, agenv_home=agenv_home)


def _read_audit_entries(run_dir: Path) -> list[dict[str, Any]]:
    audit_path = run_dir / "audit.jsonl"
    if not audit_path.is_file():
        return []
    entries: list[dict[str, Any]] = []
    for line in audit_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped:
            entries.append(json.loads(stripped))
    return entries


@pytest.mark.live_llm
def test_dsh_real_catalog_deep_code_review_with_bwrap_live(tmp_path: Path) -> None:
    """Prove real catalog deep-code-review mounts on DSH, spawns reviewer+fixer, and runs bwrap."""
    api_key = _resolve_deepseek_api_key()
    if not api_key:
        pytest.skip("DEEPSEEK_API_KEY not set in env or .env.local")
    if not DSH_LOCAL_BIN.is_file():
        pytest.skip(f"Isolated dsh-local launcher not found at {DSH_LOCAL_BIN}")

    host_before = _snapshot_host_paths()
    host_bashrc = Path.home() / ".bashrc"
    bashrc_mtime_before = host_bashrc.stat().st_mtime_ns if host_bashrc.exists() else None

    repo = create_smoke_repo(tmp_path)
    assert _git_status_porcelain(repo) == ""

    agenv_home = tmp_path / "agenv-home"
    dsh_home = tmp_path / "dsh-home"
    dsh_agents_home = tmp_path / "dsh-agents"

    recipe_path = REPO_ROOT / "recipes" / "deep-code-review" / "agenv.toml"
    recipe, resolved_recipe_path = load_recipe(recipe_path)
    recipe_dir = resolved_recipe_path.parent
    assert recipe.canonical_coord() == "verify::local::deep-code-review::main"

    run_state = create_run(
        recipe,
        recipe_path=resolved_recipe_path,
        target_repo=repo,
        harness=["dsh"],
        model_profile="deepseek-test",
        agenv_home=agenv_home,
    )
    run_id = run_state.run_id
    workspace_dir = Path(run_state.workspace_dir)
    run_dir = agenv_home / "runs" / run_id

    manifest = freeze_run(run_id, agenv_home=agenv_home)
    assert "tests/test_contract.py" in manifest.files

    artifacts = DshAdapter().mount(
        recipe,
        run_state,
        target_root=repo,
        recipe_dir=recipe_dir,
    )
    run_state.generated_files = [str(p) for p in artifacts.generated_files]
    run_state.mcp_configs = [str(p) for p in artifacts.mcp_configs]
    (run_dir / "state.json").write_text(run_state.model_dump_json(indent=2), encoding="utf-8")

    reviewer_preset = "agenv-deep-code-review-reviewer"
    fixer_preset = "agenv-deep-code-review-fixer"
    assert reviewer_preset in artifacts.agent_names
    assert fixer_preset in artifacts.agent_names

    overlay_path = run_dir / "dsh-overlay.yml"
    assert overlay_path.is_file()
    overlay_text = overlay_path.read_text(encoding="utf-8")
    assert reviewer_preset in overlay_text
    assert fixer_preset in overlay_text

    # Force deepseek-flash for coordinator & child presets in live tests (recipe tier is strong).
    # Cordis --patch replaces the full `config` object on matching ids, so preserve all
    # `tool-subagent` keys alongside the overridden `agentOptions.model`.
    flash_override_path = run_dir / "dsh-flash-override.yml"
    flash_override_path.write_text(
        render_cordis_overlay_yaml(
            [
                {
                    "id": "tool-subagent",
                    "name": "@deepseek-ai/dsh-tool-subagent",
                    "inject": ["agentPresets"],
                    "config": {
                        "provider": "spawn",
                        "toolName": "subagent",
                        "allowedAgentPresets": list(artifacts.agent_names),
                        "agentOptions": {
                            "provider": "deepseek-official",
                            "model": "deepseek-flash",
                        },
                        "maxDepth": 1,
                    },
                },
                {
                    "id": "agent-default-model",
                    "name": "@deepseek-ai/dsh-agent-default-model",
                    "config": {
                        "provider": "deepseek-official",
                        "model": "deepseek-flash",
                    },
                },
            ],
            header_comment="Live E2E model override pinning deepseek-flash.",
        ),
        encoding="utf-8",
    )

    prompt = (
        "You are strictly a COORDINATOR agent running the real catalog `deep-code-review` "
        "workflow (`verify::local::deep-code-review::main`) inside an isolated git worktree at "
        f"the current working directory (`run_id={run_id}`).\n"
        "CRITICAL RULES:\n"
        "- Do NOT edit, write, or create any source files yourself!\n"
        "- Do NOT run `agenv exec` yourself — delegate sandboxed verification to the fixer "
        "subagent.\n"
        "Execute these exact steps using the native `subagent` tool:\n"
        f"1. First, invoke `subagent` with `agent_preset=\"{reviewer_preset}\"` and "
        "`name=\"reviewer\"`, instructing it to perform a strictly read-only deep review of "
        "`tests/test_contract.py`, `pkg/calculator.py`, and `pkg/formatter.py` in the current "
        "working directory and return structured `review_findings.md` findings (`F1`, `F2`, ... "
        "with exact file:line locations and minimal fixes) without editing any files. Wait for "
        "the reviewer subagent to finish.\n"
        f"2. Second, once you receive the reviewer's findings, invoke `subagent` with "
        f"`agent_preset=\"{fixer_preset}\"` and `name=\"fixer\"`, passing the reviewer's "
        f"findings and exact run ID `{run_id}`, and instructing it to:\n"
        "   - Apply minimal surgical fixes to `pkg/calculator.py` and `pkg/formatter.py` "
        "(NEVER modify `tests/test_contract.py`),\n"
        f"   - MANDATORY: verify all tests pass inside bubblewrap by executing:\n"
        f"     `agenv exec {run_id} --role fixer -- pytest -q`\n"
        "   - Stop immediately once that `agenv exec` command exits 0 and report the test output.\n"
        "Wait for the fixer subagent to finish.\n"
        "3. Finally, reply concisely with both subagent outcomes and the `agenv exec` result."
    )

    # On macOS, Apple Seatbelt forbids nesting `sandbox-exec` inside an outer
    # `workspace-write` Seatbelt sandbox, so let `agenv exec` own the Seatbelt boundary.
    dsh_perm_mode = "danger-full-access" if sys.platform == "darwin" else "workspace-write"
    cmd = build_dsh_headless_command(
        overlay_path=overlay_path,
        extra_patches=[flash_override_path],
        prompt=prompt,
        dsh_bin=str(DSH_LOCAL_BIN),
        permission_mode=dsh_perm_mode,
        approval_policy="never",
        add_dirs=[workspace_dir, agenv_home],
        json_output=True,
    )

    env = os.environ.copy()
    venv_bin = str(Path(sys.executable).parent)
    env["PATH"] = f"{venv_bin}{os.pathsep}{env.get('PATH', '')}"
    env["AGENV_HOME"] = str(agenv_home)
    env["DSH_HOME"] = str(dsh_home)
    env["DSH_AGENTS_HOME"] = str(dsh_agents_home)
    env["DEEPSEEK_API_KEY"] = api_key

    cleaned = False
    t0 = time.monotonic()
    try:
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
            f"dsh-local headless deep-code-review failed (rc={proc.returncode}, "
            f"elapsed={elapsed:.2f}s):\n"
            f"STDOUT:\n{proc.stdout[:2500]}\nSTDERR:\n{proc.stderr[:2500]}"
        )

        raw_lines = [line for line in proc.stdout.splitlines() if line.strip()]
        assert raw_lines, "dsh-local produced empty JSON stdout"
        events = [json.loads(line) for line in raw_lines]
        assert events[0].get("type") == "session"
        assert events[-1].get("type") == "final"
        assert events[-1].get("reason", {}).get("kind") == "completed", (
            f"Unexpected final reason: {events[-1]}"
        )

        subagent_calls = [
            ev
            for ev in events
            if ev.get("type") == "tool_call" and ev.get("tool") == "subagent"
        ]
        tool_results_by_id = {
            ev.get("callId"): ev for ev in events if ev.get("type") == "tool_result"
        }
        dispatched_presets = [
            ev.get("input", {}).get("agent_preset")
            for ev in subagent_calls
            if isinstance(ev.get("input"), dict)
        ]
        completed_subagent_results = [
            tool_results_by_id[ev["callId"]]
            for ev in subagent_calls
            if ev.get("callId") in tool_results_by_id
            and tool_results_by_id[ev["callId"]].get("status") == "completed"
        ]
        coordinator_file_edits = [
            ev
            for ev in events
            if ev.get("type") == "tool_call" and ev.get("tool") in {"write", "edit", "apply_patch"}
        ]
        coordinator_agenv_exec_calls = [
            ev
            for ev in events
            if ev.get("type") == "tool_call"
            and ev.get("tool") == "bash"
            and "agenv exec" in json.dumps(ev.get("input", {}))
        ]

        child_headers = _collect_dsh_child_session_headers(dsh_home)
        child_header_presets = [h.get("agentPreset") for h in child_headers]
        child_depths = [h.get("delegationDepth") for h in child_headers]

        audit_entries = _read_audit_entries(run_dir)
        fixer_bwrap_ok = [
            entry
            for entry in audit_entries
            if entry.get("event") == "exec"
            and entry.get("sandbox") in {"bwrap", "seatbelt"}
            and entry.get("role_id") == "fixer"
            and entry.get("returncode") == 0
            and "pytest" in " ".join(str(p) for p in entry.get("command", []))
        ]

        fixer_bwrap_summary = [
            (e.get("role_id"), e.get("sandbox"), e.get("command"), e.get("returncode"))
            for e in fixer_bwrap_ok
        ]
        print(
            f"\n[dsh-deep-code-review LIVE] elapsed={elapsed:.2f}s "
            f"subagent_calls={len(subagent_calls)} "
            f"dispatched_presets={dispatched_presets} "
            f"child_session_headers={len(child_headers)} ({child_header_presets}, "
            f"depths={child_depths}) "
            f"coordinator_direct_edits={len(coordinator_file_edits)} "
            f"coordinator_agenv_exec={len(coordinator_agenv_exec_calls)} "
            f"fixer_bwrap_ok={fixer_bwrap_summary}"
        )

        assert len(subagent_calls) >= 2, (
            f"Expected >= 2 native `subagent` tool calls, got {len(subagent_calls)}: "
            f"{subagent_calls}"
        )
        assert reviewer_preset in dispatched_presets, (
            f"Expected real catalog reviewer preset {reviewer_preset!r}; got {dispatched_presets}"
        )
        assert fixer_preset in dispatched_presets, (
            f"Expected real catalog fixer preset {fixer_preset!r}; got {dispatched_presets}"
        )
        assert len(completed_subagent_results) >= 2, (
            f"Expected >= 2 completed `subagent` results, got {completed_subagent_results}"
        )
        assert not coordinator_file_edits, (
            f"Coordinator edited files directly instead of delegating: {coordinator_file_edits}"
        )
        assert not coordinator_agenv_exec_calls, (
            f"Coordinator ran agenv exec directly instead of fixer subagent: "
            f"{coordinator_agenv_exec_calls}"
        )
        assert len(child_headers) >= 2, (
            f"Expected >= 2 durable child session headers in {dsh_home}/sessions; "
            f"got {child_headers}"
        )
        assert all(
            h.get("origin") == "subagent" and h.get("delegationDepth") == 1
            for h in child_headers
        ), f"Unexpected child session header metadata: {child_headers}"
        assert reviewer_preset in child_header_presets and fixer_preset in child_header_presets, (
            f"Expected both real catalog presets in durable child sessions; got {child_headers}"
        )
        assert fixer_bwrap_ok, (
            f"Expected audit.jsonl bwrap exec (role_id='fixer', rc=0, pytest) from DSH child "
            f"subagent; got: {audit_entries}"
        )

        report = verify_run(run_id, agenv_home=agenv_home)
        assert report.ok is True and report.status == "PASS" and report.tampered_files == [], (
            f"verify_run failed: status={report.status}, "
            f"tampered={report.tampered_files}, "
            f"missing={report.missing_files}, "
            f"details={report.details}"
        )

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

        _assert_no_secret_in_tree(tmp_path, api_key)
        _assert_host_paths_untouched(host_before)
        if bashrc_mtime_before is not None:
            assert host_bashrc.stat().st_mtime_ns == bashrc_mtime_before
    finally:
        if not cleaned:
            with contextlib.suppress(Exception):
                finish_run(run_id, cleanup=True, agenv_home=agenv_home)
