"""Real install, MCP stdio probe, and live DeepSeek E2E tests for catalog agents.

Covers 4 diverse specialized agents from the 10-agent catalog:
1. `serena` (`code-nav::oraios::serena::main`) — real `create_env` + live stdio MCP
   JSON-RPC `initialize` & `tools/list` probe with `SERENA_HOME` isolation.
2. `mini-swe-agent` (`swe::swe-agent::mini-swe-agent::main`) — real `create_env`,
   `mini --help` isolation (`MSWEA_GLOBAL_CONFIG_DIR`), and live DeepSeek bug-fix E2E.
3. `openevolve` (`evolve::codelion::openevolve::main`) — real `create_env`,
   `openevolve-run --help`, and live DeepSeek optimization E2E on `claude-local` with
   frozen `evaluator.py` under `bwrap`.
4. `trailofbits-skills` (`security::trailofbits::trailofbits-skills::main@auditor`) —
   real `create_env` (9 upstream SKILL.md cards) + live DeepSeek read-only security audit
   on `dsh-local` (DeepSeek Harness) over a read-only snapshot (`ro-snapshot`).

All tests run strictly isolated inside `tmp_path` with zero host pollution and zero secret leaks.
"""

from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import json
import os
import select
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
RECIPES_DIR = REPO_ROOT / "recipes"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from agenv.adapters.dsh import (  # noqa: E402
    DshAdapter,
    build_dsh_headless_command,
    render_cordis_overlay_yaml,
)
from agenv.bootloader import init_harness, render_boot_md  # noqa: E402
from agenv.env_manager import create_env  # noqa: E402
from agenv.runner import (  # noqa: E402
    create_run,
    exec_in_run,
    finish_run,
    freeze_run,
    save_run_state,
    verify_run,
)
from agenv.schema import load_recipe, parse_agent_coord  # noqa: E402

CLAUDE_LOCAL_BIN = Path("/home/antigravity/bin/claude-local")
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


def _git_env() -> dict[str, str]:
    env = os.environ.copy()
    env["GIT_CONFIG_GLOBAL"] = os.devnull
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_AUTHOR_NAME"] = "agenv-e2e"
    env["GIT_AUTHOR_EMAIL"] = "agenv-e2e@example.invalid"
    env["GIT_COMMITTER_NAME"] = "agenv-e2e"
    env["GIT_COMMITTER_EMAIL"] = "agenv-e2e@example.invalid"
    return env


def _git_init_and_commit(repo_dir: Path, message: str = "Initial commit") -> None:
    genv = _git_env()
    subprocess.run(["git", "init", "-b", "main"], cwd=repo_dir, env=genv, check=True)
    subprocess.run(["git", "add", "."], cwd=repo_dir, env=genv, check=True)
    subprocess.run(["git", "commit", "-m", message], cwd=repo_dir, env=genv, check=True)


def _git_status_porcelain(repo_dir: Path) -> str:
    proc = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=repo_dir,
        env=_git_env(),
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _sha256_tree(root: Path) -> dict[str, str]:
    digests: dict[str, str] = {}
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root)
        if ".git" in rel.parts or ".dsh" in rel.parts or ".claude" in rel.parts:
            continue
        if p.is_file() and not p.is_symlink():
            digests[rel.as_posix()] = _sha256_file(p)
    return digests


def _assert_no_secret_in_tree(root: Path, secret: str) -> None:
    if not secret or not root.exists():
        return
    needle = secret.encode("utf-8")
    for path in root.rglob("*"):
        if path.is_symlink() or not path.is_file():
            continue
        if path.name == "runner-env.json":
            raise AssertionError(f"runner-env.json was not cleaned up: {path}")
        try:
            raw = path.read_bytes()
        except OSError:
            continue
        assert needle not in raw, f"Secret leaked into {path}"


