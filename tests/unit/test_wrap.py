"""Offline unit and contract tests for agenv.wrap (inspection, drafting, smoke validation)."""

from __future__ import annotations

import json
import subprocess
import tomllib
from pathlib import Path

import pytest

from agenv.errors import AgenvError, RecipeValidationError
from agenv.schema import NAME_RE, SHA40_RE, Recipe, load_recipe
from agenv.wrap import draft_recipe_from_inspection, inspect_repo_source, wrap_repository
from tests.helpers.git import git_env as _git_env
from tests.helpers.git import init_git_repo


def _init_git_repo(repo_dir: Path, files: dict[str, str]) -> str:
    """Create a local git repository with committed files and return its 40-char HEAD SHA."""
    sha = init_git_repo(repo_dir, files=files, message="Initial commit")
    assert SHA40_RE.match(sha)
    return sha


def test_wrap_mcp_python_repo(tmp_path: Path) -> None:
    agenv_home = tmp_path / "agenv-home"
    repo_dir = tmp_path / "My_MCP.Agent"
    head_sha = _init_git_repo(
        repo_dir,
        {
            "pyproject.toml": (
                '[project]\n'
                'name = "my-mcp-agent"\n'
                'version = "1.2.3"\n'
                'description = "Scoped MCP refactoring engine with bwrap confinement"\n'
                'requires-python = ">=3.11"\n'
                'dependencies = ["mcp[cli]>=1.2.0", "pydantic>=2.10"]\n'
                '\n'
                '[project.scripts]\n'
                'my-mcp = "my_mcp.cli:main"\n'
                '\n'
                '[dependency-groups]\n'
                'dev = ["pytest>=8.0"]\n'
            ),
            "src/my_mcp/server.py": (
                'from mcp.server.fastmcp import FastMCP\n'
                'SANDBOX_CMD = ["bwrap", "--ro-bind", "/", "/"]\n'
                'mcp = FastMCP("my-mcp")\n'
            ),
            "skills/triage/SKILL.md": "# Triage Skill\n\nInspect module boundaries carefully.\n",
            "tests/test_server.py": "def test_ok():\n    assert True\n",
            "README.md": (
                "# My MCP Agent\n\n"
                "An automated codebase simplifier orchestrated through MCP and bubblewrap.\n"
            ),
        },
    )

    info = inspect_repo_source(str(repo_dir), agenv_home=agenv_home)
    assert info["upstream_ref"] == head_sha
    assert NAME_RE.match(info["agent_name"])
    assert info["agent_name"] == "my_mcp-agent"
    assert info["pyproject"]["present"] is True
    assert info["pyproject"]["requires_python"] == ">=3.11"
    assert info["pyproject"]["console_scripts"] == {"my-mcp": "my_mcp.cli:main"}
    assert info["pyproject"]["detected_deps"] == {"mcp": True, "torch": False, "pytest": True}
    assert info["skill_paths"] == ["skills/triage/SKILL.md"]
    assert info["uses_bwrap"] is True
    assert "src/my_mcp/server.py" in info["bwrap_references"]
    assert info["has_tests"] is True
    assert info["has_mcp"] is True
    assert "automated codebase simplifier" in info["readme_summary"]

    out_dir = tmp_path / "recipes" / "wrapped-mcp"
    summary = wrap_repository(
        str(repo_dir),
        out_dir=out_dir,
        agenv_home=agenv_home,
        smoke_validate=True,
    )

    assert summary["ok"] is True
    assert summary["agent_name"] == "my_mcp-agent"
    assert summary["upstream_ref"] == head_sha
    assert summary["integration_mode"] == "mcp_orchestrated"
    assert summary["output_dir"] == str(out_dir.resolve())
    assert summary["smoke_validated"] is True
    assert len(summary["files_written"]) == 3
    json.dumps(summary)

    toml_path = out_dir / "agenv.toml"
    prompt_path = out_dir / "prompts" / "worker.md"
    analysis_path = out_dir / "WRAP_ANALYSIS.md"
    assert toml_path.is_file()
    assert prompt_path.is_file()
    assert analysis_path.is_file()

    loaded_recipe, _ = load_recipe(toml_path)
    assert loaded_recipe.agent.integration_mode == "mcp_orchestrated"
    assert loaded_recipe.agent.upstream_ref == head_sha
    assert "mcp" in loaded_recipe.harness.capabilities
    assert loaded_recipe.runtime.shims == ["my-mcp"]
    assert len(loaded_recipe.mcp) == 1
    assert loaded_recipe.mcp[0].command == "my-mcp"
    assert loaded_recipe.mcp[0].args == ["serve"]
    assert loaded_recipe.roles[0].skill_sources == ["upstream://skills/triage/SKILL.md"]


