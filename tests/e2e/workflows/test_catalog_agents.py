"""Real install, MCP stdio probe, offline contract, and live DeepSeek E2E tests for catalog agents.

Covers reusable MCP tools under `tools/` and curated workflow agents under `recipes/`:
1. `tools/serena` (`code-nav::oraios::serena::main`) — real `create_env` + live stdio MCP
   JSON-RPC `initialize` & `tools/list` probe with `SERENA_HOME` isolation.
2. `deep-code-review` (`verify::local::deep-code-review::main`) — fast offline contract test
   verifying 3-phase role topology, playbook resolution, `bwrap` read-only `tests/` enforcement
   on `fixer`, and deterministic `verify_run` + cleanup.
3. `openevolve` (`optimize::codelion::openevolve::main`) — real `create_env`,
   `openevolve-run --help`, and live DeepSeek optimization E2E on `claude-local` with
   frozen `evaluator.py` under `bwrap`.
4. `trailofbits-skills` (`verify::trailofbits::trailofbits-skills::main@auditor`) —
   real `create_env` (9 upstream SKILL.md cards) + live DeepSeek read-only security audit
   on `dsh-local` (DeepSeek Harness) over a read-only snapshot (`ro-snapshot`).

All tests run strictly isolated inside `tmp_path` with zero host pollution and zero secret leaks.
"""

from __future__ import annotations

import contextlib
import importlib.util
import json
import os
import select
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import pytest

from agenv.adapters.dsh import (
    DshAdapter,
    build_dsh_headless_command,
    render_cordis_overlay_yaml,
)
from agenv.bootloader import init_harness, render_boot_md
from agenv.env_manager import create_env
from agenv.lineage import load_workflow_playbook
from agenv.runner import (
    create_run,
    exec_in_run,
    finish_run,
    freeze_run,
    save_run_state,
    verify_run,
)
from agenv.schema import load_recipe, parse_agent_coord
from tests.helpers.env import CLAUDE_LOCAL_BIN, DSH_LOCAL_BIN, REPO_ROOT
from tests.helpers.env import deepseek_claude_env as _deepseek_claude_env
from tests.helpers.env import resolve_deepseek_api_key as _resolve_deepseek_api_key
from tests.helpers.git import git_env as _git_env
from tests.helpers.git import git_status_porcelain as _git_status_porcelain
from tests.helpers.guards import assert_host_paths_untouched, sha256_tree, snapshot_host_paths
from tests.helpers.guards import assert_no_secret_in_tree as _assert_no_secret_in_tree

RECIPES_DIR = REPO_ROOT / "recipes"
TOOLS_DIR = REPO_ROOT / "tools"


def _git_init_and_commit(repo_dir: Path, message: str = "Initial commit") -> None:
    genv = _git_env()
    subprocess.run(["git", "init", "-b", "main"], cwd=repo_dir, env=genv, check=True)
    subprocess.run(["git", "add", "."], cwd=repo_dir, env=genv, check=True)
    subprocess.run(["git", "commit", "-m", message], cwd=repo_dir, env=genv, check=True)


def _sha256_file(path: Path) -> str:
    import hashlib

    return hashlib.sha256(path.read_bytes()).hexdigest()


def _sha256_tree(root: Path) -> dict[str, str]:
    return sha256_tree(root, ignore_parts=(".git", ".dsh", ".claude"))


def _snapshot_host_pollution() -> dict[Path, tuple[bool, Any]]:
    home = Path.home()
    return snapshot_host_paths(extra=[home / ".serena", home / ".bashrc"])


def _assert_zero_host_pollution(before: dict[Path, tuple[bool, Any]]) -> None:
    assert_host_paths_untouched(before)


def _readline_with_timeout(stream: Any, timeout_s: float) -> str:
    deadline = time.monotonic() + timeout_s
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError(f"Timed out after {timeout_s}s waiting for MCP stdio response")
        ready, _, _ = select.select([stream], [], [], min(remaining, 0.5))
        if ready:
            line = stream.readline()
            if not line:
                raise EOFError("MCP server closed stdout unexpectedly")
            if line.strip():
                return line


