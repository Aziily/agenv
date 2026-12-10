"""Unit tests for Schema v1.1, 4-level coordinates, lineage management, and derivative drift."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from agenv.errors import RecipeValidationError
from agenv.lineage import (
    check_derivative_drift,
    derive_recipe,
    get_lineage_tree,
    list_registry,
    resolve_coord,
)
from agenv.schema import (
    AgentCoord,
    AgentMeta,
    LineageSpec,
    McpServerSpec,
    Recipe,
    RunState,
    load_recipe,
    parse_agent_coord,
    parse_agent_ref,
    resolve_recipe_path,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
RBA_SHA = "f55512babed53dbe80f81c76eebcbf94b439b44a"
NEW_SHA = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
ALT_SHA = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"


# ---------------------------------------------------------------------------
# 1. Schema v1.1 upgrades & security audit fixes
# ---------------------------------------------------------------------------


def test_harness_name_supports_claude_agy_codex_dsh() -> None:
    state = RunState(
        run_id="run-harness-4",
        agent_name="researchboost",
        recipe_path="/tmp/agenv.toml",
        harness=["claude", "agy", "codex", "dsh"],
        target_repo="/tmp/repo",
        workspace_dir="/tmp/ws",
        workspace_mode="git-worktree",
        audit_log_path="/tmp/audit.jsonl",
    )
    assert state.harness == ["claude", "agy", "codex", "dsh"]

    with pytest.raises(ValidationError):
        RunState(
            run_id="run-harness-bad",
            agent_name="researchboost",
            recipe_path="/tmp/agenv.toml",
            harness=["unknown-harness"],  # type: ignore[list-item]
            target_repo="/tmp/repo",
            workspace_dir="/tmp/ws",
            workspace_mode="git-worktree",
            audit_log_path="/tmp/audit.jsonl",
        )


@pytest.mark.parametrize(
    "remote_url",
    [
        "ssh://git@github.com/DAGroup-PKU/ResearchBoost-Agent.git",
        "ssh://example.com/org/agent.git",
        "git://github.com/org/agent.git",
    ],
)
def test_ssh_and_git_urls_require_40_char_sha(remote_url: str) -> None:
    valid = AgentMeta(
        name="ssh-pinned",
        description="Pinned over SSH",
        upstream_repo=remote_url,
        upstream_ref=RBA_SHA,
    )
    assert valid.upstream_ref == RBA_SHA

    for bad_ref in ("", "main", "v1.0.0", RBA_SHA[:-1], "z" * 40):
        with pytest.raises(ValidationError, match="40-char commit SHA"):
            AgentMeta(
                name="ssh-unpinned",
                description="Unpinned SSH must fail",
                upstream_repo=remote_url,
                upstream_ref=bad_ref,
            )


@pytest.mark.parametrize(
    "bad_mcp_name",
    [
        "",
        "BadUpper",
        "has space",
        "inject: yaml",
        "line\nbreak",
        "-leading-dash",
        "has/slash",
        "a" * 65,
    ],
)
def test_mcp_server_name_enforces_name_re(bad_mcp_name: str) -> None:
    with pytest.raises(ValidationError, match="Invalid MCP server name"):
        McpServerSpec(name=bad_mcp_name, command="server")


@pytest.mark.parametrize("good_mcp_name", ["nanolize", "serena_mcp", "mcp-1", "a"])
def test_mcp_server_name_accepts_valid_names(good_mcp_name: str) -> None:
    spec = McpServerSpec(name=good_mcp_name, command="server")
    assert spec.name == good_mcp_name


def test_lineage_spec_validation_and_schema_v11() -> None:
    recipe_v10 = Recipe(agent=AgentMeta(name="plain-agent", description="v1.0 default"))
    assert recipe_v10.schema_version == "1.0"
    assert recipe_v10.lineage == LineageSpec()
    assert recipe_v10.canonical_coord() == "general::local::plain-agent::main"

    recipe_v11 = Recipe(
        schema_version="1.1",
        agent=AgentMeta(name="researchboost", description="v1.1 derivative"),
        lineage=LineageSpec(
            kind="optimize",
            source="local",
            branch="asm-opt",
            parent="optimize::dagroup-pku::researchboost::main",
            parent_upstream_ref=RBA_SHA,
            overlay_notes="x86-64/ARM64 assembly kernel specialization",
        ),
    )
    assert recipe_v11.schema_version == "1.1"
    assert recipe_v11.canonical_coord() == "optimize::local::researchboost::asm-opt"

    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        LineageSpec.model_validate({"kind": "optimize", "unknown_field": True})

    with pytest.raises(ValidationError, match="Invalid lineage coordinate segment"):
        LineageSpec(kind="BadKind")

    with pytest.raises(ValidationError, match="Invalid lineage parent"):
        LineageSpec(parent="only::three::parts")

    with pytest.raises(ValidationError, match="Invalid parent_upstream_ref"):
        LineageSpec(parent_upstream_ref="--upload-pack=evil")


# ---------------------------------------------------------------------------
# 2. 1-part, 2-part, and 4-part (@role) coordinate parsing
# ---------------------------------------------------------------------------


def test_parse_agent_coord_all_three_forms() -> None:
    # 1-part
    assert parse_agent_coord("nanolize") == ("nanolize", None, None)
    assert parse_agent_coord(Path("/tmp/foo/agenv.toml")) == ("/tmp/foo/agenv.toml", None, None)
    assert parse_agent_ref("nanolize") == ("nanolize", None)

    # 2-part (existing hierarchical <pkg>::<role> behavior preserved)
    assert parse_agent_coord("researchboost::optimizer") == ("researchboost", "optimizer", None)
    assert parse_agent_coord("/tmp/foo/agenv.toml::worker") == (
        "/tmp/foo/agenv.toml",
        "worker",
        None,
    )
    assert parse_agent_ref("researchboost::optimizer") == ("researchboost", "optimizer")

    # 4-part without @role
    pkg, role, coord = parse_agent_coord("optimize::local::researchboost::asm-opt")
    assert pkg == "optimize::local::researchboost::asm-opt"
    assert role is None
    assert coord == AgentCoord(
        kind="optimize",
        source="local",
        agent_name="researchboost",
        branch="asm-opt",
        role=None,
    )
    assert coord.canonical == "optimize::local::researchboost::asm-opt"
    assert coord.derivative_slug == "researchboost--asm-opt"
    assert str(coord) == "optimize::local::researchboost::asm-opt"
    assert parse_agent_ref("optimize::local::researchboost::asm-opt") == (
        "optimize::local::researchboost::asm-opt",
        None,
    )

    # 4-part with @role suffix
    pkg_r, role_r, coord_r = parse_agent_coord(
        "optimize::local::researchboost::asm-opt@optimizer"
    )
    assert pkg_r == "optimize::local::researchboost::asm-opt"
    assert role_r == "optimizer"
    assert coord_r == AgentCoord(
        kind="optimize",
        source="local",
        agent_name="researchboost",
        branch="asm-opt",
        role="optimizer",
    )
    assert coord_r.full_ref == "optimize::local::researchboost::asm-opt@optimizer"
    assert parse_agent_ref("optimize::local::researchboost::asm-opt@optimizer") == (
        "optimize::local::researchboost::asm-opt",
        "optimizer",
    )


@pytest.mark.parametrize(
    "bad_ref",
    [
        "",
        "   ",
        "nanolize::",
        "::discover",
        "nanolize::BadRole",
        "a::b::c",
        "a::b::c::d::e",
        "Optimize::local::researchboost::asm-opt",
        "optimize::local::researchboost::asm-opt@",
        "optimize::local::researchboost::asm-opt@BadRole",
        "optimize::local::researchboost::asm-opt@a@b",
        "optimize::local::researchboost::",
    ],
)
def test_parse_agent_coord_rejects_malformed_inputs(bad_ref: str) -> None:
    with pytest.raises(RecipeValidationError):
        parse_agent_coord(bad_ref)


# ---------------------------------------------------------------------------
# 3. Concrete derivative: recipes/derivatives/researchboost--asm-opt/
# ---------------------------------------------------------------------------


def test_researchboost_asm_opt_derivative_loads_and_preserves_invariants() -> None:
    expected_path = (
        REPO_ROOT / "recipes" / "derivatives" / "researchboost--asm-opt" / "agenv.toml"
    ).resolve()
    assert expected_path.is_file()

    # Resolves via 4-level coord, 4-level coord with @role, derivative slug, and direct path
    by_coord, path_coord = load_recipe("optimize::local::researchboost::asm-opt")
    pkg_ref, role_id = parse_agent_ref("optimize::local::researchboost::asm-opt@optimizer")
    by_role_coord, path_role_coord = load_recipe(pkg_ref)
    by_slug, path_slug = load_recipe("researchboost--asm-opt")
    by_path, path_direct = load_recipe(expected_path)

    assert path_coord == expected_path
    assert path_role_coord == expected_path
    assert path_slug == expected_path
    assert path_direct == expected_path
    assert by_coord == by_role_coord == by_slug == by_path
    assert role_id == "optimizer"

    # Schema v1.1 + lineage metadata
    assert by_coord.schema_version == "1.1"
    assert by_coord.agent.name == "researchboost"
    assert by_coord.agent.upstream_repo == "https://github.com/DAGroup-PKU/ResearchBoost-Agent"
    assert by_coord.agent.upstream_ref == RBA_SHA
    assert by_coord.lineage.kind == "optimize"
    assert by_coord.lineage.source == "local"
    assert by_coord.lineage.branch == "asm-opt"
    assert by_coord.lineage.parent == "optimize::dagroup-pku::researchboost::main"
    assert by_coord.lineage.parent_upstream_ref == RBA_SHA
    assert by_coord.canonical_coord() == "optimize::local::researchboost::asm-opt"

    # Runtime toolchain for C + assembly optimization
    assert "gcc" in by_coord.runtime.system_bins
    assert "objdump" in by_coord.runtime.system_bins
    assert "bwrap" in by_coord.runtime.system_bins

    # Frozen Judge anti-tamper invariants match parent researchboost
    assert by_coord.isolation.sandbox == "bwrap"
    assert by_coord.isolation.workspace_mode == "git-worktree"
    formulator = by_coord.get_role("formulator")
    optimizer = by_coord.get_role("optimizer")
    assert formulator.phase == 1
    assert optimizer.phase == 2
    assert optimizer.readonly_paths == ["bench", "numerics", "task", "targets"]
    assert optimizer.hidden_paths == ["formulation", "prep"]
    assert optimizer.prompt_source == "local://prompts/asm_optimizer.md"

    prompt_file = expected_path.parent / "prompts" / "asm_optimizer.md"
    assert prompt_file.is_file()
    prompt_text = prompt_file.read_text(encoding="utf-8")
    assert "objdump" in prompt_text
    assert "gcc" in prompt_text
    assert "Frozen Judge" in prompt_text

    # Registry, lineage tree, and drift check on repo recipes/
    registry = list_registry()
    coords = {e.coord for e in registry}
    assert "optimize::local::researchboost::asm-opt" in coords

    drift = check_derivative_drift("optimize::local::researchboost::asm-opt")
    assert len(drift) == 1
    assert drift[0].status == "in_sync"
    assert drift[0].needs_rebase is False
    assert drift[0].recorded_parent_upstream_ref == RBA_SHA
    assert drift[0].current_parent_upstream_ref == RBA_SHA

    tree = get_lineage_tree("optimize::local::researchboost::asm-opt")
    assert tree.focus_coord == "optimize::local::researchboost::asm-opt"
    assert "optimize::local::researchboost::asm-opt" in tree.in_sync_coords
    assert len(tree.edges) == 1
    parent_coord, child_coord = tree.edges[0]
    assert child_coord == "optimize::local::researchboost::asm-opt"
    assert tree.nodes[parent_coord].agent_name == "researchboost"
    assert tree.nodes[parent_coord].drift_status == "root"


# ---------------------------------------------------------------------------
# 4. Isolated registry, derive_recipe, lineage tree, and drift detection
# ---------------------------------------------------------------------------


def _write_base_researchboost(recipes_root: Path, *, upstream_ref: str = RBA_SHA) -> Path:
    rba_dir = recipes_root / "researchboost"
    rba_dir.mkdir(parents=True, exist_ok=True)
    toml_path = rba_dir / "agenv.toml"
    toml_path.write_text(
        f"""\
