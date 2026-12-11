"""Validation, 4-harness dry-render, playbook, registry, and smoke tests for curated catalog."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

from agenv.adapters import (
    LEGAL_AGY_MODELS,
    LEGAL_AGY_TOOLS,
    AntigravityAdapter,
    ClaudeCodeAdapter,
    resolve_prompt_source,
)
from agenv.adapters.codex import CodexAdapter
from agenv.adapters.dsh import DSH_SKILL_NAME_RE, DshAdapter
from agenv.env_manager import create_env, inspect_env
from agenv.lineage import get_lineage_tree, list_registry, load_workflow_playbook
from agenv.schema import SHA40_RE, Recipe, RunState, load_recipe
from tests.helpers.env import REPO_ROOT

RECIPES_DIR = REPO_ROOT / "recipes"
TOOLS_DIR = REPO_ROOT / "tools"
RESEARCH_CACHE_DIR = Path("/tmp/agenv-research/agents10")

WORKFLOW_CATALOG_SPECS: dict[str, dict[str, object]] = {
    "smoke-refactor": {
        "coord": "smoke::local::smoke-refactor::main",
        "path": RECIPES_DIR / "smoke-refactor" / "agenv.toml",
        "kind": "smoke",
        "source": "local",
        "branch": "main",
        "mode": "native_subagent",
        "sha": "",
        "roles": ["worker"],
        "phases": {1},
    },
    "nanolize": {
        "coord": "simplify::nvlabs::nanolize::main",
        "path": RECIPES_DIR / "nanolize" / "agenv.toml",
        "kind": "simplify",
        "source": "nvlabs",
        "branch": "main",
        "mode": "mcp_orchestrated",
        "sha": "7924214e0b423096f5aa33aa61e98450fb0cdc4a",
        "roles": ["orchestrator", "discover", "run", "verify"],
        "phases": {1, 2, 3},
    },
    "researchboost": {
        "coord": "optimize::dagroup-pku::researchboost::main",
        "path": RECIPES_DIR / "researchboost" / "agenv.toml",
        "kind": "optimize",
        "source": "dagroup-pku",
        "branch": "main",
        "mode": "multi_phase_subagent",
        "sha": "f55512babed53dbe80f81c76eebcbf94b439b44a",
        "roles": ["formulator", "optimizer"],
        "phases": {1, 2},
    },
    "researchboost--asm-opt": {
        "coord": "optimize::local::researchboost::asm-opt",
        "path": RECIPES_DIR / "derivatives" / "researchboost--asm-opt" / "agenv.toml",
        "agent_name": "researchboost",
        "kind": "optimize",
        "source": "local",
        "branch": "asm-opt",
        "mode": "multi_phase_subagent",
        "sha": "f55512babed53dbe80f81c76eebcbf94b439b44a",
        "roles": ["formulator", "optimizer"],
        "phases": {1, 2},
    },
    "openevolve": {
        "coord": "evolve::codelion::openevolve::main",
        "path": RECIPES_DIR / "openevolve" / "agenv.toml",
        "kind": "evolve",
        "source": "codelion",
        "branch": "main",
        "mode": "hybrid",
        "sha": "a183518d99c37c27024f459e644eafda492645f8",
        "roles": ["evolver", "evaluator_auditor"],
        "phases": {1, 2},
    },
    "agentless": {
        "coord": "repair::openautocoder::agentless::main",
        "path": RECIPES_DIR / "agentless" / "agenv.toml",
        "kind": "repair",
        "source": "openautocoder",
        "branch": "main",
        "mode": "multi_phase_subagent",
        "sha": "5ce5888b9f149beaace393957a55ea8ee46c9f71",
        "roles": ["localizer", "repairer", "validator"],
        "phases": {1, 2, 3},
    },
    "deep-code-review": {
        "coord": "review::local::deep-code-review::main",
        "path": RECIPES_DIR / "deep-code-review" / "agenv.toml",
        "kind": "review",
        "source": "local",
        "branch": "main",
        "mode": "multi_phase_subagent",
        "sha": "",
        "roles": ["triage", "reviewer", "fixer"],
        "phases": {1, 2, 3},
    },
    "trailofbits-skills": {
        "coord": "security::trailofbits::trailofbits-skills::main",
        "path": RECIPES_DIR / "trailofbits-skills" / "agenv.toml",
        "kind": "security",
        "source": "trailofbits",
        "branch": "main",
        "mode": "native_subagent",
        "sha": "c8b882174a4a67ef0ff56ea9eb1f02fd62e764e5",
        "roles": ["auditor", "triage"],
        "phases": {1, 2},
    },
    "storm": {
        "coord": "research::stanford-oval::storm::main",
        "path": RECIPES_DIR / "storm" / "agenv.toml",
        "kind": "research",
        "source": "stanford-oval",
        "branch": "main",
        "mode": "multi_phase_subagent",
        "sha": "fb951af7744dab086e34962e9bc6fe878e145f83",
        "roles": ["researcher", "writer"],
        "phases": {1, 2},
    },
    "ai-scientist-v2": {
        "coord": "science::sakanaai::ai-scientist-v2::main",
        "path": RECIPES_DIR / "ai-scientist-v2" / "agenv.toml",
        "kind": "science",
        "source": "sakanaai",
        "branch": "main",
        "mode": "multi_phase_subagent",
        "sha": "e248f3b4cc49bf583d675087da232282754b1bdc",
        "roles": ["ideator", "experimenter", "writer", "reviewer"],
        "phases": {1, 2, 3, 4},
    },
    "pr-agent": {
        "coord": "review::codium-ai::pr-agent::main",
        "path": RECIPES_DIR / "pr-agent" / "agenv.toml",
        "kind": "review",
        "source": "codium-ai",
        "branch": "main",
        "mode": "hybrid",
        "sha": "c5af43a14fc9830574e37edce3b7a85a31d68555",
        "roles": ["reviewer", "improver"],
        "phases": {1, 2},
    },
}

MCP_TOOL_SPECS: dict[str, dict[str, object]] = {
    "serena": {
        "coord": "code-nav::oraios::serena::main",
        "path": TOOLS_DIR / "serena" / "agenv.toml",
        "kind": "code-nav",
        "source": "oraios",
        "mode": "mcp_orchestrated",
        "sha": "09b14b9bdb688bb911d7084b729283fe38de913c",
        "roles": ["navigator", "editor"],
        "phases": {1, 2},
    },
    "browser-use": {
        "coord": "web::browser-use::browser-use::main",
        "path": TOOLS_DIR / "browser-use" / "agenv.toml",
        "kind": "web",
        "source": "browser-use",
        "mode": "mcp_orchestrated",
        "sha": "8e6a1c11b8f869f066a8331f6c53975480946aee",
        "roles": ["navigator", "qa_verifier"],
        "phases": {1, 2},
    },
}

EXPECTED_ALL_11_WORKFLOW_COORDS: set[str] = {
    str(spec["coord"]) for spec in WORKFLOW_CATALOG_SPECS.values()
}

REMOVED_OR_MOVED_SLUGS = ("serena", "browser-use", "aider", "mini-swe-agent")

CODEX_STRIPPED_KEYS = frozenset(
    {"sandbox_mode", "approval_policy", "mcp_servers", "model_provider"}
)


def _iter_upstream_refs(recipe: Recipe) -> list[str]:
    refs: list[str] = []
    for role in recipe.roles:
        if role.prompt_source.startswith("upstream://"):
            refs.append(role.prompt_source)
        for skill in role.skill_sources:
            if skill.startswith("upstream://"):
                refs.append(skill)
    return refs


def _build_store_dir(slug: str, recipe: Recipe, tmp_path: Path) -> Path:
    cached = RESEARCH_CACHE_DIR / slug
    if cached.is_dir():
        return cached
    stub = tmp_path / "stub-stores" / slug
    for ref in _iter_upstream_refs(recipe):
        rel = ref[len("upstream://") :]
        target = stub / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(f"# Placeholder upstream content for {slug}/{rel}\n", encoding="utf-8")
    return stub


def _parse_dsh_yaml_if_available(yaml_text: str) -> object | None:
    """Validate Cordis YAML (including !!js tags) using dsh's bundled js-yaml when installed."""
    node24 = Path("/home/antigravity/.harness/node24/bin/node")
    dsh_root = Path("/home/antigravity/.harness/dsh")
    if not (node24.is_file() and (dsh_root / "node_modules" / "js-yaml").is_dir()):
        return None

    script = (
        "import yaml from 'js-yaml';"
        "const jsType = new yaml.Type('tag:yaml.org,2002:js', {"
        "  kind: 'scalar', construct: (d) => ({ __js: d })"
        "});"
        "const schema = yaml.DEFAULT_SCHEMA.extend([jsType]);"
        "const chunks = [];"
        "for await (const c of process.stdin) chunks.push(c);"
        "const doc = yaml.load(Buffer.concat(chunks).toString('utf8'), { schema });"
        "process.stdout.write(JSON.stringify(doc));"
    )
    proc = subprocess.run(
        [str(node24), "--input-type=module", "-e", script],
        input=yaml_text,
        text=True,
        capture_output=True,
        cwd=str(dsh_root),
        check=True,
    )
    return json.loads(proc.stdout)