def _assert_zero_host_pollution(bashrc_mtime_before: int | None) -> None:
    home = Path.home()
    assert not (home / ".serena").exists(), "~/.serena was polluted!"
    assert not (home / ".config" / "mini-swe-agent").exists(), "~/.config/mini-swe-agent polluted!"
    assert not (home / ".dsh").exists(), "~/.dsh was polluted!"
    assert not (home / ".claude").exists(), "~/.claude was polluted!"
    assert not (home / ".codex").exists(), "~/.codex was polluted!"
    host_bashrc = home / ".bashrc"
    if bashrc_mtime_before is not None and host_bashrc.exists():
        assert host_bashrc.stat().st_mtime_ns == bashrc_mtime_before


def _deepseek_claude_env(agenv_home: Path, claude_cfg: Path, api_key: str) -> dict[str, str]:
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
    """Real create_env('serena') + live stdio MCP initialize & tools/list with SERENA_HOME."""
    host_bashrc = Path.home() / ".bashrc"
    bashrc_mtime_before = host_bashrc.stat().st_mtime_ns if host_bashrc.exists() else None
    assert not (Path.home() / ".serena").exists()

    agenv_home = tmp_path / "agenv-home"
    meta = create_env("serena", agenv_home=agenv_home, recipes_dir=RECIPES_DIR)
    assert meta.name == "serena"
    assert "serena" in meta.shims
    serena_shim = Path(meta.shims_dir) / "serena"
    assert serena_shim.is_file() and os.access(serena_shim, os.X_OK)

    recipe, _ = load_recipe("code-nav::oraios::serena::main", recipes_dir=RECIPES_DIR)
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

    proc = subprocess.Popen(
        [str(serena_shim), *args],
        cwd=py_repo,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        text=True,
    )
    stderr_out = ""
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
            _, stderr_out = proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            _, stderr_out = proc.communicate()

    assert (serena_home / "serena_config.yml").is_file(), (
        f"Expected Serena config inside SERENA_HOME={serena_home}, stderr={stderr_out[-400:]}"
    )
    _assert_zero_host_pollution(bashrc_mtime_before)


def test_real_create_env_mini_swe_agent_and_cli_isolation(tmp_path: Path) -> None:
    """Real create_env('mini-swe-agent') + `mini --help` with zero ~/.config/mini-swe-agent."""
    host_bashrc = Path.home() / ".bashrc"
    bashrc_mtime_before = host_bashrc.stat().st_mtime_ns if host_bashrc.exists() else None
    assert not (Path.home() / ".config" / "mini-swe-agent").exists()

    agenv_home = tmp_path / "agenv-home"
    meta = create_env("mini-swe-agent", agenv_home=agenv_home, recipes_dir=RECIPES_DIR)
    assert meta.name == "mini-swe-agent"
    assert "mini" in meta.shims
    assert "mini-swe-agent" in meta.shims

    mini_shim = Path(meta.shims_dir) / "mini"
    assert mini_shim.is_file() and os.access(mini_shim, os.X_OK)

    recipe, _ = load_recipe("swe::swe-agent::mini-swe-agent::main", recipes_dir=RECIPES_DIR)
    assert "MSWEA_GLOBAL_CONFIG_DIR" in recipe.runtime.env_passthrough

    mswea_cfg = tmp_path / "mswea-global-config"
    env = os.environ.copy()
    env["MSWEA_GLOBAL_CONFIG_DIR"] = str(mswea_cfg)
    env["MSWEA_CONFIGURED"] = "true"
    env["MSWEA_SILENT_STARTUP"] = "1"
    env["XDG_CACHE_HOME"] = str(tmp_path / "cache")

    proc = subprocess.run(
        [str(mini_shim), "--help"],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, f"mini --help failed:\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}"
    assert "--model" in proc.stdout
    assert "--task" in proc.stdout
    assert mswea_cfg.is_dir()
    _assert_zero_host_pollution(bashrc_mtime_before)


def test_real_create_env_openevolve_and_cli_help(tmp_path: Path) -> None:
    """Real create_env('openevolve') + `openevolve-run --help` via isolated shim."""
    host_bashrc = Path.home() / ".bashrc"
    bashrc_mtime_before = host_bashrc.stat().st_mtime_ns if host_bashrc.exists() else None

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
    _assert_zero_host_pollution(bashrc_mtime_before)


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

    host_bashrc = Path.home() / ".bashrc"
    bashrc_mtime_before = host_bashrc.stat().st_mtime_ns if host_bashrc.exists() else None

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
        "security::trailofbits::trailofbits-skills::main@auditor"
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
        _assert_zero_host_pollution(bashrc_mtime_before)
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

    host_bashrc = Path.home() / ".bashrc"
    bashrc_mtime_before = host_bashrc.stat().st_mtime_ns if host_bashrc.exists() else None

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
        assert "Read-only file system" in tamper_probe["stderr"]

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
            opt_repo / ".claude" / "skills" / "agenv" / "SKILL.md",
        ):
            if rel_path.exists():
                rel_path.unlink()
        assert _git_status_porcelain(opt_repo) == ""

        _assert_no_secret_in_tree(tmp_path, api_key)
        _assert_zero_host_pollution(bashrc_mtime_before)
        print(
            f"\n=== TEST B (openevolve::evolver @ claude-local + bwrap) PASS in {elapsed}s: "
            f"metrics={metrics} ==="
        )
    finally:
        if not cleaned:
            with contextlib.suppress(Exception):
                finish_run(run_id, cleanup=True, agenv_home=agenv_home)