def test_wrap_multi_phase_judge_repo(tmp_path: Path) -> None:
    agenv_home = tmp_path / "agenv-home"
    repo_dir = tmp_path / "ResearchBoost-Clone"
    head_sha = _init_git_repo(
        repo_dir,
        {
            "pyproject.toml": (
                '[project]\n'
                'name = "researchboost-clone"\n'
                'version = "0.2.0"\n'
                'requires-python = ">=3.11"\n'
                'dependencies = ["torch>=2.4", "numpy>=1.26"]\n'
            ),
            "bench/bench.py": "print('frozen judge check')\n",
            "numerics/reference.py": "TOLERANCE = 1e-5\n",
            "goal/templates/FORMULATOR_BRIEF.md": (
                "# FORMULATOR Brief\n\nBuild bench/ and freeze numerics/ under bwrap.\n"
            ),
            "skills/profiling/SKILL.md": "# Profiling Skill\n\nMeasure step time cleanly.\n",
            "README.md": "# ResearchBoost Clone\n\nMulti-phase GPU training optimization agent.\n",
        },
    )

    info = inspect_repo_source(str(repo_dir), agenv_home=agenv_home)
    assert info["upstream_ref"] == head_sha
    assert info["pyproject"]["detected_deps"]["torch"] is True
    assert info["multi_phase_hints"]["has_bench"] is True
    assert info["multi_phase_hints"]["has_numerics"] is True
    assert info["multi_phase_hints"]["has_formulator"] is True
    assert info["uses_bwrap"] is True
    assert info["skill_paths"] == ["skills/profiling/SKILL.md"]

    out_dir = tmp_path / "recipes" / "rba-draft"
    summary = wrap_repository(
        str(repo_dir),
        out_dir=out_dir,
        agenv_home=agenv_home,
        smoke_validate=True,
    )

    assert summary["ok"] is True
    assert summary["integration_mode"] == "multi_phase_subagent"
    assert summary["smoke_validated"] is True

    loaded_recipe, _ = load_recipe(out_dir / "agenv.toml")
    assert loaded_recipe.agent.integration_mode == "multi_phase_subagent"
    assert loaded_recipe.isolation.gpu_passthrough is False
    assert loaded_recipe.fidelity.hash_protected_globs == ["bench/**", "numerics/**"]
    assert loaded_recipe.fidelity.verify_command == "python3 bench/bench.py check --final"
    assert [r.id for r in loaded_recipe.roles] == ["formulator", "optimizer"]
    assert [r.phase for r in loaded_recipe.roles] == [1, 2]
    assert loaded_recipe.roles[1].readonly_paths == ["bench", "numerics"]
    assert loaded_recipe.roles[1].hidden_paths == ["formulation", "prep"]
    assert loaded_recipe.roles[1].skill_sources == ["upstream://skills/profiling/SKILL.md"]

    analysis_text = (out_dir / "WRAP_ANALYSIS.md").read_text(encoding="utf-8")
    assert "Upstream Firewall & Isolation Audit" in analysis_text
    assert "Frozen Checks & Deterministic Verification Audit" in analysis_text
    assert "Smoke Verification Checklist" in analysis_text


