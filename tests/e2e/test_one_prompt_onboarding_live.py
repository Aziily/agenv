"""Live 1-prompt onboarding E2E test from a fresh, uninitialized project repo.

Proves that a brand-new user can paste ONE single prompt into a normal Claude Code
session (`claude-local`, NO `--agent` flag!) inside a completely uninitialized repo
and go all the way through:
  agenv quickstart -> agenv registry -> agenv prepare (4-level coord@role) ->
  native Agent subagent dispatch -> agenv verify -> agenv finish --cleanup
with deterministic PASS, untouched target repo, zero secret leaks, and zero host pollution.
"""

from __future__ import annotations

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

from agenv.runner import load_run_state  # noqa: E402

CLAUDE_LOCAL_BIN = Path("/home/antigravity/bin/claude-local")
ENV_LOCAL_FILE = REPO_ROOT / ".env.local"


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
    env["DSH_HOME"] = str(agenv_home / "dsh-home")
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


def _git_env() -> dict[str, str]:
    env = os.environ.copy()
    env["GIT_CONFIG_GLOBAL"] = os.devnull
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_AUTHOR_NAME"] = "agenv-e2e"
    env["GIT_AUTHOR_EMAIL"] = "agenv-e2e@example.invalid"
    env["GIT_COMMITTER_NAME"] = "agenv-e2e"
    env["GIT_COMMITTER_EMAIL"] = "agenv-e2e@example.invalid"
    return env


def _create_fresh_project(root: Path) -> Path:
    """Create a fresh, uninitialized git repo with a buggy math module and frozen contract test."""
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
    # Confirm zero pre-initialization: no .claude/ directory exists yet!
    assert not (project / ".claude").exists()
    return project


def _parse_claude_json(stdout: str) -> dict[str, Any]:
    text = stdout.strip()
    if text.startswith("{"):
        return json.loads(text)
    for line in reversed(text.splitlines()):
        stripped = line.strip()
        if stripped.startswith("{") and stripped.endswith("}"):
            return json.loads(stripped)
    raise AssertionError(f"Could not parse Claude JSON output:\n{stdout[:2000]}")


def _inspect_agent_tool_calls(claude_cfg: Path) -> list[dict[str, Any]]:
    """Extract all native Agent tool_use calls from Claude Code's session JSONL transcripts."""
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


def _assert_zero_secret_leaks(root: Path, api_key: str) -> None:
    for path in root.rglob("*"):
        if path.is_symlink() or not path.is_file():
            continue
        if path.name == "runner-env.json":
            raise AssertionError(f"runner-env.json was not cleaned up: {path}")
        try:
            raw = path.read_bytes()
        except OSError:
            continue
        assert api_key.encode("utf-8") not in raw, f"API key leaked into {path}"