@pytest.mark.live_llm
def test_live_mini_swe_agent_bugfix_verified(tmp_path: Path) -> None:
    """Test C: Real mini-swe-agent `mini` CLI solving a bug inside bwrap + verify_run PASS."""
    api_key = _resolve_deepseek_api_key()
    if not api_key:
        pytest.skip("DEEPSEEK_API_KEY not set in env or .env.local")

    host_bashrc = Path.home() / ".bashrc"
    bashrc_mtime_before = host_bashrc.stat().st_mtime_ns if host_bashrc.exists() else None
    assert not (Path.home() / ".config" / "mini-swe-agent").exists()

    # Build a small Python repo with a real failing pytest test
    bug_repo = tmp_path / "range_bug_repo"
    (bug_repo / "pkg").mkdir(parents=True)
    (bug_repo / "tests").mkdir(parents=True)
    (bug_repo / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (bug_repo / "pkg" / "ranges.py").write_text(
        '"""Merge overlapping integer intervals."""\n\n'
        "def merge_intervals(intervals: list[tuple[int, int]]) -> list[tuple[int, int]]:\n"
        "    if not intervals:\n"
        "        return []\n"
        "    ordered = sorted(intervals, key=lambda pair: pair[0])\n"
        "    merged = [ordered[0]]\n"
        "    for start, end in ordered[1:]:\n"
        "        prev_start, prev_end = merged[-1]\n"
        "        # BUG 1: strict `<` instead of `<=` (misses touching intervals)\n"
        "        # BUG 2: overwrites end without max(prev_end, end) (shrinks nested)\n"
        "        if start < prev_end:\n"
        "            merged[-1] = (prev_start, end)\n"
        "        else:\n"
        "            merged.append((start, end))\n"
        "    return merged\n",
        encoding="utf-8",
    )
    (bug_repo / "tests" / "test_ranges.py").write_text(
        "import sys\n"
        "from pathlib import Path\n\n"
        "sys.path.insert(0, str(Path(__file__).resolve().parents[1]))\n"
        "from pkg.ranges import merge_intervals\n\n\n"
        "def test_merge_overlapping_and_touching() -> None:\n"
        "    assert merge_intervals([(1, 3), (3, 5), (7, 9)]) == [(1, 5), (7, 9)]\n\n\n"
        "def test_merge_nested_interval() -> None:\n"
        "    assert merge_intervals([(1, 10), (2, 5), (6, 8)]) == [(1, 10)]\n\n\n"
        "def test_merge_unsorted_and_empty() -> None:\n"
        "    assert merge_intervals([]) == []\n"
        "    assert merge_intervals([(5, 7), (1, 4), (4, 6)]) == [(1, 7)]\n",
        encoding="utf-8",
    )
    _git_init_and_commit(bug_repo, "Initial buggy merge_intervals repo")
    ranges_sha_before = _sha256_file(bug_repo / "pkg" / "ranges.py")

    agenv_home = tmp_path / "agenv-home"
    env_meta = create_env("mini-swe-agent", agenv_home=agenv_home, recipes_dir=RECIPES_DIR)
    assert "mini" in env_meta.shims

    pkg_ref, role_id, _ = parse_agent_coord("mini-swe-agent::solver")
    assert role_id == "solver"
    recipe, recipe_path = load_recipe(pkg_ref, recipes_dir=RECIPES_DIR)

    run_state = create_run(
        recipe,
        recipe_path=recipe_path,
        target_repo=bug_repo,
        harness=["claude"],
        model_profile="deepseek-test",
        agenv_home=agenv_home,
    )
    run_id = run_state.run_id
    freeze_run(run_id, extra_protect=["tests/test_ranges.py"], agenv_home=agenv_home)

    # Run the REAL installed `mini` CLI shim headlessly inside bwrap via exec_in_run!
    task_prompt = (
        "Fix the bugs in `pkg/ranges.py` so that `pytest -q` passes completely. "
        "Do NOT modify `tests/test_ranges.py`. "
        "Run `pytest -q` to confirm all tests pass, then finish immediately."
    )
    venv_bin = str(Path(sys.executable).parent)
    base_path = os.environ.get("PATH", "")
    extra_env = {
        "PATH": f"{env_meta.shims_dir}{os.pathsep}{venv_bin}{os.pathsep}{base_path}",
        "DEEPSEEK_API_KEY": api_key,
        "OPENAI_API_KEY": api_key,
        "OPENAI_BASE_URL": "https://api.deepseek.com",
        "MSWEA_GLOBAL_CONFIG_DIR": "/tmp/mswea-config",
        "MSWEA_CONFIGURED": "true",
        "MSWEA_SILENT_STARTUP": "1",
        "MSWEA_COST_TRACKING": "ignore_errors",
    }

    cleaned = False
    t0 = time.monotonic()
    try:
        exec_res = exec_in_run(
            run_id,
            [
                "mini",
                "-m",
                "openai/deepseek-flash",
                "-t",
                task_prompt,
                "-y",
                "--exit-immediately",
                "-l",
                "0",
                "-o",
                "/tmp/mini-traj.json",
            ],
            role_id="solver",
            agenv_home=agenv_home,
            timeout_s=150.0,
            extra_env=extra_env,
        )
        elapsed = round(time.monotonic() - t0, 2)
        assert api_key not in exec_res["stdout"]
        assert api_key not in exec_res["stderr"]
        assert exec_res["returncode"] == 0, (
            f"mini CLI inside bwrap failed (rc={exec_res['returncode']}, elapsed={elapsed}s):\n"
            f"STDOUT:\n{exec_res['stdout'][-2000:]}\nSTDERR:\n{exec_res['stderr'][-2000:]}"
        )

        # Deterministic verify_run executes `pytest -q` and checks tests/test_ranges.py SHA-256
        report = verify_run(run_id, agenv_home=agenv_home)
        assert report.ok is True and report.status == "PASS", (
            f"verify_run failed: status={report.status}, tampered={report.tampered_files}, "
            f"stdout={report.verify_stdout}, stderr={report.verify_stderr}"
        )
        assert report.tampered_files == []

        # Cleanup and verify original target repo stayed untouched
        finish_run(run_id, cleanup=True, agenv_home=agenv_home)
        cleaned = True
        assert _sha256_file(bug_repo / "pkg" / "ranges.py") == ranges_sha_before
        assert _git_status_porcelain(bug_repo) == ""

        _assert_no_secret_in_tree(tmp_path, api_key)
        _assert_zero_host_pollution(bashrc_mtime_before)
        print(
            f"\n=== TEST C (mini-swe-agent `mini` CLI @ bwrap + DeepSeek) PASS in {elapsed}s ==="
        )
    finally:
        if not cleaned:
            with contextlib.suppress(Exception):
                finish_run(run_id, cleanup=True, agenv_home=agenv_home)