def test_wrap_simple_python_and_node_repos(tmp_path: Path) -> None:
    agenv_home = tmp_path / "agenv-home"

    py_repo = tmp_path / "simple-py-helper"
    py_sha = _init_git_repo(
        py_repo,
        {
            "pyproject.toml": (
                '[project]\n'
                'name = "simple-py-helper"\n'
                'version = "0.1.0"\n'
                'description = "Simple Python coding helper"\n'
                'requires-python = ">=3.12"\n'
                'dependencies = []\n'
            ),
            "tests/test_smoke.py": "def test_smoke():\n    assert 1 + 1 == 2\n",
            "README.md": "# Simple Py Helper\n\nHelps with simple Python tasks.\n",
        },
    )

    py_out = tmp_path / "out-py"
    py_summary = wrap_repository(str(py_repo), out_dir=py_out, agenv_home=agenv_home)
    assert py_summary["integration_mode"] == "native_subagent"
    assert py_summary["upstream_ref"] == py_sha
    assert py_summary["smoke_validated"] is True
    py_recipe, _ = load_recipe(py_out / "agenv.toml")
    assert py_recipe.runtime.python == ">=3.12"
    assert py_recipe.runtime.node is None
    assert py_recipe.fidelity.verify_command == "python3 -m pytest -q"
    assert [r.id for r in py_recipe.roles] == ["worker"]

    node_repo = tmp_path / "simple-node-agent"
    node_sha = _init_git_repo(
        node_repo,
        {
            "package.json": json.dumps(
                {
                    "name": "@acme/simple-node-agent",
                    "version": "1.0.0",
                    "description": "Lightweight Node.js CLI agent",
                    "engines": {"node": ">=22"},
                    "bin": {"node-agent": "./bin/cli.js"},
                    "scripts": {"test": "node --test"},
                    "dependencies": {"commander": "^12.0.0"},
                }
            ),
            "bin/cli.js": "#!/usr/bin/env node\nconsole.log('ok');\n",
            "README.md": "# Simple Node Agent\n\nRuns deterministic Node CLI checks.\n",
        },
    )

    node_out = tmp_path / "out-node"
    node_summary = wrap_repository(str(node_repo), out_dir=node_out, agenv_home=agenv_home)
    assert node_summary["integration_mode"] == "native_subagent"
    assert node_summary["upstream_ref"] == node_sha
    assert node_summary["smoke_validated"] is True
    node_recipe, _ = load_recipe(node_out / "agenv.toml")
    assert node_recipe.runtime.node == ">=22"
    assert "node" in node_recipe.runtime.system_bins
    assert "npm" in node_recipe.runtime.system_bins
    assert node_recipe.runtime.shims == ["node-agent"]
    assert node_recipe.fidelity.verify_command == "npm test"


def test_wrap_dry_run_and_name_override(tmp_path: Path) -> None:
    agenv_home = tmp_path / "agenv-home"
    repo_dir = tmp_path / "DemoRepo"
    head_sha = _init_git_repo(
        repo_dir,
        {
            "README.md": (
                "# Demo Repo\n\nMinimal repository for testing dry run and name override.\n"
            ),
        },
    )

    dry_out = tmp_path / "should-not-exist"
    dry_summary = wrap_repository(
        str(repo_dir),
        out_dir=dry_out,
        name_override="Custom_Agent.V2",
        agenv_home=agenv_home,
        smoke_validate=True,
        dry_run=True,
    )

    assert dry_summary["ok"] is True
    assert dry_summary["dry_run"] is True
    assert dry_summary["agent_name"] == "custom_agent-v2"
    assert dry_summary["upstream_ref"] == head_sha
    assert dry_summary["files_written"] == []
    assert dry_summary["smoke_validated"] is True
    assert not dry_out.exists()

    parsed = tomllib.loads(dry_summary["recipe_preview"])
    validated = Recipe.model_validate(parsed)
    assert validated.agent.name == "custom_agent-v2"
    assert validated.agent.upstream_ref == head_sha

    info = inspect_repo_source(str(repo_dir), agenv_home=agenv_home)
    with pytest.raises(RecipeValidationError):
        draft_recipe_from_inspection(info, name_override="")
    with pytest.raises(RecipeValidationError):
        draft_recipe_from_inspection(info, name_override="!!!")


