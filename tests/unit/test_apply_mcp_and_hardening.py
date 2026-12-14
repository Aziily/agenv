"""Unit tests for `agenv apply`, bridge auth tokens, run-scoped MCP wiring, and .pth envs."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from typing import Any

import pytest
from typer.testing import CliRunner

from agenv.adapters.base import build_system_prompt_body
from agenv.bridges._common import resolve_chat_completions_url
from agenv.bridges.gemini_proxy import GeminiToChatBridge
from agenv.bridges.responses_proxy import ResponsesToChatBridge
from agenv.cli import app
from agenv.env_manager import create_env, inspect_env, install_package
from agenv.errors import AgenvError, RunStateError
from agenv.orchestrator import execute_agent_run
from agenv.paths import run_dir_for
from agenv.runner import apply_run_patch
from agenv.schema import RunState, load_recipe

runner = CliRunner()


def _init_git_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "test@agenv.local"],
        cwd=repo,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "agenv test"],
        cwd=repo,
        check=True,
        capture_output=True,
    )
    (repo / "hello.py").write_text("def greet():\n    return 'old'\n", encoding="utf-8")
    subprocess.run(["git", "add", "hello.py"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)


def _sample_patch() -> str:
    return (
        "diff --git a/hello.py b/hello.py\n"
        "--- a/hello.py\n"
        "+++ b/hello.py\n"
        "@@ -1,2 +1,2 @@\n"
        " def greet():\n"
        "-    return 'old'\n"
        "+    return 'new'\n"
    )


def _write_verified_regular_run(
    agenv_home: Path,
    run_id: str,
    target_repo: Path,
    *,
    patch_text: str | None = None,
    verify_ok: bool = True,
    verify_status: str = "PASS",
    write_report: bool = True,
) -> Path:
    rdir = run_dir_for(run_id, agenv_home)
    rdir.mkdir(parents=True, exist_ok=True)
    diff_path = rdir / "diff.patch"
    diff_path.write_text(
        _sample_patch() if patch_text is None else patch_text,
        encoding="utf-8",
    )
    state_payload = {
        "run_id": run_id,
        "agent_name": "smoke-refactor",
        "recipe_path": str(agenv_home / "recipes" / "smoke-refactor" / "agenv.toml"),
        "target_repo": str(target_repo),
        "workspace_dir": str(rdir / "workspace"),
        "workspace_mode": "git-worktree",
        "harness": ["claude"],
        "status": "COMPLETED",
        "audit_log_path": str(rdir / "audit.jsonl"),
        "report_path": str(rdir / "report.json") if write_report else None,
    }
    (rdir / "state.json").write_text(json.dumps(state_payload), encoding="utf-8")
    if write_report:
        report_payload = {
            "ok": verify_ok,
            "status": verify_status,
            "run_id": run_id,
            "diff_path": str(diff_path),
            "tampered": [] if verify_ok else ["tests/test_app.py"],
        }
        (rdir / "report.json").write_text(json.dumps(report_payload), encoding="utf-8")
    return rdir


def _write_flow_run(
    agenv_home: Path,
    run_id: str,
    target_repo: Path,
    *,
    ok: bool = True,
    patch_text: str | None = None,
) -> Path:
    rdir = run_dir_for(run_id, agenv_home)
    rdir.mkdir(parents=True, exist_ok=True)
    diff_path = rdir / "diff.patch"
    diff_path.write_text(
        _sample_patch() if patch_text is None else patch_text,
        encoding="utf-8",
    )
    flow_report = {
        "ok": ok,
        "run_id": run_id,
        "target_root": str(target_repo),
        "diff_path": str(diff_path),
        "halt_reason": None if ok else "gate::verify failed",
    }
    (rdir / "flow_report.json").write_text(json.dumps(flow_report), encoding="utf-8")
    return rdir


def test_apply_regular_run_check_apply_and_branch(tmp_path: Path) -> None:
    agenv_home = tmp_path / "agenv-home"
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    _write_verified_regular_run(agenv_home, "run-apply-ok", repo)

    chk = apply_run_patch("run-apply-ok", check=True, agenv_home=agenv_home)
    assert chk["ok"] is True
    assert chk["check_only"] is True
    assert chk["applied"] is False
    assert chk["files_changed"] == ["hello.py"]
    assert "return 'old'" in (repo / "hello.py").read_text(encoding="utf-8")

    applied = apply_run_patch(
        "run-apply-ok",
        branch="feat/verified-fix",
        agenv_home=agenv_home,
    )
    assert applied["ok"] is True
    assert applied["applied"] is True
    assert applied["branch"] == "feat/verified-fix"
    assert "return 'new'" in (repo / "hello.py").read_text(encoding="utf-8")
    br = subprocess.run(
        ["git", "branch", "--show-current"],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    )
    assert br.stdout.strip() == "feat/verified-fix"


def test_apply_flow_run_and_empty_diff(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    agenv_home = tmp_path / "agenv-home"
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    _write_flow_run(agenv_home, "flow-ok", repo)
    _write_flow_run(agenv_home, "flow-empty", repo, patch_text="")

    monkeypatch.setenv("AGENV_HOME", str(agenv_home))
    res_empty = runner.invoke(app, ["apply", "flow-empty", "--json"])
    assert res_empty.exit_code == 0, res_empty.output
    data_empty = json.loads(res_empty.output)
    assert data_empty["ok"] is True
    assert data_empty["empty_diff"] is True
    assert data_empty["applied"] is False

    res_apply = runner.invoke(app, ["apply", "flow-ok", "--json"])
    assert res_apply.exit_code == 0, res_apply.output
    data_apply = json.loads(res_apply.output)
    assert data_apply["ok"] is True
    assert data_apply["run_kind"] == "flow"
    assert data_apply["applied"] is True
    assert "return 'new'" in (repo / "hello.py").read_text(encoding="utf-8")


def test_apply_fail_closed_and_dirty_repo_rules(tmp_path: Path) -> None:
    agenv_home = tmp_path / "agenv-home"
    repo = tmp_path / "repo"
    _init_git_repo(repo)

    # 1. Unverified run rejected even with force=True
    _write_verified_regular_run(agenv_home, "run-unverified", repo, write_report=False)
    with pytest.raises(RunStateError, match="not been verified"):
        apply_run_patch("run-unverified", force=True, agenv_home=agenv_home)

    # 2. Tampered run rejected even with force=True
    _write_verified_regular_run(
        agenv_home,
        "run-tampered",
        repo,
        verify_ok=False,
        verify_status="FAIL_TAMPERED",
    )
    with pytest.raises(RunStateError, match="FAIL_TAMPERED"):
        apply_run_patch("run-tampered", force=True, agenv_home=agenv_home)

    # 3. Failed flow run rejected even with force=True
    _write_flow_run(agenv_home, "flow-failed", repo, ok=False)
    with pytest.raises(RunStateError, match="failed flow run"):
        apply_run_patch("flow-failed", force=True, agenv_home=agenv_home)

    # 4. Symlinked diff.patch outside run_dir rejected
    outside = tmp_path / "outside.patch"
    outside.write_text(_sample_patch(), encoding="utf-8")
    rdir = _write_verified_regular_run(agenv_home, "run-symlink", repo)
    (rdir / "diff.patch").unlink()
    (rdir / "diff.patch").symlink_to(outside)
    with pytest.raises(RunStateError, match="symlinked diff.patch"):
        apply_run_patch("run-symlink", agenv_home=agenv_home)

    # 5. Dirty working tree rejected without --force, allowed with --force when PASS
    _write_verified_regular_run(agenv_home, "run-dirty", repo)
    (repo / "untracked.txt").write_text("dirty\n", encoding="utf-8")
    with pytest.raises(RunStateError, match="uncommitted changes"):
        apply_run_patch("run-dirty", agenv_home=agenv_home)
    forced = apply_run_patch("run-dirty", force=True, agenv_home=agenv_home)
    assert forced["applied"] is True
    assert "return 'new'" in (repo / "hello.py").read_text(encoding="utf-8")


def test_resolve_chat_completions_url_rejects_non_http_schemes() -> None:
    assert (
        resolve_chat_completions_url("https://api.deepseek.com")
        == "https://api.deepseek.com/chat/completions"
    )
    assert (
        resolve_chat_completions_url("http://127.0.0.1:8080/v1")
        == "http://127.0.0.1:8080/v1/chat/completions"
    )
    for bad in ("file:///etc/passwd", "ftp://example.com/v1", "api.deepseek.com/v1", ""):
        with pytest.raises(ValueError, match="http://|https://|non-empty"):
            resolve_chat_completions_url(bad)


class _MockChatUpstream(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        _ = self.rfile.read(length)
        payload = {
            "id": "chatcmpl-test",
            "model": "deepseek-flash",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": "ok"},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        }
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


def test_loopback_bridges_enforce_expected_auth_token() -> None:
    upstream = HTTPServer(("127.0.0.1", 0), _MockChatUpstream)
    up_thread = Thread(target=upstream.serve_forever, daemon=True)
    up_thread.start()
    up_url = f"http://127.0.0.1:{upstream.server_port}/v1"

    try:
        token = "per-run-secret-token-xyz"
        with ResponsesToChatBridge(
            up_url,
            api_key="real-upstream-key",
            expected_auth_token=token,
        ) as resp_bridge:
            body = json.dumps({"model": "deepseek-flash", "input": "hi"}).encode("utf-8")
            req_bad = urllib.request.Request(
                f"{resp_bridge.base_url}/responses",
                data=body,
                headers={"Content-Type": "application/json", "Authorization": "Bearer wrong"},
                method="POST",
            )
            with pytest.raises(urllib.error.HTTPError) as err_info:
                urllib.request.urlopen(req_bad, timeout=5)
            assert err_info.value.code == 401

            req_ok = urllib.request.Request(
                f"{resp_bridge.base_url}/responses",
                data=body,
                headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
                method="POST",
            )
            with urllib.request.urlopen(req_ok, timeout=5) as resp:
                assert resp.status == 200

        with GeminiToChatBridge(
            up_url,
            api_key="real-upstream-key",
            expected_auth_token=token,
        ) as gem_bridge:
            gbody = json.dumps({"contents": [{"role": "user", "parts": [{"text": "hi"}]}]}).encode(
                "utf-8"
            )
            greq_bad = urllib.request.Request(
                f"{gem_bridge.base_url}/v1beta/models/gemini-2.5-flash:generateContent",
                data=gbody,
                headers={"Content-Type": "application/json", "x-goog-api-key": "wrong"},
                method="POST",
            )
            with pytest.raises(urllib.error.HTTPError) as gerr_info:
                urllib.request.urlopen(greq_bad, timeout=5)
            assert gerr_info.value.code == 401

            greq_ok = urllib.request.Request(
                f"{gem_bridge.base_url}/v1beta/models/gemini-2.5-flash:generateContent",
                data=gbody,
                headers={"Content-Type": "application/json", "x-goog-api-key": token},
                method="POST",
            )
            with urllib.request.urlopen(greq_ok, timeout=5) as gresp:
                assert gresp.status == 200
    finally:
        upstream.shutdown()
        upstream.server_close()


def _create_fake_harness_bin(bin_dir: Path, name: str, capture_file: Path) -> Path:
    bin_dir.mkdir(parents=True, exist_ok=True)
    script = bin_dir / name
    script.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, pathlib, sys\n"
        f"out = pathlib.Path({str(capture_file)!r})\n"
        "payload = {\n"
        "    'argv': sys.argv[1:],\n"
        "    'HOME': os.environ.get('HOME', ''),\n"
        "    'AGENV_BRIDGE_TOKEN': os.environ.get('AGENV_BRIDGE_TOKEN', ''),\n"
        "    'GEMINI_API_KEY': os.environ.get('GEMINI_API_KEY', ''),\n"
        "    'CODEX_HOME': os.environ.get('CODEX_HOME', ''),\n"
        "}\n"
        "out.write_text(json.dumps(payload), encoding='utf-8')\n"
        "print('fake harness done')\n",
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return script


def _create_mcp_recipe(recipe_dir: Path) -> Path:
    recipe_dir.mkdir(parents=True, exist_ok=True)
    (recipe_dir / "worker.md").write_text("You are a test worker.\n", encoding="utf-8")
    (recipe_dir / "agenv.toml").write_text(
        """schema_version = "1.1"