schema_version = "1.1"

[agent]
name = "researchboost"
version = "0.1.0"
description = "Multi-phase PyTorch training optimization agent"
upstream_repo = "https://github.com/DAGroup-PKU/ResearchBoost-Agent"
upstream_ref = "{upstream_ref}"
integration_mode = "multi_phase_subagent"

[lineage]
kind = "optimize"
source = "dagroup-pku"
branch = "main"

[runtime]
python = ">=3.11"
system_bins = ["git", "bwrap", "uv"]
install_steps = ["uv venv .venv --python 3.12"]
shims = ["python"]
env_passthrough = ["DEEPSEEK_API_KEY"]

[isolation]
workspace_mode = "git-worktree"
sandbox = "bwrap"
readonly_paths = ["targets"]
hidden_paths = ["prep"]
gpu_passthrough = false

[fidelity]
hash_protected_globs = ["bench/**", "numerics/**"]
verify_command = "python bench/bench.py check --final"
preserve_roles = true

[harness]
capabilities = ["file_read", "file_write", "shell_exec", "search"]
isolate_parent_context = true
model_tier = "balanced"
max_turns = 30

[[mcp]]
name = "rba_helper"
command = "python"
args = ["-m", "rba.mcp"]

[[roles]]
id = "formulator"
phase = 1
description = "Phase 1 Formulator"
prompt_source = "upstream://goal/templates/FORMULATOR_BRIEF.md"
allowed_tools = ["file_read", "file_write", "shell_exec", "search"]

