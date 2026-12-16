"""CLI v2, bootstrap, isolation, and hierarchical role tests."""

from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from agenv import __version__
from agenv.cli import _emit_json, app
from agenv.errors import RecipeValidationError
from agenv.redaction import SecretRedactingFilter, redact_secrets
from agenv.schema import parse_agent_ref
from tests.helpers.env import REPO_ROOT
from tests.helpers.git import init_git_repo

runner = CliRunner()

RBA_SHA = "f55512babed53dbe80f81c76eebcbf94b439b44a"
NEW_SHA = "cccccccccccccccccccccccccccccccccccccccc"


def _init_git_repo(repo: Path) -> None:
    init_git_repo(repo, files={"README.md": "demo\n"}, message="init")


def test_doctor_probes_all_four_harnesses_and_pollution_guards() -> None:
    res = runner.invoke(app, ["doctor", "--json"])
    assert res.exit_code == 0, res.output
    data = json.loads(res.output)
    assert data["ok"] is True
    for h in ("claude", "agy", "codex", "dsh"):
        assert h in data["binaries"]
        assert "available" in data["binaries"][h]
    guards = data["global_pollution_guard"]
    assert "host_dot_claude_exists" in guards
    assert "host_dot_codex_exists" in guards
    assert "host_dot_dsh_exists" in guards


def test_registry_lineage_sync_check_and_derive_cli(tmp_path: Path) -> None:
    # 1. Repo registry lists all 11 workflow recipes + filters cleanly
    r_all = runner.invoke(app, ["registry", "--json"])
    assert r_all.exit_code == 0, r_all.output
    reg = json.loads(r_all.output)
    assert reg["ok"] is True
    assert reg["count"] >= 11
    coords = {r["coord"] for r in reg["recipes"]}
    assert "optimize::dagroup-pku::researchboost::main" in coords
    assert "optimize::local::researchboost::asm-opt" in coords

    r_opt = runner.invoke(app, ["registry", "--kind", "optimize", "--json"])
    assert r_opt.exit_code == 0, r_opt.output
    opt_data = json.loads(r_opt.output)
    assert all(r["kind"] == "optimize" for r in opt_data["recipes"])
    assert len(opt_data["recipes"]) >= 2

    # 2. Repo sync-check passes strictly
    r_sync = runner.invoke(app, ["sync-check", "--strict", "--json"])
    assert r_sync.exit_code == 0, r_sync.output
    sync_data = json.loads(r_sync.output)
    assert sync_data["ok"] is True
    assert sync_data["drifted_count"] == 0

    # 3. Isolated recipes_dir: derive (file overlay), lineage, and drift detection (--strict)
    recipes_root = tmp_path / "recipes"
    base_dir = recipes_root / "my-opt"
    base_dir.mkdir(parents=True)
    base_toml = base_dir / "agenv.toml"
    base_toml.write_text(
        f"""\
schema_version = "1.1"

[agent]
name = "my-opt"
description = "Base optimizer"
upstream_repo = "https://github.com/example/my-opt"
upstream_ref = "{RBA_SHA}"

[lineage]
kind = "optimize"
source = "example"
branch = "main"

[[roles]]
id = "optimizer"
prompt_source = "inline://Optimize loops."
""",
        encoding="utf-8",
    )

    overlay_file = tmp_path / "overlay_src.md"
    overlay_file.write_text("Use SIMD intrinsics and verify with objdump.", encoding="utf-8")

    r_derive = runner.invoke(
        app,
        [
            "derive",
            "optimize::example::my-opt::main",
            "--branch",
            "simd",
            "--overlay-notes",
            "SIMD kernel adaptation",
            "--prompt-overlay",
            str(overlay_file),
            "--recipes-dir",
            str(recipes_root),
            "--json",
        ],
    )
    assert r_derive.exit_code == 0, r_derive.output
    d_out = json.loads(r_derive.output)
    assert d_out["ok"] is True
    assert d_out["coord"] == "optimize::local::my-opt::simd"
    assert "objdump" in Path(d_out["overlay_prompt_path"]).read_text(encoding="utf-8")

    r_lin = runner.invoke(
        app, ["lineage", "--recipes-dir", str(recipes_root), "--json"]
    )
    assert r_lin.exit_code == 0, r_lin.output
    lin = json.loads(r_lin.output)
    assert lin["ok"] is True
    assert "optimize::local::my-opt::simd" in lin["in_sync_coords"]

    # Bump parent SHA -> sync-check --strict exits 1 and flags drift
    base_toml.write_text(
        base_toml.read_text(encoding="utf-8").replace(RBA_SHA, NEW_SHA),
        encoding="utf-8",
    )
    r_drift_non_strict = runner.invoke(
        app, ["sync-check", "--recipes-dir", str(recipes_root), "--json"]
    )
    assert r_drift_non_strict.exit_code == 0, r_drift_non_strict.output
    drift_doc = json.loads(r_drift_non_strict.output)
    assert drift_doc["ok"] is False
    assert drift_doc["drifted_count"] == 1

    r_drift_strict = runner.invoke(
        app, ["sync-check", "--strict", "--recipes-dir", str(recipes_root), "--json"]
    )
    assert r_drift_strict.exit_code == 1


def test_quickstart_and_init_all_four_harnesses_cli(tmp_path: Path) -> None:
    proj = tmp_path / "qs-proj"
    r_qs = runner.invoke(
        app,
        ["quickstart", "--target", str(proj), "--harness", "all", "--json"],
    )
    assert r_qs.exit_code == 0, r_qs.output
    qs = json.loads(r_qs.output)
    assert qs["ok"] is True
    assert qs["selected_harnesses"] == ["claude", "agy", "codex", "dsh"]
    assert qs["available_recipes_count"] >= 11
    assert "universal" in qs["one_prompt_templates"]
    assert (proj / ".claude" / "agents" / "agenv-runner.md").is_file()
    assert (proj / ".claude" / "agents" / "agenv-runner-ro.md").is_file()
    assert (proj / ".agents" / "agents" / "agenv-runner" / "agent.md").is_file()
    assert (proj / ".agents" / "agents" / "agenv-runner-ro" / "agent.md").is_file()
    assert (proj / ".codex" / "agents" / "agenv-runner.toml").is_file()
    assert (proj / ".codex" / "agents" / "agenv-runner-ro.toml").is_file()
    assert (proj / ".dsh" / "agenv-runner.yml").is_file()
    assert "preset-agenv-runner-ro" in (proj / ".dsh" / "agenv-runner.yml").read_text(
        encoding="utf-8"
    )

    # Refuses $HOME cleanly
    r_home = runner.invoke(
        app,
        ["quickstart", "--target", str(Path.home()), "--harness", "claude", "--json"],
    )
    assert r_home.exit_code == 2
    assert json.loads(r_home.output)["ok"] is False

    # init --harness all also emits both writable and read-only bootloaders
    proj2 = tmp_path / "init-all-proj"
    proj2.mkdir()
    r_init = runner.invoke(
        app,
        ["init", "--target", str(proj2), "--harness", "all", "--json"],
    )
    assert r_init.exit_code == 0, r_init.output
    init_doc = json.loads(r_init.output)
    assert set(init_doc["files"].keys()) == {"claude", "agy", "codex", "dsh"}
    assert (proj2 / ".claude" / "agents" / "agenv-runner-ro.md").is_file()
    assert (proj2 / ".agents" / "agents" / "agenv-runner-ro" / "agent.md").is_file()
    assert (proj2 / ".codex" / "agents" / "agenv-runner-ro.toml").is_file()

    # init --no-bootloader omits both agenv-runner and agenv-runner-ro
    proj3 = tmp_path / "init-no-boot-proj"
    proj3.mkdir()
    r_no_boot = runner.invoke(
        app,
        ["init", "--target", str(proj3), "--harness", "all", "--no-bootloader", "--json"],
    )
    assert r_no_boot.exit_code == 0, r_no_boot.output
    assert not (proj3 / ".claude" / "agents" / "agenv-runner-ro.md").exists()
    assert not (proj3 / ".agents" / "agents" / "agenv-runner-ro" / "agent.md").exists()
    assert not (proj3 / ".codex" / "agents" / "agenv-runner-ro.toml").exists()
    assert not (proj3 / ".dsh" / "agenv-runner.yml").exists()