def _assert_all_4_adapters_dry_render(
    slug: str, recipe: Recipe, toml_path: Path, tmp_path: Path
) -> None:
    recipe_dir = toml_path.parent
    store_dir = _build_store_dir(slug, recipe, tmp_path)

    run_dir = tmp_path / "agenv-home" / "runs" / f"run-{slug}"
    workspace_dir = run_dir / "workspace"
    target_repo = tmp_path / "target-repo"
    shims_dir = tmp_path / "shims"
    for d in (run_dir, workspace_dir, target_repo, shims_dir):
        d.mkdir(parents=True, exist_ok=True)
    for shim in recipe.runtime.shims:
        shim_path = shims_dir / shim
        shim_path.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")

    state = RunState(
        run_id=f"run-{slug}",
        agent_name=recipe.agent.name,
        recipe_path=str(toml_path),
        harness=["claude", "agy", "codex", "dsh"],
        model_profile="deepseek-test",
        target_repo=str(target_repo),
        workspace_dir=str(workspace_dir),
        workspace_mode=recipe.isolation.workspace_mode,
        sandbox=recipe.isolation.sandbox,
        readonly_paths=list(recipe.isolation.readonly_paths),
        hidden_paths=list(recipe.isolation.hidden_paths),
        audit_log_path=str(run_dir / "audit.jsonl"),
    )

    # 1. Claude Code
    claude_artifacts = ClaudeCodeAdapter().mount(
        recipe,
        state,
        target_root=target_repo,
        recipe_dir=recipe_dir,
        store_dir=store_dir,
        shims_dir=shims_dir,
    )
    assert len(claude_artifacts.generated_files) == len(recipe.roles)
    for gen in claude_artifacts.generated_files:
        text = gen.read_text(encoding="utf-8")
        assert text.startswith("---\n")
        assert f"agenv-{recipe.agent.name}-" in text

    # 2. Antigravity (agy) — strictly legal tools/models and ZERO view_file
    agy_artifacts = AntigravityAdapter().mount(
        recipe,
        state,
        target_root=target_repo,
        recipe_dir=recipe_dir,
        store_dir=store_dir,
        shims_dir=shims_dir,
    )
    assert len(agy_artifacts.generated_files) == len(recipe.roles)
    for gen in agy_artifacts.generated_files:
        text = gen.read_text(encoding="utf-8")
        assert text.startswith("---\n")
        assert "view_file" not in text, f"Illegal 'view_file' found in agy output for {slug}: {gen}"
        assert "subagent: true" in text
        frontmatter = text[4 : text.index("\n---\n", 4)]
        model_match = re.search(r"^model:\s*(\S+)$", frontmatter, flags=re.MULTILINE)
        assert model_match and model_match.group(1) in LEGAL_AGY_MODELS
        tools_block = re.search(
            r"^tools:\n((?:[ \t]+-[ \t]+[^\n]+\n?)+)",
            frontmatter,
            flags=re.MULTILINE,
        )
        assert tools_block is not None, f"Missing tools block in agy frontmatter for {slug}"
        for tool_line in re.findall(
            r"^[ \t]+-[ \t]+(\S+)$", tools_block.group(1), flags=re.MULTILINE
        ):
            assert tool_line in LEGAL_AGY_TOOLS

    # 3. OpenAI Codex CLI — valid TOML via tomllib, no stripped keys in role TOMLs
    codex_artifacts = CodexAdapter().mount(
        recipe,
        state,
        target_root=target_repo,
        recipe_dir=recipe_dir,
        store_dir=store_dir,
        shims_dir=shims_dir,
    )
    codex_role_tomls = [p for p in codex_artifacts.generated_files if p.suffix == ".toml"]
    assert len(codex_role_tomls) == len(recipe.roles)
    for role_toml in codex_role_tomls:
        parsed_toml = tomllib.loads(role_toml.read_text(encoding="utf-8"))
        assert parsed_toml["name"].startswith(f"agenv-{recipe.agent.name}-")
        assert parsed_toml["description"]
        assert parsed_toml["developer_instructions"]
        assert CODEX_STRIPPED_KEYS.isdisjoint(parsed_toml.keys())
    if recipe.mcp:
        codex_cfg = target_repo / ".codex" / "config.toml"
        assert codex_cfg.is_file()
        parsed_cfg = tomllib.loads(codex_cfg.read_text(encoding="utf-8"))
        for server in recipe.mcp:
            assert server.name in parsed_cfg["mcp_servers"]

    # 4. DeepSeek Harness (dsh) — valid Cordis YAML + kebab-case skill frontmatter
    dsh_artifacts = DshAdapter().mount(
        recipe,
        state,
        target_root=target_repo,
        recipe_dir=recipe_dir,
        store_dir=store_dir,
        shims_dir=shims_dir,
    )
    assert len(dsh_artifacts.agent_names) == len(recipe.roles)
    for agent_name in dsh_artifacts.agent_names:
        assert DSH_SKILL_NAME_RE.match(agent_name)
        skill_md = target_repo / ".dsh" / "skills" / agent_name / "SKILL.md"
        assert skill_md.is_file()
        assert skill_md.read_text(encoding="utf-8").startswith("---\n")
    overlay_path = run_dir / "dsh-overlay.yml"
    assert overlay_path.is_file()
    parsed_yaml = _parse_dsh_yaml_if_available(overlay_path.read_text(encoding="utf-8"))
    if parsed_yaml is not None:
        assert isinstance(parsed_yaml, list)
        assert len(parsed_yaml) == 3


