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

from agpkg.errors import RecipeValidationError
from agpkg.lineage import (
    check_derivative_drift,
    derive_recipe,
    list_registry,
    rebase_derivative,
    render_recipe_toml,
)
from agpkg.schema import (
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
        "Preserve Frozen Judge.\n", encoding="utf-8"
    )
    toml_path = recipe_dir / "agpkg.toml"
    toml_path.write_text(
        f'schema_version = "1.1"\n[agent]\nname = "{name}"\nversion = "0.1.0"\n'
        'description = "Base optimization agent"\n'
        'upstream_repo = "https://github.com/DAGroup-PKU/ResearchBoost-Agent"\n'
        f'upstream_ref = "{upstream_ref}"\nintegration_mode = "multi_phase_subagent"\n'
        f'[lineage]\nkind = "optimize"\nsource = "dagroup-pku"\nbranch = "main"\ntier = "{tier}"\n'
        '[isolation]\nworkspace_mode = "git-worktree"\nsandbox = "native"\n'
        'readonly_paths = ["bench"]\nhidden_paths = ["formulation"]\n'
        '[fidelity]\nhash_protected_globs = ["bench/**"]\n'
        'verify_command = "python3 bench/check.py"\n'
        '[[roles]]\nid = "optimizer"\nphase = 1\ndescription = "Optimizer role"\n'
        'prompt_source = "local://prompts/optimizer.md"\n'
        'allowed_tools = ["file_read", "file_write", "shell_exec"]\n',
        encoding="utf-8",
    )
    return toml_path


def _run_cmd(
    cmd: list[str], *, cwd: str = "/tmp", env: dict[str, str] | None = None, timeout: int = 60
) -> str:
    proc = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout)
    assert proc.returncode == 0, f"{cmd} failed:\n{proc.stdout}\n{proc.stderr}"
    return proc.stdout


def test_lineage_spec_tier_default_validation_and_round_trip(tmp_path: Path) -> None:
    assert LineageSpec().tier == "experimental"
    for tier in ("verified_live", "install_tested", "experimental"):
        rec = Recipe(
            schema_version="1.1",
            agent=AgentMeta(name="tier-agent", description="Tier roundtrip"),
            lineage=LineageSpec(kind="optimize", source="local", branch="main", tier=tier),
        )
        p = tmp_path / f"{tier}.toml"
        p.write_text(render_recipe_toml(rec), encoding="utf-8")
        assert load_recipe(p)[0].lineage.tier == tier

    with pytest.raises(ValidationError):
        LineageSpec(tier="gold")  # type: ignore[arg-type]

    recipes_root = tmp_path / "recipes"
    _write_base_recipe(recipes_root, tier="install_tested")
    entries = list_registry(recipes_dir=recipes_root)
    assert len(entries) == 1 and entries[0].tier == "install_tested"
    assert entries[0].model_dump(mode="json")["tier"] == "install_tested"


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
    deriv_toml, overlay_md = Path(derived.recipe_path), Path(derived.overlay_prompt_path)
    orig_overlay = overlay_md.read_text(encoding="utf-8")
    deriv_toml.write_text(
        deriv_toml.read_text("utf-8").replace('tier = "experimental"', 'tier = "install_tested"'),
        encoding="utf-8",
    )

    assert check_derivative_drift(derived.coord, recipes_dir=recipes_root)[0].status == "in_sync"

    base_toml.write_text(base_toml.read_text("utf-8").replace(OLD_SHA, NEW_SHA), encoding="utf-8")
    bumped = check_derivative_drift(derived.coord, recipes_dir=recipes_root)[0]
    assert bumped.status == "drifted" and bumped.needs_rebase is True
    assert (
        bumped.recorded_parent_upstream_ref == OLD_SHA
        and bumped.current_parent_upstream_ref == NEW_SHA
    )

    rebased = rebase_derivative(derived.coord, recipes_dir=recipes_root)
    assert rebased["ok"] is True and rebased["changed"] is True and rebased["status"] == "in_sync"
    assert rebased["before"] == {"upstream_ref": OLD_SHA, "parent_upstream_ref": OLD_SHA}
    assert rebased["after"] == {"upstream_ref": NEW_SHA, "parent_upstream_ref": NEW_SHA}
    assert check_derivative_drift(derived.coord, recipes_dir=recipes_root)[0].status == "in_sync"

    reloaded, _ = load_recipe(deriv_toml)
    assert (
        reloaded.agent.upstream_ref == NEW_SHA and reloaded.lineage.parent_upstream_ref == NEW_SHA
    )
    assert reloaded.lineage.overlay_notes == "SIMD vectorization overlay notes"
    assert reloaded.lineage.tier == "install_tested"
    assert reloaded.get_role("optimizer").prompt_source == "local://prompts/optimizer.md"
    assert "local://prompts/overlay.md" in reloaded.get_role("optimizer").skill_sources
    assert overlay_md.read_text("utf-8") == orig_overlay and not list(
        deriv_toml.parent.glob("*.tmp-*")
    )

    assert rebase_derivative(derived.coord, recipes_dir=recipes_root)["changed"] is False
    with pytest.raises(RecipeValidationError, match="no lineage.parent"):
        rebase_derivative("optimize::dagroup-pku::researchboost::main", recipes_dir=recipes_root)