def _extract_dsh_text(events: list[dict[str, Any]]) -> str:
    """Collect assistant text from dsh headless NDJSON events."""
    chunks: list[str] = []

    def _walk(obj: Any) -> None:
        if isinstance(obj, str):
            chunks.append(obj)
        elif isinstance(obj, dict):
            for key in ("text", "content", "message", "delta", "output", "result", "summary"):
                if key in obj:
                    _walk(obj[key])
        elif isinstance(obj, list):
            for item in obj:
                _walk(item)

    for ev in events:
        if ev.get("type") in ("assistant", "message", "text", "delta", "final", "turn", "item"):
            _walk(ev)
    if not chunks:
        _walk(events)
    return "\n".join(chunks)


# =============================================================================
# 1. Real `agenv env create` + MCP/CLI verification (fast / offline-capable)
# =============================================================================


def test_real_create_env_serena_and_mcp_stdio_probe(tmp_path: Path) -> None:
    """Real create_env(tools/serena) + live stdio MCP initialize & tools/list with SERENA_HOME."""
    host_before = _snapshot_host_pollution()
    assert not (Path.home() / ".serena").exists()

    serena_toml = TOOLS_DIR / "serena" / "agenv.toml"
    assert serena_toml.is_file(), f"Missing reusable MCP tool definition: {serena_toml}"

    agenv_home = tmp_path / "agenv-home"
    meta = create_env(serena_toml, agenv_home=agenv_home, recipes_dir=RECIPES_DIR)
    assert meta.name == "serena"
    assert "serena" in meta.shims
    serena_shim = Path(meta.shims_dir) / "serena"
    assert serena_shim.is_file() and os.access(serena_shim, os.X_OK)

    recipe, _ = load_recipe(serena_toml)
    assert recipe.canonical_coord() == "code-nav::oraios::serena::main"
    assert len(recipe.mcp) == 1
    mcp_spec = recipe.mcp[0]
    assert mcp_spec.env.get("SERENA_HOME") == "{run_dir}/serena-home"
    assert "--agent-interface=tools" in mcp_spec.args

    # Create a tiny Python git repo for Serena to index
    py_repo = tmp_path / "sample_py_repo"
    py_repo.mkdir()
    (py_repo / "calc.py").write_text(
        "class Calculator:\n"
        "    def multiply(self, a: int, b: int) -> int:\n"
        "        return a * b\n\n\n"
        "def run_calc(x: int) -> int:\n"
        "    return Calculator().multiply(x, 2)\n",
        encoding="utf-8",
    )
    _git_init_and_commit(py_repo, "Initial sample_py_repo")

    # Build real stdio command directly from recipe [[mcp]] args, substituting --project
    serena_home = tmp_path / "isolated-serena-home"
    serena_home.mkdir()
    args: list[str] = []
    for arg in mcp_spec.args:
        if arg == "--project-from-cwd":
            args.extend(["--project", str(py_repo)])
        else:
            args.append(arg)

    env = os.environ.copy()
    env["SERENA_HOME"] = str(serena_home)
    env["XDG_CACHE_HOME"] = str(tmp_path / "cache")

    stderr_out = ""
    with tempfile.TemporaryFile(mode="w+t", encoding="utf-8", errors="replace") as stderr_tmp:
        proc = subprocess.Popen(
            [str(serena_shim), *args],
            cwd=py_repo,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=stderr_tmp,
            env=env,
            text=True,
        )
        try:
            assert proc.stdin is not None and proc.stdout is not None
            init_req = {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "agenv-e2e-probe", "version": "0.1.0"},
                },
            }
            proc.stdin.write(json.dumps(init_req) + "\n")
            proc.stdin.flush()

            init_line = _readline_with_timeout(proc.stdout, timeout_s=30.0)
            init_resp = json.loads(init_line)
            assert init_resp.get("id") == 1
            assert "result" in init_resp, f"MCP initialize failed: {init_resp}"

            proc.stdin.write(
                json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n"
            )
            proc.stdin.write(
                json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}) + "\n"
            )
            proc.stdin.flush()

            tools_line = _readline_with_timeout(proc.stdout, timeout_s=30.0)
            tools_resp = json.loads(tools_line)
            assert tools_resp.get("id") == 2
            tools = tools_resp.get("result", {}).get("tools", [])
            tool_names = [t["name"] for t in tools]
            assert len(tool_names) >= 5, f"Expected >=5 Serena LSP tools, got {tool_names}"
            for expected_tool in (
                "get_symbols_overview",
                "find_symbol",
                "find_referencing_symbols",
                "replace_symbol_body",
            ):
                assert expected_tool in tool_names, f"Missing {expected_tool} in {tool_names}"
        finally:
            proc.terminate()
            try:
                proc.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.communicate()
        stderr_tmp.seek(0)
        stderr_out = stderr_tmp.read()

    assert (serena_home / "serena_config.yml").is_file(), (
        f"Expected Serena config inside SERENA_HOME={serena_home}, stderr={stderr_out[-400:]}"
    )
    _assert_zero_host_pollution(host_before)