def test_all_11_workflow_recipes_load_with_lineage_and_playbooks() -> None:
    seen_coords: set[str] = set()
    for slug, expected in WORKFLOW_CATALOG_SPECS.items():
        toml_path = expected["path"]
        assert isinstance(toml_path, Path)
        assert toml_path.is_file(), f"Missing recipe TOML: {toml_path}"

        recipe, resolved = load_recipe(str(expected["coord"]), recipes_dir=RECIPES_DIR)
        assert resolved == toml_path.resolve()
        assert recipe.schema_version in ("1.0", "1.1")
        expected_agent_name = str(expected.get("agent_name", slug))
        assert recipe.agent.name == expected_agent_name

        assert recipe.lineage.kind == expected["kind"]
        assert recipe.lineage.source == expected["source"]
        assert recipe.lineage.branch == expected["branch"]
        assert recipe.canonical_coord() == expected["coord"]
        assert recipe.canonical_coord() not in seen_coords
        seen_coords.add(recipe.canonical_coord())

        expected_sha = str(expected["sha"])
        if expected_sha:
            assert SHA40_RE.match(recipe.agent.upstream_ref)
            assert recipe.agent.upstream_ref == expected_sha
        else:
            assert recipe.agent.upstream_ref == ""

        assert recipe.agent.integration_mode == expected["mode"]
        assert recipe.role_ids() == expected["roles"]
        assert {r.phase for r in recipe.roles} == expected["phases"]

        # Every workflow recipe declares a real local://workflow.md playbook
        assert recipe.workflow.guide == "local://workflow.md"
        assert len(recipe.workflow.recommended_flow) >= 2
        assert recipe.workflow.notes.strip()
        guide_file = toml_path.parent / "workflow.md"
        assert guide_file.is_file(), f"Missing workflow.md for {slug}"
        assert guide_file.read_text(encoding="utf-8").strip()

        playbook = load_workflow_playbook(str(expected["coord"]), recipes_dir=RECIPES_DIR)
        assert playbook["coord"] == expected["coord"]
        assert playbook["guide_source"] == "local://workflow.md"
        assert playbook["guide_text"].strip()
        assert playbook["markdown"].strip()
        assert len(playbook["roles"]) == len(recipe.roles)

        if recipe.schema_version == "1.1" and any(
            "uv " in step for step in recipe.runtime.install_steps
        ):
            assert "uv" in recipe.runtime.system_bins, (
                f"{slug} uses uv without declaring uv in system_bins"
            )
        if recipe.isolation.sandbox == "bwrap":
            assert "bwrap" in recipe.runtime.system_bins, (
                f"{slug} uses bwrap without declaring bwrap in system_bins"
            )

    assert len(seen_coords) == 11


