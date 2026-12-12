"""Release packaging, wheel bundling, LineageSpec.tier, rebase, and Docker sandbox tests."""

from __future__ import annotations

import json
import os
import re
import stat
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from pydantic import ValidationError

from agenv.errors import RecipeValidationError, SandboxError
from agenv.lineage import (
    check_derivative_drift,
    derive_recipe,
    list_registry,
    rebase_derivative,
    render_recipe_toml,
)
from agenv.sandbox import build_docker_command, run_in_sandbox
from agenv.schema import (
    AgentMeta,
    LineageSpec,
    Recipe,
    get_bundled_recipes_dir,
    load_recipe,
    resolve_recipe_path,
)
from tests.helpers.env import REPO_ROOT

OLD_SHA = "f55512babed53dbe80f81c76eebcbf94b439b44a"
NEW_SHA = "1111111111111111111111111111111111111111"


def _write_base_recipe(
    recipes_root: Path,
    *,
    name: str = "researchboost",
    upstream_ref: str = OLD_SHA,
    tier: str = "verified_live",
) -> Path:
    recipe_dir = recipes_root / name
    (recipe_dir / "prompts").mkdir(parents=True, exist_ok=True)
    (recipe_dir / "prompts" / "optimizer.md").write_text(
        "Preserve Frozen Judge invariants.\n",
        encoding="utf-8",
    )
    toml_path = recipe_dir / "agenv.toml"
    toml_path.write_text(
        f"""\
schema_version = "1.1"

[agent]
name = "{name}"
version = "0.1.0"
description = "Base optimization agent"
upstream_repo = "https://github.com/DAGroup-PKU/ResearchBoost-Agent"
upstream_ref = "{upstream_ref}"
integration_mode = "multi_phase_subagent"

[lineage]
kind = "optimize"
source = "dagroup-pku"
branch = "main"
tier = "{tier}"

[isolation]
workspace_mode = "git-worktree"
sandbox = "bwrap"
readonly_paths = ["bench"]
hidden_paths = ["formulation"]

[fidelity]
hash_protected_globs = ["bench/**"]
verify_command = "python3 bench/check.py"

[[roles]]
id = "optimizer"
phase = 1
description = "Optimizer role"
prompt_source = "local://prompts/optimizer.md"
allowed_tools = ["file_read", "file_write", "shell_exec"]
""",
        encoding="utf-8",
    )
    return toml_path


# ---------------------------------------------------------------------------
# 1. LineageSpec.tier & registry serialization
# ---------------------------------------------------------------------------


def test_lineage_spec_tier_default_validation_and_round_trip(tmp_path: Path) -> None:
    # Backwards-compatible default for both Schema v1.0 and v1.1
    default_lineage = LineageSpec()
    assert default_lineage.tier == "experimental"

    for valid_tier in ("verified_live", "install_tested", "experimental"):
        recipe = Recipe(
            schema_version="1.1",
            agent=AgentMeta(name="tier-agent", description="Tier roundtrip"),
            lineage=LineageSpec(kind="optimize", source="local", branch="main", tier=valid_tier),
        )
        toml_path = tmp_path / f"{valid_tier}.toml"
        toml_path.write_text(render_recipe_toml(recipe), encoding="utf-8")
        reloaded, _ = load_recipe(toml_path)
        assert reloaded.lineage.tier == valid_tier

    with pytest.raises(ValidationError):
        LineageSpec(tier="gold")  # type: ignore[arg-type]

    # Registry entries expose tier both as attribute and in JSON dump
    recipes_root = tmp_path / "recipes"
    _write_base_recipe(recipes_root, tier="install_tested")
    entries = list_registry(recipes_dir=recipes_root)
    assert len(entries) == 1
    assert entries[0].tier == "install_tested"
    assert entries[0].model_dump(mode="json")["tier"] == "install_tested"


# ---------------------------------------------------------------------------
# 2. rebase_derivative end-to-end (bump -> drift -> rebase -> in_sync)
# ---------------------------------------------------------------------------


