"""Live DeepSeek API E2E test proving TRUE native multi-subagent dispatch in `codex-local`."""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from agenv.adapters.codex import (  # noqa: E402
    CodexAdapter,
    build_codex_exec_command,
    render_codex_multi_agent_config,
)
from agenv.bridges import ResponsesToChatBridge, render_codex_bridge_config_toml  # noqa: E402
from agenv.runner import create_run, finish_run, verify_run  # noqa: E402
from agenv.schema import Recipe, load_recipe  # noqa: E402
from tests.fixtures.smoke_repo import create_smoke_repo  # noqa: E402

CODEX_LOCAL_BIN = Path("/home/antigravity/bin/codex-local")
ENV_LOCAL_FILE = REPO_ROOT / ".env.local"
DEFAULT_DEEPSEEK_BASE_URL = "https://api.deepseek.com"
DEFAULT_DEEPSEEK_MODEL = "deepseek-flash"


def _load_env_file_vars(path: Path) -> dict[str, str]:
    """Parse KEY=VALUE pairs from .env.local without printing or mutating os.environ."""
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


def _resolve_deepseek_config() -> tuple[str | None, str, str]:
    file_vars = _load_env_file_vars(ENV_LOCAL_FILE)
    api_key = (
        os.environ.get("DEEPSEEK_API_KEY", "").strip()
        or file_vars.get("DEEPSEEK_API_KEY", "").strip()
        or None
    )
    base_url = (
        os.environ.get("OPENAI_BASE_URL", "").strip()
        or file_vars.get("OPENAI_BASE_URL", "").strip()
        or DEFAULT_DEEPSEEK_BASE_URL
    )
    model = (
        os.environ.get("AGENV_TEST_MODEL", "").strip()
        or file_vars.get("AGENV_TEST_MODEL", "").strip()
        or DEFAULT_DEEPSEEK_MODEL
    )
    return api_key, base_url, model


def _git_status_porcelain(repo_dir: Path) -> str:
    proc = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=repo_dir,
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _assert_no_secret_in_tree(root: Path, secret: str) -> None:
    if not secret or not root.exists():
        return
    for path in root.rglob("*"):
        if path.is_symlink() or not path.is_file():
            continue
        try:
            raw = path.read_bytes()
        except OSError:
            continue
        assert secret.encode("utf-8") not in raw, f"Secret leaked into {path}"


def _build_multi_role_fixture(recipe_dir: Path) -> tuple[Recipe, Path]:
    prompts_dir = recipe_dir / "prompts"
    prompts_dir.mkdir(parents=True, exist_ok=True)
    (prompts_dir / "reviewer.md").write_text(
        (
            "You are the strict read-only code reviewer subagent (shell_tool disabled).\n"
            "Analyze the Python files and contract tests supplied in your prompt.\n"
            "Immediately return a concise bulleted list of every bug and exact minimal fix."
        ),
        encoding="utf-8",
    )
    (prompts_dir / "fixer.md").write_text(
        (
            "You are the implementation fixer subagent.\n"
            "Directly edit `pkg/calculator.py` and `pkg/formatter.py` in the current working "
            "directory so `python3 -m pytest -q tests/test_contract.py` passes completely.\n"
            "NEVER modify `tests/test_contract.py`.\n"
            "Run `python3 -m pytest -q tests/test_contract.py` directly (do NOT invoke "
            "`agenv exec`), confirm all tests pass, and reply concisely in 2 sentences."
        ),
        encoding="utf-8",
    )
    recipe_path = recipe_dir / "agenv.toml"
    recipe_path.write_text(
        """\
schema_version = "1.0"

[agent]
name = "multi-role-demo"
version = "0.1.0"
description = "Two-role review-and-fix workflow (readonly reviewer + writable fixer)."
upstream_repo = ""
upstream_ref = ""
integration_mode = "multi_phase_subagent"

[runtime]
python = ">=3.11"
system_bins = ["git"]
install_steps = []
shims = []
env_passthrough = ["DEEPSEEK_API_KEY"]

[isolation]
workspace_mode = "git-worktree"
sandbox = "bwrap"
readonly_paths = ["tests/test_contract.py"]
hidden_paths = []
gpu_passthrough = false

[fidelity]
hash_protected_globs = ["tests/test_contract.py"]
verify_command = "python3 -m pytest -q tests/test_contract.py"
cleanup_command = ""
preserve_roles = true

[harness]
capabilities = ["file_read", "file_write", "search", "shell_exec"]
isolate_parent_context = true
model_tier = "balanced"
max_turns = 16

[[roles]]
id = "reviewer"
description = "Strict read-only code reviewer (shell_tool disabled)."
prompt_source = "local://prompts/reviewer.md"
readonly = true
allowed_tools = ["file_read", "search"]
model_tier = "fast"
phase = 1

[[roles]]
id = "fixer"
description = "Writable code fixer that edits source files and runs pytest."
prompt_source = "local://prompts/fixer.md"
readonly = false
allowed_tools = ["file_read", "file_write", "search", "shell_exec"]
model_tier = "balanced"
phase = 2
""",
        encoding="utf-8",
    )
    recipe, resolved_path = load_recipe(recipe_path)
    return recipe, resolved_path