def test_full_11_workflow_registry_lineage_and_tool_separation() -> None:
    entries = list_registry(recipes_dir=RECIPES_DIR)
    coords = [e.coord for e in entries]
    assert len(coords) == len(set(coords)), f"Duplicate coordinates found: {coords}"
    assert set(coords) == EXPECTED_ALL_11_WORKFLOW_COORDS
    assert len(entries) == 11
    assert all(e.tier == "verified_live" for e in entries), [
        (e.coord, e.tier) for e in entries if e.tier != "verified_live"
    ]
    assert sum(1 for e in entries if e.tier == "experimental") == 0

    base_entries = [e for e in entries if not e.is_derivative]
    deriv_entries = [e for e in entries if e.is_derivative]
    assert len(base_entries) == 10
    assert [e.coord for e in deriv_entries] == ["optimize::local::researchboost::asm-opt"]

    # MCP tools and redundant generic coding CLIs are NOT in recipes/
    for removed in REMOVED_OR_MOVED_SLUGS:
        assert not (RECIPES_DIR / removed).exists(), f"recipes/{removed} must not exist"
    assert (TOOLS_DIR / "README.md").is_file()

    tree = get_lineage_tree(recipes_dir=RECIPES_DIR)
    assert tree.drifted_coords == []
    assert tree.orphaned_coords == []
    assert "optimize::local::researchboost::asm-opt" in tree.in_sync_coords
    assert (
        "optimize::dagroup-pku::researchboost::main",
        "optimize::local::researchboost::asm-opt",
    ) in tree.edges