def test_rebase_derivative_syncs_sha_and_preserves_overlays(tmp_path: Path) -> None:
    recipes_root = tmp_path / "recipes"
    base_toml = _write_base_recipe(recipes_root, upstream_ref=OLD_SHA, tier="verified_live")

    derived = derive_recipe(
        "optimize::dagroup-pku::researchboost::main",
        branch="simd-opt",
        overlay_notes="SIMD vectorization overlay notes",
        prompt_overlay="Use AVX2 intrinsics and inspect disassembly.",
        recipes_dir=recipes_root,
    )
    deriv_toml = Path(derived.recipe_path)
    overlay_md = Path(derived.overlay_prompt_path)
    original_overlay_text = overlay_md.read_text(encoding="utf-8")

    # Customize derivative tier to confirm rebase preserves it too
    deriv_toml.write_text(
        deriv_toml.read_text(encoding="utf-8").replace(
            'tier = "experimental"',
            'tier = "install_tested"',
        ),
        encoding="utf-8",
    )

    # Before parent bump: in_sync
    drift_initial = check_derivative_drift(derived.coord, recipes_dir=recipes_root)
    assert len(drift_initial) == 1
    assert drift_initial[0].status == "in_sync"
    assert drift_initial[0].needs_rebase is False

    # Simulate parent SHA bump -> drift detected
    base_toml.write_text(
        base_toml.read_text(encoding="utf-8").replace(OLD_SHA, NEW_SHA),
        encoding="utf-8",
    )
    drift_bumped = check_derivative_drift(derived.coord, recipes_dir=recipes_root)
    assert len(drift_bumped) == 1
    assert drift_bumped[0].status == "drifted"
    assert drift_bumped[0].needs_rebase is True
    assert drift_bumped[0].recorded_parent_upstream_ref == OLD_SHA
    assert drift_bumped[0].current_parent_upstream_ref == NEW_SHA

    # Rebase derivative atomically
    rebased = rebase_derivative(derived.coord, recipes_dir=recipes_root)
    assert rebased["ok"] is True
    assert rebased["changed"] is True
    assert rebased["status"] == "in_sync"
    assert rebased["coord"] == derived.coord
    assert rebased["parent_coord"] == "optimize::dagroup-pku::researchboost::main"
    assert rebased["before"] == {
        "upstream_ref": OLD_SHA,
        "parent_upstream_ref": OLD_SHA,
    }
    assert rebased["after"] == {
        "upstream_ref": NEW_SHA,
        "parent_upstream_ref": NEW_SHA,
    }
    assert rebased["before_upstream_ref"] == OLD_SHA
    assert rebased["after_upstream_ref"] == NEW_SHA

    # Post-rebase drift check is back to in_sync
    drift_after = check_derivative_drift(derived.coord, recipes_dir=recipes_root)
    assert len(drift_after) == 1
    assert drift_after[0].status == "in_sync"
    assert drift_after[0].needs_rebase is False

    # Overlay notes, tier, role prompt files, and safety invariants preserved verbatim
    reloaded, _ = load_recipe(deriv_toml)
    assert reloaded.agent.upstream_ref == NEW_SHA
    assert reloaded.lineage.parent_upstream_ref == NEW_SHA
    assert reloaded.lineage.overlay_notes == "SIMD vectorization overlay notes"
    assert reloaded.lineage.tier == "install_tested"
    assert reloaded.get_role("optimizer").prompt_source == "local://prompts/optimizer.md"
    assert "local://prompts/overlay.md" in reloaded.get_role("optimizer").skill_sources
    assert overlay_md.read_text(encoding="utf-8") == original_overlay_text
    assert not list(deriv_toml.parent.glob("*.tmp-*"))

    # Second rebase is a clean no-op
    rebased_again = rebase_derivative(derived.coord, recipes_dir=recipes_root)
    assert rebased_again["changed"] is False
    assert rebased_again["after_upstream_ref"] == NEW_SHA

    # Root recipes cannot be rebased
    with pytest.raises(RecipeValidationError, match="no lineage.parent"):
        rebase_derivative(
            "optimize::dagroup-pku::researchboost::main",
            recipes_dir=recipes_root,
        )


# ---------------------------------------------------------------------------
# 3. $AGENV_HOME/recipes/derivatives/ fallback & search-root priority
# ---------------------------------------------------------------------------


