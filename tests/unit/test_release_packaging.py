"""Release packaging, wheel bundling, LineageSpec.tier, and derivative rebase tests."""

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

from agenv.errors import RecipeValidationError
from agenv.lineage import (
    check_derivative_drift,
    derive_recipe,
    list_registry,
    rebase_derivative,
    render_recipe_toml,
)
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
sandbox = "native"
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
        "coder",
        branch="home-fallback",
        overlay_notes="Derived outside repo into AGENV_HOME",
        agenv_home=agenv_home,
    )
    expected_toml = (
        agenv_home / "recipes" / "derivatives" / "coder--home-fallback" / "agenv.toml"
    ).resolve()
    assert Path(derived.recipe_path) == expected_toml
    assert expected_toml.is_file()

    # Search root priority discovers user derivative automatically
    assert resolve_recipe_path("coder--home-fallback", agenv_home=agenv_home) == (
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
            "coder",
            branch="ro-fallback",
            agenv_home=agenv_home,
        )
        assert Path(derived_ro.recipe_path).is_relative_to(
            (agenv_home / "recipes" / "derivatives").resolve()
        )
    finally:
        ro_recipes.chmod(stat.S_IRWXU)

    # Higher-priority $AGENV_HOME/recipes/ overrides repo recipe for the same canonical coord
    override_dir = agenv_home / "recipes" / "coder"
    override_dir.mkdir(parents=True)
    override_toml = override_dir / "agenv.toml"
    override_toml.write_text(
        """\
schema_version = "1.1"

[agent]
name = "coder"
version = "0.9.9"
description = "User override from AGENV_HOME"

[lineage]
kind = "build"
source = "local"
branch = "main"
tier = "verified_live"
""",
        encoding="utf-8",
    )
    assert resolve_recipe_path("coder", agenv_home=agenv_home) == override_toml.resolve()
    override_entries = [
        e
        for e in list_registry(agenv_home=agenv_home)
        if e.coord == "build::local::coder::main"
    ]
    assert len(override_entries) == 1
    assert override_entries[0].recipe_path == str(override_toml.resolve())
    assert override_entries[0].tier == "verified_live"


# ---------------------------------------------------------------------------
# 4. Release metadata & benchmark report layout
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
        ".github/ISSUE_TEMPLATE/config.yml",
        ".github/ISSUE_TEMPLATE/bug_report.yml",
        ".github/ISSUE_TEMPLATE/feature_request.yml",
        ".github/ISSUE_TEMPLATE/agent_export.yml",
        ".github/PULL_REQUEST_TEMPLATE.md",
        "docs/ADAPTER_GUIDE.md",
        "docs/DEVELOPMENT.md",
        "src/agenv/py.typed",
    ):
        assert (REPO_ROOT / rel_path).is_file(), f"Missing expected OSS file: {rel_path}"

    pyproject_text = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert "Operating System :: MacOS" in pyproject_text
    assert 'Documentation = "https://aziily.github.io/agenv/"' in pyproject_text

    release_text = (REPO_ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert 'data["count"] == 11' in release_text
    assert "pypa/gh-action-pypi-publish" in release_text

    ci_yml = REPO_ROOT / ".github" / "workflows" / "ci.yml"
    assert ci_yml.is_file()
    ci_text = ci_yml.read_text(encoding="utf-8")
    assert "3.11" in ci_text and "3.12" in ci_text
    assert "macos-latest" in ci_text
    assert "uv run ruff check ." in ci_text
    assert 'uv run pytest -m "not live_llm and not docker_cleanroom"' in ci_text
    assert "uv build" in ci_text
    ci_count_thresholds = [
        int(n) for n in re.findall(r'data\["count"\]\s*(?:>=|==)\s*(\d+)', ci_text)
    ]
    assert ci_count_thresholds, "ci.yml wheel verification must assert registry count"
    assert all(n == 11 for n in ci_count_thresholds), (
        f"ci.yml must assert curated bundled registry count == 11: {ci_count_thresholds}"
    )

    assert (REPO_ROOT / "docs" / "benchmarks" / "BENCHMARKS.md").is_file()
    assert (REPO_ROOT / "docs" / "benchmarks" / "benchmark_results_20261215.json").is_file()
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
    assert "agenv/_bundled_recipes/coder/agenv.toml" in names
    assert "agenv/_bundled_recipes/coder/prompts/coder.md" in names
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
    assert reg_data["count"] == 11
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
            "coder",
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
    assert derive_data["coord"] == "build::local::coder::wheel-smoke"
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
        r["coord"] == "build::local::coder::wheel-smoke"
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