def test_derive_falls_back_to_agpkg_home_and_overrides_registry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    outside_cwd = tmp_path / "outside-work"
    outside_cwd.mkdir()
    agpkg_home = tmp_path / "isolated-agpkg-home"
    monkeypatch.chdir(outside_cwd)
    monkeypatch.setenv("AGPKG_HOME", str(agpkg_home))

    derived = derive_recipe(
        "coder", branch="home-fallback", overlay_notes="Derived", agpkg_home=agpkg_home
    )
    expected = (
        agpkg_home / "recipes" / "derivatives" / "coder--home-fallback" / "agpkg.toml"
    ).resolve()
    assert Path(derived.recipe_path) == expected and expected.is_file()
    assert resolve_recipe_path("coder--home-fallback", agpkg_home=agpkg_home) == expected
    coords = [e.coord for e in list_registry(agpkg_home=agpkg_home)]
    assert derived.coord in coords and len(coords) == len(set(coords))

    ro_recipes = outside_cwd / "recipes"
    ro_recipes.mkdir()
    ro_recipes.chmod(stat.S_IRUSR | stat.S_IXUSR)
    try:
        derived_ro = derive_recipe("coder", branch="ro-fallback", agpkg_home=agpkg_home)
        assert Path(derived_ro.recipe_path).is_relative_to(
            (agpkg_home / "recipes" / "derivatives").resolve()
        )
    finally:
        ro_recipes.chmod(stat.S_IRWXU)

    override_toml = agpkg_home / "recipes" / "coder" / "agpkg.toml"
    override_toml.parent.mkdir(parents=True)
    override_toml.write_text(
        'schema_version = "1.1"\n[agent]\nname = "coder"\nversion = "0.9.9"\n'
        'description = "User override"\n[lineage]\nkind = "build"\nsource = "local"\n'
        'branch = "main"\ntier = "verified_live"\n',
        encoding="utf-8",
    )
    assert resolve_recipe_path("coder", agpkg_home=agpkg_home) == override_toml.resolve()
    matches = [
        e for e in list_registry(agpkg_home=agpkg_home) if e.coord == "build::local::coder::main"
    ]
    assert len(matches) == 1 and matches[0].recipe_path == str(override_toml.resolve())


