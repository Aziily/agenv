"""Live DeepSeek API E2E test proving TRUE native multi-subagent dispatch in `dsh-local`."""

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

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from agenv.adapters.dsh import DshAdapter, build_dsh_headless_command  # noqa: E402
from agenv.runner import create_run, finish_run, verify_run  # noqa: E402
from agenv.schema import Recipe, load_recipe  # noqa: E402
from tests.fixtures.smoke_repo import create_smoke_repo  # noqa: E402

DSH_LOCAL_BIN = Path("/home/antigravity/bin/dsh-local")
ENV_LOCAL_FILE = REPO_ROOT / ".env.local"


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


def _resolve_deepseek_api_key() -> str | None:
    key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if key:
        return key
    file_vars = _load_env_file_vars(ENV_LOCAL_FILE)
    file_key = file_vars.get("DEEPSEEK_API_KEY", "").strip()
    return file_key or None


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
            "You are the strict read-only code reviewer subagent.\n"
            "Read ONLY `tests/test_contract.py`, `pkg/calculator.py`, and `pkg/formatter.py` "
            "using the file `read` tool (do NOT run shell commands or `agenv exec`, and do NOT "
            "modify any files).\n"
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
            "Run `python3 -m pytest -q tests/test_contract.py` directly via bash (do NOT call "
            "`agenv exec`), confirm all tests pass, and reply in 2 sentences."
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
description = "Strict read-only code reviewer that diagnoses bugs without edits."
prompt_source = "local://prompts/reviewer.md"
readonly = true
allowed_tools = ["file_read", "search"]
model_tier = "fast"
phase = 1

[[roles]]
id = "fixer"
description = "Writable code fixer that patches source files and verifies pytest."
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


NODE24_BIN = Path("/home/antigravity/.harness/node24/bin/node")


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

    host_bashrc = Path.home() / ".bashrc"
    bashrc_mtime_before = host_bashrc.stat().st_mtime_ns if host_bashrc.exists() else None
    host_dsh_existed_before = (Path.home() / ".dsh").exists()

    repo = create_smoke_repo(tmp_path)
    assert _git_status_porcelain(repo) == ""

    agenv_home = tmp_path / "agenv-home"
    dsh_home = tmp_path / "dsh-home"
    dsh_agents_home = tmp_path / "dsh-agents"
    recipe_dir = tmp_path / "multi-role-recipe"
    recipe, recipe_path = _build_multi_role_fixture(recipe_dir)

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

        # (a) Parse host-emitted NDJSON event stream from dsh-local
        raw_lines = [line for line in proc.stdout.splitlines() if line.strip()]
        assert raw_lines, "dsh-local produced empty JSON stdout"
        events = [json.loads(line) for line in raw_lines]
        assert events[0].get("type") == "session"
        assert events[-1].get("type") == "final"
        assert events[-1].get("reason", {}).get("kind") == "completed", (
            f"Unexpected final reason: {events[-1]}"
        )

        # Prove host-emitted native `subagent` tool calls for BOTH presets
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

        # Coordinator itself must not have directly edited/written source files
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

        # (c) Cleanup removes generated .dsh/skills and isolated worktree cleanly
        finish_run(run_id, cleanup=True, agenv_home=agenv_home)
        cleaned = True
        assert _git_status_porcelain(repo) == ""
        for gen_file in artifacts.generated_files:
            assert not gen_file.exists(), f"Generated file not cleaned up: {gen_file}"

        # (d) Zero secret leaks & zero ~/.dsh global pollution
        _assert_no_secret_in_tree(tmp_path, api_key)
        if not host_dsh_existed_before:
            assert not (Path.home() / ".dsh").exists()
        assert not (Path.home() / ".codex").exists()
        assert not (Path.home() / ".claude").exists()
        if bashrc_mtime_before is not None:
            assert host_bashrc.stat().st_mtime_ns == bashrc_mtime_before
    finally:
        if not cleaned:
            with contextlib.suppress(Exception):
                finish_run(run_id, cleanup=True, agenv_home=agenv_home)