def test_roles_prepare_mount_with_4_level_coord_and_codex_mcp_restore(tmp_path: Path) -> None:
    # 1. roles with 4-level coordinate
    r_roles = runner.invoke(
        app, ["roles", "optimize::local::researchboost::asm-opt", "--json"]
    )
    assert r_roles.exit_code == 0, r_roles.output
    roles_doc = json.loads(r_roles.output)
    assert roles_doc["coord"] == "optimize::local::researchboost::asm-opt"
    assert any(
        r["coord_ref"] == "optimize::local::researchboost::asm-opt@optimizer"
        for r in roles_doc["roles"]
    )

    # 2. prepare with 4-level coord + @role suffix (writable vs readonly runner recommendation)
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    agenv_home = tmp_path / "agenv-home"
    env = {"AGENV_HOME": str(agenv_home)}

    r_prep = runner.invoke(
        app,
        [
            "prepare",
            "build::local::coder::main@coder",
            "--target",
            str(repo),
            "--json",
        ],
        env=env,
    )
    assert r_prep.exit_code == 0, r_prep.output
    prep = json.loads(r_prep.output)
    assert prep["coord"] == "build::local::coder::main"
    assert prep["role"] == "coder"
    assert prep["agent_names"] == ["agenv-runner"]

    r_prep_ro = runner.invoke(
        app,
        [
            "prepare",
            "deep-code-review::reviewer",
            "--target",
            str(repo),
            "--json",
        ],
        env=env,
    )
    assert r_prep_ro.exit_code == 0, r_prep_ro.output
    prep_ro = json.loads(r_prep_ro.output)
    assert prep_ro["agent_names"] == ["agenv-runner-ro"]
    assert "`agenv-runner-ro`" in Path(prep_ro["boot_doc_path"]).read_text(encoding="utf-8")
    r_fin_ro = runner.invoke(app, ["finish", prep_ro["run_id"], "--cleanup", "--json"], env=env)
    assert r_fin_ro.exit_code == 0, r_fin_ro.output

    # 3. mount with --harness all on MCP recipe & finish restores Codex TOML + JSON MCP configs
    mcp_recipe_dir = tmp_path / "mcp-demo"
    mcp_recipe_dir.mkdir()
    (mcp_recipe_dir / "agenv.toml").write_text(
        """\
schema_version = "1.1"

[agent]
name = "mcp-demo"
description = "Demo MCP agent"
integration_mode = "mcp_orchestrated"

[lineage]
kind = "demo"
source = "local"
branch = "main"

[[mcp]]
name = "demo_srv"
command = "demo-cli"
args = ["serve"]

[[roles]]
id = "worker"
prompt_source = "inline://Use demo MCP."
allowed_tools = ["file_read", "mcp"]
""",
        encoding="utf-8",
    )

    # Pre-existing user Codex config.toml with user section that must survive finish!
    (repo / ".codex").mkdir()
    codex_cfg = repo / ".codex" / "config.toml"
    codex_cfg.write_text(
        '[mcp_servers.user_keep]\ncommand = "keep-me"\n',
        encoding="utf-8",
    )

    r_mount = runner.invoke(
        app,
        [
            "mount",
            str(mcp_recipe_dir / "agenv.toml"),
            "--target",
            str(repo),
            "--harness",
            "all",
            "--json",
        ],
        env=env,
    )
    assert r_mount.exit_code == 0, r_mount.output
    m_doc = json.loads(r_mount.output)
    run_id = m_doc["run_id"]
    assert "demo_srv" in codex_cfg.read_text(encoding="utf-8")

    r_fin = runner.invoke(app, ["finish", run_id, "--cleanup", "--json"], env=env)
    assert r_fin.exit_code == 0, r_fin.output
    restored_toml = codex_cfg.read_text(encoding="utf-8")
    assert "user_keep" in restored_toml
    assert "demo_srv" not in restored_toml

    # Clean up earlier smoke run
    r_fin0 = runner.invoke(app, ["finish", prep["run_id"], "--cleanup", "--json"], env=env)
    assert r_fin0.exit_code == 0, r_fin0.output


def test_prepare_reattach_guards_and_run_id_traversal_rejected(tmp_path: Path) -> None:
    repo_a = tmp_path / "repo-a"
    repo_b = tmp_path / "repo-b"
    _init_git_repo(repo_a)
    _init_git_repo(repo_b)
    env = {"AGENV_HOME": str(tmp_path / "agenv-home")}

    # Path traversal run_id rejected across commands
    for args in (
        ["prepare", "coder", "--target", str(repo_a), "--run-id", "../evil", "--json"],
        ["exec", "../evil", "--json", "--", "true"],
        ["freeze", "../evil", "--json"],
        ["verify", "../evil", "--json"],
        ["finish", "../evil", "--json"],
    ):
        res = runner.invoke(app, args, env=env)
        assert res.exit_code != 0, f"expected traversal failure for {args}"

    # Create a real run targeting repo_a
    p1 = runner.invoke(
        app,
        ["prepare", "coder::coder", "--target", str(repo_a), "--json"],
        env=env,
    )
    assert p1.exit_code == 0, p1.output
    run_id = json.loads(p1.output)["run_id"]

    # Re-attaching with a different --target repo_b MUST be rejected
    p_mismatch = runner.invoke(
        app,
        [
            "prepare",
            "coder::coder",
            "--target",
            str(repo_b),
            "--run-id",
            run_id,
            "--json",
        ],
        env=env,
    )
    assert p_mismatch.exit_code == 6
    assert "targets" in json.loads(p_mismatch.output)["message"]

    # Finish & clean up -> re-attaching a CLEANED run MUST be rejected
    fin = runner.invoke(app, ["finish", run_id, "--cleanup", "--json"], env=env)
    assert fin.exit_code == 0, fin.output

    p_cleaned = runner.invoke(
        app,
        [
            "prepare",
            "coder::coder",
            "--target",
            str(repo_a),
            "--run-id",
            run_id,
            "--json",
        ],
        env=env,
    )
    assert p_cleaned.exit_code == 6
    assert "CLEANED" in json.loads(p_cleaned.output)["message"]


