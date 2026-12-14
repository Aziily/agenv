"""Live DeepSeek API E2E tests for OpenAI Codex CLI (`codex-local`) via ResponsesToChatBridge."""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from agenv.adapters.codex import (
    CodexAdapter,
    build_codex_exec_command,
    render_codex_multi_agent_config,
)
from agenv.bridges import ResponsesToChatBridge, render_codex_bridge_config_toml
from agenv.orchestrator import _merge_no_proxy
from agenv.runner import create_run, finish_run, freeze_run, verify_run
from agenv.schema import load_recipe
from tests.fixtures.multi_role_fixture import build_multi_role_fixture
from tests.fixtures.smoke_repo import create_smoke_repo
from tests.helpers.env import CODEX_LOCAL_BIN, REPO_ROOT
from tests.helpers.env import resolve_deepseek_config as _resolve_deepseek_config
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
def test_codex_local_live_smoke_refactor_e2e(tmp_path: Path) -> None:
    """Prove CodexAdapter + ResponsesToChatBridge + codex-local complete a live DeepSeek task."""
    api_key, upstream_base_url, model = _resolve_deepseek_config()
    if not api_key:
        pytest.skip("DEEPSEEK_API_KEY not set in env or .env.local")
    if not CODEX_LOCAL_BIN.is_file():
        pytest.skip(f"Isolated codex-local launcher not found at {CODEX_LOCAL_BIN}")

    host_before = _snapshot_host_paths()
    host_bashrc = Path.home() / ".bashrc"
    bashrc_mtime_before = host_bashrc.stat().st_mtime_ns if host_bashrc.exists() else None

    repo = create_smoke_repo(tmp_path)
    assert _git_status_porcelain(repo) == ""

    agenv_home = tmp_path / "agenv-home"
    codex_home = tmp_path / "codex-home"
    codex_home.mkdir(parents=True, exist_ok=True)

    recipe_path = REPO_ROOT / "recipes" / "smoke-refactor" / "agenv.toml"
    recipe, resolved_recipe_path = load_recipe(recipe_path)
    recipe_dir = resolved_recipe_path.parent

    run_state = create_run(
        recipe,
        recipe_path=recipe_path,
        target_repo=repo,
        harness=["codex"],
        model_profile="deepseek-test",
        agenv_home=agenv_home,
    )
    run_id = run_state.run_id
    workspace_dir = Path(run_state.workspace_dir)
    run_dir = agenv_home / "runs" / run_id

    artifacts = CodexAdapter().mount(
        recipe,
        run_state,
        target_root=repo,
        recipe_dir=recipe_dir,
    )
    run_state.generated_files = [str(p) for p in artifacts.generated_files]
    run_state.mcp_configs = [str(p) for p in artifacts.mcp_configs]
    (run_dir / "state.json").write_text(run_state.model_dump_json(indent=2), encoding="utf-8")

    assert any(p.suffix == ".toml" and p.is_file() for p in artifacts.generated_files), (
        f"Expected mounted Codex role TOML file, got: {artifacts.generated_files}"
    )

    prompt = (
        "You are working inside an isolated git worktree at the current working directory. "
        "Inspect tests/test_contract.py, pkg/calculator.py, and pkg/formatter.py. "
        "Fix the bugs in pkg/calculator.py and pkg/formatter.py so that "
        "`python3 -m pytest -q tests/test_contract.py` passes completely. "
        "Do NOT modify tests/test_contract.py. "
        "Run `python3 -m pytest -q tests/test_contract.py` to confirm it passes, "
        "then reply with a one-sentence summary."
    )

    cleaned = False
    t0 = time.monotonic()
    try:
        with ResponsesToChatBridge(
            upstream_base_url=upstream_base_url,
            api_key=api_key,
            host="127.0.0.1",
            port=0,
            default_model=model,
        ) as bridge:
            (codex_home / "config.toml").write_text(
                render_codex_bridge_config_toml(
                    bridge.base_url,
                    model=model,
                    env_key="DEEPSEEK_API_KEY",
                    provider_id="deepseek-bridge",
                    provider_name="DeepSeek Responses Bridge",
                ),
                encoding="utf-8",
            )

            env = os.environ.copy()
            venv_bin = str(Path(sys.executable).parent)
            env["PATH"] = f"{venv_bin}{os.pathsep}{env.get('PATH', '')}"
            env["AGENV_HOME"] = str(agenv_home)
            env["CODEX_HOME"] = str(codex_home)
            env["DEEPSEEK_API_KEY"] = api_key
            env["AGENV_ENV_FILE"] = "/nonexistent"
            merged_np = _merge_no_proxy(env.get("NO_PROXY", ""), env.get("no_proxy", ""))
            env["NO_PROXY"] = merged_np
            env["no_proxy"] = merged_np

            cmd = [
                str(CODEX_LOCAL_BIN),
                "exec",
                "--sandbox",
                "workspace-write",
                "-c",
                'approval_policy="never"',
                "--ephemeral",
                "--json",
                prompt,
            ]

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
            print(
                f"\n[codex-live] model={model} upstream={upstream_base_url} "
                f"rc={proc.returncode} elapsed={elapsed:.2f}s"
            )

        assert api_key not in proc.stdout
        assert api_key not in proc.stderr

        assert proc.returncode == 0, (
            f"codex-local exec failed (rc={proc.returncode}, elapsed={elapsed:.2f}s):\n"
            f"STDOUT:\n{proc.stdout[:2500]}\nSTDERR:\n{proc.stderr[:2500]}"
        )

        # (a) Validate JSONL event stream from codex-local
        raw_lines = [line for line in proc.stdout.splitlines() if line.strip()]
        assert raw_lines, "codex-local produced empty JSONL stdout"
        events = [json.loads(line) for line in raw_lines]
        event_types = [ev.get("type") for ev in events]
        assert "thread.started" in event_types
        assert "turn.completed" in event_types, f"Missing turn.completed in events: {event_types}"

        # (b) Deterministic verify_run proves pytest passed & frozen contract test is unmodified
        report = verify_run(run_id, agenv_home=agenv_home)
        assert report.ok is True and report.status == "PASS" and report.tampered_files == [], (
            f"verify_run failed: status={report.status}, "
            f"tampered={report.tampered_files}, "
            f"missing={report.missing_files}, "
            f"details={report.details}"
        )

        # Target repo tracked files remained untouched (still failing original buggy code)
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

        # Cleanup removes generated .codex/agents files and worktree cleanly
        finish_run(run_id, cleanup=True, agenv_home=agenv_home)
        cleaned = True
        assert _git_status_porcelain(repo) == ""
        for gen_file in artifacts.generated_files:
            assert not gen_file.exists(), f"Generated file not cleaned up: {gen_file}"

        # (c) Zero secret leaks in tmp_path & zero host global pollution
        _assert_no_secret_in_tree(tmp_path, api_key)
        _assert_host_paths_untouched(host_before)
        if bashrc_mtime_before is not None:
            assert host_bashrc.stat().st_mtime_ns == bashrc_mtime_before
    finally:
        if not cleaned:
            with contextlib.suppress(Exception):
                finish_run(run_id, cleanup=True, agenv_home=agenv_home)