def test_derive_falls_back_to_agenv_home_and_overrides_registry(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    outside_cwd = tmp_path / "outside-work"
    outside_cwd.mkdir()
    agenv_home = tmp_path / "isolated-agenv-home"

    monkeypatch.chdir(outside_cwd)
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))

    # No ./recipes in cwd -> derives cleanly into $AGENV_HOME/recipes/derivatives/
    derived = derive_recipe(
        "smoke-refactor",
        branch="home-fallback",
        overlay_notes="Derived outside repo into AGENV_HOME",
        agenv_home=agenv_home,
    )
    expected_toml = (
        agenv_home / "recipes" / "derivatives" / "smoke-refactor--home-fallback" / "agenv.toml"
    ).resolve()
    assert Path(derived.recipe_path) == expected_toml
    assert expected_toml.is_file()

    # Search root priority discovers user derivative automatically
    assert resolve_recipe_path("smoke-refactor--home-fallback", agenv_home=agenv_home) == (
        expected_toml
    )
    registry = list_registry(agenv_home=agenv_home)
    coords = [e.coord for e in registry]
    assert derived.coord in coords
    assert len(coords) == len(set(coords)), "Registry must deduplicate canonical coords"

    # Read-only ./recipes directory also triggers clean $AGENV_HOME fallback
    ro_recipes = outside_cwd / "recipes"
    ro_recipes.mkdir()
    ro_recipes.chmod(stat.S_IRUSR | stat.S_IXUSR)
    try:
        derived_ro = derive_recipe(
            "smoke-refactor",
            branch="ro-fallback",
            agenv_home=agenv_home,
        )
        assert Path(derived_ro.recipe_path).is_relative_to(
            (agenv_home / "recipes" / "derivatives").resolve()
        )
    finally:
        ro_recipes.chmod(stat.S_IRWXU)

    # Higher-priority $AGENV_HOME/recipes/ overrides repo recipe for the same canonical coord
    override_dir = agenv_home / "recipes" / "smoke-refactor"
    override_dir.mkdir(parents=True)
    override_toml = override_dir / "agenv.toml"
    override_toml.write_text(
        """\
schema_version = "1.1"

[agent]
name = "smoke-refactor"
version = "0.9.9"
description = "User override from AGENV_HOME"

[lineage]
kind = "smoke"
source = "local"
branch = "main"
tier = "verified_live"
""",
        encoding="utf-8",
    )
    assert resolve_recipe_path("smoke-refactor", agenv_home=agenv_home) == override_toml.resolve()
    override_entries = [
        e
        for e in list_registry(agenv_home=agenv_home)
        if e.coord == "smoke::local::smoke-refactor::main"
    ]
    assert len(override_entries) == 1
    assert override_entries[0].recipe_path == str(override_toml.resolve())
    assert override_entries[0].tier == "verified_live"


# ---------------------------------------------------------------------------
# 4. Docker sandbox backend (build_docker_command & fail-closed run_in_sandbox)
# ---------------------------------------------------------------------------