@pytest.mark.parametrize("slug", sorted(WORKFLOW_CATALOG_SPECS))
def test_workflow_catalog_local_and_upstream_prompt_sources_exist(slug: str) -> None:
    spec = WORKFLOW_CATALOG_SPECS[slug]
    recipe, toml_path = load_recipe(str(spec["coord"]), recipes_dir=RECIPES_DIR)
    recipe_dir = toml_path.parent
    cached_store = RESEARCH_CACHE_DIR / recipe.agent.name

    # Workflow guide resolves cleanly via resolve_prompt_source
    guide_text = resolve_prompt_source(
        recipe.workflow.guide,
        recipe_dir=recipe_dir,
        store_dir=None,
    )
    assert guide_text.strip(), f"Empty workflow.guide in {slug}"

    upstream_count = 0
    for role in recipe.roles:
        for src in [role.prompt_source, *role.skill_sources]:
            if src.startswith("local://"):
                text = resolve_prompt_source(src, recipe_dir=recipe_dir, store_dir=None)
                assert text.strip(), f"Empty local prompt {src} in {slug}"
            elif src.startswith("upstream://"):
                upstream_count += 1
                if cached_store.is_dir():
                    text = resolve_prompt_source(src, recipe_dir=recipe_dir, store_dir=cached_store)
                    assert text.strip(), f"Empty upstream file {src} in {slug}"
    if recipe.agent.upstream_repo and slug != "nanolize":
        assert upstream_count >= 1, f"{slug} should reference at least one real upstream:// file"