@pytest.mark.live_llm
def test_one_prompt_onboarding_fresh_project_live(tmp_path: Path) -> None:
    """Brand-new user pastes ONE prompt into fresh uninitialized repo -> PASS + CLEANED."""
    api_key = _require_live_prereqs()

    host_bashrc = Path.home() / ".bashrc"
    bashrc_mtime_before = host_bashrc.stat().st_mtime_ns if host_bashrc.exists() else None

    project = _create_fresh_project(tmp_path)
    agenv_home = tmp_path / "agenv-home"
    claude_cfg = tmp_path / "claude-cfg"
    claude_cfg.mkdir()
    env = _deepseek_isolated_env(agenv_home, claude_cfg, api_key)

    # Single user prompt (modeled directly on QUICKSTART.md) pasted into an uninitialized repo!
    one_prompt = (
        "Configure and start using `agenv` in this brand-new project in ONE go "
        "(strictly project-local, zero global pollution — NEVER touch ~/.claude, ~/.gemini, "
        "~/.codex, ~/.dsh, or ~/.bashrc, and NEVER edit `app/math_ops.py` directly in the main "
        "conversation). Execute these exact steps in order:\n"
        "1. Run `agenv quickstart --target . --harness claude --model-profile deepseek-test "
        "--json`.\n"
        "2. Run `agenv registry --json` and confirm both `smoke::local::smoke-refactor::main` "
        "and `optimize::local::researchboost::asm-opt` appear in the registry.\n"
        "3. Run `agenv prepare smoke::local::smoke-refactor::main@worker --target . "
        "--model-profile deepseek-test --json` and note `run_id`, `workspace_dir`, and "
        "`boot_doc_path`.\n"
        "4. Dispatch a native subagent via the `Agent` tool to do the fix inside `workspace_dir`: "
        "try `subagent_type=\"agenv-runner\"` first, passing `boot_doc_path`. If Claude Code "
        "rejects `agenv-runner` because `.claude/agents/agenv-runner.md` was just created "
        "mid-session, immediately retry with `subagent_type=\"general-purpose\"` passing the exact "
        "same `boot_doc_path`. Instruct the subagent to read `boot_doc_path`, fix the bugs in "
        "`app/math_ops.py` strictly inside `workspace_dir` (do NOT modify `tests/test_contract.py` "
        "or the main target repo), and run "
        "`agenv exec <run_id> --role worker -- python3 -m pytest -q tests/test_contract.py` to "
        "confirm tests pass.\n"
        "5. After the subagent completes, run `agenv verify <run_id> --json` and "
        "`agenv finish <run_id> --cleanup --json`.\n"
        "6. Reply concisely with the `run_id`, whether `agenv-runner` or `general-purpose` ran, "
        "and the verify verdict."
    )

    t0 = time.monotonic()
    proc = subprocess.run(
        [
            str(CLAUDE_LOCAL_BIN),
            "-p",
            one_prompt,
            "--dangerously-skip-permissions",
            "--max-turns",
            "18",
            "--output-format",
            "json",
        ],
        cwd=project,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    elapsed = round(time.monotonic() - t0, 2)

    assert api_key not in proc.stdout
    assert api_key not in proc.stderr
    assert proc.returncode == 0, (
        f"claude-local failed (rc={proc.returncode}, elapsed={elapsed}s):\n"
        f"STDOUT:\n{proc.stdout[:2000]}\nSTDERR:\n{proc.stderr[:2000]}"
    )

    doc = _parse_claude_json(proc.stdout)
    subagent_stats = doc.get("subagent_stats") or {}
    agent_calls = _inspect_agent_tool_calls(claude_cfg)

    # 1. agenv quickstart initialized project-local Claude bootloader files
    assert (project / ".claude" / "agents" / "agenv-runner.md").is_file()
    assert (project / ".claude" / "skills" / "agenv" / "SKILL.md").is_file()

    # 2. Exactly one isolated agenv run was created, verified PASS, and cleaned up
    runs_dir = agenv_home / "runs"
    assert runs_dir.is_dir()
    run_dirs = sorted(p for p in runs_dir.iterdir() if p.is_dir())
    assert len(run_dirs) >= 1, "Expected at least one agenv run directory"
    run_dir = run_dirs[-1]
    run_id = run_dir.name

    report_path = run_dir / "report.json"
    assert report_path.is_file(), f"Missing report.json in {run_dir}"
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["ok"] is True, f"Verify failed: {report}"
    assert report["status"] == "PASS", f"Verify status not PASS: {report}"
    assert report["tampered_files"] == []

    state = load_run_state(run_id, agenv_home=agenv_home)
    assert state.status == "CLEANED", f"Expected CLEANED status, got {state.status}"

    # 3. Real native subagent was dispatched (check either subagent_stats or transcript Agent calls)
    spawned = subagent_stats.get("spawned", 0) if isinstance(subagent_stats, dict) else 0
    assert spawned >= 1 or len(agent_calls) >= 1, (
        f"Expected >=1 native subagent dispatch! subagent_stats={subagent_stats}, "
        f"agent_calls={agent_calls}"
    )

    # 4. Fresh project tracked files are 100% untouched
    diff_proc = subprocess.run(
        ["git", "diff", "--stat"],
        cwd=project,
        env=_git_env(),
        capture_output=True,
        text=True,
        check=True,
    )
    assert diff_proc.stdout.strip() == "", f"Target project modified:\n{diff_proc.stdout}"

    # 5. Zero secret leaks across tmp_path & zero host global pollution
    _assert_zero_secret_leaks(tmp_path, api_key)
    assert not (Path.home() / ".claude").exists()
    assert not (Path.home() / ".codex").exists()
    assert not (Path.home() / ".dsh").exists()
    assert not (Path.home() / ".gemini" / "config").exists()
    if bashrc_mtime_before is not None:
        assert host_bashrc.stat().st_mtime_ns == bashrc_mtime_before

    summary = {
        "run_id": run_id,
        "wall_s": elapsed,
        "verify_status": report["status"],
        "state_status": state.status,
        "subagent_stats": subagent_stats,
        "agent_tool_calls": agent_calls,
        "result_preview": str(doc.get("result", ""))[:300],
    }
    print("\n=== ONE-PROMPT ONBOARDING LIVE SUMMARY ===\n" + json.dumps(summary, indent=2))