def test_build_docker_command_mounts_gpu_and_fail_closed_guards(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run_dir = tmp_path / "run-docker"
    ws = run_dir / "workspace"
    (ws / "bench").mkdir(parents=True)
    (ws / "bench" / "judge.py").write_text("OK = True\n", encoding="utf-8")
    (ws / "contract.py").write_text("assert True\n", encoding="utf-8")
    (ws / "secret_dir").mkdir()
    (ws / "secret_dir" / "notes.md").write_text("SECRET\n", encoding="utf-8")
    (ws / "secret_file.txt").write_text("SECRET_FILE\n", encoding="utf-8")
    runner_env = run_dir / "runner-env.json"
    runner_env.write_text('{"DEEPSEEK_API_KEY": "sk-test"}\n', encoding="utf-8")
    extra_ro = tmp_path / "shared-tools"
    extra_ro.mkdir()

    monkeypatch.setattr("agenv.sandbox.shutil.which", lambda name: "/usr/bin/docker")

    cmd = build_docker_command(
        ["python3", "-c", "print('hi')"],
        workspace_dir=ws,
        readonly_paths=["bench", "contract.py"],
        hidden_paths=["secret_dir", "secret_file.txt"],
        extra_expose_paths=[str(extra_ro)],
        gpu_passthrough=False,
        image="python:3.12-slim",
    )
    assert cmd[:7] == [
        "/usr/bin/docker",
        "run",
        "--rm",
        "--init",
        "--read-only",
        "--tmpfs",
        "/tmp",
    ]
    assert "--gpus" not in cmd
    assert f"{extra_ro.resolve()}:{extra_ro.resolve()}:ro" in cmd
    assert f"{ws.resolve()}:{ws.resolve()}:rw" in cmd
    assert "-w" in cmd and str(ws.resolve()) in cmd
    assert f"{(ws / 'bench').resolve()}:{(ws / 'bench').resolve()}:ro" in cmd
    assert f"{(ws / 'contract.py').resolve()}:{(ws / 'contract.py').resolve()}:ro" in cmd
    assert "--tmpfs" in cmd and str((ws / "secret_dir").resolve()) in cmd
    assert f"/dev/null:{(ws / 'secret_file.txt').resolve()}:ro" in cmd
    assert cmd[-4:] == ["python:3.12-slim", "python3", "-c", "print('hi')"]

    # Ordering invariant: extra expose -> ws rw -> readonly overlays -> hidden overlays
    idx_ws = cmd.index(f"{ws.resolve()}:{ws.resolve()}:rw")
    idx_ro = cmd.index(f"{(ws / 'bench').resolve()}:{(ws / 'bench').resolve()}:ro")
    idx_hid = cmd.index(str((ws / "secret_dir").resolve()))
    assert idx_ws < idx_ro < idx_hid

    # GPU passthrough adds --gpus all
    cmd_gpu = build_docker_command(
        ["true"],
        workspace_dir=ws,
        readonly_paths=[],
        hidden_paths=[],
        gpu_passthrough=True,
    )
    assert "--gpus" in cmd_gpu and "all" in cmd_gpu

    # Forbidden expose paths & secret guards fail closed
    for bad_expose in ("/", "/tmp", str(runner_env), str(run_dir)):
        with pytest.raises(SandboxError):
            build_docker_command(
                ["true"],
                workspace_dir=ws,
                readonly_paths=[],
                hidden_paths=["secret_dir"],
                extra_expose_paths=[bad_expose],
            )

    with pytest.raises(SandboxError, match="parent of hidden path"):
        build_docker_command(
            ["true"],
            workspace_dir=ws,
            readonly_paths=[],
            hidden_paths=["secret_dir"],
            extra_expose_paths=[str(ws / "secret_dir")],
        )

    with pytest.raises(SandboxError, match="Invalid Docker sandbox image"):
        build_docker_command(
            ["true"],
            workspace_dir=ws,
            readonly_paths=[],
            hidden_paths=[],
            image="--privileged",
        )

    # Missing docker binary fails closed (never degrades to none)
    monkeypatch.setattr("agenv.sandbox.shutil.which", lambda _name: None)
    with pytest.raises(SandboxError, match="Docker"):
        build_docker_command(
            ["true"],
            workspace_dir=ws,
            readonly_paths=[],
            hidden_paths=[],
        )


def test_run_in_sandbox_docker_fails_closed_and_forwards_env_safely(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()

    monkeypatch.setattr("agenv.sandbox.shutil.which", lambda _name: "/usr/bin/docker")

    # 1. Unreachable Docker daemon -> fail-closed SandboxError
    def _daemon_down(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(cmd, 1, "", "Cannot connect to the Docker daemon")

    monkeypatch.setattr("agenv.sandbox.subprocess.run", _daemon_down)
    with pytest.raises(SandboxError, match="Docker daemon is not reachable"):
        run_in_sandbox(["true"], workspace_dir=ws, sandbox="docker")

    # 2. Reachable daemon + ready image -> runs docker with -e KEY (never value in argv)
    observed_cmds: list[list[str]] = []

    def _daemon_ready(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        observed_cmds.append(list(cmd))
        if cmd[1:3] == ["info", "--format"]:
            return subprocess.CompletedProcess(cmd, 0, "29.0.0\n", "")
        if cmd[1:3] == ["image", "inspect"]:
            return subprocess.CompletedProcess(cmd, 0, "[]\n", "")
        return subprocess.CompletedProcess(cmd, 0, "DOCKER_OK\n", "")

    monkeypatch.setattr("agenv.sandbox.subprocess.run", _daemon_ready)
    secret_val = "sk-docker-secret-never-in-argv-999"
    proc = run_in_sandbox(
        ["echo", "hi"],
        workspace_dir=ws,
        sandbox="docker",
        env={"MY_TOKEN": secret_val},
    )
    assert proc.returncode == 0
    assert proc.stdout.strip() == "DOCKER_OK"
    run_cmd = observed_cmds[-1]
    assert run_cmd[1] == "run"
    assert "-e" in run_cmd and "MY_TOKEN" in run_cmd
    assert all(secret_val not in arg for arg in run_cmd)

    # 3. Docker exit code 125 (launch failure) -> fail-closed SandboxError
    def _launch_error(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        if cmd[1] == "run":
            return subprocess.CompletedProcess(cmd, 125, "", "invalid mount config")
        return subprocess.CompletedProcess(cmd, 0, "ok\n", "")

    monkeypatch.setattr("agenv.sandbox.subprocess.run", _launch_error)
    with pytest.raises(SandboxError, match="exit 125"):
        run_in_sandbox(["true"], workspace_dir=ws, sandbox="docker")


# ---------------------------------------------------------------------------
# 5. Release metadata & benchmark report layout
# ---------------------------------------------------------------------------


def test_release_metadata_ci_and_moved_benchmark_reports() -> None:
    assert (REPO_ROOT / "LICENSE").is_file()
    assert "MIT License" in (REPO_ROOT / "LICENSE").read_text(encoding="utf-8")

    assert (REPO_ROOT / "CHANGELOG.md").is_file()
    assert "0.1.0" in (REPO_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")

    # Open-source governance, templates, release workflow, guides, and PEP 561 marker
    for rel_path in (
        "CONTRIBUTING.md",
        "SECURITY.md",
        "CODE_OF_CONDUCT.md",
        ".github/workflows/release.yml",
        ".github/ISSUE_TEMPLATE/bug_report.yml",
        ".github/ISSUE_TEMPLATE/recipe_request.yml",
        ".github/PULL_REQUEST_TEMPLATE.md",
        "docs/ADAPTER_GUIDE.md",
        "docs/DEVELOPMENT.md",
        "src/agenv/py.typed",
    ):
        assert (REPO_ROOT / rel_path).is_file(), f"Missing expected OSS file: {rel_path}"

    pyproject_text = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert "Operating System :: MacOS" in pyproject_text

    ci_yml = REPO_ROOT / ".github" / "workflows" / "ci.yml"
    assert ci_yml.is_file()
    ci_text = ci_yml.read_text(encoding="utf-8")
    assert "3.11" in ci_text and "3.12" in ci_text
    assert "macos-latest" in ci_text
    assert "bubblewrap" in ci_text
    assert "uv run ruff check ." in ci_text
    assert 'uv run pytest -m "not live_llm and not docker_cleanroom"' in ci_text
    assert "uv build" in ci_text
    ci_count_thresholds = [int(n) for n in re.findall(r'data\["count"\]\s*>=\s*(\d+)', ci_text)]
    assert ci_count_thresholds, "ci.yml wheel verification must assert registry count"
    assert all(n <= 11 for n in ci_count_thresholds), (
        f"ci.yml asserts stale bundled registry count > 11: {ci_count_thresholds}"
    )

    assert (REPO_ROOT / "docs" / "benchmarks" / "OVERNIGHT_REPORT.md").is_file()
    assert (REPO_ROOT / "docs" / "benchmarks" / "AB_BENCHMARK_REPORT.md").is_file()
    assert not (REPO_ROOT / "OVERNIGHT_REPORT.md").exists()
    assert not (REPO_ROOT / "AB_BENCHMARK_REPORT.md").exists()
    assert get_bundled_recipes_dir().name == "_bundled_recipes"


# ---------------------------------------------------------------------------
# 6. REAL wheel build -> isolated venv install -> outside-repo CLI smoke test
# ---------------------------------------------------------------------------


def test_real_wheel_build_and_isolated_venv_outside_repo(tmp_path: Path) -> None:
    dist_dir = tmp_path / "dist"
    dist_dir.mkdir()

    build_proc = subprocess.run(
        ["uv", "build", "--wheel", "--out-dir", str(dist_dir)],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert build_proc.returncode == 0, f"uv build failed:\n{build_proc.stdout}\n{build_proc.stderr}"

    wheels = list(dist_dir.glob("agenv-*.whl"))
    assert len(wheels) == 1, f"Expected 1 wheel in {dist_dir}, found {wheels}"
    wheel_path = wheels[0]

    # Verify py.typed and bundled recipes/derivative prompts are included cleanly in the wheel
    with zipfile.ZipFile(wheel_path) as zf:
        names = set(zf.namelist())
    assert "agenv/py.typed" in names
    assert "agenv/_bundled_recipes/smoke-refactor/agenv.toml" in names
    assert "agenv/_bundled_recipes/smoke-refactor/prompts/worker.md" in names
    assert "agenv/_bundled_recipes/researchboost/agenv.toml" in names
    assert "agenv/_bundled_recipes/derivatives/researchboost--asm-opt/agenv.toml" in names
    assert "agenv/_bundled_recipes/derivatives/researchboost--asm-opt/prompts/asm_optimizer.md" in (
        names
    )

    # Create fresh isolated venv and install the built wheel
    venv_dir = tmp_path / "wheel-venv"
    venv_proc = subprocess.run(
        ["uv", "venv", str(venv_dir), "--python", sys.executable],
        cwd="/tmp",
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert venv_proc.returncode == 0, f"uv venv failed:\n{venv_proc.stderr}"

    venv_python = venv_dir / "bin" / "python"
    install_proc = subprocess.run(
        ["uv", "pip", "install", "--python", str(venv_python), str(wheel_path)],
        cwd="/tmp",
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert install_proc.returncode == 0, (
        f"uv pip install failed:\n{install_proc.stdout}\n{install_proc.stderr}"
    )

    agenv_bin = venv_dir / "bin" / "agenv"
    assert agenv_bin.is_file()

    isolated_home = tmp_path / "isolated-agenv-home"
    env = os.environ.copy()
    env["AGENV_HOME"] = str(isolated_home)

    # 1. Run `agenv registry --json` from cwd=/tmp OUTSIDE the repo
    reg_proc = subprocess.run(
        [str(agenv_bin), "registry", "--json"],
        cwd="/tmp",
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert reg_proc.returncode == 0, f"agenv registry failed:\n{reg_proc.stdout}\n{reg_proc.stderr}"
    reg_data = json.loads(reg_proc.stdout)
    assert reg_data["ok"] is True
    assert reg_data["count"] >= 11
    for entry in reg_data["recipes"]:
        assert entry["tier"] in ("verified_live", "install_tested", "experimental")
        assert "_bundled_recipes" in entry["recipe_path"]
        assert str(venv_dir.resolve()) in entry["recipe_path"]
        assert not entry["recipe_path"].startswith(str(REPO_ROOT.resolve()))

    # 2. Run `agenv derive` from cwd=/tmp OUTSIDE the repo -> writes into isolated AGENV_HOME
    derive_proc = subprocess.run(
        [
            str(agenv_bin),
            "derive",
            "smoke-refactor",
            "--branch",
            "wheel-smoke",
            "--overlay-notes",
            "Derived from wheel install outside repo",
            "--json",
        ],
        cwd="/tmp",
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert derive_proc.returncode == 0, (
        f"agenv derive failed:\n{derive_proc.stdout}\n{derive_proc.stderr}"
    )
    derive_data = json.loads(derive_proc.stdout)
    assert derive_data["ok"] is True
    assert derive_data["coord"] == "smoke::local::smoke-refactor::wheel-smoke"
    derived_toml = Path(derive_data["recipe_path"]).resolve()
    assert derived_toml.is_file()
    assert derived_toml.is_relative_to((isolated_home / "recipes" / "derivatives").resolve())

    # 3. Subsequent `agenv registry --json` discovers both bundled recipes and new user derivative
    reg_after_proc = subprocess.run(
        [str(agenv_bin), "registry", "--json"],
        cwd="/tmp",
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert reg_after_proc.returncode == 0, reg_after_proc.stderr
    reg_after = json.loads(reg_after_proc.stdout)
    assert reg_after["count"] == reg_data["count"] + 1
    assert any(
        r["coord"] == "smoke::local::smoke-refactor::wheel-smoke"
        for r in reg_after["recipes"]
    )

    # 4. `agenv init --harness all --bootloader` from wheel emits agenv-runner + agenv-runner-ro
    init_proj = tmp_path / "wheel-init-proj"
    init_proj.mkdir()
    init_proc = subprocess.run(
        [
            str(agenv_bin),
            "init",
            "--target",
            str(init_proj),
            "--harness",
            "all",
            "--bootloader",
            "--json",
        ],
        cwd="/tmp",
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert init_proc.returncode == 0, f"agenv init failed:\n{init_proc.stdout}\n{init_proc.stderr}"
    assert (init_proj / ".claude" / "agents" / "agenv-runner.md").is_file()
    assert (init_proj / ".claude" / "agents" / "agenv-runner-ro.md").is_file()
    assert (init_proj / ".agents" / "agents" / "agenv-runner" / "agent.md").is_file()
    assert (init_proj / ".agents" / "agents" / "agenv-runner-ro" / "agent.md").is_file()
    assert (init_proj / ".codex" / "agents" / "agenv-runner.toml").is_file()
    assert (init_proj / ".codex" / "agents" / "agenv-runner-ro.toml").is_file()
    assert "preset-agenv-runner-ro" in (
        init_proj / ".dsh" / "agenv-runner.yml"
    ).read_text(encoding="utf-8")