[[roles]]
id = "optimizer"
phase = 2
description = "Phase 2 Optimizer"
prompt_source = "upstream://tasks/dmd2/GOAL.md"
readonly_paths = ["bench", "numerics", "task", "targets"]
hidden_paths = ["formulation", "prep"]
allowed_tools = ["file_read", "file_write", "shell_exec", "search"]
skill_sources = ["upstream://skills/train-opt-measurement/SKILL.md"]
""",
        encoding="utf-8",
    )
    return toml_path


def test_derive_recipe_python_to_assembly_and_round_trip(tmp_path: Path) -> None:
    recipes_root = tmp_path / "recipes"
    _write_base_researchboost(recipes_root)

    derived = derive_recipe(
        "optimize::dagroup-pku::researchboost::main",
        branch="avx512-asm",
        kind="optimize",
        source="local",
        description="AVX-512 inline assembly derivative of ResearchBoost",
        overlay_notes="Convert Python/PyTorch hot loops to x86-64 AVX-512 C + inline asm",
        prompt_overlay="Use gcc -O3 -mavx512f and inspect hot loops with objdump -d -M intel.",
        verify_command="python bench/bench.py check --final --arch avx512",
        recipes_dir=recipes_root,
    )

    assert derived.coord == "optimize::local::researchboost::avx512-asm"
    assert derived.parent_coord == "optimize::dagroup-pku::researchboost::main"
    assert derived.parent_upstream_ref == RBA_SHA

    deriv_toml = Path(derived.recipe_path)
    assert deriv_toml == (
        recipes_root / "derivatives" / "researchboost--avx512-asm" / "agenv.toml"
    ).resolve()
    assert Path(derived.overlay_prompt_path).is_file()
    overlay_text = Path(derived.overlay_prompt_path).read_text(encoding="utf-8")
    assert "objdump -d -M intel" in overlay_text
    assert "optimize::dagroup-pku::researchboost::main" in overlay_text

    # Round-trip load via 4-level coord and slug
    loaded, resolved_path = load_recipe(
        "optimize::local::researchboost::avx512-asm",
        recipes_dir=recipes_root,
    )
    assert resolved_path == deriv_toml
    assert resolve_recipe_path("researchboost--avx512-asm", recipes_dir=recipes_root) == deriv_toml

    # Inherited parent invariants preserved faithfully without duplicating upstream source
    assert loaded.schema_version == "1.1"
    assert loaded.agent.upstream_repo == "https://github.com/DAGroup-PKU/ResearchBoost-Agent"
    assert loaded.agent.upstream_ref == RBA_SHA
    assert loaded.lineage.parent == "optimize::dagroup-pku::researchboost::main"
    assert loaded.lineage.parent_upstream_ref == RBA_SHA
    assert loaded.isolation.sandbox == "bwrap"
    assert loaded.isolation.readonly_paths == ["targets"]
    assert loaded.isolation.hidden_paths == ["prep"]
    assert loaded.fidelity.hash_protected_globs == ["bench/**", "numerics/**"]
    assert loaded.fidelity.verify_command == "python bench/bench.py check --final --arch avx512"
    assert len(loaded.mcp) == 1 and loaded.mcp[0].name == "rba_helper"

    opt_role = loaded.get_role("optimizer")
    assert opt_role.prompt_source == "upstream://tasks/dmd2/GOAL.md"
    assert opt_role.readonly_paths == ["bench", "numerics", "task", "targets"]
    assert opt_role.hidden_paths == ["formulation", "prep"]
    assert "upstream://skills/train-opt-measurement/SKILL.md" in opt_role.skill_sources
    assert "local://prompts/overlay.md" in opt_role.skill_sources

    # Refuses overwriting an already-existing derivative
    with pytest.raises(RecipeValidationError, match="already exists"):
        derive_recipe(
            "researchboost",
            branch="avx512-asm",
            recipes_dir=recipes_root,
        )


def test_derive_recipe_copies_local_wrapper_prompts_cleanly(tmp_path: Path) -> None:
    recipes_root = tmp_path / "recipes"
    base_dir = recipes_root / "smoke-demo"
    (base_dir / "prompts").mkdir(parents=True)
    (base_dir / "prompts" / "worker.md").write_text("Base worker prompt.\n", encoding="utf-8")
    (base_dir / "agenv.toml").write_text(
        """\