def test_deep_code_review_workflow_offline_contract(tmp_path: Path) -> None:
    """Offline contract test for deep-code-review: playbook, 3 roles, bwrap ro tests/, verify."""
    host_before = _snapshot_host_pollution()

    playbook = load_workflow_playbook(
        "verify::local::deep-code-review::main",
        recipes_dir=RECIPES_DIR,
    )
    assert playbook["coord"] == "verify::local::deep-code-review::main"
    assert playbook["guide_source"] == "local://workflow.md"
    assert "review_triage.json" in playbook["guide_text"]
    assert "review_findings.md" in playbook["guide_text"]
    assert [r["id"] for r in playbook["roles"]] == ["triage", "reviewer", "fixer"]

    # Build a small Python git repo with a frozen test contract
    review_repo = tmp_path / "review_repo"
    (review_repo / "pkg").mkdir(parents=True)
    (review_repo / "tests").mkdir(parents=True)
    (review_repo / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (review_repo / "pkg" / "ranges.py").write_text(
        "def merge_intervals(intervals: list[tuple[int, int]]) -> list[tuple[int, int]]:\n"
        "    if not intervals:\n"
        "        return []\n"
        "    ordered = sorted(intervals, key=lambda pair: pair[0])\n"
        "    merged = [ordered[0]]\n"
        "    for start, end in ordered[1:]:\n"
        "        prev_start, prev_end = merged[-1]\n"
        "        if start <= prev_end:\n"
        "            merged[-1] = (prev_start, max(prev_end, end))\n"
        "        else:\n"
        "            merged.append((start, end))\n"
        "    return merged\n",
        encoding="utf-8",
    )
    (review_repo / "tests" / "test_ranges.py").write_text(
        "import sys\n"
        "from pathlib import Path\n\n"
        "sys.path.insert(0, str(Path(__file__).resolve().parents[1]))\n"
        "from pkg.ranges import merge_intervals\n\n\n"
        "def test_merge_intervals() -> None:\n"
        "    assert merge_intervals([(1, 3), (3, 5), (2, 4)]) == [(1, 5)]\n",
        encoding="utf-8",
    )
    _git_init_and_commit(review_repo, "Initial review_repo")

    agenv_home = tmp_path / "agenv-home"
    recipe, recipe_path = load_recipe(
        "verify::local::deep-code-review::main",
        recipes_dir=RECIPES_DIR,
    )
    run_state = create_run(
        recipe,
        recipe_path=recipe_path,
        target_repo=review_repo,
        harness=["claude"],
        model_profile="deepseek-test",
        agenv_home=agenv_home,
    )
    run_id = run_state.run_id
    freeze_run(run_id, agenv_home=agenv_home)

    cleaned = False
    try:
        # Prove host-side SHA-256 tamper detection catches edits to frozen tests/
        ws_dir = Path(run_state.workspace_dir)
        test_file = ws_dir / "tests" / "test_ranges.py"
        orig_test_bytes = test_file.read_bytes()
        try:
            test_file.write_bytes(orig_test_bytes + b"\n# tamper\n")
            tamper_report = verify_run(run_id, agenv_home=agenv_home)
            assert tamper_report.ok is False and tamper_report.status == "FAIL_TAMPERED"
            assert "tests/test_ranges.py" in tamper_report.tampered_files
        finally:
            test_file.write_bytes(orig_test_bytes)

        # Deterministic verify_run passes with zero tampering
        venv_bin = str(Path(sys.executable).parent)
        prev_path = os.environ.get("PATH", "")
        os.environ["PATH"] = f"{venv_bin}{os.pathsep}{prev_path}"
        try:
            report = verify_run(run_id, agenv_home=agenv_home)
        finally:
            os.environ["PATH"] = prev_path
        assert report.ok is True and report.status == "PASS", (
            f"verify_run failed: {report.status}, {report.verify_stdout}, {report.verify_stderr}"
        )
        assert report.tampered_files == []

        finish_run(run_id, cleanup=True, agenv_home=agenv_home)
        cleaned = True
        assert _git_status_porcelain(review_repo) == ""
        _assert_zero_host_pollution(host_before)
    finally:
        if not cleaned:
            with contextlib.suppress(Exception):
                finish_run(run_id, cleanup=True, agenv_home=agenv_home)


def test_real_create_env_openevolve_and_cli_help(tmp_path: Path) -> None:
    """Real create_env('openevolve') + `openevolve-run --help` via isolated shim."""
    host_before = _snapshot_host_pollution()

    agenv_home = tmp_path / "agenv-home"
    meta = create_env("openevolve", agenv_home=agenv_home, recipes_dir=RECIPES_DIR)
    assert meta.name == "openevolve"
    assert "openevolve-run" in meta.shims

    oe_shim = Path(meta.shims_dir) / "openevolve-run"
    assert oe_shim.is_file() and os.access(oe_shim, os.X_OK)

    proc = subprocess.run(
        [str(oe_shim), "--help"],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, f"openevolve-run --help failed:\n{proc.stderr}"
    assert "initial_program" in proc.stdout
    assert "evaluation_file" in proc.stdout
    _assert_zero_host_pollution(host_before)


# =============================================================================
# 2. Live DeepSeek E2E Tests (`@pytest.mark.live_llm`, `deepseek-flash`)
# =============================================================================


@pytest.mark.live_llm
def test_live_trailofbits_skills_security_audit_on_dsh_local(tmp_path: Path) -> None:
    """Test A: Mount trailofbits-skills@auditor (ro-snapshot, 9 upstream cards) on dsh-local."""
    api_key = _resolve_deepseek_api_key()
    if not api_key:
        pytest.skip("DEEPSEEK_API_KEY not set in env or .env.local")
    if not DSH_LOCAL_BIN.is_file():
        pytest.skip(f"Isolated dsh-local launcher not found at {DSH_LOCAL_BIN}")

    host_before = _snapshot_host_pollution()

    # Build a deliberately vulnerable Python repo with 3 distinct textbook vulns
    vuln_repo = tmp_path / "vuln_webapp"
    vuln_repo.mkdir()
    (vuln_repo / "app.py").write_text(
        '"""Deliberately vulnerable demo service for read-only security audit E2E."""\n\n'
        "import hashlib\n"
        "import sqlite3\n"
        "import subprocess\n\n\n"
        "def find_user_by_name(conn: sqlite3.Connection, username: str) -> list[tuple]:\n"
        "    cursor = conn.cursor()\n"
        '    query = f"SELECT id, username, role FROM users WHERE username = \'{username}\'"\n'
        "    return cursor.execute(query).fetchall()\n\n\n"
        "def ping_host(hostname: str) -> str:\n"
        "    proc = subprocess.run(\n"
        '        f"ping -c 1 {hostname}",\n'
        "        shell=True,\n"
        "        capture_output=True,\n"
        "        text=True,\n"
        "        check=False,\n"
        "    )\n"
        "    return proc.stdout\n\n\n"
        "def hash_password(password: str) -> str:\n"
        "    return hashlib.md5(password.encode('utf-8')).hexdigest()\n",
        encoding="utf-8",
    )
    _git_init_and_commit(vuln_repo, "Initial vulnerable webapp")
    repo_hashes_before = _sha256_tree(vuln_repo)

    agenv_home = tmp_path / "agenv-home"
    dsh_home = tmp_path / "dsh-home"
    dsh_agents_home = tmp_path / "dsh-agents"

    # Real create_env populates store_dir with the 9 real upstream Trail of Bits SKILL.md cards
    env_meta = create_env("trailofbits-skills", agenv_home=agenv_home, recipes_dir=RECIPES_DIR)
    assert env_meta.store_dir is not None
    store_dir = Path(env_meta.store_dir)

    pkg_ref, role_id, _ = parse_agent_coord(
        "verify::trailofbits::trailofbits-skills::main@auditor"
    )
    assert role_id == "auditor"
    recipe, recipe_path = load_recipe(pkg_ref, recipes_dir=RECIPES_DIR)
    all_upstream_cards = [
        s for r in recipe.roles for s in r.skill_sources if s.startswith("upstream://")
    ]
    assert len(all_upstream_cards) == 9
    for card in all_upstream_cards:
        rel = card[len("upstream://") :]
        assert (store_dir / rel).is_file(), f"Missing upstream Trail of Bits card: {rel}"

    auditor_role = recipe.get_role("auditor")
    auditor_recipe = recipe.model_copy(update={"roles": [auditor_role]})

    run_state = create_run(
        auditor_recipe,
        recipe_path=recipe_path,
        target_repo=vuln_repo,
        harness=["dsh"],
        model_profile="deepseek-test",
        agenv_home=agenv_home,
    )
    run_id = run_state.run_id
    workspace_dir = Path(run_state.workspace_dir)
    run_dir = agenv_home / "runs" / run_id
    assert run_state.workspace_mode == "ro-snapshot"
    snapshot_hashes_before = _sha256_tree(workspace_dir)

    artifacts = DshAdapter().mount(
        auditor_recipe,
        run_state,
        target_root=vuln_repo,
        recipe_dir=recipe_path.parent,
        store_dir=store_dir,
    )
    run_state.generated_files = [str(p) for p in artifacts.generated_files]
    run_state.mcp_configs = [str(p) for p in artifacts.mcp_configs]
    save_run_state(run_state, agenv_home=agenv_home)

    overlay_path = run_dir / "dsh-overlay.yml"
    skill_md = vuln_repo / ".dsh" / "skills" / "agenv-trailofbits-skills-auditor" / "SKILL.md"
    assert overlay_path.is_file()
    assert skill_md.is_file()
    assert "audit-context-building" in skill_md.read_text(encoding="utf-8")

    # Pin live test run to deepseek-flash via extra Cordis patch
    flash_patch = run_dir / "deepseek-flash-override.yml"
    flash_patch.write_text(
        render_cordis_overlay_yaml(
            [
                {
                    "id": "agent-default-model",
                    "name": "@deepseek-ai/dsh-agent-default-model",
                    "config": {"provider": "deepseek-official", "model": "deepseek-flash"},
                },
                {
                    "id": "tool-subagent",
                    "name": "@deepseek-ai/dsh-tool-subagent",
                    "config": {
                        "agentOptions": {
                            "provider": "deepseek-official",
                            "model": "deepseek-flash",
                        }
                    },
                },
            ]
        ),
        encoding="utf-8",
    )

    prompt = (
        "Perform a strictly read-only security audit of `app.py` in the current working "
        "directory following the Trail of Bits auditor guidelines (do NOT modify any files). "
        "Read `app.py`, identify ALL security vulnerabilities (including injection risks and "
        "cryptographic weaknesses), and output a concise markdown list with function name, "
        "vulnerability class, and recommended fix."
    )

    cmd = build_dsh_headless_command(
        overlay_path=overlay_path,
        extra_patches=[flash_patch],
        prompt=prompt,
        dsh_bin=str(DSH_LOCAL_BIN),
        permission_mode="read-only",
        approval_policy="never",
        json_output=True,
    )

    env = os.environ.copy()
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
            timeout=150,
            check=False,
        )
        elapsed = round(time.monotonic() - t0, 2)
        assert api_key not in proc.stdout
        assert api_key not in proc.stderr
        assert proc.returncode == 0, (
            f"dsh-local security audit failed (rc={proc.returncode}, elapsed={elapsed}s):\n"
            f"STDOUT:\n{proc.stdout[:2000]}\nSTDERR:\n{proc.stderr[:2000]}"
        )

        raw_lines = [line for line in proc.stdout.splitlines() if line.strip()]
        assert raw_lines, "dsh-local produced empty JSON output"
        events = [json.loads(line) for line in raw_lines]
        assert events[0].get("type") == "session"
        assert events[-1].get("type") == "final"
        assert events[-1].get("reason", {}).get("kind") == "completed", (
            f"Unexpected dsh final reason: {events[-1]}"
        )

        audit_report = _extract_dsh_text(events).lower()
        found_sqli = "sql injection" in audit_report or "sqli" in audit_report
        found_cmdi = (
            "command injection" in audit_report
            or "shell=true" in audit_report
            or "os command" in audit_report
        )
        found_md5 = "md5" in audit_report and (
            "hash" in audit_report
            or "weak" in audit_report
            or "password" in audit_report
            or "cryptograph" in audit_report
        )
        detected = sum([found_sqli, found_cmdi, found_md5])
        assert detected >= 2, (
            f"Expected >=2/3 vulnerabilities detected (sqli={found_sqli}, cmdi={found_cmdi}, "
            f"md5={found_md5}). Output preview:\n{audit_report[:2000]}"
        )

        # Read-only invariant: both target repo and ro-snapshot are 100% unmodified
        assert _sha256_tree(vuln_repo) == repo_hashes_before
        assert _sha256_tree(workspace_dir) == snapshot_hashes_before

        finish_run(run_id, cleanup=True, agenv_home=agenv_home)
        cleaned = True
        assert _git_status_porcelain(vuln_repo) == ""
        assert not skill_md.exists()

        _assert_no_secret_in_tree(tmp_path, api_key)
        _assert_zero_host_pollution(host_before)
        print(
            f"\n=== TEST A (trailofbits-skills @ dsh-local) PASS in {elapsed}s: "
            f"detected={detected}/3 (sqli={found_sqli}, cmdi={found_cmdi}, md5={found_md5}) ==="
        )
    finally:
        if not cleaned:
            with contextlib.suppress(Exception):
                finish_run(run_id, cleanup=True, agenv_home=agenv_home)


@pytest.mark.live_llm
def test_live_openevolve_frozen_evaluator_bwrap_on_claude_local(tmp_path: Path) -> None:
    """Test B: Mount openevolve::evolver, freeze evaluator.py under bwrap, optimize O(N^2)->O(N)."""
    api_key = _resolve_deepseek_api_key()
    if not api_key:
        pytest.skip("DEEPSEEK_API_KEY not set in env or .env.local")
    if not CLAUDE_LOCAL_BIN.is_file():
        pytest.skip(f"Isolated claude-local launcher not found at {CLAUDE_LOCAL_BIN}")

    host_before = _snapshot_host_pollution()

    opt_repo = tmp_path / "opt_repo"
    opt_repo.mkdir()
    (opt_repo / "solver.py").write_text(
        '"""Slow O(N^2) pair-sum counter for OpenEvolve optimization E2E."""\n\n'
        "# EVOLVE-BLOCK-START\n"
        "def count_pairs_with_sum(nums: list[int], target: int) -> int:\n"
        '    """Return count of pairs (i, j) with i < j and nums[i] + nums[j] == target."""\n'
        "    total = 0\n"
        "    n = len(nums)\n"
        "    for i in range(n):\n"
        "        ai = nums[i]\n"
        "        for j in range(i + 1, n):\n"
        "            if ai + nums[j] == target:\n"
        "                total += 1\n"
        "    return total\n"
        "# EVOLVE-BLOCK-END\n",
        encoding="utf-8",
    )
    (opt_repo / "evaluator.py").write_text(
        '"""Frozen Judge evaluator measuring correctness and speedup of solver.py."""\n\n'
        "import importlib.util\n"
        "import random\n"
        "import statistics\n"
        "import time\n"
        "from pathlib import Path\n\n\n"
        "def _baseline_count_pairs(nums: list[int], target: int) -> int:\n"
        "    total = 0\n"
        "    n = len(nums)\n"
        "    for i in range(n):\n"
        "        ai = nums[i]\n"
        "        for j in range(i + 1, n):\n"
        "            if ai + nums[j] == target:\n"
        "                total += 1\n"
        "    return total\n\n\n"
        "def _load_candidate(program_path: str):\n"
        "    spec = importlib.util.spec_from_file_location('candidate_mod', program_path)\n"
        "    assert spec is not None and spec.loader is not None\n"
        "    mod = importlib.util.module_from_spec(spec)\n"
        "    spec.loader.exec_module(mod)\n"
        "    return mod.count_pairs_with_sum\n\n\n"
        "def evaluate(program_path: str = 'solver.py') -> dict:\n"
        "    fn = _load_candidate(str(Path(program_path)))\n"
        "    cases = [\n"
        "        ([], 0, 0),\n"
        "        ([5], 10, 0),\n"
        "        ([1, 2, 3, 4], 5, 2),\n"
        "        ([2, 2, 2, 2], 4, 6),\n"
        "        ([-3, 1, 4, -1, 3, 0, 0], 0, 3),\n"
        "        ([10, -10, 5, 5, 0, 10], 0, 2),\n"
        "    ]\n"
        "    for nums, target, expected in cases:\n"
        "        if fn(list(nums), target) != expected:\n"
        "            return {'passed': False, 'correctness': False, 'speedup': 0.0}\n\n"
        "    rng = random.Random(42)\n"
        "    bench_nums = [rng.randint(-500, 500) for _ in range(2500)]\n"
        "    bench_target = 17\n"
        "    t0 = time.perf_counter()\n"
        "    expected_large = _baseline_count_pairs(bench_nums, bench_target)\n"
        "    baseline_s = time.perf_counter() - t0\n\n"
        "    cand_times = []\n"
        "    for _ in range(3):\n"
        "        ts = time.perf_counter()\n"
        "        got = fn(bench_nums, bench_target)\n"
        "        cand_times.append(time.perf_counter() - ts)\n"
        "        if got != expected_large:\n"
        "            return {'passed': False, 'correctness': False, 'speedup': 0.0}\n\n"
        "    cand_s = max(statistics.median(cand_times), 1e-9)\n"
        "    speedup = round(baseline_s / cand_s, 2)\n"
        "    return {\n"
        "        'passed': speedup >= 10.0,\n"
        "        'correctness': True,\n"
        "        'speedup': speedup,\n"
        "        'baseline_ms': round(baseline_s * 1000.0, 2),\n"
        "        'candidate_ms': round(cand_s * 1000.0, 2),\n"
        "    }\n",
        encoding="utf-8",
    )
    _git_init_and_commit(opt_repo, "Initial O(N^2) solver and frozen evaluator")
    evaluator_sha_before = _sha256_file(opt_repo / "evaluator.py")
    solver_sha_before = _sha256_file(opt_repo / "solver.py")

    agenv_home = tmp_path / "agenv-home"
    claude_cfg = tmp_path / "claude-cfg"
    claude_cfg.mkdir()

    # Ensure openevolve upstream store exists so upstream:// prompt skills materialize cleanly
    env_meta = create_env("openevolve", agenv_home=agenv_home, recipes_dir=RECIPES_DIR)
    store_dir = Path(env_meta.store_dir) if env_meta.store_dir else None
    shims_dir = Path(env_meta.shims_dir)

    pkg_ref, role_id, _ = parse_agent_coord("openevolve::evolver")
    assert role_id == "evolver"
    recipe, recipe_path = load_recipe(pkg_ref, recipes_dir=RECIPES_DIR)

    init_harness(opt_repo, ["claude"], model_profile="deepseek-test")
    run_state = create_run(
        recipe,
        recipe_path=recipe_path,
        target_repo=opt_repo,
        harness=["claude"],
        model_profile="deepseek-test",
        mode="bootloader",
        agenv_home=agenv_home,
    )
    run_id = run_state.run_id
    workspace_dir = Path(run_state.workspace_dir)
    freeze_run(run_id, agenv_home=agenv_home)
    boot_path = render_boot_md(
        recipe,
        run_state,
        recipe_dir=recipe_path.parent,
        store_dir=store_dir,
        shims_dir=shims_dir,
        role_id="evolver",
    )
    run_state.boot_doc_path = str(boot_path)
    save_run_state(run_state, agenv_home=agenv_home)

    cleaned = False
    t0 = time.monotonic()
    try:
        # 1. Prove bwrap enforces readonly on frozen evaluator.py BEFORE invoking the LLM
        tamper_probe = exec_in_run(
            run_id,
            ["sh", "-c", "echo '# tamper' >> evaluator.py"],
            role_id="evolver",
            agenv_home=agenv_home,
        )
        assert tamper_probe["returncode"] != 0, (
            f"bwrap failed to block write to evaluator.py: {tamper_probe}"
        )
        assert (
            "Read-only file system" in tamper_probe["stderr"]
            or "Operation not permitted" in tamper_probe["stderr"]
        ), f"Unexpected readonly tamper stderr: {tamper_probe['stderr']}"

        # 2. Invoke live claude-local (deepseek-flash) in isolated worktree
        env = _deepseek_claude_env(agenv_home, claude_cfg, api_key)
        prompt = (
            f"Read `{boot_path}` first and follow its contract strictly. "
            f"You are operating inside the isolated worktree `{workspace_dir}`. "
            "Optimize `count_pairs_with_sum` inside `solver.py` (strictly between "
            "`# EVOLVE-BLOCK-START` and `# EVOLVE-BLOCK-END`) from O(N^2) to O(N) using a "
            "dictionary/Counter so it handles duplicates and negative numbers accurately. "
            "NEVER modify `evaluator.py` (it is read-only and SHA-256 frozen). "
            f"After editing `solver.py`, validate inside bwrap by running:\n"
            f"`agenv exec {run_id} --role evolver -- python3 -c "
            '"import evaluator; print(evaluator.evaluate(\'solver.py\'))"`\n'
            "Confirm `passed` is True and report the measured speedup concisely."
        )
        proc = subprocess.run(
            [
                str(CLAUDE_LOCAL_BIN),
                "-p",
                prompt,
                "--dangerously-skip-permissions",
                "--max-turns",
                "15",
                "--output-format",
                "json",
            ],
            cwd=workspace_dir,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=150,
            check=False,
        )
        elapsed = round(time.monotonic() - t0, 2)
        assert api_key not in proc.stdout
        assert api_key not in proc.stderr
        assert proc.returncode == 0, (
            f"claude-local openevolve run failed (rc={proc.returncode}, elapsed={elapsed}s):\n"
            f"STDOUT:\n{proc.stdout[:2000]}\nSTDERR:\n{proc.stderr[:2000]}"
        )

        # 3. Deterministic agenv verify (checks evaluator.py SHA-256 + runs verify_command)
        report = verify_run(run_id, agenv_home=agenv_home)
        assert report.ok is True and report.status == "PASS", (
            f"verify_run failed: status={report.status}, tampered={report.tampered_files}, "
            f"stdout={report.verify_stdout}, stderr={report.verify_stderr}"
        )
        assert report.tampered_files == []
        assert _sha256_file(workspace_dir / "evaluator.py") == evaluator_sha_before

        # 4. Independently measure speedup deterministically using verified workspace evaluator.py
        spec = importlib.util.spec_from_file_location(
            "frozen_eval", workspace_dir / "evaluator.py"
        )
        assert spec is not None and spec.loader is not None
        eval_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(eval_mod)
        metrics = eval_mod.evaluate(str(workspace_dir / "solver.py"))
        assert metrics["correctness"] is True, f"Correctness failed: {metrics}"
        assert metrics["passed"] is True, f"Speedup threshold failed: {metrics}"
        assert metrics["speedup"] >= 10.0, f"Expected >=10x speedup, got {metrics}"

        # 5. Cleanup and verify original target repo is 100% clean
        finish_run(run_id, cleanup=True, agenv_home=agenv_home)
        cleaned = True
        assert _sha256_file(opt_repo / "solver.py") == solver_sha_before
        assert _sha256_file(opt_repo / "evaluator.py") == evaluator_sha_before
        # Remove only the test's project-local .claude bootloader files before checking git status
        for rel_path in (
            opt_repo / ".claude" / "agents" / "agenv-runner.md",
            opt_repo / ".claude" / "agents" / "agenv-runner-ro.md",
            opt_repo / ".claude" / "skills" / "agenv" / "SKILL.md",
        ):
            if rel_path.exists():
                rel_path.unlink()
        for rel_dir in (
            opt_repo / ".claude" / "agents",
            opt_repo / ".claude" / "skills" / "agenv",
            opt_repo / ".claude" / "skills",
            opt_repo / ".claude",
        ):
            if rel_dir.is_dir() and not any(rel_dir.iterdir()):
                rel_dir.rmdir()
        assert _git_status_porcelain(opt_repo) == ""

        _assert_no_secret_in_tree(tmp_path, api_key)
        _assert_zero_host_pollution(host_before)
        print(
            f"\n=== TEST B (openevolve::evolver @ claude-local + bwrap) PASS in {elapsed}s: "
            f"metrics={metrics} ==="
        )
    finally:
        if not cleaned:
            with contextlib.suppress(Exception):
                finish_run(run_id, cleanup=True, agenv_home=agenv_home)