[agent]
name = "mcp-smoke"
version = "0.1.0"
description = "Test recipe with run-scoped external MCP server"
upstream_repo = ""
upstream_ref = ""
integration_mode = "native_subagent"

[lineage]
kind = "verify"
source = "local"
branch = "main"
tier = "verified_live"

[runtime]
python = ">=3.11"
system_bins = ["git"]
install_steps = []
shims = []
env_passthrough = []

[isolation]
workspace_mode = "git-worktree"
sandbox = "none"

[fidelity]
verify_command = "true"
hash_protected_globs = ["hello.py"]

[harness]
capabilities = ["file_read", "mcp"]
model_tier = "fast"

[[roles]]
id = "worker"
description = "Read-only worker"
readonly = true
model_tier = "fast"
allowed_tools = ["file_read", "mcp"]
prompt_source = "local://worker.md"

[[mcp]]
name = "demo-lsp"
command = "/usr/bin/env"
args = ["echo", "mcp-demo"]
""",
        encoding="utf-8",
    )
    return recipe_dir / "agenv.toml"


@pytest.mark.parametrize("harness_name", ["claude", "codex", "agy", "dsh"])
def test_orchestrator_wires_run_scoped_mcp_and_random_bridge_token(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    harness_name: str,
) -> None:
    agenv_home = tmp_path / "agenv-home"
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    recipe_path = _create_mcp_recipe(tmp_path / "mcp-recipe")

    capture = tmp_path / f"capture-{harness_name}.json"
    fake_bin_dir = tmp_path / "fake-bin"
    _create_fake_harness_bin(fake_bin_dir, harness_name, capture)

    monkeypatch.setenv("PATH", f"{fake_bin_dir}:{os.environ.get('PATH', '')}")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-unit-test-fake-deepseek-key")

    res = execute_agent_run(
        str(recipe_path),
        target_root=repo,
        task="Inspect repo",
        harness=harness_name,
        model_profile="deepseek-test",
        sandbox="none",
        no_freeze=True,
        no_verify=True,
        keep_workspace=True,
        auto_bridge=True,
        agenv_home=agenv_home,
    )
    assert res["ok"] is True, res
    run_dir = run_dir_for(res["run_id"], agenv_home)
    captured = json.loads(capture.read_text(encoding="utf-8"))

    # Run-scoped mcp.json always created inside run_dir with 0600 mode
    mcp_json = run_dir / "mcp.json"
    assert mcp_json.is_file()
    assert (mcp_json.stat().st_mode & 0o777) == 0o600
    mcp_data = json.loads(mcp_json.read_text(encoding="utf-8"))
    assert "demo-lsp" in mcp_data["mcpServers"]

    if harness_name == "claude":
        assert "--mcp-config" in captured["argv"]
        idx = captured["argv"].index("--mcp-config")
        assert Path(captured["argv"][idx + 1]).resolve() == mcp_json.resolve()
    elif harness_name == "agy":
        agy_mcp = run_dir / "harness-home" / ".gemini" / "antigravity" / "mcp_config.json"
        assert agy_mcp.is_file()
        assert "demo-lsp" in json.loads(agy_mcp.read_text(encoding="utf-8"))["mcpServers"]
        # Random per-run bridge token (NOT static dummy key, NOT real DEEPSEEK_API_KEY)
        assert captured["GEMINI_API_KEY"]
        assert captured["GEMINI_API_KEY"] != "agenv-loopback-gemini-dummy-key"
        assert captured["GEMINI_API_KEY"] != "sk-unit-test-fake-deepseek-key"
    elif harness_name == "codex":
        codex_cfg = (run_dir / "harness-home" / ".codex" / "config.toml").read_text(
            encoding="utf-8"
        )
        assert "[mcp_servers.demo-lsp]" in codex_cfg
        assert captured["AGENV_BRIDGE_TOKEN"]
        assert captured["AGENV_BRIDGE_TOKEN"] != "agenv-loopback-codex-dummy-key"
        assert captured["AGENV_BRIDGE_TOKEN"] != "sk-unit-test-fake-deepseek-key"
    elif harness_name == "dsh":
        dsh_overlay = (run_dir / "dsh-runner.yml").read_text(encoding="utf-8")
        assert "@deepseek-ai/dsh-mcp-client" in dsh_overlay
        assert "demo-lsp" in dsh_overlay


def test_static_mount_truncates_oversized_code_skill_but_keeps_markdown(tmp_path: Path) -> None:
    recipe_dir = tmp_path / "big-skill-recipe"
    recipe_dir.mkdir(parents=True)
    (recipe_dir / "role.md").write_text("Role prompt.\n", encoding="utf-8")
    (recipe_dir / "GUIDE.md").write_text("# Guide\n" + ("m" * 20_000), encoding="utf-8")
    (recipe_dir / "huge_module.py").write_text("# py\n" + ("x = 1\n" * 4_000), encoding="utf-8")
    (recipe_dir / "agenv.toml").write_text(
        """schema_version = "1.1"