schema_version = "1.0"

[agent]
name = "smoke-demo"
description = "Local prompt base agent"

[isolation]
sandbox = "bwrap"
readonly_paths = ["tests/test_contract.py"]

[fidelity]
hash_protected_globs = ["tests/test_contract.py"]

[[roles]]
id = "worker"
prompt_source = "local://prompts/worker.md"
""",
        encoding="utf-8",
    )

    res = derive_recipe(
        "smoke-demo",
        branch="rust-port",
        overlay_notes="Port Python module to Rust FFI",
        recipes_dir=recipes_root,
    )
    deriv_dir = Path(res.recipe_dir)
    assert (deriv_dir / "prompts" / "worker.md").read_text(encoding="utf-8") == (
        "Base worker prompt.\n"
    )
    assert (deriv_dir / "prompts" / "overlay.md").is_file()
    loaded, _ = load_recipe(deriv_dir / "agenv.toml")
    assert loaded.get_role("worker").prompt_source == "local://prompts/worker.md"
    assert "local://prompts/overlay.md" in loaded.get_role("worker").skill_sources


def test_lineage_tree_and_drift_detection_when_parent_sha_bumps(tmp_path: Path) -> None:
    recipes_root = tmp_path / "recipes"
    base_toml = _write_base_researchboost(recipes_root, upstream_ref=RBA_SHA)

    # Create two direct children + one grandchild
    d_asm = derive_recipe(
        "optimize::dagroup-pku::researchboost::main",
        branch="asm-opt",
        overlay_notes="x86-64 inline assembly",
        recipes_dir=recipes_root,
    )
    d_cuda = derive_recipe(
        "optimize::dagroup-pku::researchboost::main",
        branch="cuda-opt",
        overlay_notes="CUDA warp-level primitives",
        recipes_dir=recipes_root,
    )
    d_arm = derive_recipe(
        d_asm.coord,
        branch="arm64-neon",
        overlay_notes="ARM64 NEON specialization derived from asm-opt",
        recipes_dir=recipes_root,
    )

    # Registry lists all 4 recipes with canonical coords
    registry = list_registry(recipes_dir=recipes_root)
    assert len(registry) == 4
    assert {e.coord for e in registry} == {
        "optimize::dagroup-pku::researchboost::main",
        d_asm.coord,
        d_cuda.coord,
        d_arm.coord,
    }

    # Before parent SHA bump: all derivatives are in_sync
    drift_before = check_derivative_drift(recipes_dir=recipes_root)
    assert len(drift_before) == 3
    assert all(d.status == "in_sync" and not d.needs_rebase for d in drift_before)

    tree_before = get_lineage_tree(recipes_dir=recipes_root)
    assert tree_before.root_coords == ["optimize::dagroup-pku::researchboost::main"]
    assert tree_before.drifted_coords == []
    assert set(tree_before.in_sync_coords) == {d_asm.coord, d_cuda.coord, d_arm.coord}
    assert ("optimize::dagroup-pku::researchboost::main", d_asm.coord) in tree_before.edges
    assert ("optimize::dagroup-pku::researchboost::main", d_cuda.coord) in tree_before.edges
    assert (d_asm.coord, d_arm.coord) in tree_before.edges

    # Focused tree on grandchild includes root -> asm-opt -> arm64-neon, excluding cuda-opt
    focused = get_lineage_tree(d_arm.coord, recipes_dir=recipes_root)
    assert focused.focus_coord == d_arm.coord
    assert set(focused.nodes) == {
        "optimize::dagroup-pku::researchboost::main",
        d_asm.coord,
        d_arm.coord,
    }
    assert d_cuda.coord not in focused.nodes

    # Bump parent researchboost's upstream_ref to NEW_SHA -> direct children drift!
    base_toml.write_text(
        base_toml.read_text(encoding="utf-8").replace(RBA_SHA, NEW_SHA),
        encoding="utf-8",
    )

    drift_after = {d.coord: d for d in check_derivative_drift(recipes_dir=recipes_root)}
    assert drift_after[d_asm.coord].status == "drifted"
    assert drift_after[d_asm.coord].needs_rebase is True
    assert drift_after[d_asm.coord].recorded_parent_upstream_ref == RBA_SHA
    assert drift_after[d_asm.coord].current_parent_upstream_ref == NEW_SHA

    assert drift_after[d_cuda.coord].status == "drifted"
    assert drift_after[d_cuda.coord].needs_rebase is True

    # Grandchild's parent (asm-opt) still pins RBA_SHA, so grandchild stays in_sync with asm-opt
    assert drift_after[d_arm.coord].status == "in_sync"
    assert drift_after[d_arm.coord].needs_rebase is False

    tree_after = get_lineage_tree(recipes_dir=recipes_root)
    assert set(tree_after.drifted_coords) == {d_asm.coord, d_cuda.coord}
    assert tree_after.in_sync_coords == [d_arm.coord]
    assert tree_after.nodes[d_asm.coord].drift_status == "drifted"
    assert tree_after.nodes[d_asm.coord].needs_rebase is True


def test_resolve_coord_ambiguity_missing_and_orphaned_derivative(tmp_path: Path) -> None:
    recipes_root = tmp_path / "recipes"
    # Create two derivatives of 'orphan-agent' with NO base recipe directory
    for branch, sha in (("branch-a", RBA_SHA), ("branch-b", ALT_SHA)):
        d = recipes_root / "derivatives" / f"orphan-agent--{branch}"
        d.mkdir(parents=True)
        (d / "agenv.toml").write_text(
            f"""\