def test_wrap_invalid_repo_errors(tmp_path: Path) -> None:
    agenv_home = tmp_path / "agenv-home"

    with pytest.raises(AgenvError, match="must not be empty"):
        inspect_repo_source("   ", agenv_home=agenv_home)

    with pytest.raises(AgenvError, match="does not exist"):
        inspect_repo_source(str(tmp_path / "missing-repo"), agenv_home=agenv_home)

    plain_dir = tmp_path / "not-a-git-repo"
    plain_dir.mkdir()
    (plain_dir / "README.md").write_text("hello\n", encoding="utf-8")
    with pytest.raises(AgenvError, match="not a valid Git repository"):
        inspect_repo_source(str(plain_dir), agenv_home=agenv_home)

    empty_git = tmp_path / "empty-git-repo"
    empty_git.mkdir()
    subprocess.run(
        ["git", "init", "-b", "main"],
        cwd=empty_git,
        env=_git_env(),
        check=True,
        capture_output=True,
    )
    with pytest.raises(AgenvError, match="Failed to resolve HEAD"):
        inspect_repo_source(str(empty_git), agenv_home=agenv_home)

    with pytest.raises(AgenvError, match="Failed to clone repository"):
        inspect_repo_source(
            f"file://{(tmp_path / 'does-not-exist-remote').as_posix()}",
            agenv_home=agenv_home,
        )