[agent]
name = "big-skill"
version = "0.1.0"
description = "Test oversized code file cap"
upstream_repo = ""
upstream_ref = ""
integration_mode = "native_subagent"

[lineage]
kind = "build"
source = "local"
branch = "main"
tier = "verified_live"

[runtime]
python = ">=3.11"

[isolation]
workspace_mode = "git-worktree"
sandbox = "none"

[fidelity]
verify_command = "true"

[harness]
capabilities = ["file_read"]
model_tier = "fast"

[[roles]]
id = "worker"
description = "Worker"
readonly = false
model_tier = "fast"
allowed_tools = ["file_read"]
prompt_source = "local://role.md"
skill_sources = ["local://GUIDE.md", "local://huge_module.py"]
""",
        encoding="utf-8",
    )
    recipe, _ = load_recipe(recipe_dir / "agenv.toml")
    role = recipe.roles[0]
    run_state = RunState(
        run_id="run-skill-cap",
        agent_name="big-skill",
        recipe_path=str(recipe_dir / "agenv.toml"),
        target_repo=str(tmp_path / "repo"),
        workspace_dir=str(tmp_path / "ws"),
        workspace_mode="git-worktree",
        harness=["claude"],
        audit_log_path=str(tmp_path / "audit.jsonl"),
    )
    body = build_system_prompt_body(
        recipe=recipe,
        role=role,
        run_state=run_state,
        recipe_dir=recipe_dir,
        store_dir=None,
        shims_dir=None,
    )
    assert "### Skill (local://GUIDE.md)" in body
    assert "m" * 19_000 in body
    assert "### Skill (local://huge_module.py)" in body
    assert "truncated large code reference" in body
    assert "x = 1\n" * 3_500 not in body


def test_agentless_and_ai_scientist_v2_wire_upstream_pth() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    for name in ("agentless", "ai-scientist-v2"):
        recipe, _ = load_recipe(repo_root / "recipes" / name / "agenv.toml")
        joined = "\n".join(recipe.runtime.install_steps)
        assert "agenv_upstream.pth" in joined
        assert "AGENV_STORE_DIR" in joined
        assert "python" in recipe.runtime.shims


def test_apply_rejects_bad_branch_and_non_git_target(tmp_path: Path) -> None:
    agenv_home = tmp_path / "agenv-home"
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    _write_verified_regular_run(agenv_home, "run-bad-br", repo)

    with pytest.raises(RunStateError, match="Invalid git branch name"):
        apply_run_patch("run-bad-br", branch="-bad-flag", agenv_home=agenv_home)

    non_git = tmp_path / "not-a-git-repo"
    non_git.mkdir()
    with pytest.raises(AgenvError, match="not a git working tree"):
        apply_run_patch("run-bad-br", target=non_git, agenv_home=agenv_home)

    # Report path pointing outside run_dir must be rejected
    outside_report = tmp_path / "evil-report.json"
    outside_report.write_text(
        json.dumps({"ok": True, "status": "PASS", "diff_path": str(outside_report)}),
        encoding="utf-8",
    )
    rdir_evil = _write_verified_regular_run(agenv_home, "run-evil-report", repo)
    st_data = json.loads((rdir_evil / "state.json").read_text(encoding="utf-8"))
    st_data["report_path"] = str(outside_report)
    (rdir_evil / "state.json").write_text(json.dumps(st_data), encoding="utf-8")
    with pytest.raises(RunStateError, match="outside run directory"):
        apply_run_patch("run-evil-report", agenv_home=agenv_home)

    # Replayed report.json from another run_id must be rejected
    rdir_mismatch = _write_verified_regular_run(agenv_home, "run-id-mismatch", repo)
    rep_data = json.loads((rdir_mismatch / "report.json").read_text(encoding="utf-8"))
    rep_data["run_id"] = "other-run-id"
    (rdir_mismatch / "report.json").write_text(json.dumps(rep_data), encoding="utf-8")
    with pytest.raises(RunStateError, match="run_id mismatch"):
        apply_run_patch("run-id-mismatch", agenv_home=agenv_home)

    # Empty expected_auth_token must fail closed instead of silently disabling auth
    with pytest.raises(ValueError, match="non-empty"):
        ResponsesToChatBridge(
            "https://api.deepseek.com",
            api_key="real-key",
            expected_auth_token="   ",
        )


def test_env_metadata_records_env_scoped_mcp_servers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agenv_home = tmp_path / "agenv-home"
    recipe_path = _create_mcp_recipe(tmp_path / "mcp-env-recipe")

    meta = create_env(recipe_path, agenv_home=agenv_home)
    assert meta.mcp_servers == ["demo-lsp"]
    reloaded = inspect_env("mcp-smoke", agenv_home=agenv_home)
    assert reloaded.mcp_servers == ["demo-lsp"]

    monkeypatch.setenv("AGENV_HOME", str(agenv_home))
    res = runner.invoke(app, ["env", "inspect", "mcp-smoke", "--json"])
    assert res.exit_code == 0, res.output
    data = json.loads(res.output)
    assert data["ok"] is True
    assert data["mcp_servers"] == ["demo-lsp"]


def test_cli_help_orders_core_workflow_panel_first() -> None:
    res = runner.invoke(app, ["--help"])
    assert res.exit_code == 0, res.output
    out = res.output
    core_idx = out.index("Core Workflow (Start Here)")
    cat_idx = out.index("Catalog & Authoring")
    proj_idx = out.index("Project, Profiles & Health")
    prim_idx = out.index("Low-Level Subagent Primitives")
    opt_idx = out.index("Optional Bridges & Tools")
    assert core_idx < cat_idx < proj_idx < prim_idx < opt_idx
    core_section = out[core_idx:cat_idx]
    for verb in ("install", "uninstall", "quickstart", "env", "run", "flow", "apply"):
        assert verb in core_section


def test_conda_style_install_dry_run_local_and_uninstall(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agenv_home = tmp_path / "agenv-home"
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))

    # 1. Dry-run resolves curated recipes/ AND env-scoped tools/ seamlessly
    dry_nano = install_package("nanolize", dry_run=True, agenv_home=agenv_home)
    assert dry_nano["ok"] is True
    assert dry_nano["name"] == "nanolize"
    assert dry_nano["mcp_servers"] == ["nanolize"]
    assert dry_nano["upstream_lock"] is not None
    assert dry_nano["install_script"] is not None

    dry_serena = install_package("serena", dry_run=True, agenv_home=agenv_home)
    assert dry_serena["ok"] is True
    assert dry_serena["name"] == "serena"
    assert dry_serena["mcp_servers"] == ["serena"]
    assert dry_serena["upstream_lock"] is not None

    # Remote github: dry-run returns structured plan without crashing
    dry_remote = install_package("github:org/demo-agent", dry_run=True, agenv_home=agenv_home)
    assert dry_remote["ok"] is True
    assert dry_remote["dry_run"] is True
    assert dry_remote["remote_source"] == "github:org/demo-agent"
    assert str(agenv_home.resolve()) == dry_remote["agenv_home"]

    # Symlinked package directory under $AGENV_HOME/tools must be ignored/rejected
    outside_pkg = tmp_path / "outside-evil-pkg"
    _create_mcp_recipe(outside_pkg)
    tools_home = agenv_home / "tools"
    tools_home.mkdir(parents=True, exist_ok=True)
    (tools_home / "mcp-smoke").symlink_to(outside_pkg)
    with pytest.raises(AgenvError, match="not found|symlink"):
        install_package("mcp-smoke", dry_run=True, agenv_home=agenv_home)
    with pytest.raises(AgenvError, match="symlink"):
        install_package(tools_home / "mcp-smoke", dry_run=True, agenv_home=agenv_home)

    # 2. End-to-end CLI install + idempotent re-install + uninstall on local package dir
    pkg_dir = tmp_path / "local-pkg"
    _create_mcp_recipe(pkg_dir)
    res_inst = runner.invoke(app, ["install", str(pkg_dir), "--json"])
    assert res_inst.exit_code == 0, res_inst.output
    data_inst = json.loads(res_inst.output)
    assert data_inst["ok"] is True
    assert data_inst["already_installed"] is False
    assert data_inst["mcp_servers"] == ["demo-lsp"]

    res_again = runner.invoke(app, ["install", str(pkg_dir), "--json"])
    assert res_again.exit_code == 0, res_again.output
    assert json.loads(res_again.output)["already_installed"] is True

    res_uninst = runner.invoke(app, ["uninstall", "mcp-smoke", "--json"])
    assert res_uninst.exit_code == 0, res_uninst.output
    assert json.loads(res_uninst.output)["removed"] is True


def test_all_external_packages_have_synced_upstream_lock_and_install_sh() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    checked = 0
    for parent in (repo_root / "recipes", repo_root / "tools"):
        for pdir in sorted(parent.iterdir()):
            toml_path = pdir / "agenv.toml"
            if not toml_path.is_file():
                continue
            recipe, _ = load_recipe(toml_path)
            if not recipe.agent.upstream_repo:
                continue
            lock_path = pdir / "upstream.lock"
            sh_path = pdir / "install.sh"
            assert lock_path.is_file(), f"Missing upstream.lock in {pdir}"
            assert sh_path.is_file(), f"Missing install.sh in {pdir}"
            assert bool(sh_path.stat().st_mode & stat.S_IXUSR), f"install.sh not +x: {sh_path}"
            lock_data = json.loads(lock_path.read_text(encoding="utf-8"))
            assert lock_data["package"] == recipe.agent.name
            assert lock_data["coord"] == recipe.canonical_coord()
            assert lock_data["upstream_repo"] == recipe.agent.upstream_repo
            assert lock_data["upstream_ref"] == recipe.agent.upstream_ref
            assert lock_data["mcp_servers"] == [m.name for m in recipe.mcp]
            chk = subprocess.run(["bash", "-n", str(sh_path)], capture_output=True, text=True)
            assert chk.returncode == 0, chk.stderr
            checked += 1
    assert checked == 10