@pytest.mark.live_llm
def test_codex_local_native_multi_subagent_dispatch_e2e(tmp_path: Path) -> None:
    """Prove a single `codex-local exec` coordinator natively spawns reviewer + fixer subagents."""
    api_key, upstream_base_url, model = _resolve_deepseek_config()
    if not api_key:
        pytest.skip("DEEPSEEK_API_KEY not set in env or .env.local")
    if not CODEX_LOCAL_BIN.is_file():
        pytest.skip(f"Isolated codex-local launcher not found at {CODEX_LOCAL_BIN}")

    host_bashrc = Path.home() / ".bashrc"
    bashrc_mtime_before = host_bashrc.stat().st_mtime_ns if host_bashrc.exists() else None
    host_codex_existed_before = (Path.home() / ".codex").exists()

    repo = create_smoke_repo(tmp_path)
    assert _git_status_porcelain(repo) == ""

    agenv_home = tmp_path / "agenv-home"
    codex_home = tmp_path / "codex-home"
    codex_home.mkdir(parents=True, exist_ok=True)
    recipe_dir = tmp_path / "multi-role-recipe"
    recipe, recipe_path = _build_multi_role_fixture(recipe_dir)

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

    # Mount `.codex/agents/*.toml` inside the isolated worktree where `codex-local exec` runs,
    # keeping `target_repo` completely untouched.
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

        # (a) Parse host-emitted JSONL event stream from codex-local
        raw_lines = [line for line in proc.stdout.splitlines() if line.strip()]
        assert raw_lines, "codex-local produced empty JSONL stdout"
        events = [json.loads(line) for line in raw_lines]
        event_types = [ev.get("type") for ev in events]
        assert "thread.started" in event_types
        assert "turn.completed" in event_types, f"Missing turn.completed: {event_types}"

        # Prove host-emitted native Codex `collab_tool_call` subagent dispatch events!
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

        # (b) Deterministic verify_run proves pytest passed & frozen tests/test_contract.py intact
        report = verify_run(run_id, agenv_home=agenv_home)
        assert report.ok is True and report.status == "PASS" and report.tampered_files == [], (
            f"verify_run failed: status={report.status}, "
            f"tampered={report.tampered_files}, "
            f"missing={report.missing_files}, "
            f"details={report.details}"
        )

        # Target repo remained untouched (original buggy code still fails pytest)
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

        # (c) Cleanup removes generated .codex/agents files and worktree cleanly
        finish_run(run_id, cleanup=True, agenv_home=agenv_home)
        cleaned = True
        assert _git_status_porcelain(repo) == ""
        for gen_file in artifacts.generated_files:
            assert not gen_file.exists(), f"Generated file not cleaned up: {gen_file}"

        # (d) Zero secret leaks & zero ~/.codex global pollution
        _assert_no_secret_in_tree(tmp_path, api_key)
        if not host_codex_existed_before:
            assert not (Path.home() / ".codex").exists()
        if bashrc_mtime_before is not None:
            assert host_bashrc.stat().st_mtime_ns == bashrc_mtime_before
    finally:
        if not cleaned:
            with contextlib.suppress(Exception):
                finish_run(run_id, cleanup=True, agenv_home=agenv_home)