@pytest.mark.live_llm
def test_codex_local_native_multi_subagent_dispatch_e2e(tmp_path: Path) -> None:
    """Prove a single `codex-local exec` coordinator natively spawns reviewer + fixer subagents."""
    api_key, upstream_base_url, model = _resolve_deepseek_config()
    if not api_key:
        pytest.skip("DEEPSEEK_API_KEY not set in env or .env.local")
    if not CODEX_LOCAL_BIN.is_file():
        pytest.skip(f"Isolated codex-local launcher not found at {CODEX_LOCAL_BIN}")

    host_before = _snapshot_host_paths()
    host_bashrc = Path.home() / ".bashrc"
    bashrc_mtime_before = host_bashrc.stat().st_mtime_ns if host_bashrc.exists() else None

    repo = create_smoke_repo(tmp_path)
    assert _git_status_porcelain(repo) == ""

    agenv_home = tmp_path / "agenv-home"
    codex_home = tmp_path / "codex-home"
    codex_home.mkdir(parents=True, exist_ok=True)
    recipe_dir = tmp_path / "multi-role-recipe"
    recipe, recipe_path = build_multi_role_fixture(recipe_dir, harness="codex")

    run_state = create_run(
        recipe,
        recipe_path=recipe_path,
        target_repo=repo,
        harness=["codex"],
        model_profile="deepseek-test",
        agenv_home=agenv_home,
    )
    run_id = run_state.run_id
    workspace_dir = Path(run_state.workspace_dir)
    run_dir = agenv_home / "runs" / run_id

    artifacts = CodexAdapter().mount(
        recipe,
        run_state,
        target_root=workspace_dir,
        recipe_dir=recipe_dir,
    )
    run_state.generated_files = [str(p) for p in artifacts.generated_files]
    run_state.mcp_configs = [str(p) for p in artifacts.mcp_configs]
    (run_dir / "state.json").write_text(run_state.model_dump_json(indent=2), encoding="utf-8")

    reviewer_role = "agenv-multi-role-demo-reviewer"
    fixer_role = "agenv-multi-role-demo-fixer"
    assert artifacts.agent_names == [reviewer_role, fixer_role]
    assert (workspace_dir / ".codex" / "agents" / f"{reviewer_role}.toml").is_file()
    assert (workspace_dir / ".codex" / "agents" / f"{fixer_role}.toml").is_file()

    prompt = (
        "You are strictly a COORDINATOR agent working inside an isolated git worktree at the "
        "current working directory. Do NOT modify any Python files directly!\n"
        "You MUST use Codex's native multi-agent tools (`spawn_agent` and `wait_agent`) to "
        "orchestrate TWO separate subagents:\n"
        "1. First, read `tests/test_contract.py`, `pkg/calculator.py`, and `pkg/formatter.py` "
        "(read-only) so you can include their exact contents for the read-only reviewer.\n"
        f"2. Spawn the read-only reviewer subagent via `spawn_agent` with "
        f"`agent_type=\"{reviewer_role}\"` passing the contents of those three files in `message` "
        "and asking for a concise audit of every bug and exact fix. Wait for it to finish using "
        "`wait_agent`.\n"
        f"3. Once the reviewer completes, spawn the writable fixer subagent via `spawn_agent` "
        f"with `agent_type=\"{fixer_role}\"` passing the reviewer's findings and instructing it "
        "to fix `pkg/calculator.py` and `pkg/formatter.py` (NEVER modifying "
        "`tests/test_contract.py`) and run `python3 -m pytest -q tests/test_contract.py` to "
        "verify all tests pass. Wait for it to finish using `wait_agent`.\n"
        "4. Finally, reply with a concise two-sentence summary citing both subagents' outcomes."
    )

    cleaned = False
    t0 = time.monotonic()
    try:
        with ResponsesToChatBridge(
            upstream_base_url=upstream_base_url,
            api_key=api_key,
            host="127.0.0.1",
            port=0,
            default_model=model,
        ) as bridge:
            bridge_cfg = render_codex_bridge_config_toml(
                bridge.base_url,
                model=model,
                env_key="DEEPSEEK_API_KEY",
                provider_id="deepseek-bridge",
                provider_name="DeepSeek Responses Bridge",
            )
            multi_agent_cfg = render_codex_multi_agent_config(
                trusted_paths=[workspace_dir],
                max_threads=4,
                max_depth=1,
            )
            (codex_home / "config.toml").write_text(
                f"{bridge_cfg}\n{multi_agent_cfg}",
                encoding="utf-8",
            )

            env = os.environ.copy()
            venv_bin = str(Path(sys.executable).parent)
            env["PATH"] = f"{venv_bin}{os.pathsep}{env.get('PATH', '')}"
            env["AGENV_HOME"] = str(agenv_home)
            env["CODEX_HOME"] = str(codex_home)
            env["DEEPSEEK_API_KEY"] = api_key
            env["AGENV_ENV_FILE"] = "/nonexistent"
            merged_np = _merge_no_proxy(env.get("NO_PROXY", ""), env.get("no_proxy", ""))
            env["NO_PROXY"] = merged_np
            env["no_proxy"] = merged_np

            cmd = build_codex_exec_command(
                prompt=prompt,
                codex_bin=str(CODEX_LOCAL_BIN),
                sandbox_mode="workspace-write",
                approval_policy="never",
                ephemeral=True,
                json_output=True,
            )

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
            f"codex-local exec multi-subagent failed (rc={proc.returncode}, "
            f"elapsed={elapsed:.2f}s):\n"
            f"STDOUT:\n{proc.stdout[:2500]}\nSTDERR:\n{proc.stderr[:2500]}"
        )

        raw_lines = [line for line in proc.stdout.splitlines() if line.strip()]
        assert raw_lines, "codex-local produced empty JSONL stdout"
        events = [json.loads(line) for line in raw_lines]
        event_types = [ev.get("type") for ev in events]
        assert "thread.started" in event_types
        assert "turn.completed" in event_types, f"Missing turn.completed: {event_types}"

        collab_completed = [
            ev["item"]
            for ev in events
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
        close_events = [
            item
            for item in collab_completed
            if item.get("tool") == "close_agent" and item.get("status") == "completed"
        ]
        distinct_child_threads = {
            tid
            for item in spawn_events
            for tid in (item.get("receiver_thread_ids") or [])
            if isinstance(tid, str) and tid
        }
        completed_child_threads = {
            tid
            for item in [*wait_events, *close_events]
            for tid, state in (item.get("agents_states") or {}).items()
            if isinstance(state, dict) and state.get("status") == "completed"
        }

        print(
            f"\n[codex-multi-subagent] model={model} elapsed={elapsed:.2f}s "
            f"collab_events={len(collab_completed)} "
            f"spawn_agent={len(spawn_events)} "
            f"wait={len(wait_events)} "
            f"close_agent={len(close_events)} "
            f"distinct_child_threads={len(distinct_child_threads)} "
            f"completed_child_threads={len(completed_child_threads)}"
        )

        assert len(spawn_events) >= 2, (
            f"Expected >= 2 host-emitted `collab_tool_call` spawn_agent events, "
            f"got {len(spawn_events)}: {collab_completed}"
        )
        assert len(distinct_child_threads) >= 2, (
            f"Expected >= 2 distinct child thread IDs spawned by Codex, "
            f"got {distinct_child_threads}"
        )
        assert len(wait_events) >= 2, (
            f"Expected >= 2 host-emitted `collab_tool_call` wait events, "
            f"got {collab_completed}"
        )
        assert len(completed_child_threads) >= 2, (
            f"Expected >= 2 child threads to reach status='completed', "
            f"got {completed_child_threads}"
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


def _read_audit_entries(run_dir: Path) -> list[dict[str, object]]:
    audit_path = run_dir / "audit.jsonl"
    if not audit_path.is_file():
        return []
    entries: list[dict[str, object]] = []
    for line in audit_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped:
            entries.append(json.loads(stripped))
    return entries


@pytest.mark.live_llm
def test_codex_real_catalog_deep_code_review_with_bwrap_live(tmp_path: Path) -> None:
    """Prove real catalog deep-code-review on Codex spawns reviewer+fixer and runs bwrap."""
    api_key, upstream_base_url, model = _resolve_deepseek_config()
    if not api_key:
        pytest.skip("DEEPSEEK_API_KEY not set in env or .env.local")
    if not CODEX_LOCAL_BIN.is_file():
        pytest.skip(f"Isolated codex-local launcher not found at {CODEX_LOCAL_BIN}")

    host_before = _snapshot_host_paths()
    host_bashrc = Path.home() / ".bashrc"
    bashrc_mtime_before = host_bashrc.stat().st_mtime_ns if host_bashrc.exists() else None

    repo = create_smoke_repo(tmp_path)
    assert _git_status_porcelain(repo) == ""

    agenv_home = tmp_path / "agenv-home"
    codex_home = tmp_path / "codex-home"
    codex_home.mkdir(parents=True, exist_ok=True)

    recipe_path = REPO_ROOT / "recipes" / "deep-code-review" / "agenv.toml"
    recipe, resolved_recipe_path = load_recipe(recipe_path)
    recipe_dir = resolved_recipe_path.parent
    assert recipe.canonical_coord() == "verify::local::deep-code-review::main"

    run_state = create_run(
        recipe,
        recipe_path=resolved_recipe_path,
        target_repo=repo,
        harness=["codex"],
        model_profile="deepseek-test",
        agenv_home=agenv_home,
    )
    run_id = run_state.run_id
    workspace_dir = Path(run_state.workspace_dir)
    run_dir = agenv_home / "runs" / run_id

    manifest = freeze_run(run_id, agenv_home=agenv_home)
    assert "tests/test_contract.py" in manifest.files

    artifacts = CodexAdapter().mount(
        recipe,
        run_state,
        target_root=workspace_dir,
        recipe_dir=recipe_dir,
    )
    run_state.generated_files = [str(p) for p in artifacts.generated_files]
    run_state.mcp_configs = [str(p) for p in artifacts.mcp_configs]
    (run_dir / "state.json").write_text(run_state.model_dump_json(indent=2), encoding="utf-8")

    reviewer_role = "agenv-deep-code-review-reviewer"
    fixer_role = "agenv-deep-code-review-fixer"
    assert reviewer_role in artifacts.agent_names
    assert fixer_role in artifacts.agent_names
    reviewer_toml = workspace_dir / ".codex" / "agents" / f"{reviewer_role}.toml"
    fixer_toml = workspace_dir / ".codex" / "agents" / f"{fixer_role}.toml"
    assert reviewer_toml.is_file()
    assert fixer_toml.is_file()
    assert "shell_tool = false" in reviewer_toml.read_text(encoding="utf-8")

    prompt = (
        "You are strictly a COORDINATOR agent running the real catalog `deep-code-review` "
        "workflow (`verify::local::deep-code-review::main`) inside an isolated git worktree at "
        f"the current working directory (`run_id={run_id}`).\n"
        "CRITICAL RULES:\n"
        "- Do NOT modify any Python files directly!\n"
        "- Do NOT run `agenv exec` yourself — delegate sandboxed verification to the fixer "
        "subagent.\n"
        "You MUST use Codex's native multi-agent tools (`spawn_agent` and `wait_agent`) to "
        "orchestrate TWO separate subagents:\n"
        "1. First, read `tests/test_contract.py`, `pkg/calculator.py`, and `pkg/formatter.py` "
        "(read-only) so you can pass their exact contents inline to the read-only reviewer "
        "(whose `shell_tool` is disabled).\n"
        f"2. Spawn the read-only reviewer subagent via `spawn_agent` with "
        f"`agent_type=\"{reviewer_role}\"` passing the contents of those three files in `message` "
        "and asking for structured `file:line` findings (`F1`, `F2`, ...) and minimal fixes. "
        "Wait for it to finish using `wait_agent`.\n"
        f"3. Once the reviewer completes, spawn the writable fixer subagent via `spawn_agent` "
        f"with `agent_type=\"{fixer_role}\"` passing the reviewer's findings and exact run ID "
        f"`{run_id}`, instructing it to:\n"
        "   - Apply minimal surgical fixes to `pkg/calculator.py` and `pkg/formatter.py` "
        "(NEVER modify `tests/test_contract.py`),\n"
        f"   - MANDATORY: verify all tests pass inside bubblewrap by executing:\n"
        f"     `agenv exec {run_id} --role fixer -- pytest -q`\n"
        "   - Stop immediately once that `agenv exec` command exits 0 and report the test output.\n"
        "Wait for it to finish using `wait_agent`.\n"
        "4. Finally, reply concisely citing both subagents' outcomes and the `agenv exec` result."
    )

    cleaned = False
    t0 = time.monotonic()
    try:
        with ResponsesToChatBridge(
            upstream_base_url=upstream_base_url,
            api_key=api_key,
            host="127.0.0.1",
            port=0,
            default_model=model,
            override_model=model,
        ) as bridge:
            bridge_cfg = render_codex_bridge_config_toml(
                bridge.base_url,
                model=model,
                env_key="DEEPSEEK_API_KEY",
                provider_id="deepseek-bridge",
                provider_name="DeepSeek Responses Bridge",
            )
            multi_agent_cfg = render_codex_multi_agent_config(
                trusted_paths=[workspace_dir],
                max_threads=4,
                max_depth=1,
            )
            writable_roots_cfg = (
                "\n[sandbox_workspace_write]\n"
                f"writable_roots = [{json.dumps(str(agenv_home))}]\n"
            )
            (codex_home / "config.toml").write_text(
                f"{bridge_cfg}\n{multi_agent_cfg}{writable_roots_cfg}",
                encoding="utf-8",
            )

            env = os.environ.copy()
            venv_bin = str(Path(sys.executable).parent)
            env["PATH"] = f"{venv_bin}{os.pathsep}{env.get('PATH', '')}"
            env["AGENV_HOME"] = str(agenv_home)
            env["CODEX_HOME"] = str(codex_home)
            env["DEEPSEEK_API_KEY"] = api_key
            env["AGENV_ENV_FILE"] = "/nonexistent"
            merged_np = _merge_no_proxy(env.get("NO_PROXY", ""), env.get("no_proxy", ""))
            env["NO_PROXY"] = merged_np
            env["no_proxy"] = merged_np

            # On macOS, Apple Seatbelt forbids nesting `sandbox-exec` inside an outer
            # `workspace-write` Seatbelt sandbox, so let `agenv exec` own the Seatbelt boundary.
            outer_sandbox = "danger-full-access" if sys.platform == "darwin" else "workspace-write"
            cmd = build_codex_exec_command(
                prompt=None,
                codex_bin=str(CODEX_LOCAL_BIN),
                sandbox_mode=outer_sandbox,
                approval_policy="never",
                ephemeral=True,
                json_output=True,
            )
            cmd.extend(["--add-dir", str(agenv_home), prompt])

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
            f"codex-local exec deep-code-review failed (rc={proc.returncode}, "
            f"elapsed={elapsed:.2f}s):\n"
            f"STDOUT:\n{proc.stdout[:2500]}\nSTDERR:\n{proc.stderr[:2500]}"
        )

        raw_lines = [line for line in proc.stdout.splitlines() if line.strip()]
        assert raw_lines, "codex-local produced empty JSONL stdout"
        events = [json.loads(line) for line in raw_lines]
        event_types = [ev.get("type") for ev in events]
        assert "thread.started" in event_types
        assert "turn.completed" in event_types, f"Missing turn.completed: {event_types}"

        collab_completed = [
            ev["item"]
            for ev in events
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
        close_events = [
            item
            for item in collab_completed
            if item.get("tool") == "close_agent" and item.get("status") == "completed"
        ]
        distinct_child_threads = {
            tid
            for item in spawn_events
            for tid in (item.get("receiver_thread_ids") or [])
            if isinstance(tid, str) and tid
        }
        completed_child_threads = {
            tid
            for item in [*wait_events, *close_events]
            for tid, state in (item.get("agents_states") or {}).items()
            if isinstance(state, dict) and state.get("status") == "completed"
        }
        coordinator_agenv_exec_calls = [
            ev["item"]
            for ev in events
            if ev.get("type") == "item.completed"
            and isinstance(ev.get("item"), dict)
            and ev["item"].get("type") == "command_execution"
            and "agenv exec" in str(ev["item"].get("command", ""))
        ]

        audit_entries = _read_audit_entries(run_dir)
        fixer_bwrap_ok = [
            entry
            for entry in audit_entries
            if entry.get("event") == "exec"
            and entry.get("sandbox") in {"bwrap", "seatbelt"}
            and entry.get("role_id") == "fixer"
            and entry.get("returncode") == 0
            and "pytest" in " ".join(str(p) for p in (entry.get("command") or []))  # type: ignore[union-attr]
        ]

        fixer_bwrap_summary = [
            (e.get("role_id"), e.get("sandbox"), e.get("command"), e.get("returncode"))
            for e in fixer_bwrap_ok
        ]
        print(
            f"\n[codex-deep-code-review LIVE] model={model} elapsed={elapsed:.2f}s "
            f"collab_events={len(collab_completed)} "
            f"spawn_agent={len(spawn_events)} "
            f"wait={len(wait_events)} "
            f"close_agent={len(close_events)} "
            f"distinct_child_threads={len(distinct_child_threads)} "
            f"completed_child_threads={len(completed_child_threads)} "
            f"coordinator_agenv_exec={len(coordinator_agenv_exec_calls)} "
            f"fixer_bwrap_ok={fixer_bwrap_summary}"
        )

        assert len(spawn_events) >= 2, (
            f"Expected >= 2 host-emitted `collab_tool_call` spawn_agent events, "
            f"got {len(spawn_events)}: {collab_completed}"
        )
        assert len(distinct_child_threads) >= 2, (
            f"Expected >= 2 distinct child thread IDs spawned by Codex, "
            f"got {distinct_child_threads}"
        )
        assert len(wait_events) >= 2, (
            f"Expected >= 2 host-emitted `collab_tool_call` wait events, "
            f"got {collab_completed}"
        )
        assert len(completed_child_threads) >= 2, (
            f"Expected >= 2 child threads to reach status='completed', "
            f"got {completed_child_threads}"
        )
        assert not coordinator_agenv_exec_calls, (
            f"Coordinator ran agenv exec directly instead of fixer subagent: "
            f"{coordinator_agenv_exec_calls}"
        )
        assert fixer_bwrap_ok, (
            f"Expected audit.jsonl bwrap exec (role_id='fixer', rc=0, pytest) from Codex child "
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