schema_version = "1.1"

[agent]
name = "orphan-agent"
description = "Orphan derivative {branch}"
upstream_repo = "https://github.com/org/orphan"
upstream_ref = "{sha}"

[lineage]
kind = "optimize"
source = "local"
branch = "{branch}"
parent = "optimize::org::orphan-agent::main"
parent_upstream_ref = "{sha}"

[[roles]]
id = "worker"
prompt_source = "inline://work"
""",
            encoding="utf-8",
        )

    # Exact 4-part coord and slug resolve unambiguously
    entry_a = resolve_coord("optimize::local::orphan-agent::branch-a", recipes_dir=recipes_root)
    assert entry_a.branch == "branch-a"
    assert resolve_coord("orphan-agent--branch-b", recipes_dir=recipes_root).branch == "branch-b"
    assert (
        resolve_coord(
            "optimize::local::orphan-agent::branch-a@worker",
            recipes_dir=recipes_root,
        ).branch
        == "branch-a"
    )

    # Unknown role suffix fails cleanly
    with pytest.raises(RecipeValidationError, match="Unknown role"):
        resolve_coord("optimize::local::orphan-agent::branch-a@missing", recipes_dir=recipes_root)

    # Unqualified 'orphan-agent' is ambiguous across branch-a and branch-b
    with pytest.raises(RecipeValidationError, match="Ambiguous"):
        resolve_coord("orphan-agent", recipes_dir=recipes_root)

    # Missing coordinate fails cleanly
    with pytest.raises(RecipeValidationError, match="not found"):
        resolve_coord("optimize::local::nonexistent::main", recipes_dir=recipes_root)

    # Orphaned derivatives are reported with status='orphaned' and needs_rebase=True
    drift = check_derivative_drift(recipes_dir=recipes_root)
    assert len(drift) == 2
    assert all(d.status == "orphaned" and d.needs_rebase for d in drift)

    tree = get_lineage_tree(recipes_dir=recipes_root)
    assert len(tree.orphaned_coords) == 2
