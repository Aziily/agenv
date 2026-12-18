"""Offline unit and contract tests for agenv.wrap (inspection, drafting, smoke validation)."""

from __future__ import annotations

import json
import subprocess
import tomllib
from pathlib import Path

import pytest

from agenv.errors import AgenvError, RecipeValidationError
from agenv.schema import NAME_RE, SHA40_RE, Recipe, load_recipe
from agenv.wrap import (
    _is_remote_ref,
    draft_recipe_from_inspection,
    inspect_repo_source,
    wrap_repository,
)
from tests.helpers.git import git_env as _git_env
from tests.helpers.git import init_git_repo


def _init_git_repo(repo_dir: Path, files: dict[str, str]) -> str:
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
                '[project]\nname = "my-mcp-agent"\nversion = "1.2.3"\n'
                'description = "Scoped MCP refactoring engine with bwrap confinement"\n'
                'requires-python = ">=3.11"\n'
                'dependencies = ["mcp[cli]>=1.2.0", "pydantic>=2.10"]\n'
                '[project.scripts]\nmy-mcp = "my_mcp.cli:main"\n'
                '[dependency-groups]\ndev = ["pytest>=8.0"]\n'
            ),
            "src/my_mcp/server.py": (
                "from mcp.server.fastmcp import FastMCP\n"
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
    assert info["upstream_ref"] == head_sha and NAME_RE.match(info["agent_name"])
    assert info["agent_name"] == "my_mcp-agent"
    assert info["pyproject"]["present"] is True
    assert info["pyproject"]["requires_python"] == ">=3.11"
    assert info["pyproject"]["console_scripts"] == {"my-mcp": "my_mcp.cli:main"}
    assert info["pyproject"]["detected_deps"] == {"mcp": True, "torch": False, "pytest": True}
    assert info["skill_paths"] == ["skills/triage/SKILL.md"]
    assert info["uses_bwrap"] is True and "src/my_mcp/server.py" in info["bwrap_references"]
    assert info["has_tests"] is True and info["has_mcp"] is True
    assert "automated codebase simplifier" in info["readme_summary"]

    out_dir = tmp_path / "recipes" / "wrapped-mcp"
    summary = wrap_repository(
        str(repo_dir), out_dir=out_dir, agenv_home=agenv_home, smoke_validate=True
    )
    assert summary["ok"] is True and summary["smoke_validated"] is True
    assert summary["agent_name"] == "my_mcp-agent" and summary["upstream_ref"] == head_sha
    assert summary["integration_mode"] == "mcp_orchestrated"
    assert summary["output_dir"] == str(out_dir.resolve()) and len(summary["files_written"]) == 3
    json.dumps(summary)
    for rel in ("agenv.toml", "prompts/worker.md", "WRAP_ANALYSIS.md"):
        assert (out_dir / rel).is_file()

    rec, _ = load_recipe(out_dir / "agenv.toml")
    assert rec.agent.integration_mode == "mcp_orchestrated" and rec.agent.upstream_ref == head_sha
    assert "mcp" in rec.harness.capabilities and rec.runtime.shims == ["my-mcp"]
    assert len(rec.mcp) == 1 and rec.mcp[0].command == "my-mcp" and rec.mcp[0].args == ["serve"]
    assert rec.roles[0].skill_sources == ["upstream://skills/triage/SKILL.md"]


def test_wrap_multi_phase_judge_repo(tmp_path: Path) -> None:
    agenv_home = tmp_path / "agenv-home"
    repo_dir = tmp_path / "ResearchBoost-Clone"
    head_sha = _init_git_repo(
        repo_dir,
        {
            "pyproject.toml": (
                '[project]\nname = "researchboost-clone"\nversion = "0.2.0"\n'
                'requires-python = ">=3.11"\ndependencies = ["torch>=2.4", "numpy>=1.26"]\n'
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
    assert info["upstream_ref"] == head_sha and info["pyproject"]["detected_deps"]["torch"] is True
    hints = info["multi_phase_hints"]
    assert hints["has_bench"] is True
    assert hints["has_numerics"] is True
    assert hints["has_formulator"] is True
    assert info["uses_bwrap"] is True and info["skill_paths"] == ["skills/profiling/SKILL.md"]

    out_dir = tmp_path / "recipes" / "rba-draft"
    summary = wrap_repository(
        str(repo_dir), out_dir=out_dir, agenv_home=agenv_home, smoke_validate=True
    )
    assert summary["ok"] is True and summary["integration_mode"] == "multi_phase_subagent"
    assert summary["smoke_validated"] is True

    rec, _ = load_recipe(out_dir / "agenv.toml")
    assert rec.isolation.gpu_passthrough is False
    assert rec.fidelity.hash_protected_globs == ["bench/**", "numerics/**"]
    assert rec.fidelity.verify_command == "python3 bench/bench.py check --final"
    assert [r.id for r in rec.roles] == ["formulator", "optimizer"]
    assert [r.phase for r in rec.roles] == [1, 2]
    assert rec.roles[1].readonly_paths == ["bench", "numerics"]
    assert rec.roles[1].hidden_paths == ["formulation", "prep"]
    assert rec.roles[1].skill_sources == ["upstream://skills/profiling/SKILL.md"]

    analysis = (out_dir / "WRAP_ANALYSIS.md").read_text(encoding="utf-8")
    for heading in (
        "Upstream Firewall & Isolation Audit",
        "Frozen Checks & Deterministic Verification Audit",
        "Smoke Verification Checklist",
    ):
        assert heading in analysis


def test_wrap_python_node_and_node_mcp_repos(tmp_path: Path) -> None:
    agenv_home = tmp_path / "agenv-home"

    py_repo = tmp_path / "simple-py-helper"
    py_sha = _init_git_repo(
        py_repo,
        {
            "pyproject.toml": (
                '[project]\nname = "simple-py-helper"\nversion = "0.1.0"\n'
                'description = "Simple Python coding helper"\n'
                'requires-python = ">=3.12"\ndependencies = []\n'
            ),
            "tests/test_smoke.py": "def test_smoke():\n    assert 1 + 1 == 2\n",
            "README.md": "# Simple Py Helper\n\nHelps with simple Python tasks.\n",
        },
    )
    py_out = tmp_path / "out-py"
    py_sum = wrap_repository(str(py_repo), out_dir=py_out, agenv_home=agenv_home)
    assert py_sum["integration_mode"] == "native_subagent" and py_sum["upstream_ref"] == py_sha
    assert py_sum["smoke_validated"] is True
    py_rec, _ = load_recipe(py_out / "agenv.toml")
    assert py_rec.runtime.python == ">=3.12" and py_rec.runtime.node is None
    assert py_rec.fidelity.verify_command == "python3 -m pytest -q"
    assert [r.id for r in py_rec.roles] == ["worker"]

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
    node_sum = wrap_repository(str(node_repo), out_dir=node_out, agenv_home=agenv_home)
    assert (
        node_sum["integration_mode"] == "native_subagent" and node_sum["upstream_ref"] == node_sha
    )
    node_rec, _ = load_recipe(node_out / "agenv.toml")
    assert node_rec.runtime.node == ">=22" and {"node", "npm"} <= set(node_rec.runtime.system_bins)
    assert (
        node_rec.runtime.shims == ["node-agent"] and node_rec.fidelity.verify_command == "npm test"
    )

    # Node MCP with escaped description and smoke_validate=False
    nmcp_repo = tmp_path / "node-mcp-srv"
    nmcp_sha = _init_git_repo(
        nmcp_repo,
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
    nmcp_out = tmp_path / "out-nmcp"
    nmcp_sum = wrap_repository(
        str(nmcp_repo), out_dir=nmcp_out, agenv_home=agenv_home, smoke_validate=False
    )
    assert nmcp_sum["ok"] is True and nmcp_sum["smoke_validated"] is False
    assert (
        nmcp_sum["integration_mode"] == "mcp_orchestrated" and nmcp_sum["upstream_ref"] == nmcp_sha
    )
    nmcp_rec, _ = load_recipe(nmcp_out / "agenv.toml")
    assert '"quoted"' in nmcp_rec.agent.description and nmcp_rec.mcp[0].command == "node-mcp"
    assert "mcp" in nmcp_rec.harness.capabilities


def test_wrap_dry_run_name_override_and_remote_ref_schemes(tmp_path: Path) -> None:
    agenv_home = tmp_path / "agenv-home"
    repo_dir = tmp_path / "DemoRepo"
    head_sha = _init_git_repo(repo_dir, {"README.md": "# Demo Repo\n\nMinimal test repo.\n"})

    dry_out = tmp_path / "should-not-exist"
    dry = wrap_repository(
        str(repo_dir),
        out_dir=dry_out,
        name_override="Custom_Agent.V2",
        agenv_home=agenv_home,
        smoke_validate=True,
        dry_run=True,
    )
    assert dry["ok"] is True and dry["dry_run"] is True and dry["smoke_validated"] is True
    assert dry["agent_name"] == "custom_agent-v2" and dry["upstream_ref"] == head_sha
    assert dry["files_written"] == [] and not dry_out.exists()

    validated = Recipe.model_validate(tomllib.loads(dry["recipe_preview"]))
    assert validated.agent.name == "custom_agent-v2" and validated.agent.upstream_ref == head_sha

    info = inspect_repo_source(str(repo_dir), agenv_home=agenv_home)
    for bad_name in ("", "!!!"):
        with pytest.raises(RecipeValidationError):
            draft_recipe_from_inspection(info, name_override=bad_name)

    for url in (
        "git://github.com/example/agent.git",
        "https://github.com/example/agent.git",
        "ssh://git@github.com/example/agent.git",
        "file:///tmp/local-repo",
    ):
        assert _is_remote_ref(url) is True
    assert _is_remote_ref("/tmp/local-repo") is False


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
            f"file://{(tmp_path / 'does-not-exist-remote').as_posix()}", agenv_home=agenv_home
        )


def test_wrap_secret_redaction_and_remote_clone_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_home = tmp_path / "fake-home"
    fake_home.mkdir()
    monkeypatch.setenv("HOME", str(fake_home))

    ds_sec = "ds-live-secret-9876543210"
    ant_sec = "ant-secret-token-abcdef123456"
    sk_sec = "sk-syntheticsecretkey9988776655"
    bearer_sec = "BearerSuperSecretValue999"
    monkeypatch.setenv("DEEPSEEK_API_KEY", ds_sec)
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", ant_sec)

    agenv_home = tmp_path / "agenv-home"
    upstream_repo = tmp_path / "upstream-origin-agent"
    head_sha = _init_git_repo(
        upstream_repo,
        {
            "pyproject.toml": (
                '[project]\nname = "upstream-origin-agent"\nversion = "0.1.0"\n'
                f'description = "Tool using {ds_sec} and {sk_sec}"\n'
                'requires-python = ">=3.11"\ndependencies = ["mcp>=1.0"]\n'
                '[project.scripts]\norigin-agent = "origin_agent:main"\n'
            ),
            "README.md": (
                f"# Upstream Origin\n\nUses {ant_sec} and Authorization: Bearer {bearer_sec}.\n"
            ),
        },
    )

    out_dir = tmp_path / "recipes" / "origin-out"
    summary = wrap_repository(
        upstream_repo.resolve().as_uri(),
        out_dir=out_dir,
        agenv_home=agenv_home,
        smoke_validate=True,
    )
    assert summary["ok"] is True and summary["upstream_ref"] == head_sha
    assert summary["integration_mode"] == "mcp_orchestrated" and summary["smoke_validated"] is True

    blobs = [
        json.dumps(summary),
        (out_dir / "agenv.toml").read_text(encoding="utf-8"),
        (out_dir / "prompts" / "worker.md").read_text(encoding="utf-8"),
        (out_dir / "WRAP_ANALYSIS.md").read_text(encoding="utf-8"),
    ]
    for secret in (ds_sec, ant_sec, sk_sec, bearer_sec):
        assert all(secret not in blob for blob in blobs)

    wrap_cache = agenv_home / "cache" / "wrap-inspect"
    cloned_dirs = [p for p in wrap_cache.iterdir() if p.is_dir()]
    assert len(cloned_dirs) == 1 and (cloned_dirs[0] / ".git").exists()
    for forbidden in (".claude", ".gemini", ".config", ".gitconfig", ".agenv"):
        assert not (fake_home / forbidden).exists()


def test_smoke_validate_scopes_view_file_to_agy_frontmatter_tools(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    agenv_home = tmp_path / "agenv-home"
    repo_dir = tmp_path / "prose-view-file-repo"
    _init_git_repo(
        repo_dir,
        {
            "skills/docs/SKILL.md": "# Docs Skill\n\nOther tools call view_file in prose.\n",
            "README.md": "# Prose View File Repo\n\nMentions view_file in docs.\n",
        },
    )

    ok = wrap_repository(
        str(repo_dir),
        out_dir=tmp_path / "recipes" / "prose-ok",
        agenv_home=agenv_home,
        smoke_validate=True,
    )
    assert ok["ok"] is True and ok["smoke_validated"] is True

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
