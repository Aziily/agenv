"""Unit tests for agenv recipe self-authoring, SHA pinning, validation, and CLI."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from agenv.bootloader import init_harness
from agenv.cli import app
from agenv.errors import AgenvError, RecipeValidationError
from agenv.flow.html_compiler import (
    _extract_catalog_script_payload,
    compile_flow_html,
)
from agenv.flow.schema import AgentStep, FlowDocument, parse_flow_ref
from agenv.lineage import list_registry
from agenv.recipe_authoring import (
    CANONICAL_RECIPE_KINDS,
    _normalize_and_validate_repo_url,
    resolve_remote_head_sha,
    scaffold_recipe,
    validate_recipe_dir,
)
from agenv.schema import SHA40_RE, load_recipe
from agenv.store import isolated_git_env

runner = CliRunner()


def _init_temp_git_repo(repo_dir: Path) -> str:
    """Create a real local Git repository with a single commit and return its 40-char SHA."""
    repo_dir.mkdir(parents=True, exist_ok=True)
    env = isolated_git_env()
    env.update(
        {
            "GIT_AUTHOR_NAME": "Agenv Test",
            "GIT_AUTHOR_EMAIL": "agenv-test@example.com",
            "GIT_COMMITTER_NAME": "Agenv Test",
            "GIT_COMMITTER_EMAIL": "agenv-test@example.com",
        }
    )
    subprocess.run(["git", "init", "-b", "main"], cwd=repo_dir, env=env, check=True)
    (repo_dir / "README.md").write_text("# Sample Upstream Agent\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo_dir, env=env, check=True)
    subprocess.run(
        ["git", "commit", "-m", "initial commit"],
        cwd=repo_dir,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    sha = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=repo_dir,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    assert SHA40_RE.match(sha)
    return sha


def test_scaffold_local_atomic_readonly_and_validate(tmp_path: Path) -> None:
    out_dir = tmp_path / "sec-auditor"
    result = scaffold_recipe(
        "sec-auditor",
        kind="verify",
        description="Read-only security audit agent.",
        readonly=True,
        verify_command="pytest -q",
        out_dir=out_dir,
        agenv_home=tmp_path / "agenv-home",
    )

    assert result["ok"] is True
    assert result["coord"] == "verify::local::sec-auditor::main"
    assert result["tier"] == "experimental"
    assert result["readonly"] is True
    assert result["roles"] == ["sec-auditor"]
    assert result["upstream_repo"] == ""
    assert result["upstream_ref"] == ""
    assert result["warnings"] == []
    assert result["installed"] is False

    assert (out_dir / "agenv.toml").is_file()
    assert (out_dir / "workflow.md").is_file()
    assert (out_dir / "prompts" / "sec-auditor.md").is_file()

    recipe, _ = load_recipe(out_dir)
    assert recipe.schema_version == "1.1"
    assert recipe.agent.integration_mode == "native_subagent"
    assert recipe.lineage.tier == "experimental"
    assert recipe.lineage.source == "local"
    assert recipe.runtime.install_steps == []
    assert len(recipe.roles) == 1
    assert recipe.roles[0].readonly is True
    assert "file_write" not in recipe.roles[0].allowed_tools
    assert "file_write" not in recipe.harness.capabilities

    validation = validate_recipe_dir(out_dir, agenv_home=tmp_path / "agenv-home")
    assert validation["ok"] is True
    assert validation["coord"] == "verify::local::sec-auditor::main"
    assert validation["roles"] == ["sec-auditor"]
    assert validation["warnings"] == []
    assert validation["errors"] == []


def test_scaffold_local_multi_role_writable_workflow(tmp_path: Path) -> None:
    out_dir = tmp_path / "bug-squad"
    result = scaffold_recipe(
        "bug-squad",
        kind="build",
        roles=["triage", "fixer"],
        readonly=False,
        verify_command="pytest tests/unit -q",
        out_dir=out_dir,
        agenv_home=tmp_path / "agenv-home",
    )

    assert result["ok"] is True
    assert result["coord"] == "build::local::bug-squad::main"
    assert result["roles"] == ["triage", "fixer"]
    assert (out_dir / "prompts" / "triage.md").is_file()
    assert (out_dir / "prompts" / "fixer.md").is_file()

    recipe, _ = load_recipe(out_dir)
    assert recipe.agent.integration_mode == "multi_phase_subagent"
    assert [r.id for r in recipe.roles] == ["triage", "fixer"]
    assert [r.phase for r in recipe.roles] == [1, 2]
    assert all(r.readonly is False for r in recipe.roles)
    assert "file_write" in recipe.roles[0].allowed_tools
    assert recipe.isolation.readonly_paths == ["tests"]
    assert recipe.fidelity.hash_protected_globs == ["tests/**"]
    assert recipe.fidelity.verify_command == "pytest tests/unit -q"
    assert recipe.workflow.recommended_flow == ["freeze", "triage", "fixer", "verify"]


def test_scaffold_from_repo_real_local_git_sha_pinning(tmp_path: Path) -> None:
    upstream_parent = tmp_path / "OpenOrg_Labs"
    upstream_repo = upstream_parent / "cool-agent"
    head_sha = _init_temp_git_repo(upstream_repo)

    # Direct resolve_remote_head_sha against local git repo & file:// URI
    assert resolve_remote_head_sha(str(upstream_repo), ref="HEAD") == head_sha.lower()
    assert resolve_remote_head_sha(upstream_repo.as_uri(), ref="main") == head_sha.lower()

    out_dir = tmp_path / "recipes" / "cool-agent"
    result = scaffold_recipe(
        "cool-agent",
        kind="research",
        from_repo=str(upstream_repo),
        repo_ref="HEAD",
        out_dir=out_dir,
        agenv_home=tmp_path / "agenv-home",
    )

    assert result["ok"] is True
    assert result["upstream_ref"] == head_sha.lower()
    assert SHA40_RE.match(result["upstream_ref"])
    assert result["upstream_repo"] == str(upstream_repo.resolve())
    assert result["source"] == "openorg_labs"
    assert result["coord"] == "research::openorg_labs::cool-agent::main"
    assert result["tier"] == "experimental"

    recipe, _ = load_recipe(out_dir)
    assert recipe.agent.upstream_ref == head_sha.lower()
    assert recipe.lineage.tier == "experimental"
    assert "uv venv .venv --python 3.11" in recipe.runtime.install_steps
    assert "python" in recipe.runtime.shims


def test_github_shorthand_normalization_and_source_inference() -> None:
    norm_url, inferred_source = _normalize_and_validate_repo_url("github:OpenAutoCoder/Agentless")
    assert norm_url == "https://github.com/OpenAutoCoder/Agentless.git"
    assert inferred_source == "openautocoder"

    norm_https, src_https = _normalize_and_validate_repo_url(
        "https://github.com/NVlabs/Nanolize.git"
    )
    assert norm_https == "https://github.com/NVlabs/Nanolize.git"
    assert src_https == "nvlabs"

    norm_ssh, src_ssh = _normalize_and_validate_repo_url("git@github.com:My-Org/my-tool.git")
    assert norm_ssh == "git@github.com:My-Org/my-tool.git"
    assert src_ssh == "my-org"


def test_scaffold_install_roundtrip_registry_and_flow_html_catalog(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agenv_home = tmp_path / "agenv-home"
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))

    out_dir = tmp_path / "authored" / "perf-scout"
    result = scaffold_recipe(
        "perf-scout",
        kind="optimize",
        description="Profile hot loops and propose bounded optimizations.",
        readonly=True,
        out_dir=out_dir,
        install=True,
        agenv_home=agenv_home,
    )

    assert result["ok"] is True
    assert result["installed"] is True
    assert result["installed_record"] is not None
    assert result["installed_record"]["name"] == "perf-scout"

    # Immediately discoverable via list_registry()
    entries = list_registry(agenv_home=agenv_home)
    coords = {entry.coord for entry in entries}
    assert "optimize::local::perf-scout::main" in coords

    # Immediately embedded into compile_flow_html(...)'s #agenv-flow-catalog
    doc = FlowDocument(
        name="catalog-check",
        steps=[
            AgentStep(
                id="step-1",
                ref=parse_flow_ref("[agent] optimize::local::perf-scout::main"),
            )
        ],
    )
    html_text = compile_flow_html(doc)
    catalog_payload = _extract_catalog_script_payload(html_text)
    catalog_items = json.loads(catalog_payload)
    matched = [
        item for item in catalog_items if item["coord"] == "optimize::local::perf-scout::main"
    ]
    assert len(matched) == 1
    assert matched[0]["name"] == "perf-scout"
    assert matched[0]["kind"] == "optimize"
    assert matched[0]["roles"] == ["perf-scout"]


def test_toml_injection_safety_with_quotes_newlines_and_del_char(tmp_path: Path) -> None:
    tricky_desc = (
        'Line 1 "quoted" \\ path\x7fdel\n[agent]\nname = "pwned"\n[[roles]]\nid = "evil"'
    )
    tricky_verify = 'pytest -k "foo and not bar" && echo "ok\\done\x7f"'
    out_dir = tmp_path / "safe-toml"

    result = scaffold_recipe(
        "safe-toml",
        kind="build",
        description=tricky_desc,
        verify_command=tricky_verify,
        out_dir=out_dir,
        agenv_home=tmp_path / "agenv-home",
    )

    assert result["ok"] is True
    raw_toml = (out_dir / "agenv.toml").read_text(encoding="utf-8")
    assert "\x7f" not in raw_toml
    recipe, _ = load_recipe(out_dir)
    assert recipe.agent.name == "safe-toml"
    assert recipe.agent.description == tricky_desc
    assert recipe.fidelity.verify_command == tricky_verify
    assert recipe.role_ids() == ["safe-toml"]


@pytest.mark.parametrize(
    "bad_repo",
    [
        "",
        "   ",
        "--upload-pack=touch /tmp/pwn",
        "-oProxyCommand=id",
        "https://github.com/org/repo\ninjected",
        "https://github.com/org/repo with spaces",
        "ext::sh -c id",
        "ftp://example.com/repo.git",
        "github:only-one-segment",
        "github:owner/repo/extra",
        "git@-evilhost:owner/repo.git",
        "ssh://-evilhost/owner/repo.git",
        "ssh://-oProxyCommand=id@example.com/owner/repo.git",
        "https://-eviluser@example.com/owner/repo.git",
        "ssh://@example.com/owner/repo.git",
    ],
)
def test_option_injection_and_malformed_repo_url_rejected(bad_repo: str) -> None:
    with pytest.raises((RecipeValidationError, AgenvError)):
        resolve_remote_head_sha(bad_repo)


@pytest.mark.parametrize(
    "bad_ref",
    [
        "",
        "   ",
        "--upload-pack=id",
        "-f",
        "main\n--evil",
        "refs/heads/my branch",
    ],
)
def test_option_injection_in_ref_rejected(tmp_path: Path, bad_ref: str) -> None:
    repo_dir = tmp_path / "git-repo"
    _init_temp_git_repo(repo_dir)
    with pytest.raises(RecipeValidationError):
        resolve_remote_head_sha(str(repo_dir), ref=bad_ref)


def test_validate_recipe_dir_detects_missing_local_prompt_and_symlinks(tmp_path: Path) -> None:
    out_dir = tmp_path / "broken-agent"
    scaffold_recipe(
        "broken-agent",
        kind="build",
        out_dir=out_dir,
        agenv_home=tmp_path / "agenv-home",
    )

    # Remove local:// prompt file
    prompt_file = out_dir / "prompts" / "broken-agent.md"
    prompt_file.unlink()

    res_missing = validate_recipe_dir(out_dir)
    assert res_missing["ok"] is False
    assert res_missing["coord"] == "build::local::broken-agent::main"
    assert any("Local asset file not found" in err for err in res_missing["errors"])

    # Replace prompt with a symlink pointing outside recipe dir
    outside = tmp_path / "outside-secret.md"
    outside.write_text("outside content\n", encoding="utf-8")
    prompt_file.symlink_to(outside)

    res_symlink = validate_recipe_dir(out_dir)
    assert res_symlink["ok"] is False
    assert any("symlink" in err.lower() for err in res_symlink["errors"])


def test_validate_recipe_dir_warns_non_canonical_kind_without_failing(tmp_path: Path) -> None:
    assert CANONICAL_RECIPE_KINDS == ("plan", "build", "optimize", "verify", "research")
    out_dir = tmp_path / "custom-kind-agent"
    result = scaffold_recipe(
        "custom-kind-agent",
        kind="security",
        out_dir=out_dir,
        agenv_home=tmp_path / "agenv-home",
    )
    assert result["ok"] is True
    assert result["warnings"]
    assert "Non-canonical lineage.kind" in result["warnings"][0]

    val = validate_recipe_dir(out_dir)
    assert val["ok"] is True
    assert val["kind"] == "security"
    assert len(val["warnings"]) == 1
    assert val["errors"] == []


def test_scaffold_refuses_overwrite_without_force_and_refuses_symlink_out_dir(
    tmp_path: Path,
) -> None:
    out_dir = tmp_path / "no-clobber"
    scaffold_recipe("no-clobber", out_dir=out_dir, agenv_home=tmp_path / "agenv-home")

    with pytest.raises(RecipeValidationError, match="already exists"):
        scaffold_recipe("no-clobber", out_dir=out_dir, agenv_home=tmp_path / "agenv-home")

    # force=True succeeds
    overwritten = scaffold_recipe(
        "no-clobber",
        description="Updated description",
        out_dir=out_dir,
        force=True,
        agenv_home=tmp_path / "agenv-home",
    )
    assert overwritten["ok"] is True

    # Symlink out_dir is rejected (direct and via nonexistent/../sym collapse)
    real_dir = tmp_path / "real-target"
    real_dir.mkdir()
    sym_dir = tmp_path / "sym-out"
    sym_dir.symlink_to(real_dir)
    with pytest.raises(RecipeValidationError, match="symlink"):
        scaffold_recipe("sym-agent", out_dir=sym_dir, agenv_home=tmp_path / "agenv-home")

    bypass_out = tmp_path / "nonexistent" / ".." / "sym-out" / "evil"
    with pytest.raises(RecipeValidationError, match="symlink"):
        scaffold_recipe("sym-bypass", out_dir=bypass_out, agenv_home=tmp_path / "agenv-home")
    assert not (real_dir / "evil").exists()

    # validate_recipe_dir also rejects nonexistent/../<symlink> traversal
    valid_recipe_dir = real_dir / "legit"
    scaffold_recipe("legit", out_dir=valid_recipe_dir, agenv_home=tmp_path / "agenv-home")
    bypass_val = validate_recipe_dir(tmp_path / "nonexistent" / ".." / "sym-out" / "legit")
    assert bypass_val["ok"] is False
    assert any("symlink" in err.lower() for err in bypass_val["errors"])


def test_resolve_remote_head_sha_respects_explicit_agenv_home(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo_dir = tmp_path / "repo"
    head_sha = _init_temp_git_repo(repo_dir)
    custom_home = tmp_path / "custom-agenv-home"

    captured_env: dict[str, str] = {}
    orig_run = subprocess.run

    def _spy_run(*args, **kwargs):  # type: ignore[no-untyped-def]
        if isinstance(kwargs.get("env"), dict):
            captured_env.update(kwargs["env"])
        return orig_run(*args, **kwargs)

    monkeypatch.setattr("agenv.recipe_authoring.subprocess.run", _spy_run)
    sha = resolve_remote_head_sha(str(repo_dir), ref="HEAD", agenv_home=custom_home)
    assert sha == head_sha.lower()
    assert captured_env.get("GIT_TERMINAL_PROMPT") == "0"
    assert captured_env.get("XDG_CACHE_HOME") == str((custom_home / "cache").resolve())


def test_cli_recipe_new_and_validate_json_and_human(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agenv_home = tmp_path / "agenv-home"
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))

    # 1. CLI `agenv recipe new --json` with --readonly and --install
    out_ro = tmp_path / "cli-auditor"
    res_new_json = runner.invoke(
        app,
        [
            "recipe",
            "new",
            "cli-auditor",
            "--kind",
            "verify",
            "--readonly",
            "--description",
            "CLI read-only auditor",
            "--out",
            str(out_ro),
            "--install",
            "--json",
        ],
    )
    assert res_new_json.exit_code == 0, res_new_json.output
    payload = json.loads(res_new_json.stdout)
    assert payload["ok"] is True
    assert payload["coord"] == "verify::local::cli-auditor::main"
    assert payload["readonly"] is True
    assert payload["installed"] is True

    # 2. CLI `agenv recipe validate --json` (valid -> exit 0)
    res_val_json = runner.invoke(app, ["recipe", "validate", str(out_ro), "--json"])
    assert res_val_json.exit_code == 0, res_val_json.output
    val_payload = json.loads(res_val_json.stdout)
    assert val_payload["ok"] is True
    assert val_payload["name"] == "cli-auditor"
    assert val_payload["roles"] == ["cli-auditor"]

    # 3. CLI `agenv recipe new` human output with multi-role and --from-repo
    upstream = tmp_path / "vendor" / "sample-repo"
    head_sha = _init_temp_git_repo(upstream)
    out_multi = tmp_path / "cli-multi"
    res_new_human = runner.invoke(
        app,
        [
            "recipe",
            "new",
            "cli-multi",
            "--kind",
            "build",
            "--from-repo",
            str(upstream),
            "--role",
            "triage",
            "--role",
            "fixer",
            "--out",
            str(out_multi),
        ],
    )
    assert res_new_human.exit_code == 0, res_new_human.output
    assert "Scaffolded recipe 'cli-multi'" in res_new_human.stdout
    assert head_sha[:12] in res_new_human.stdout

    # 4. CLI `agenv recipe validate` human output (valid -> exit 0)
    res_val_human = runner.invoke(app, ["recipe", "validate", str(out_multi)])
    assert res_val_human.exit_code == 0, res_val_human.output
    assert "[OK]" in res_val_human.stdout
    assert "2 role(s)" in res_val_human.stdout

    # 5. CLI `agenv recipe validate` invalid recipe -> exit 1 (both JSON and human)
    (out_multi / "prompts" / "fixer.md").unlink()

    res_bad_json = runner.invoke(app, ["recipe", "validate", str(out_multi), "--json"])
    assert res_bad_json.exit_code == 1
    bad_payload = json.loads(res_bad_json.stdout)
    assert bad_payload["ok"] is False
    assert bad_payload["errors"]

    res_bad_human = runner.invoke(app, ["recipe", "validate", str(out_multi)])
    assert res_bad_human.exit_code == 1
    assert "[INVALID]" in res_bad_human.output

    # 6. CLI rejects option injection in --from-repo
    res_inject = runner.invoke(
        app,
        [
            "recipe",
            "new",
            "bad-opt",
            "--from-repo=--upload-pack=id",
            "--out",
            str(tmp_path / "bad-opt"),
            "--json",
        ],
    )
    assert res_inject.exit_code != 0
    inject_payload = json.loads(res_inject.stdout)
    assert inject_payload["ok"] is False


def test_bootloader_entry_skill_includes_authoring_workflow_and_stays_compact(
    tmp_path: Path,
) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    init_harness(proj, ["claude", "agy"], bootloader=True)

    for skill_path in (
        proj / ".claude" / "skills" / "agenv" / "SKILL.md",
        proj / ".agents" / "skills" / "agenv" / "SKILL.md",
    ):
        text = skill_path.read_text(encoding="utf-8")
        assert "### Authoring New Agent Envs & Composable Flows" in text
        assert "agenv recipe new" in text
        assert "agenv recipe validate" in text
        assert "agenv recipe add" in text
        assert "agenv env create" in text
        assert "agenv flow render" in text
        assert "agenv flow run" in text
        assert len(text.split()) < 200


def test_validate_recipe_dir_rejects_readonly_file_write_and_invalid_flow_tokens(
    tmp_path: Path,
) -> None:
    """Community recipe validator fails closed on readonly+file_write and unknown flow tokens."""
    out_dir = tmp_path / "bad-guards"
    scaffold_recipe(
        "bad-guards",
        kind="verify",
        readonly=True,
        out_dir=out_dir,
        agenv_home=tmp_path / "agenv-home",
    )
    toml_path = out_dir / "agenv.toml"
    original = toml_path.read_text(encoding="utf-8")

    # 1. readonly = true + "file_write" in allowed_tools must fail validation.
    mutated_ro = original.replace(
        'allowed_tools = ["file_read", "shell_exec", "search"]',
        'allowed_tools = ["file_read", "file_write", "search"]',
    )
    toml_path.write_text(mutated_ro, encoding="utf-8")
    res_ro = validate_recipe_dir(out_dir)
    assert res_ro["ok"] is False
    assert any("readonly = true" in err and "file_write" in err for err in res_ro["errors"])

    # 2. Unknown token in [workflow].recommended_flow must fail validation.
    mutated_flow = original.replace(
        'recommended_flow = ["bad-guards"]',
        'recommended_flow = ["freeze", "ghost_role", "verify"]',
    )
    toml_path.write_text(mutated_flow, encoding="utf-8")
    res_flow = validate_recipe_dir(out_dir)
    assert res_flow["ok"] is False
    assert any("recommended_flow" in err and "ghost_role" in err for err in res_flow["errors"])

    # 3. Valid freeze / declared role / verify tokens pass cleanly.
    valid_flow = original.replace(
        'recommended_flow = ["bad-guards"]',
        'recommended_flow = ["freeze", "bad-guards", "verify"]',
    )
    toml_path.write_text(valid_flow, encoding="utf-8")
    res_ok = validate_recipe_dir(out_dir)
    assert res_ok["ok"] is True, res_ok["errors"]