def test_workflow_and_mcp_tool_specific_fidelity_and_isolation_guards() -> None:
    # Workflows
    r_dcr, p_dcr = load_recipe("review::local::deep-code-review::main", recipes_dir=RECIPES_DIR)
    assert r_dcr.agent.integration_mode == "multi_phase_subagent"
    assert r_dcr.lineage.tier == "verified_live"
    assert r_dcr.runtime.install_steps == []
    assert r_dcr.isolation.sandbox == "bwrap"
    assert r_dcr.isolation.workspace_mode == "git-worktree"
    assert r_dcr.get_role("triage").phase == 1 and r_dcr.get_role("triage").readonly is True
    assert r_dcr.get_role("reviewer").phase == 2 and r_dcr.get_role("reviewer").readonly is True
    fixer = r_dcr.get_role("fixer")
    assert fixer.phase == 3 and fixer.readonly is False and "tests" in fixer.readonly_paths
    triage_prompt = (p_dcr.parent / "prompts" / "triage.md").read_text(encoding="utf-8")
    reviewer_prompt = (p_dcr.parent / "prompts" / "reviewer.md").read_text(encoding="utf-8")
    assert "review_triage.json" in triage_prompt
    assert "review_findings.md" in reviewer_prompt

    r_oe, _ = load_recipe("openevolve", recipes_dir=RECIPES_DIR)
    assert "evaluator.py" in r_oe.isolation.readonly_paths
    assert "evaluator.py" in r_oe.fidelity.hash_protected_globs
    assert r_oe.get_role("evaluator_auditor").readonly is True

    r_tob, _ = load_recipe("trailofbits-skills", recipes_dir=RECIPES_DIR)
    assert r_tob.isolation.workspace_mode == "ro-snapshot"
    assert r_tob.runtime.install_steps == []
    assert all(role.readonly for role in r_tob.roles)
    all_skills = [s for role in r_tob.roles for s in role.skill_sources]
    assert sum(1 for s in all_skills if s.endswith("SKILL.md")) >= 5

    r_al, _ = load_recipe("agentless", recipes_dir=RECIPES_DIR)
    assert r_al.lineage.tier == "verified_live"
    assert r_al.get_role("localizer").phase == 1 and r_al.get_role("localizer").readonly is True
    assert r_al.get_role("repairer").phase == 2 and r_al.get_role("repairer").readonly is False
    assert r_al.get_role("validator").phase == 3 and r_al.get_role("validator").readonly is True

    r_pr, _ = load_recipe("pr-agent", recipes_dir=RECIPES_DIR)
    assert r_pr.get_role("reviewer").phase == 1 and r_pr.get_role("reviewer").readonly is True
    assert r_pr.get_role("improver").phase == 2 and r_pr.get_role("improver").readonly is False

    r_storm, _ = load_recipe("storm", recipes_dir=RECIPES_DIR)
    assert r_storm.get_role("researcher").phase == 1
    assert r_storm.get_role("writer").phase == 2

    r_ais, _ = load_recipe("ai-scientist-v2", recipes_dir=RECIPES_DIR)
    assert r_ais.isolation.gpu_passthrough is False
    assert r_ais.get_role("ideator").phase == 1
    assert r_ais.get_role("experimenter").phase == 2
    assert r_ais.get_role("writer").phase == 3
    assert r_ais.get_role("reviewer").phase == 4 and r_ais.get_role("reviewer").readonly is True

    # Reusable MCP Tool Servers under tools/
    r_serena, p_serena = load_recipe(TOOLS_DIR / "serena" / "agenv.toml")
    assert r_serena.canonical_coord() == "code-nav::oraios::serena::main"
    assert len(r_serena.mcp) == 1
    assert r_serena.mcp[0].env.get("SERENA_HOME") == "{run_dir}/serena-home"
    serena_nav_prompt = (p_serena.parent / "prompts" / "navigator.md").read_text(encoding="utf-8")
    assert "SERENA_HOME" in serena_nav_prompt
    assert r_serena.get_role("navigator").readonly is True

    r_bu, _ = load_recipe(TOOLS_DIR / "browser-use" / "agenv.toml")
    assert r_bu.canonical_coord() == "web::browser-use::browser-use::main"
    assert r_bu.agent.integration_mode == "mcp_orchestrated"
    assert len(r_bu.mcp) == 1
    assert r_bu.mcp[0].command == "browser-use"
    assert "--cli-mcp" in r_bu.mcp[0].args
    assert r_bu.fidelity.cleanup_command == "browser-use close"


@pytest.mark.parametrize("slug", sorted(WORKFLOW_CATALOG_SPECS))
def test_all_4_adapters_dry_render_all_11_workflows(slug: str, tmp_path: Path) -> None:
    spec = WORKFLOW_CATALOG_SPECS[slug]
    recipe, toml_path = load_recipe(str(spec["coord"]), recipes_dir=RECIPES_DIR)
    _assert_all_4_adapters_dry_render(slug, recipe, toml_path, tmp_path)


