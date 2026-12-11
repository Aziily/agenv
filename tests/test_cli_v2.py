"""CLI v2 integration tests: 4 harnesses, 4-level coords, lineage/quickstart, and audit fixes."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from typer.testing import CliRunner

from agenv.cli import _emit_json, app

runner = CliRunner()

RBA_SHA = "f55512babed53dbe80f81c76eebcbf94b439b44a"
NEW_SHA = "cccccccccccccccccccccccccccccccccccccccc"


def _init_git_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=repo, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "t@t"], cwd=repo, check=True, capture_output=True
    )
    (repo / "README.md").write_text("demo\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)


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
    assert (proj / ".agents" / "agents" / "agenv-runner" / "agent.md").is_file()
    assert (proj / ".codex" / "agents" / "agenv-runner.toml").is_file()
    assert (proj / ".dsh" / "agenv-runner.yml").is_file()

    # Refuses $HOME cleanly
    r_home = runner.invoke(
        app,
        ["quickstart", "--target", str(Path.home()), "--harness", "claude", "--json"],
    )
    assert r_home.exit_code == 2
    assert json.loads(r_home.output)["ok"] is False

    # init --harness all also works
    proj2 = tmp_path / "init-all-proj"
    proj2.mkdir()
    r_init = runner.invoke(
        app,
        ["init", "--target", str(proj2), "--harness", "all", "--json"],
    )
    assert r_init.exit_code == 0, r_init.output
    init_doc = json.loads(r_init.output)
    assert set(init_doc["files"].keys()) == {"claude", "agy", "codex", "dsh"}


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

    # 2. prepare with 4-level coord + @role suffix
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    agenv_home = tmp_path / "agenv-home"
    env = {"AGENV_HOME": str(agenv_home)}

    r_prep = runner.invoke(
        app,
        [
            "prepare",
            "smoke::local::smoke-refactor::main@worker",
            "--target",
            str(repo),
            "--json",
        ],
        env=env,
    )
    assert r_prep.exit_code == 0, r_prep.output
    prep = json.loads(r_prep.output)
    assert prep["coord"] == "smoke::local::smoke-refactor::main"
    assert prep["role"] == "worker"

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
        ["prepare", "smoke-refactor", "--target", str(repo_a), "--run-id", "../evil", "--json"],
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
        ["prepare", "smoke-refactor::worker", "--target", str(repo_a), "--json"],
        env=env,
    )
    assert p1.exit_code == 0, p1.output
    run_id = json.loads(p1.output)["run_id"]

    # Re-attaching with a different --target repo_b MUST be rejected
    p_mismatch = runner.invoke(
        app,
        [
            "prepare",
            "smoke-refactor::worker",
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
            "smoke-refactor::worker",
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
                "recipe_path": str(
                    Path(__file__).resolve().parents[1] / "recipes" / "researchboost" / "agenv.toml"
                ),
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
    r_help = runner.invoke(app, ["bridge", "responses", "--help"])
    assert r_help.exit_code == 0, r_help.output
    for flag in ("--upstream-base-url", "--host", "--port", "--model"):
        assert flag in r_help.output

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