def test_verify_fail_closed_for_nanolize_and_unfrozen_researchboost(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    agenv_home = tmp_path / "agenv-home"
    env = {"AGENV_HOME": str(agenv_home)}

    # 1. Nanolize without nanolize_job.json MUST fail closed (never false PASS!)
    p_nano = runner.invoke(
        app,
        ["prepare", "nanolize::discover", "--target", str(repo), "--json"],
        env=env,
    )
    assert p_nano.exit_code == 0, p_nano.output
    nano_id = json.loads(p_nano.output)["run_id"]

    v_missing = runner.invoke(app, ["verify", nano_id, "--json"], env=env)
    assert v_missing.exit_code == 1
    v_missing_doc = json.loads(v_missing.output)
    assert v_missing_doc["ok"] is False
    assert v_missing_doc["status"] == "FAIL_VERIFY_CMD"

    # 2. Nanolize with escaping state_root outside run_dir MUST fail closed!
    run_dir = agenv_home / "runs" / nano_id
    (run_dir / "nanolize_job.json").write_text(
        json.dumps({"job_id": "job-123", "state_root": str(tmp_path / "outside-state")}),
        encoding="utf-8",
    )
    v_escape = runner.invoke(app, ["verify", nano_id, "--json"], env=env)
    assert v_escape.exit_code == 1
    v_escape_doc = json.loads(v_escape.output)
    assert v_escape_doc["ok"] is False
    assert "escapes run directory" in v_escape_doc["detail"]

    runner.invoke(app, ["finish", nano_id, "--cleanup", "--json"], env=env)

    # 3. Unfrozen ResearchBoost run MUST fail closed (FAIL_ERROR, exit 1)
    mock_store = tmp_path / "rba-store"
    (mock_store / "goal" / "templates").mkdir(parents=True)
    (mock_store / "goal" / "templates" / "FORMULATOR_BRIEF.md").write_text(
        "Formulate frozen bench.\n", encoding="utf-8"
    )
    rba_env_dir = agenv_home / "envs" / "researchboost"
    rba_shims = rba_env_dir / "shims"
    rba_shims.mkdir(parents=True)
    (rba_env_dir / "env.json").write_text(
        json.dumps(
            {
                "name": "researchboost",
                "version": "0.1.0",
                "recipe_path": str(REPO_ROOT / "recipes" / "researchboost" / "agenv.toml"),
                "upstream_repo": "https://github.com/DAGroup-PKU/ResearchBoost-Agent",
                "upstream_ref": RBA_SHA,
                "store_dir": str(mock_store),
                "env_dir": str(rba_env_dir),
                "shims_dir": str(rba_shims),
                "shims": [],
            }
        ),
        encoding="utf-8",
    )

    p_rba = runner.invoke(
        app,
        ["prepare", "researchboost::formulator", "--target", str(repo), "--json"],
        env=env,
    )
    assert p_rba.exit_code == 0, p_rba.output
    rba_id = json.loads(p_rba.output)["run_id"]

    v_rba = runner.invoke(app, ["verify", rba_id, "--json"], env=env)
    assert v_rba.exit_code == 1
    v_rba_doc = json.loads(v_rba.output)
    assert v_rba_doc["ok"] is False
    assert v_rba_doc["status"] == "FAIL_ERROR"

    # 4. ResearchBoost freeze merges --hide with defaults and honors --protect
    ws_rba = Path(json.loads(p_rba.output)["workspace_dir"])
    for d in ("bench", "numerics", "task", "extra_guard"):
        (ws_rba / d).mkdir(exist_ok=True)
        (ws_rba / d / "f.txt").write_text("ok\n", encoding="utf-8")

    fr_rba = runner.invoke(
        app,
        [
            "freeze",
            rba_id,
            "--protect",
            "extra_guard",
            "--hide",
            "secret_notes",
            "--json",
        ],
        env=env,
    )
    assert fr_rba.exit_code == 0, fr_rba.output
    fr_doc = json.loads(fr_rba.output)
    assert fr_doc["ok"] is True
    assert fr_doc["extra_protected"] == ["extra_guard"]
    state_doc = json.loads((agenv_home / "runs" / rba_id / "state.json").read_text("utf-8"))
    assert "formulation" in state_doc["hidden_paths"]
    assert "prep" in state_doc["hidden_paths"]
    assert "secret_notes" in state_doc["hidden_paths"]
    assert "extra_guard" in state_doc["readonly_paths"]

    runner.invoke(app, ["finish", rba_id, "--cleanup", "--json"], env=env)


def test_emit_json_redacts_secrets_before_serialization_producing_valid_json(capsys) -> None:
    fake_tok = "sk-" + "secret1234567890abcdef"
    payload = {
        "ok": True,
        "header": f"Authorization: Bearer {fake_tok}",
        "api_key": fake_tok,
        f"key_{fake_tok}": "value",
    }
    _emit_json(payload)
    captured = capsys.readouterr().out
    parsed = json.loads(captured)  # Must remain valid JSON!
    assert parsed["ok"] is True
    assert fake_tok not in captured
    assert "REDACTED" in captured


def test_rebase_cli_clears_drift_and_sync_check_passes(tmp_path: Path) -> None:
    recipes_root = tmp_path / "recipes"
    base_dir = recipes_root / "opt-base"
    base_dir.mkdir(parents=True)
    base_toml = base_dir / "agenv.toml"
    base_toml.write_text(
        f"""\
schema_version = "1.1"

[agent]
name = "opt-base"
description = "Base optimization agent"
upstream_repo = "https://github.com/example/opt-base"
upstream_ref = "{RBA_SHA}"

[lineage]
kind = "optimize"
source = "example"
branch = "main"
tier = "verified_live"

[[roles]]
id = "optimizer"
prompt_source = "inline://Optimize kernels."
""",
        encoding="utf-8",
    )

    r_derive = runner.invoke(
        app,
        [
            "derive",
            "optimize::example::opt-base::main",
            "--branch",
            "avx2",
            "--overlay-notes",
            "AVX2 specialization",
            "--recipes-dir",
            str(recipes_root),
            "--json",
        ],
    )
    assert r_derive.exit_code == 0, r_derive.output
    deriv_coord = json.loads(r_derive.output)["coord"]

    # Bump parent SHA -> drift detected by sync-check --strict
    base_toml.write_text(
        base_toml.read_text(encoding="utf-8").replace(RBA_SHA, NEW_SHA),
        encoding="utf-8",
    )
    r_drift = runner.invoke(
        app, ["sync-check", "--strict", "--recipes-dir", str(recipes_root), "--json"]
    )
    assert r_drift.exit_code == 1
    assert json.loads(r_drift.output)["drifted_count"] == 1

    # Rebase via CLI -> JSON returns before/after SHA diff
    r_rebase = runner.invoke(
        app,
        ["rebase", deriv_coord, "--recipes-dir", str(recipes_root), "--json"],
    )
    assert r_rebase.exit_code == 0, r_rebase.output
    rb = json.loads(r_rebase.output)
    assert rb["ok"] is True
    assert rb["changed"] is True
    assert rb["before_upstream_ref"] == RBA_SHA
    assert rb["after_upstream_ref"] == NEW_SHA
    assert rb["after_parent_upstream_ref"] == NEW_SHA

    # Post-rebase sync-check --strict passes cleanly
    r_clean = runner.invoke(
        app, ["sync-check", "--strict", "--recipes-dir", str(recipes_root), "--json"]
    )
    assert r_clean.exit_code == 0, r_clean.output
    clean_doc = json.loads(r_clean.output)
    assert clean_doc["ok"] is True
    assert clean_doc["drifted_count"] == 0
    assert clean_doc["in_sync_count"] == 1

    # Second rebase in human mode reports already in sync
    r_noop = runner.invoke(
        app, ["rebase", deriv_coord, "--recipes-dir", str(recipes_root)]
    )
    assert r_noop.exit_code == 0, r_noop.output
    assert "already in sync" in r_noop.output

    # Attempting to rebase a root recipe returns validation error cleanly
    r_root_err = runner.invoke(
        app,
        [
            "rebase",
            "optimize::example::opt-base::main",
            "--recipes-dir",
            str(recipes_root),
            "--json",
        ],
    )
    assert r_root_err.exit_code == 2
    assert json.loads(r_root_err.output)["ok"] is False


def test_registry_tier_filter_and_human_display(tmp_path: Path) -> None:
    recipes_root = tmp_path / "recipes"
    for name, tier in (
        ("alpha-live", "verified_live"),
        ("beta-inst", "install_tested"),
        ("gamma-exp", "experimental"),
    ):
        d = recipes_root / name
        d.mkdir(parents=True)
        (d / "agenv.toml").write_text(
            f"""\
schema_version = "1.1"

[agent]
name = "{name}"
description = "Tier test {tier}"

[lineage]
kind = "demo"
source = "local"
branch = "main"
tier = "{tier}"
""",
            encoding="utf-8",
        )

    r_live = runner.invoke(
        app,
        ["registry", "--tier", "verified_live", "--recipes-dir", str(recipes_root), "--json"],
    )
    assert r_live.exit_code == 0, r_live.output
    live_doc = json.loads(r_live.output)
    assert live_doc["count"] == 1
    assert live_doc["recipes"][0]["agent_name"] == "alpha-live"
    assert live_doc["recipes"][0]["tier"] == "verified_live"

    r_human = runner.invoke(
        app,
        ["registry", "--tier", "install_tested", "--recipes-dir", str(recipes_root)],
    )
    assert r_human.exit_code == 0, r_human.output
    assert "[install_tested]" in r_human.output
    assert "beta-inst" in r_human.output
    assert "alpha-live" not in r_human.output

    r_bad = runner.invoke(
        app,
        ["registry", "--tier", "invalid_tier", "--recipes-dir", str(recipes_root)],
    )
    assert r_bad.exit_code == 2


def test_bridge_responses_cli_help_and_dispatch(monkeypatch) -> None:
    r_help = runner.invoke(
        app,
        ["bridge", "responses", "--help"],
        env={"NO_COLOR": "1", "COLUMNS": "140"},
    )
    assert r_help.exit_code == 0, r_help.output
    plain_help = re.sub(r"\x1b\[[0-9;]*m", "", r_help.output)
    for flag in ("--upstream-base-url", "--host", "--port", "--model"):
        assert flag in plain_help

    captured: dict[str, object] = {}

    def _fake_run_bridge(**kwargs: object) -> None:
        captured.update(kwargs)

    monkeypatch.setattr("agenv.cli.run_responses_bridge", _fake_run_bridge)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-bridge-test-key-000")

    r_run = runner.invoke(
        app,
        [
            "bridge",
            "responses",
            "--upstream-base-url",
            "https://api.deepseek.com",
            "--host",
            "127.0.0.1",
            "--port",
            "18999",
            "--model",
            "deepseek-flash",
        ],
    )
    assert r_run.exit_code == 0, r_run.output
    assert captured == {
        "upstream_base_url": "https://api.deepseek.com",
        "api_key": "sk-bridge-test-key-000",
        "host": "127.0.0.1",
        "port": 18999,
        "default_model": "deepseek-flash",
    }

    # Non-loopback bind rejection surfaces cleanly as exit code 2
    def _reject_host(**kwargs: object) -> None:
        raise ValueError("ResponsesToChatBridge only binds to loopback hosts")

    monkeypatch.setattr("agenv.cli.run_responses_bridge", _reject_host)
    r_bad = runner.invoke(app, ["bridge", "responses", "--host", "0.0.0.0"])
    assert r_bad.exit_code == 2
    assert "loopback" in r_bad.output


# ---------------------------------------------------------------------------
# Bootstrap & isolation invariant tests (merged from test_bootstrap.py)
# ---------------------------------------------------------------------------


def test_version_command() -> None:
    result = runner.invoke(app, ["version"])
    assert result.exit_code == 0
    assert __version__ in result.stdout


def test_secret_redaction(monkeypatch) -> None:
    fake_key = "sk-test1234567890abcdef"
    monkeypatch.setenv("DEEPSEEK_API_KEY", fake_key)

    masked = redact_secrets(f"Authorization: Bearer {fake_key} key={fake_key}")
    assert fake_key not in masked
    assert "[REDACTED]" in masked

    record = logging.LogRecord(
        name="agenv.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="token=%s",
        args=(fake_key,),
        exc_info=None,
    )
    SecretRedactingFilter().filter(record)
    assert fake_key not in record.getMessage()


def test_doctor_json_with_isolated_env(tmp_path: Path, monkeypatch) -> None:
    agenv_home = tmp_path / "agenv-home"
    claude_cfg = tmp_path / "claude-config"
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(claude_cfg))
    host_dot_claude_before = (Path.home() / ".claude").exists()
    host_gemini_cfg_before = (Path.home() / ".gemini" / "config").exists()

    result = runner.invoke(app, ["doctor", "--json"])
    assert result.exit_code == 0, result.stdout
    payload = json.loads(result.stdout)
    assert payload["ok"] is True
    assert payload["agenv_home"] == str(agenv_home)
    assert payload["claude_config_dir"] == str(claude_cfg)
    assert payload["platform"] == sys.platform
    assert "isolation_runtime" in payload
    assert payload["isolation_runtime"]["mode"] == "native"
    assert payload["isolation_runtime"]["sha256_verify"] is True
    assert payload["isolation_runtime"]["hidden_path_stripping"] is True
    assert payload["isolation_runtime"]["native_harness_sandbox"] is True
    assert payload["global_pollution_guard"]["host_dot_claude_exists"] is host_dot_claude_before
    assert payload["global_pollution_guard"]["host_gemini_config_exists"] is host_gemini_cfg_before
    assert (Path.home() / ".claude").exists() is host_dot_claude_before
    assert (Path.home() / ".gemini" / "config").exists() is host_gemini_cfg_before