@pytest.mark.parametrize("slug", sorted(MCP_TOOL_SPECS))
def test_mcp_tool_servers_under_tools_dir_validate_and_dry_render(
    slug: str, tmp_path: Path
) -> None:
    expected = MCP_TOOL_SPECS[slug]
    toml_path = expected["path"]
    assert isinstance(toml_path, Path) and toml_path.is_file()

    recipe, resolved = load_recipe(toml_path)
    assert resolved == toml_path.resolve()
    assert recipe.canonical_coord() == expected["coord"]
    assert SHA40_RE.match(recipe.agent.upstream_ref)
    assert recipe.agent.upstream_ref == expected["sha"]
    assert recipe.agent.integration_mode == expected["mode"]
    assert recipe.role_ids() == expected["roles"]
    assert {r.phase for r in recipe.roles} == expected["phases"]
    assert len(recipe.mcp) >= 1

    _assert_all_4_adapters_dry_render(slug, recipe, toml_path, tmp_path)


def test_real_env_create_smoke_trailofbits_skills_isolated(tmp_path: Path) -> None:
    """Run real `create_env` on trailofbits-skills (0-dep instant install) inside tmp_path."""
    agenv_home = tmp_path / "agenv-home"
    src_recipe_dir = RECIPES_DIR / "trailofbits-skills"
    recipe_orig, _ = load_recipe("trailofbits-skills", recipes_dir=RECIPES_DIR)

    local_clone = RESEARCH_CACHE_DIR / "trailofbits-skills"
    if local_clone.is_dir() and (local_clone / ".git").exists():
        staged_recipe_dir = tmp_path / "staged-trailofbits"
        shutil.copytree(src_recipe_dir, staged_recipe_dir)
        raw_toml = (staged_recipe_dir / "agenv.toml").read_text(encoding="utf-8")
        patched_toml = raw_toml.replace(
            f'upstream_repo = "{recipe_orig.agent.upstream_repo}"',
            f'upstream_repo = "{local_clone}"',
        )
        (staged_recipe_dir / "agenv.toml").write_text(patched_toml, encoding="utf-8")
        target_ref: str | Path = staged_recipe_dir
    else:
        target_ref = src_recipe_dir

    meta = create_env(
        target_ref,
        agenv_home=agenv_home,
        recipes_dir=RECIPES_DIR,
    )
    assert meta.name == "trailofbits-skills"
    assert meta.upstream_ref == recipe_orig.agent.upstream_ref
    assert meta.store_dir is not None
    store_path = Path(meta.store_dir)
    assert store_path.is_dir()
    assert store_path.is_relative_to(agenv_home.resolve())

    for ref in _iter_upstream_refs(recipe_orig):
        rel = ref[len("upstream://") :]
        assert (store_path / rel).is_file(), f"Installed store missing {rel}"

    inspected = inspect_env("trailofbits-skills", agenv_home=agenv_home)
    assert inspected.name == "trailofbits-skills"
    assert inspected.upstream_ref == recipe_orig.agent.upstream_ref


def test_real_env_create_smoke_openevolve_pure_python_isolated(tmp_path: Path) -> None:
    """Run real `create_env` (uv venv + pip install + shim) on codelion/openevolve in tmp_path."""
    local_clone = RESEARCH_CACHE_DIR / "openevolve"
    if not (local_clone.is_dir() and (local_clone / ".git").exists()):
        pytest.skip("Local openevolve clone cache not present for fast offline-safe smoke install")

    agenv_home = tmp_path / "agenv-home"
    src_recipe_dir = RECIPES_DIR / "openevolve"
    recipe_orig, _ = load_recipe("openevolve", recipes_dir=RECIPES_DIR)

    staged_recipe_dir = tmp_path / "staged-openevolve"
    shutil.copytree(src_recipe_dir, staged_recipe_dir)
    raw_toml = (staged_recipe_dir / "agenv.toml").read_text(encoding="utf-8")
    patched_toml = raw_toml.replace(
        f'upstream_repo = "{recipe_orig.agent.upstream_repo}"',
        f'upstream_repo = "{local_clone}"',
    )
    (staged_recipe_dir / "agenv.toml").write_text(patched_toml, encoding="utf-8")

    meta = create_env(
        staged_recipe_dir,
        agenv_home=agenv_home,
        recipes_dir=RECIPES_DIR,
    )
    assert meta.name == "openevolve"
    assert meta.upstream_ref == recipe_orig.agent.upstream_ref
    assert "openevolve-run" in meta.shims
    shim_bin = Path(meta.shims_dir) / "openevolve-run"
    assert shim_bin.is_file()

    proc = subprocess.run(
        [str(shim_bin), "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"openevolve-run --help failed: {proc.stderr}"
    assert "initial_program" in proc.stdout
    assert "evaluation_file" in proc.stdout