def test_release_metadata_ci_and_moved_benchmark_reports() -> None:
    assert "MIT License" in (REPO_ROOT / "LICENSE").read_text(encoding="utf-8")
    assert "0.1.0" in (REPO_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")

    for rel in (
        "CONTRIBUTING.md",
        "SECURITY.md",
        "CODE_OF_CONDUCT.md",
        ".github/dependabot.yml",
        ".github/workflows/release.yml",
        ".github/ISSUE_TEMPLATE/config.yml",
        ".github/ISSUE_TEMPLATE/bug_report.yml",
        ".github/ISSUE_TEMPLATE/feature_request.yml",
        ".github/ISSUE_TEMPLATE/agent_export.yml",
        ".github/PULL_REQUEST_TEMPLATE.md",
        "docs/ADAPTER_GUIDE.md",
        "docs/DEVELOPMENT.md",
        "src/agpkg/py.typed",
    ):
        assert (REPO_ROOT / rel).is_file(), f"Missing OSS file: {rel}"

    pyproject = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert "Operating System :: MacOS" in pyproject
    assert 'Documentation = "https://aziily.github.io/agpkg/"' in pyproject

    release_yml = (REPO_ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert 'data["count"] == 11' in release_yml and "pypa/gh-action-pypi-publish" in release_yml

    ci_text = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    for needle in (
        "3.11",
        "3.12",
        "macos-latest",
        "uv run ruff check .",
        "uv run pytest tests/unit tests/integration",
        "uv build",
    ):
        assert needle in ci_text
    thresholds = [int(n) for n in re.findall(r'data\["count"\]\s*(?:>=|==)\s*(\d+)', ci_text)]
    assert thresholds and all(n == 11 for n in thresholds)

    assert (REPO_ROOT / "docs" / "benchmarks" / "BENCHMARKS.md").is_file()
    assert (REPO_ROOT / "docs" / "benchmarks" / "benchmark_results_20261215.json").is_file()
    assert not (REPO_ROOT / "OVERNIGHT_REPORT.md").exists()
    assert not (REPO_ROOT / "AB_BENCHMARK_REPORT.md").exists()
    assert get_bundled_recipes_dir().name == "_bundled_recipes"


def test_real_wheel_build_and_isolated_venv_outside_repo(tmp_path: Path) -> None:
    dist_dir = tmp_path / "dist"
    dist_dir.mkdir()
    _run_cmd(
        ["uv", "build", "--wheel", "--out-dir", str(dist_dir)], cwd=str(REPO_ROOT), timeout=120
    )

    wheels = list(dist_dir.glob("agpkg-*.whl"))
    assert len(wheels) == 1
    wheel_path = wheels[0]

    with zipfile.ZipFile(wheel_path) as zf:
        names = set(zf.namelist())
    for member in (
        "agpkg/py.typed",
        "agpkg/_bundled_recipes/coder/agpkg.toml",
        "agpkg/_bundled_recipes/coder/prompts/coder.md",
        "agpkg/_bundled_recipes/researchboost/agpkg.toml",
        "agpkg/_bundled_recipes/derivatives/researchboost--asm-opt/agpkg.toml",
        "agpkg/_bundled_recipes/derivatives/researchboost--asm-opt/prompts/asm_optimizer.md",
    ):
        assert member in names

    venv_dir = tmp_path / "wheel-venv"
    _run_cmd(["uv", "venv", str(venv_dir), "--python", sys.executable])
    _run_cmd(
        ["uv", "pip", "install", "--python", str(venv_dir / "bin" / "python"), str(wheel_path)],
        timeout=120,
    )
    agpkg_bin = str(venv_dir / "bin" / "agpkg")

    isolated_home = tmp_path / "isolated-agpkg-home"
    env = {**os.environ, "AGPKG_HOME": str(isolated_home)}

    reg = json.loads(_run_cmd([agpkg_bin, "registry", "--json"], env=env))
    assert reg["ok"] is True and reg["count"] == 11
    for entry in reg["recipes"]:
        assert entry["tier"] in ("verified_live", "install_tested", "experimental")
        assert "_bundled_recipes" in entry["recipe_path"]
        assert str(venv_dir.resolve()) in entry["recipe_path"]
        assert not entry["recipe_path"].startswith(str(REPO_ROOT.resolve()))

    derived = json.loads(
        _run_cmd(
            [
                agpkg_bin,
                "derive",
                "coder",
                "--branch",
                "wheel-smoke",
                "--overlay-notes",
                "ok",
                "--json",
            ],
            env=env,
        )
    )
    assert derived["ok"] is True and derived["coord"] == "build::local::coder::wheel-smoke"
    assert (
        Path(derived["recipe_path"])
        .resolve()
        .is_relative_to((isolated_home / "recipes" / "derivatives").resolve())
    )

    reg_after = json.loads(_run_cmd([agpkg_bin, "registry", "--json"], env=env))
    assert reg_after["count"] == 12
    assert any(r["coord"] == "build::local::coder::wheel-smoke" for r in reg_after["recipes"])

    init_proj = tmp_path / "wheel-init-proj"
    init_proj.mkdir()
    _run_cmd(
        [
            agpkg_bin,
            "init",
            "--target",
            str(init_proj),
            "--harness",
            "all",
            "--bootloader",
            "--json",
        ],
        env=env,
    )
    for rel in (
        ".claude/agents/agpkg-runner.md",
        ".claude/agents/agpkg-runner-ro.md",
        ".agents/agents/agpkg-runner/agent.md",
        ".agents/agents/agpkg-runner-ro/agent.md",
        ".codex/agents/agpkg-runner.toml",
        ".codex/agents/agpkg-runner-ro.toml",
    ):
        assert (init_proj / rel).is_file()
    assert "preset-agpkg-runner-ro" in (init_proj / ".dsh" / "agpkg-runner.yml").read_text("utf-8")