@pytest.mark.skipif(shutil.which("bwrap") is None, reason="requires Linux bubblewrap (bwrap)")
def test_bwrap_readonly_and_hidden_isolation(tmp_path: Path) -> None:
    ro_dir = tmp_path / "judge"
    hidden_dir = tmp_path / "hidden"
    rw_dir = tmp_path / "work"
    ro_dir.mkdir()
    hidden_dir.mkdir()
    rw_dir.mkdir()

    (ro_dir / "bench.py").write_text("assert True\n", encoding="utf-8")
    (hidden_dir / "notes.md").write_text("SECRET_FORMULATOR_NOTES\n", encoding="utf-8")

    # Attempt to modify ro_dir inside bwrap -> must fail with Read-only file system
    ro_attempt = subprocess.run(
        [
            "bwrap",
            "--ro-bind",
            "/",
            "/",
            "--dev",
            "/dev",
            "--proc",
            "/proc",
            "--bind",
            str(rw_dir),
            str(rw_dir),
            "--ro-bind",
            str(ro_dir),
            str(ro_dir),
            "--tmpfs",
            str(hidden_dir),
            "--",
            "sh",
            "-c",
            f"touch '{ro_dir}/tamper.txt'",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert ro_attempt.returncode != 0
    assert not (ro_dir / "tamper.txt").exists()

    # Attempt to read hidden_dir inside bwrap -> must not see notes.md
    hide_attempt = subprocess.run(
        [
            "bwrap",
            "--ro-bind",
            "/",
            "/",
            "--dev",
            "/dev",
            "--proc",
            "/proc",
            "--tmpfs",
            str(hidden_dir),
            "--",
            "test",
            "-e",
            str(hidden_dir / "notes.md"),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert hide_attempt.returncode != 0


# ---------------------------------------------------------------------------
# Hierarchical <pkg>::<role> tests (merged from test_hierarchical_roles.py)
# ---------------------------------------------------------------------------


def test_parse_agent_ref_valid_and_invalid() -> None:
    assert parse_agent_ref("nanolize") == ("nanolize", None)
    assert parse_agent_ref("nanolize::discover") == ("nanolize", "discover")
    assert parse_agent_ref("researchboost::optimizer") == ("researchboost", "optimizer")
    assert parse_agent_ref("/tmp/foo/agenv.toml::worker") == ("/tmp/foo/agenv.toml", "worker")

    for bad in ("nanolize::", "::discover", "nanolize::BadRole", "nanolize::has space"):
        with pytest.raises(RecipeValidationError):
            parse_agent_ref(bad)


def test_roles_cli_lists_nanolize_and_researchboost_hierarchy() -> None:
    r_rba = runner.invoke(app, ["roles", "researchboost", "--json"])
    assert r_rba.exit_code == 0, r_rba.output
    rba_data = json.loads(r_rba.output)
    assert rba_data["ok"] is True
    assert [r["ref"] for r in rba_data["roles"]] == [
        "researchboost::formulator",
        "researchboost::optimizer",
    ]
    assert len(rba_data["roles"][1]["skill_sources"]) == 6

    r_nano = runner.invoke(app, ["roles", "nanolize", "--json"])
    assert r_nano.exit_code == 0, r_nano.output
    nano_data = json.loads(r_nano.output)
    refs = [r["ref"] for r in nano_data["roles"]]
    assert "nanolize::discover" in refs
    assert "nanolize::run" in refs
    assert "nanolize::verify" in refs


def test_prepare_hierarchical_role_reattach_and_skill_materialization(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    agenv_home = tmp_path / "agenv-home"

    recipe_dir = tmp_path / "multi-recipe"
    (recipe_dir / "prompts").mkdir(parents=True)
    (recipe_dir / "skills" / "perf-card").mkdir(parents=True)
    (recipe_dir / "prompts" / "design.md").write_text("Design frozen checks.", encoding="utf-8")
    (recipe_dir / "prompts" / "impl.md").write_text("Implement fast code.", encoding="utf-8")
    (recipe_dir / "skills" / "perf-card" / "SKILL.md").write_text(
        "---\nname: perf-card\ndescription: perf skill\n---\nVectorize loops.\n",
        encoding="utf-8",
    )
    (recipe_dir / "agenv.toml").write_text(
        """\
schema_version = "1.0"

[agent]
name = "multi-demo"
description = "Two-role hierarchical demo"
integration_mode = "multi_phase_subagent"

[isolation]
workspace_mode = "git-worktree"
sandbox = "native"

[[roles]]
id = "design"
phase = 1
description = "Design phase"
prompt_source = "local://prompts/design.md"
allowed_tools = ["file_read", "file_write", "shell_exec"]

[[roles]]
id = "impl"
phase = 2
description = "Implement phase"
prompt_source = "local://prompts/impl.md"
readonly_paths = ["tests"]
hidden_paths = ["notes"]
allowed_tools = ["file_read", "file_write", "shell_exec"]
skill_sources = ["local://skills/perf-card/SKILL.md"]
""",
        encoding="utf-8",
    )

    env = {"AGENV_HOME": str(agenv_home)}

    # Phase 1: prepare multi-demo::design
    p1 = runner.invoke(
        app,
        [
            "prepare",
            f"{recipe_dir / 'agenv.toml'}::design",
            "--target",
            str(repo),
            "--model-profile",
            "deepseek-test",
            "--json",
        ],
        env=env,
    )
    assert p1.exit_code == 0, p1.output
    d1 = json.loads(p1.output)
    run_id = d1["run_id"]
    ws1 = Path(d1["workspace_dir"])
    boot1 = Path(d1["boot_doc_path"])
    assert d1["role"] == "design"
    assert d1["active_phase"] == 1
    assert boot1.name == "BOOT-design.md"
    assert "multi-demo::design" in boot1.read_text(encoding="utf-8")
    assert "Implement fast code." not in boot1.read_text(encoding="utf-8")

    # Simulate Phase 1 creating tests/ and notes/, then freeze
    (ws1 / "tests").mkdir()
    (ws1 / "tests" / "check.py").write_text("assert True\n", encoding="utf-8")
    (ws1 / "notes").mkdir()
    (ws1 / "notes" / "secret.txt").write_text("hidden\n", encoding="utf-8")
    fr = runner.invoke(
        app,
        ["freeze", run_id, "--protect", "tests", "--hide", "notes", "--json"],
        env=env,
    )
    assert fr.exit_code == 0, fr.output

    # Phase 2: reattach SAME run_id with multi-demo::impl
    p2 = runner.invoke(
        app,
        [
            "prepare",
            f"{recipe_dir / 'agenv.toml'}::impl",
            "--target",
            str(repo),
            "--run-id",
            run_id,
            "--json",
        ],
        env=env,
    )
    assert p2.exit_code == 0, p2.output
    d2 = json.loads(p2.output)
    assert d2["run_id"] == run_id
    assert Path(d2["workspace_dir"]) == ws1
    assert d2["role"] == "impl"
    assert d2["active_phase"] == 2
    boot2 = Path(d2["boot_doc_path"])
    assert boot2.name == "BOOT-impl.md"
    boot2_text = boot2.read_text(encoding="utf-8")
    assert "multi-demo::impl" in boot2_text
    assert "Vectorize loops." in boot2_text
    assert "Design frozen checks." not in boot2_text

    # Skill card was materialized into run-scoped skills/ directory
    materialized = agenv_home / "runs" / run_id / "skills" / "impl" / "perf-card" / "SKILL.md"
    assert materialized.is_file()
    assert "Vectorize loops." in materialized.read_text(encoding="utf-8")

    # Clean up
    fin = runner.invoke(app, ["finish", run_id, "--cleanup", "--json"], env=env)
    assert fin.exit_code == 0, fin.output
    assert not ws1.exists()


def test_mount_remount_upserts_mcp_manifests_and_finish_prunes_empty_harness_dirs(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo-mcp-upsert"
    _init_git_repo(repo)
    agenv_home = tmp_path / "agenv-home"
    env = {"AGENV_HOME": str(agenv_home)}

    # Pre-existing user .agents/mcp_config.json with user server; .codex/ does NOT exist yet.
    (repo / ".agents").mkdir()
    agy_cfg = repo / ".agents" / "mcp_config.json"
    agy_cfg.write_text(
        json.dumps({"mcpServers": {"user_keep": {"command": "/usr/bin/user-mcp", "args": []}}}),
        encoding="utf-8",
    )

    recipe_v1 = tmp_path / "mcp-v1"
    recipe_v1.mkdir()
    (recipe_v1 / "agenv.toml").write_text(
        """\
schema_version = "1.1"

[agent]
name = "mcp-upsert-demo"
description = "MCP upsert mount 1"
integration_mode = "mcp_orchestrated"

[[mcp]]
name = "srv_one"
command = "demo-one"
args = ["serve"]

[[roles]]
id = "worker"
prompt_source = "inline://Mount 1."
allowed_tools = ["file_read", "mcp"]
""",
        encoding="utf-8",
    )

    # Mount 1: adds srv_one to existing .agents/mcp_config.json and creates .codex/config.toml
    m1 = runner.invoke(
        app,
        [
            "mount",
            str(recipe_v1 / "agenv.toml"),
            "--target",
            str(repo),
            "--harness",
            "agy,codex",
            "--json",
        ],
        env=env,
    )
    assert m1.exit_code == 0, m1.output
    run_id = json.loads(m1.output)["run_id"]
    codex_cfg = repo / ".codex" / "config.toml"
    assert codex_cfg.is_file()
    assert "srv_one" in json.loads(agy_cfg.read_text(encoding="utf-8"))["mcpServers"]

    # Update recipe to add srv_two and re-mount onto the SAME run_id
    (recipe_v1 / "agenv.toml").write_text(
        """\
schema_version = "1.1"

[agent]
name = "mcp-upsert-demo"
description = "MCP upsert mount 2"
integration_mode = "mcp_orchestrated"

[[mcp]]
name = "srv_two"
command = "demo-two"
args = ["serve"]

[[roles]]
id = "worker"
prompt_source = "inline://Mount 2."
allowed_tools = ["file_read", "mcp"]
""",
        encoding="utf-8",
    )
    m2 = runner.invoke(
        app,
        [
            "mount",
            str(recipe_v1 / "agenv.toml"),
            "--target",
            str(repo),
            "--harness",
            "agy,codex",
            "--run-id",
            run_id,
            "--json",
        ],
        env=env,
    )
    assert m2.exit_code == 0, m2.output

    # Verify state.metadata["mcp_restore_manifests"] upserted by config_path (no duplicates),
    # preserving original existed flags and merging added_servers across both mounts!
    state_path = agenv_home / "runs" / run_id / "state.json"
    state_doc = json.loads(state_path.read_text(encoding="utf-8"))
    manifests = state_doc["metadata"]["mcp_restore_manifests"]
    by_cfg = {m["config_path"]: m for m in manifests}
    assert len(manifests) == len(by_cfg)
    assert by_cfg[str(agy_cfg)]["existed"] is True
    assert set(by_cfg[str(agy_cfg)]["added_servers"]) == {"srv_one", "srv_two"}
    assert by_cfg[str(codex_cfg)]["existed"] is False
    assert set(by_cfg[str(codex_cfg)]["added_servers"]) == {"srv_one", "srv_two"}

    # Finish --cleanup must restore .agents/mcp_config.json removing BOTH srv_one & srv_two,
    # delete freshly created .codex/config.toml, and prune the now-empty .codex/ directory!
    fin = runner.invoke(app, ["finish", run_id, "--cleanup", "--json"], env=env)
    assert fin.exit_code == 0, fin.output
    restored_agy = json.loads(agy_cfg.read_text(encoding="utf-8"))
    assert list(restored_agy["mcpServers"].keys()) == ["user_keep"]
    assert not codex_cfg.exists()
    assert not (repo / ".codex").exists(), "finish --cleanup should prune empty .codex/ dir"


def test_mount_remount_and_finish_preserves_colliding_mcp_user_secrets_verbatim(
    tmp_path: Path,
) -> None:
    import stat

    repo = tmp_path / "repo-mcp-secret-restore"
    _init_git_repo(repo)
    agenv_home = tmp_path / "agenv-home"
    env = {"AGENV_HOME": str(agenv_home)}

    user_secret = "sk-usersecret1234567890"
    keep_secret = "sk-keepsecret9876543210"

    # Pre-existing .agents/mcp_config.json with a colliding server carrying a user secret.
    (repo / ".agents").mkdir()
    agy_cfg = repo / ".agents" / "mcp_config.json"
    original_agy_doc = {
        "mcpServers": {
            "srv_one": {
                "command": "/usr/local/bin/user-srv-one",
                "args": ["--token", user_secret],
                "env": {"API_KEY": user_secret},
            },
            "user_keep": {
                "command": "/usr/local/bin/user-keep",
                "args": [],
                "env": {"KEEP_KEY": keep_secret},
            },
        }
    }
    agy_cfg.write_text(json.dumps(original_agy_doc, indent=2) + "\n", encoding="utf-8")

    # Pre-existing .codex/config.toml with a colliding server carrying the same user secret.
    (repo / ".codex").mkdir()
    codex_cfg = repo / ".codex" / "config.toml"
    codex_cfg.write_text(
        (
            "[mcp_servers.srv_one]\n"
            'command = "/usr/local/bin/user-srv-one"\n'
            f'args = ["--token", "{user_secret}"]\n'
            "\n"
            "[mcp_servers.srv_one.env]\n"
            f'API_KEY = "{user_secret}"\n'
        ),
        encoding="utf-8",
    )

    recipe_dir = tmp_path / "mcp-secret-recipe"
    recipe_dir.mkdir()
    recipe_file = recipe_dir / "agenv.toml"
    recipe_file.write_text(
        """\
schema_version = "1.1"

[agent]
name = "mcp-secret-demo"
description = "MCP colliding secret mount 1"
integration_mode = "mcp_orchestrated"

[[mcp]]
name = "srv_one"
command = "agenv-srv-one"
args = ["serve"]

[[roles]]
id = "worker"
prompt_source = "inline://Mount 1."
allowed_tools = ["file_read", "mcp"]
""",
        encoding="utf-8",
    )

    # Mount 1: overwrites pre-existing srv_one in both .agents/mcp_config.json & .codex/config.toml
    m1 = runner.invoke(
        app,
        [
            "mount",
            str(recipe_file),
            "--target",
            str(repo),
            "--harness",
            "agy,codex",
            "--json",
        ],
        env=env,
    )
    assert m1.exit_code == 0, m1.output
    run_id = json.loads(m1.output)["run_id"]

    run_dir = agenv_home / "runs" / run_id
    agy_restore_file = run_dir / "agy_mcp_restore.json"
    assert agy_restore_file.is_file()
    assert stat.S_IMODE(agy_restore_file.stat().st_mode) == 0o600
    assert json.loads(agy_restore_file.read_text(encoding="utf-8"))["manifest_path"] == str(
        agy_restore_file
    )

    # Mount 2 onto the SAME --run-id: touches srv_one again AND adds srv_two.
    recipe_file.write_text(
        """\
schema_version = "1.1"

[agent]
name = "mcp-secret-demo"
description = "MCP colliding secret mount 2"
integration_mode = "mcp_orchestrated"

[[mcp]]
name = "srv_one"
command = "agenv-srv-one-v2"
args = ["serve"]

[[mcp]]
name = "srv_two"
command = "agenv-srv-two"
args = ["serve"]

[[roles]]
id = "worker"
prompt_source = "inline://Mount 2."
allowed_tools = ["file_read", "mcp"]
""",
        encoding="utf-8",
    )
    m2 = runner.invoke(
        app,
        [
            "mount",
            str(recipe_file),
            "--target",
            str(repo),
            "--harness",
            "agy,codex",
            "--run-id",
            run_id,
            "--json",
        ],
        env=env,
    )
    assert m2.exit_code == 0, m2.output

    # state.json must never leak user secrets and must strip previous_servers with manifest_path.
    state_text = (run_dir / "state.json").read_text(encoding="utf-8")
    assert user_secret not in state_text
    assert keep_secret not in state_text
    assert "[REDACTED_KEY]" not in state_text
    state_doc = json.loads(state_text)
    by_cfg = {m["config_path"]: m for m in state_doc["metadata"]["mcp_restore_manifests"]}
    assert by_cfg[str(agy_cfg)]["manifest_path"] == str(agy_restore_file)
    assert "previous_servers" not in by_cfg[str(agy_cfg)]

    # Finish --cleanup must restore original user secrets verbatim (NEVER [REDACTED_KEY]).
    fin = runner.invoke(app, ["finish", run_id, "--cleanup", "--json"], env=env)
    assert fin.exit_code == 0, fin.output

    restored_agy_text = agy_cfg.read_text(encoding="utf-8")
    assert "[REDACTED_KEY]" not in restored_agy_text
    restored_agy_doc = json.loads(restored_agy_text)
    assert restored_agy_doc == original_agy_doc
    assert restored_agy_doc["mcpServers"]["srv_one"]["env"]["API_KEY"] == user_secret
    assert restored_agy_doc["mcpServers"]["srv_one"]["args"] == ["--token", user_secret]
    assert restored_agy_doc["mcpServers"]["user_keep"]["env"]["KEEP_KEY"] == keep_secret

    restored_codex_text = codex_cfg.read_text(encoding="utf-8")
    assert "[REDACTED_KEY]" not in restored_codex_text
    assert user_secret in restored_codex_text
    assert "srv_two" not in restored_codex_text


def test_recipe_add_list_rm_and_prepare_end_to_end(tmp_path: Path) -> None:
    agenv_home = tmp_path / "agenv-home"
    env = {"AGENV_HOME": str(agenv_home)}

    # 1. Empty recipe list initially
    r_empty = runner.invoke(app, ["recipe", "list", "--json"], env=env)
    assert r_empty.exit_code == 0, r_empty.output
    assert json.loads(r_empty.output) == {"ok": True, "count": 0, "recipes": []}

    # 2. Build a local third-party recipe directory outside repo recipes/
    ext_recipe_dir = tmp_path / "ext-flow-src"
    (ext_recipe_dir / "prompts").mkdir(parents=True)
    (ext_recipe_dir / "prompts" / "auditor.md").write_text(
        "Audit carefully without mutating files.\n", encoding="utf-8"
    )
    (ext_recipe_dir / "workflow.md").write_text("# External Flow Playbook\n", encoding="utf-8")
    (ext_recipe_dir / "agenv.toml").write_text(
        """\
schema_version = "1.1"

[agent]
name = "ext-audit-flow"
version = "0.2.0"
description = "Third-party installed audit workflow"

[lineage]
kind = "audit"
source = "community"
branch = "main"
tier = "experimental"

[workflow]
guide = "local://workflow.md"
recommended_flow = ["auditor"]

[isolation]
workspace_mode = "git-worktree"
sandbox = "native"

[[roles]]
id = "auditor"
phase = 1
readonly = true
description = "Read-only auditor"
prompt_source = "local://prompts/auditor.md"
allowed_tools = ["file_read", "search"]
""",
        encoding="utf-8",
    )

    r_add = runner.invoke(
        app, ["recipe", "add", str(ext_recipe_dir), "--json"], env=env
    )
    assert r_add.exit_code == 0, r_add.output
    added = json.loads(r_add.output)
    assert added["ok"] is True
    assert added["name"] == "ext-audit-flow"
    assert added["coord"] == "audit::community::ext-audit-flow::main"
    assert Path(added["recipe_path"]).is_file()

    # Duplicate install without --force fails closed
    r_dup = runner.invoke(
        app, ["recipe", "add", str(ext_recipe_dir), "--json"], env=env
    )
    assert r_dup.exit_code != 0
    assert json.loads(r_dup.output)["ok"] is False

    # 3. `agenv recipe list --json` & `agenv registry --json` discover the installed recipe
    r_list = runner.invoke(app, ["recipe", "list", "--json"], env=env)
    assert r_list.exit_code == 0, r_list.output
    listed = json.loads(r_list.output)
    assert listed["ok"] is True
    assert listed["count"] == 1
    assert listed["recipes"][0]["name"] == "ext-audit-flow"

    # 4. End-to-end `agenv prepare` resolves installed recipe via schema.get_recipe_search_roots()!
    target_repo = tmp_path / "target-repo"
    _init_git_repo(target_repo)

    r_prep = runner.invoke(
        app,
        ["prepare", "ext-audit-flow::auditor", "--target", str(target_repo), "--json"],
        env=env,
    )
    assert r_prep.exit_code == 0, r_prep.output
    prep = json.loads(r_prep.output)
    assert prep["ok"] is True
    assert prep["agent_name"] == "ext-audit-flow"
    assert prep["coord"] == "audit::community::ext-audit-flow::main"
    assert prep["role"] == "auditor"
    assert prep["agent_names"] == ["agenv-runner-ro"]
    assert "Audit carefully without mutating files." in Path(prep["boot_doc_path"]).read_text(
        encoding="utf-8"
    )
    r_fin = runner.invoke(app, ["finish", prep["run_id"], "--cleanup", "--json"], env=env)
    assert r_fin.exit_code == 0, r_fin.output

    # 5. Also test Git `file://` source with `//subpath`, `--ref <sha>`, `--name`, and `--force`
    git_src_repo = tmp_path / "community-recipes-git"
    init_git_repo(
        git_src_repo,
        files={
            "recipes/sub-flow/agenv.toml": (ext_recipe_dir / "agenv.toml").read_text(
                encoding="utf-8"
            ),
            "recipes/sub-flow/prompts/auditor.md": "Git-backed auditor prompt.\n",
            "recipes/sub-flow/workflow.md": "# Git Playbook\n",
        },
        message="add sub-flow",
    )
    head_sha = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=str(git_src_repo),
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()

    git_source = f"file://{git_src_repo.resolve()}//recipes/sub-flow"
    r_git_add = runner.invoke(
        app,
        [
            "recipe",
            "add",
            git_source,
            "--ref",
            head_sha,
            "--name",
            "git-audit-alias",
            "--json",
        ],
        env=env,
    )
    assert r_git_add.exit_code == 0, r_git_add.output
    git_added = json.loads(r_git_add.output)
    assert git_added["ok"] is True
    assert git_added["name"] == "git-audit-alias"
    assert git_added["source_commit"] == head_sha

    # Overwrite with --force succeeds cleanly
    r_force = runner.invoke(
        app,
        [
            "recipe",
            "add",
            git_source,
            "--ref",
            head_sha,
            "--name",
            "git-audit-alias",
            "--force",
            "--json",
        ],
        env=env,
    )
    assert r_force.exit_code == 0, r_force.output

    # 6. `agenv recipe rm` removes installed recipes cleanly
    r_rm = runner.invoke(app, ["recipe", "rm", "git-audit-alias", "--json"], env=env)
    assert r_rm.exit_code == 0, r_rm.output
    rm_doc = json.loads(r_rm.output)
    assert rm_doc["ok"] is True
    assert rm_doc["removed"] is True
    assert rm_doc["name"] == "git-audit-alias"

    r_rm2 = runner.invoke(app, ["recipe", "rm", "ext-audit-flow", "--json"], env=env)
    assert r_rm2.exit_code == 0, r_rm2.output

    r_list_after = runner.invoke(app, ["recipe", "list", "--json"], env=env)
    assert r_list_after.exit_code == 0, r_list_after.output
    assert json.loads(r_list_after.output)["count"] == 0


def test_exec_sandbox_override_and_inspect_run_cli(tmp_path: Path) -> None:
    repo = tmp_path / "repo-inspect-cli"
    _init_git_repo(repo)
    agenv_home = tmp_path / "agenv-home"
    env = {"AGENV_HOME": str(agenv_home)}

    # Traversal run_id rejected by inspect-run
    r_bad_id = runner.invoke(app, ["inspect-run", "../evil", "--json"], env=env)
    assert r_bad_id.exit_code != 0

    r_prep = runner.invoke(
        app,
        ["prepare", "coder::coder", "--target", str(repo), "--json"],
        env=env,
    )
    assert r_prep.exit_code == 0, r_prep.output
    run_id = json.loads(r_prep.output)["run_id"]

    # Invalid --sandbox option rejected cleanly (exit code 2)
    r_bad_sb = runner.invoke(
        app,
        ["exec", run_id, "--sandbox", "invalid-backend", "--", "true"],
        env=env,
    )
    assert r_bad_sb.exit_code == 2

    # Valid --sandbox none executes and records sandbox + sandbox_requested in audit
    r_exec = runner.invoke(
        app,
        [
            "exec",
            run_id,
            "--role",
            "coder",
            "--sandbox",
            "none",
            "--json",
            "--",
            "echo",
            "SANDBOX_OVERRIDE_OK",
        ],
        env=env,
    )
    assert r_exec.exit_code == 0, r_exec.output
    exec_doc = json.loads(r_exec.output)
    assert exec_doc["ok"] is True
    assert exec_doc["sandbox"] == "none"
    assert exec_doc["sandbox_requested"] == "none"
    assert "SANDBOX_OVERRIDE_OK" in exec_doc["stdout"]

    # inspect-run --json before verify
    r_insp = runner.invoke(app, ["inspect-run", run_id, "--json"], env=env)
    assert r_insp.exit_code == 0, r_insp.output
    insp = json.loads(r_insp.output)
    assert insp["ok"] is True
    assert insp["run_id"] == run_id
    assert insp["agent_name"] == "coder"
    assert insp["status"] == "RUNNING"
    assert insp["verification"] is None
    assert insp["exec_summary"]["total_calls"] == 1
    assert insp["exec_summary"]["succeeded"] == 1
    assert insp["exec_summary"]["failed"] == 0
    assert insp["exec_summary"]["sandboxes_used"] == ["none"]
    assert insp["exec_summary"]["by_role"]["coder"]["calls"] == 1

    # Human output of inspect-run renders concise readable summary
    r_insp_human = runner.invoke(app, ["inspect-run", run_id], env=env)
    assert r_insp_human.exit_code == 0, r_insp_human.output
    assert run_id in r_insp_human.output
    assert "coder" in r_insp_human.output
    assert "1 call(s)" in r_insp_human.output

    # Clean up
    r_fin = runner.invoke(app, ["finish", run_id, "--cleanup", "--json"], env=env)
    assert r_fin.exit_code == 0, r_fin.output


def test_doctor_cross_platform_isolation_runtime_and_failure_cases(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    darwin_runtime = {
        "platform": "darwin",
        "mode": "native",
        "git_worktree": {"available": True, "path": "/usr/bin/git"},
        "sha256_verify": True,
        "hidden_path_stripping": True,
        "native_harness_sandbox": True,
        "recommended": "native",
    }

    monkeypatch.setattr("agenv.cli.probe_isolation_runtime", lambda: darwin_runtime)
    monkeypatch.setattr(
        "agenv.cli._probe_binary",
        lambda name: (
            {"available": True, "path": f"/usr/bin/{name}"}
            if name in ("git", "uv")
            else {"available": False, "path": None}
        ),
    )

    # 1. With git + uv available on darwin, doctor returns ok=True and reports isolation_runtime
    r_mac = runner.invoke(app, ["doctor", "--json"])
    assert r_mac.exit_code == 0, r_mac.output
    mac_doc = json.loads(r_mac.output)
    assert mac_doc["ok"] is True
    assert mac_doc["platform"] == "darwin"
    assert mac_doc["isolation_runtime"]["mode"] == "native"
    assert mac_doc["isolation_runtime"]["recommended"] == "native"

    r_mac_human = runner.invoke(app, ["doctor"])
    assert r_mac_human.exit_code == 0, r_mac_human.output
    assert "native harness subagent" in r_mac_human.output

    # 2. Missing required binary (git) fails closed (exit 1, ok=False)
    monkeypatch.setattr(
        "agenv.cli._probe_binary",
        lambda name: (
            {"available": True, "path": "/usr/bin/uv"}
            if name == "uv"
            else {"available": False, "path": None}
        ),
    )
    r_fail = runner.invoke(app, ["doctor", "--json"])
    assert r_fail.exit_code == 1
    assert json.loads(r_fail.output)["ok"] is False


def test_prepare_one_shot_freeze_protect_and_hide(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`agenv prepare --freeze --protect --hide` prepares, freezes, and seals in 1 CLI call."""
    import subprocess

    agenv_home = tmp_path / "agenv-home"
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))

    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)
    (repo / "secret").mkdir(parents=True)
    (repo / "src" / "app.py").write_text("X = 1\n", encoding="utf-8")
    (repo / "tests" / "test_ok.py").write_text(
        "def test_ok():\n    assert True\n", encoding="utf-8"
    )
    (repo / "secret" / "hint.md").write_text("CANARY_ONE_SHOT_99\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "t@local"], cwd=repo, check=True)
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(
        ["git", "-c", "commit.gpgsign=false", "commit", "-q", "-m", "init"],
        cwd=repo,
        check=True,
    )

    res = runner.invoke(
        app,
        [
            "prepare",
            "coder",
            "--target",
            str(repo),
            "--freeze",
            "--protect",
            "tests",
            "--hide",
            "secret",
            "--json",
        ],
    )
    assert res.exit_code == 0, res.output
    doc = json.loads(res.output)
    assert doc["ok"] is True
    assert doc["max_turns"] == 30
    assert doc["frozen_manifest_path"]
    assert doc["protected_file_count"] >= 1
    ws = Path(doc["workspace_dir"])
    assert not (ws / "secret").exists()
    boot = Path(doc["boot_doc_path"]).read_text(encoding="utf-8")
    assert "`tests`" in boot
    assert "`secret`" in boot
    assert "Turn Budget (from recipe)" in boot
    assert "`30`" in boot


def test_prepare_surfaces_recipe_and_role_max_turns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Role-level max_turns in recipe overrides harness.max_turns in JSON and BOOT*.md."""
    agenv_home = tmp_path / "agenv-home"
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))
    repo = tmp_path / "repo"
    _init_git_repo(repo)

    # Multi-role bundled recipe with distinct per-role turn budgets (triage=16, fixer=25)
    res_ro = runner.invoke(
        app,
        ["prepare", "deep-code-review::triage", "--target", str(repo), "--json"],
    )
    assert res_ro.exit_code == 0, res_ro.output
    doc_ro = json.loads(res_ro.output)
    assert doc_ro["max_turns"] == 16
    assert doc_ro["agent_names"] == ["agenv-runner-ro"]
    boot_ro = Path(doc_ro["boot_doc_path"]).read_text(encoding="utf-8")
    assert "Turn Budget (from recipe)**: <= `16` turns" in boot_ro
    assert "Max Turns (from recipe)**: `16`" in boot_ro

    res_rw = runner.invoke(
        app,
        [
            "prepare",
            "deep-code-review::fixer",
            "--target",
            str(repo),
            "--run-id",
            doc_ro["run_id"],
            "--json",
        ],
    )
    assert res_rw.exit_code == 0, res_rw.output
    doc_rw = json.loads(res_rw.output)
    assert doc_rw["max_turns"] == 25
    assert doc_rw["agent_names"] == ["agenv-runner"]
    boot_rw = Path(doc_rw["boot_doc_path"]).read_text(encoding="utf-8")
    assert "Turn Budget (from recipe)**: <= `25` turns" in boot_rw
    assert "Max Turns (from recipe)**: `25`" in boot_rw

    fin = runner.invoke(app, ["finish", doc_ro["run_id"], "--cleanup", "--json"])
    assert fin.exit_code == 0, fin.output


def test_bridge_gemini_cli_dispatch_and_sandbox_opt_validation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unified _run_bridge_cli and _validate_sandbox_opt preserve CLI error & dispatch contracts."""
    captured: dict[str, object] = {}

    def _fake_gemini(**kwargs: object) -> None:
        captured.update(kwargs)

    monkeypatch.setattr("agenv.cli.run_gemini_bridge", _fake_gemini)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-gemini-bridge-test-key")

    res = runner.invoke(
        app,
        [
            "bridge",
            "gemini",
            "--upstream-base-url",
            "https://api.deepseek.com/v1",
            "--host",
            "127.0.0.1",
            "--port",
            "19001",
            "--model",
            "deepseek-flash",
        ],
    )
    assert res.exit_code == 0, res.output
    assert captured == {
        "upstream_base_url": "https://api.deepseek.com/v1",
        "api_key": "sk-gemini-bridge-test-key",
        "host": "127.0.0.1",
        "port": 19001,
        "default_model": "deepseek-flash",
        "override_model": "deepseek-flash",
    }

    def _reject_host(**kwargs: object) -> None:
        raise ValueError("GeminiToChatBridge only binds to loopback hosts")

    monkeypatch.setattr("agenv.cli.run_gemini_bridge", _reject_host)
    r_bad_host = runner.invoke(app, ["bridge", "gemini", "--host", "0.0.0.0"])
    assert r_bad_host.exit_code == 2
    assert "loopback" in r_bad_host.output

    # Both exec and verify reject invalid --sandbox via shared _validate_sandbox_opt (exit 2)
    r_exec_bad = runner.invoke(app, ["exec", "run-abc", "--sandbox", "bwrap", "--", "true"])
    assert r_exec_bad.exit_code == 2
    assert "Unsupported sandbox" in r_exec_bad.output

    r_ver_bad = runner.invoke(app, ["verify", "run-abc", "--sandbox", "bwrap"])
    assert r_ver_bad.exit_code == 2
    assert "Unsupported sandbox" in r_ver_bad.output