def test_wrap_secret_redaction(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    deepseek_secret = "ds-live-secret-9876543210"
    anthropic_secret = "ant-secret-token-abcdef123456"
    inline_sk_token = "sk-syntheticsecretkey9988776655"
    bearer_token = "BearerSuperSecretValue999"

    monkeypatch.setenv("DEEPSEEK_API_KEY", deepseek_secret)
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", anthropic_secret)

    agenv_home = tmp_path / "agenv-home"
    repo_dir = tmp_path / "secret-leak-repo"
    _init_git_repo(
        repo_dir,
        {
            "pyproject.toml": (
                '[project]\n'
                'name = "secret-leak-repo"\n'
                'version = "0.1.0"\n'
                f'description = "Tool using {deepseek_secret} and {inline_sk_token}"\n'
                'requires-python = ">=3.11"\n'
            ),
            "README.md": (
                "# Secret Leak Repo\n\n"
                f"Uses {anthropic_secret} and Authorization: Bearer {bearer_token}.\n"
            ),
        },
    )

    out_dir = tmp_path / "recipes" / "redacted-out"
    summary = wrap_repository(
        str(repo_dir),
        out_dir=out_dir,
        agenv_home=agenv_home,
        smoke_validate=True,
    )

    serialized_summary = json.dumps(summary)
    all_outputs = [
        serialized_summary,
        (out_dir / "agenv.toml").read_text(encoding="utf-8"),
        (out_dir / "prompts" / "worker.md").read_text(encoding="utf-8"),
        (out_dir / "WRAP_ANALYSIS.md").read_text(encoding="utf-8"),
    ]
    for secret in (deepseek_secret, anthropic_secret, inline_sk_token, bearer_token):
        for blob in all_outputs:
            assert secret not in blob


def test_wrap_remote_clone_and_zero_global_pollution(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_home = tmp_path / "fake-home"
    fake_home.mkdir()
    monkeypatch.setenv("HOME", str(fake_home))

    agenv_home = tmp_path / "agenv-home"
    upstream_repo = tmp_path / "upstream-origin-agent"
    head_sha = _init_git_repo(
        upstream_repo,
        {
            "pyproject.toml": (
                '[project]\n'
                'name = "upstream-origin-agent"\n'
                'version = "0.1.0"\n'
                'description = "Offline file:// remote clone test"\n'
                'requires-python = ">=3.11"\n'
                'dependencies = ["mcp>=1.0"]\n'
                '\n'
                '[project.scripts]\n'
                'origin-agent = "origin_agent:main"\n'
            ),
            "README.md": "# Upstream Origin Agent\n\nRemote clone inspection test.\n",
        },
    )

    remote_url = upstream_repo.resolve().as_uri()
    out_dir = tmp_path / "recipes" / "origin-out"
    summary = wrap_repository(
        remote_url,
        out_dir=out_dir,
        agenv_home=agenv_home,
        smoke_validate=True,
    )

    assert summary["ok"] is True
    assert summary["upstream_ref"] == head_sha
    assert summary["integration_mode"] == "mcp_orchestrated"
    assert summary["smoke_validated"] is True

    wrap_inspect_cache = agenv_home / "cache" / "wrap-inspect"
    assert wrap_inspect_cache.is_dir()
    cloned_dirs = [p for p in wrap_inspect_cache.iterdir() if p.is_dir()]
    assert len(cloned_dirs) == 1
    assert (cloned_dirs[0] / ".git").exists()

    # Zero global pollution: host/home config directories must never be created or touched.
    for forbidden in (".claude", ".gemini", ".config", ".gitconfig", ".agenv"):
        assert not (fake_home / forbidden).exists()


def test_smoke_validate_scopes_view_file_to_agy_frontmatter_tools(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agenv_home = tmp_path / "agenv-home"
    repo_dir = tmp_path / "prose-view-file-repo"
    _init_git_repo(
        repo_dir,
        {
            "skills/docs/SKILL.md": (
                "# Docs Skill\n\nSome other tools call view_file in their docs.\n"
            ),
            "README.md": (
                "# Prose View File Repo\n\nMentions view_file in documentation prose.\n"
            ),
        },
    )

    # 1. Mentioning `view_file` in README / skill body must NOT false-fail smoke validation.
    summary = wrap_repository(
        str(repo_dir),
        out_dir=tmp_path / "recipes" / "prose-ok",
        agenv_home=agenv_home,
        smoke_validate=True,
    )
    assert summary["ok"] is True
    assert summary["smoke_validated"] is True

    # 2. If AntigravityAdapter actually emits `view_file` inside frontmatter `tools:`, reject it!
    monkeypatch.setattr(
        "agenv.adapters.agy.map_agy_tools",
        lambda _caps, *, readonly=False: ["read_file", "view_file"],
    )
    with pytest.raises(RecipeValidationError, match="view_file"):
        wrap_repository(
            str(repo_dir),
            out_dir=tmp_path / "recipes" / "bad-tools-out",
            agenv_home=agenv_home,
            smoke_validate=True,
        )


def test_wrap_recognizes_git_scheme_as_remote() -> None:
    from agenv.wrap import _is_remote_ref

    assert _is_remote_ref("git://github.com/example/agent.git") is True
    assert _is_remote_ref("https://github.com/example/agent.git") is True
    assert _is_remote_ref("ssh://git@github.com/example/agent.git") is True
    assert _is_remote_ref("file:///tmp/local-repo") is True
    assert _is_remote_ref("/tmp/local-repo") is False


def test_wrap_node_mcp_and_smoke_validate_disabled(tmp_path: Path) -> None:
    agenv_home = tmp_path / "agenv-home"
    repo_dir = tmp_path / "node-mcp-srv"
    head_sha = _init_git_repo(
        repo_dir,
        {
            "package.json": json.dumps(
                {
                    "name": "@org/node-mcp-srv",
                    "version": "0.3.0",
                    "description": 'Handles "quoted" paths & \\ escapes via MCP',
                    "engines": {"node": ">=22"},
                    "bin": {"node-mcp": "./dist/cli.js"},
                    "dependencies": {"@modelcontextprotocol/sdk": "^1.0.0"},
                }
            ),
            "README.md": "# Node MCP\n\nMCP server written in TypeScript.\n",
        },
    )

    out_dir = tmp_path / "recipes" / "node-mcp"
    summary = wrap_repository(
        str(repo_dir),
        out_dir=out_dir,
        agenv_home=agenv_home,
        smoke_validate=False,
    )
    assert summary["ok"] is True
    assert summary["smoke_validated"] is False
    assert summary["integration_mode"] == "mcp_orchestrated"
    assert summary["upstream_ref"] == head_sha

    loaded, _ = load_recipe(out_dir / "agenv.toml")
    assert '"quoted"' in loaded.agent.description
    assert loaded.mcp and loaded.mcp[0].command == "node-mcp"
    assert "mcp" in loaded.harness.capabilities

