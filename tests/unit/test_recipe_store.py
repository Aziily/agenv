"""Unit tests for decoupled remote/local recipe channel management (agenv.recipe_store)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from agenv.errors import RecipeValidationError
from agenv.lineage import (
    derive_recipe,
    discover_recipes,
    list_registry,
    load_workflow_playbook,
    resolve_coord,
    resolve_recipe_ref,
)
from agenv.paths import installed_recipes_dir
from agenv.recipe_store import (
    install_recipe,
    list_installed_recipes,
    parse_recipe_source,
    remove_installed_recipe,
)
from agenv.store import isolated_git_env, run_git

SAMPLE_SHA = "1111111111111111111111111111111111111111"


def _make_recipe_toml(
    *,
    name: str = "my-flow",
    version: str = "1.0.0",
    description: str = "Third-party workflow recipe",
    source_seg: str = "thirdparty",
    kind: str = "review",
    branch: str = "main",
    guide: str = "local://workflow.md",
    prompt_source: str = "local://prompts/worker.md",
    upstream_repo: str = "",
    upstream_ref: str = "",
) -> str:
    upstream_block = ""
    if upstream_repo:
        upstream_block += f'upstream_repo = "{upstream_repo}"\n'
    if upstream_ref:
        upstream_block += f'upstream_ref = "{upstream_ref}"\n'
    return (
        'schema_version = "1.1"\n\n'
        "[agent]\n"
        f'name = "{name}"\n'
        f'version = "{version}"\n'
        f'description = "{description}"\n'
        f"{upstream_block}"
        'integration_mode = "multi_phase_subagent"\n\n'
        "[lineage]\n"
        f'kind = "{kind}"\n'
        f'source = "{source_seg}"\n'
        f'branch = "{branch}"\n'
        'tier = "install_tested"\n\n'
        "[workflow]\n"
        f'guide = "{guide}"\n'
        'recommended_flow = ["worker", "verify"]\n'
        'notes = "Installed via recipe channel."\n\n'
        "[[roles]]\n"
        'id = "worker"\n'
        "phase = 1\n"
        "readonly = false\n"
        'description = "Primary worker role"\n'
        f'prompt_source = "{prompt_source}"\n'
    )


def _write_valid_recipe_dir(
    recipe_dir: Path,
    *,
    name: str = "my-flow",
    version: str = "1.0.0",
    guide_text: str = "# Flow Guide\nRun worker then verify.\n",
    prompt_text: str = "You are the installed worker.\n",
) -> Path:
    recipe_dir.mkdir(parents=True, exist_ok=True)
    (recipe_dir / "prompts").mkdir(parents=True, exist_ok=True)
    (recipe_dir / "agenv.toml").write_text(
        _make_recipe_toml(name=name, version=version),
        encoding="utf-8",
    )
    (recipe_dir / "workflow.md").write_text(guide_text, encoding="utf-8")
    (recipe_dir / "prompts" / "worker.md").write_text(prompt_text, encoding="utf-8")
    return recipe_dir


def _git_checked(
    args: list[str], *, cwd: Path, agenv_home: Path
) -> subprocess.CompletedProcess[str]:
    env = isolated_git_env(agenv_home)
    env["GIT_AUTHOR_NAME"] = "Test User"
    env["GIT_AUTHOR_EMAIL"] = "test@example.com"
    env["GIT_COMMITTER_NAME"] = "Test User"
    env["GIT_COMMITTER_EMAIL"] = "test@example.com"
    proc = run_git(args, cwd=cwd, env=env)
    assert proc.returncode == 0, f"git {args} failed: {proc.stderr or proc.stdout}"
    return proc


# ---------------------------------------------------------------------------
# 1. Path helper & parse_recipe_source
# ---------------------------------------------------------------------------


def test_installed_recipes_dir_path(tmp_path: Path) -> None:
    agenv_home = tmp_path / "agenv-home"
    assert installed_recipes_dir(agenv_home) == (agenv_home / "recipes" / "installed").resolve()


def test_parse_recipe_source_local_github_and_git_urls(tmp_path: Path) -> None:
    # Local directory
    local_dir = _write_valid_recipe_dir(tmp_path / "local-flow", name="local-flow")
    parsed_dir = parse_recipe_source(str(local_dir))
    assert parsed_dir.kind == "local"
    assert parsed_dir.local_path == local_dir.resolve()
    assert parsed_dir.subpath == ""
    assert parsed_dir.suggested_name == "local-flow"

    # Local agenv.toml file
    toml_file = local_dir / "agenv.toml"
    parsed_file = parse_recipe_source(str(toml_file))
    assert parsed_file.kind == "local"
    assert parsed_file.local_path == toml_file.resolve()
    assert parsed_file.subpath == ""
    assert parsed_file.suggested_name == "local-flow"

    # GitHub shorthand without subpath
    parsed_gh_root = parse_recipe_source("github:acme-org/agent-pack")
    assert parsed_gh_root.kind == "git"
    assert parsed_gh_root.url == "https://github.com/acme-org/agent-pack.git"
    assert parsed_gh_root.subpath == ""
    assert parsed_gh_root.suggested_name == "agent-pack"

    # GitHub shorthand with //sub/path
    parsed_gh_sub = parse_recipe_source("github:acme-org/agent-pack//recipes/foo")
    assert parsed_gh_sub.kind == "git"
    assert parsed_gh_sub.url == "https://github.com/acme-org/agent-pack.git"
    assert parsed_gh_sub.subpath == "recipes/foo"
    assert parsed_gh_sub.suggested_name == "foo"

    # HTTPS URL with //sub/path
    parsed_https = parse_recipe_source("https://example.com/team/repo.git//recipes/sub")
    assert parsed_https.kind == "git"
    assert parsed_https.url == "https://example.com/team/repo.git"
    assert parsed_https.subpath == "recipes/sub"
    assert parsed_https.suggested_name == "sub"

    # file:// URL with //sub/path
    parsed_file_url = parse_recipe_source("file:///tmp/my-repo//recipes/my-flow")
    assert parsed_file_url.kind == "git"
    assert parsed_file_url.url == "file:///tmp/my-repo"
    assert parsed_file_url.subpath == "recipes/my-flow"
    assert parsed_file_url.suggested_name == "my-flow"

    # ssh:// and git@ URLs with //sub/path
    parsed_ssh = parse_recipe_source("ssh://git@example.com/org/repo.git//packs/alpha")
    assert parsed_ssh.kind == "git"
    assert parsed_ssh.url == "ssh://git@example.com/org/repo.git"
    assert parsed_ssh.subpath == "packs/alpha"

    parsed_scp = parse_recipe_source("git@github.com:org/repo.git//packs/beta")
    assert parsed_scp.kind == "git"
    assert parsed_scp.url == "git@github.com:org/repo.git"
    assert parsed_scp.subpath == "packs/beta"
    assert parsed_scp.suggested_name == "beta"


@pytest.mark.parametrize(
    "bad_source",
    [
        "",
        "   ",
        "--upload-pack=evil",
        "github:owner/repo//../etc",
        "github:owner/repo//recipes/../../etc/passwd",
        "github:owner/repo///etc/passwd",
        "github:owner/repo//",
        "github:owner/repo//a\\b",
        "github:owner/repo/extra-without-double-slash",
        "https://github.com/owner/repo.git//../secret",
        "https://github.com/owner/repo.git///abs/path",
        "file:///tmp/repo//../etc",
        "file:///tmp/repo///etc/passwd",
        "file:////etc/passwd",
        "git@github.com:owner/repo.git//../escape",
        "git@-oProxyCommand=evil:owner/repo.git",
        "git@-evil.example.com:owner/repo.git",
        "git@:owner/repo.git",
        "ssh://-oProxyCommand=evil/owner/repo.git",
        "ssh://git@-oProxyCommand=evil/owner/repo.git",
        "ssh://git@-evil.example.com:22/owner/repo.git",
        "ssh://git@/owner/repo.git",
        "ftp://example.com/recipes/foo",
    ],
)
def test_parse_recipe_source_rejects_traversal_and_malformed(bad_source: str) -> None:
    with pytest.raises(RecipeValidationError):
        parse_recipe_source(bad_source)


# ---------------------------------------------------------------------------
# 2. Local directory & file:// Git repo installation with subpath + ref
# ---------------------------------------------------------------------------


def test_install_recipe_from_local_directory_and_toml_file(tmp_path: Path) -> None:
    agenv_home = tmp_path / "agenv-home"
    src_dir = _write_valid_recipe_dir(tmp_path / "src-local", name="local-kit", version="1.2.0")
    # Include a fake .git directory to ensure it is stripped during installation
    (src_dir / ".git").mkdir()
    (src_dir / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")

    record = install_recipe(str(src_dir), agenv_home=agenv_home)
    installed_dir = installed_recipes_dir(agenv_home) / "local-kit"
    assert record.name == "local-kit"
    assert record.coord == "review::thirdparty::local-kit::main"
    assert record.subpath == ""
    assert record.source_commit == ""
    assert record.recipe_path == str((installed_dir / "agenv.toml").resolve())
    assert (installed_dir / "agenv.toml").is_file()
    assert (installed_dir / "prompts" / "worker.md").is_file()
    assert not (installed_dir / ".git").exists()

    meta = json.loads((installed_dir / "source.json").read_text(encoding="utf-8"))
    assert meta["name"] == "local-kit"
    assert meta["coord"] == "review::thirdparty::local-kit::main"
    assert meta["recipe_path"] == record.recipe_path
    assert meta["installed_at"] == record.installed_at

    # Installing directly from agenv.toml with an explicit custom name alias
    alias_record = install_recipe(
        str(src_dir / "agenv.toml"),
        name="local-kit.v1",
        agenv_home=agenv_home,
    )
    assert alias_record.name == "local-kit.v1"
    assert (installed_recipes_dir(agenv_home) / "local-kit.v1" / "agenv.toml").is_file()


def test_install_recipe_from_file_git_repo_with_subpath_and_ref(tmp_path: Path) -> None:
    agenv_home = tmp_path / "agenv-home"
    repo_dir = tmp_path / "remote-pack"
    repo_dir.mkdir()

    _git_checked(["init", "-b", "main"], cwd=repo_dir, agenv_home=agenv_home)
    _write_valid_recipe_dir(
        repo_dir / "recipes" / "my-flow",
        name="my-flow",
        version="1.0.0",
        guide_text="# V1 Guide\nUse phase 1.\n",
        prompt_text="Worker v1 instructions.\n",
    )
    _git_checked(["add", "."], cwd=repo_dir, agenv_home=agenv_home)
    _git_checked(["commit", "-m", "Add my-flow v1"], cwd=repo_dir, agenv_home=agenv_home)
    sha_v1 = _git_checked(["rev-parse", "HEAD"], cwd=repo_dir, agenv_home=agenv_home).stdout.strip()

    # Second commit modifying recipe to v2
    _write_valid_recipe_dir(
        repo_dir / "recipes" / "my-flow",
        name="my-flow",
        version="2.0.0",
        guide_text="# V2 Guide\nUse phase 2.\n",
        prompt_text="Worker v2 instructions.\n",
    )
    _git_checked(["add", "."], cwd=repo_dir, agenv_home=agenv_home)
    _git_checked(["commit", "-m", "Upgrade my-flow to v2"], cwd=repo_dir, agenv_home=agenv_home)
    sha_v2 = _git_checked(["rev-parse", "HEAD"], cwd=repo_dir, agenv_home=agenv_home).stdout.strip()
    assert sha_v1 != sha_v2

    # Install pinned to sha_v1 using file:// URL + //recipes/my-flow subpath
    source_url = f"file://{repo_dir.resolve()}//recipes/my-flow"
    rec_v1 = install_recipe(source_url, ref=sha_v1, agenv_home=agenv_home)
    assert rec_v1.name == "my-flow"
    assert rec_v1.subpath == "recipes/my-flow"
    assert rec_v1.source_commit == sha_v1
    installed_dir = installed_recipes_dir(agenv_home) / "my-flow"
    assert "V1 Guide" in (installed_dir / "workflow.md").read_text(encoding="utf-8")
    assert not (installed_dir / ".git").exists()

    # Overwriting without force=True must fail closed
    with pytest.raises(RecipeValidationError, match="already installed"):
        install_recipe(source_url, ref=sha_v2, agenv_home=agenv_home)
    # Existing v1 installation must remain intact
    assert "V1 Guide" in (installed_dir / "workflow.md").read_text(encoding="utf-8")

    # Overwriting with force=True upgrades atomically to sha_v2
    rec_v2 = install_recipe(source_url, ref=sha_v2, force=True, agenv_home=agenv_home)
    assert rec_v2.source_commit == sha_v2
    assert "V2 Guide" in (installed_dir / "workflow.md").read_text(encoding="utf-8")
    meta = json.loads((installed_dir / "source.json").read_text(encoding="utf-8"))
    assert meta["source_commit"] == sha_v2


# ---------------------------------------------------------------------------
# 3. Fail-closed validation & security rejection tests
# ---------------------------------------------------------------------------


def test_install_recipe_rejects_invalid_toml_and_unpinned_remote_upstream(tmp_path: Path) -> None:
    agenv_home = tmp_path / "agenv-home"

    # Malformed TOML
    bad_syntax_dir = tmp_path / "bad-syntax"
    bad_syntax_dir.mkdir()
    (bad_syntax_dir / "agenv.toml").write_text("schema_version = [broken\n", encoding="utf-8")
    with pytest.raises(RecipeValidationError, match="Failed to parse TOML"):
        install_recipe(str(bad_syntax_dir), agenv_home=agenv_home)

    # Unpinned remote upstream_repo (missing 40-char SHA)
    unpinned_dir = tmp_path / "unpinned-remote"
    unpinned_dir.mkdir()
    (unpinned_dir / "agenv.toml").write_text(
        _make_recipe_toml(
            name="unpinned-agent",
            guide="inline://ok",
            prompt_source="inline://ok",
            upstream_repo="https://github.com/example/unpinned",
            upstream_ref="main",
        ),
        encoding="utf-8",
    )
    with pytest.raises(RecipeValidationError, match="40-char commit SHA"):
        install_recipe(str(unpinned_dir), agenv_home=agenv_home)

    # Pinned remote upstream_repo with 40-char SHA succeeds
    pinned_dir = tmp_path / "pinned-remote"
    pinned_dir.mkdir()
    (pinned_dir / "agenv.toml").write_text(
        _make_recipe_toml(
            name="pinned-agent",
            guide="inline://ok",
            prompt_source="inline://ok",
            upstream_repo="https://github.com/example/pinned",
            upstream_ref=SAMPLE_SHA,
        ),
        encoding="utf-8",
    )
    rec = install_recipe(str(pinned_dir), agenv_home=agenv_home)
    assert rec.name == "pinned-agent"

    # Ensure rejected recipes left nothing in installed_recipes_dir
    assert [r.name for r in list_installed_recipes(agenv_home=agenv_home)] == ["pinned-agent"]


def test_install_recipe_rejects_symlink_and_parent_dir_escapes(tmp_path: Path) -> None:
    agenv_home = tmp_path / "agenv-home"
    secret = tmp_path / "host-secret.txt"
    secret.write_text("TOP_SECRET\n", encoding="utf-8")

    # 1. Parent-dir traversal in local:// prompt_source
    parent_escape_dir = tmp_path / "parent-escape"
    parent_escape_dir.mkdir()
    (parent_escape_dir / "agenv.toml").write_text(
        _make_recipe_toml(
            name="parent-escape",
            guide="inline://ok",
            prompt_source="local://../host-secret.txt",
        ),
        encoding="utf-8",
    )
    with pytest.raises(RecipeValidationError, match="escapes recipe root"):
        install_recipe(str(parent_escape_dir), agenv_home=agenv_home)

    # 2. Parent-dir traversal in workflow.guide
    guide_escape_dir = tmp_path / "guide-escape"
    guide_escape_dir.mkdir()
    (guide_escape_dir / "agenv.toml").write_text(
        _make_recipe_toml(
            name="guide-escape",
            guide="local://../host-secret.txt",
            prompt_source="inline://ok",
        ),
        encoding="utf-8",
    )
    with pytest.raises(RecipeValidationError, match="escapes recipe root"):
        install_recipe(str(guide_escape_dir), agenv_home=agenv_home)

    # 3. Symlinked prompt escaping recipe root
    symlink_prompt_dir = _write_valid_recipe_dir(tmp_path / "symlink-prompt", name="sym-prompt")
    (symlink_prompt_dir / "prompts" / "worker.md").unlink()
    (symlink_prompt_dir / "prompts" / "worker.md").symlink_to(secret)
    with pytest.raises(RecipeValidationError, match="symlink escapes recipe root|Symlink escapes"):
        install_recipe(str(symlink_prompt_dir), agenv_home=agenv_home)

    # 4. Unreferenced stray symlink inside recipe directory escaping root
    stray_symlink_dir = _write_valid_recipe_dir(tmp_path / "stray-symlink", name="stray-sym")
    (stray_symlink_dir / "leak.txt").symlink_to(secret)
    with pytest.raises(RecipeValidationError, match="Symlink escapes recipe root"):
        install_recipe(str(stray_symlink_dir), agenv_home=agenv_home)

    # 5. Unsafe target names rejected
    valid_dir = _write_valid_recipe_dir(tmp_path / "valid-src", name="valid-src")
    for bad_name in ("../escape", "BadUpper", "a/b", "foo..bar", ".hidden", ""):
        with pytest.raises(RecipeValidationError):
            install_recipe(str(valid_dir), name=bad_name, agenv_home=agenv_home)

    assert list_installed_recipes(agenv_home=agenv_home) == []


# ---------------------------------------------------------------------------
# 4. Discovery, Playbook, Derivation, Listing & Safe Removal
# ---------------------------------------------------------------------------


def test_installed_recipe_discovery_playbook_and_removal(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agenv_home = tmp_path / "agenv-home"
    outside_cwd = tmp_path / "user-workspace"
    outside_cwd.mkdir()
    monkeypatch.chdir(outside_cwd)
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))

    src_dir = _write_valid_recipe_dir(
        tmp_path / "channel-src",
        name="ext-auditor",
        version="1.0.0",
        guide_text="# External Auditor Playbook\nInspect PR diff carefully.\n",
        prompt_text="Audit every changed line.\n",
    )
    record = install_recipe(str(src_dir), agenv_home=agenv_home)

    # list_installed_recipes finds the installed recipe
    installed = list_installed_recipes(agenv_home=agenv_home)
    assert [r.name for r in installed] == ["ext-auditor"]
    assert installed[0].coord == "review::thirdparty::ext-auditor::main"

    # discover_recipes() / list_registry() automatically includes installed recipe
    discovered = discover_recipes(agenv_home=agenv_home)
    coords = {e.coord for e in discovered}
    assert record.coord in coords
    assert len(discovered) == len(coords)
    assert any(e.coord == record.coord for e in list_registry(agenv_home=agenv_home))

    # resolve_coord() and resolve_recipe_ref() resolve by name and 4-part coord
    resolved_entry = resolve_coord("ext-auditor", agenv_home=agenv_home)
    assert resolved_entry.recipe_path == record.recipe_path
    assert resolve_recipe_ref("ext-auditor", agenv_home=agenv_home) == Path(record.recipe_path)
    assert resolve_recipe_ref(record.coord, agenv_home=agenv_home) == Path(record.recipe_path)

    # load_workflow_playbook() automatically loads the installed recipe + local:// guide
    playbook = load_workflow_playbook("ext-auditor", agenv_home=agenv_home)
    assert playbook["coord"] == record.coord
    assert playbook["agent_name"] == "ext-auditor"
    assert "External Auditor Playbook" in playbook["guide_text"]
    assert "Inspect PR diff carefully." in playbook["markdown"]

    # derive_recipe() can derive from an installed recipe seamlessly
    derived = derive_recipe(
        "ext-auditor",
        branch="strict-sec",
        overlay_notes="Extra security checks",
        agenv_home=agenv_home,
    )
    assert derived.parent_coord == record.coord
    assert Path(derived.recipe_path).is_file()

    # remove_installed_recipe() rejects traversal and removes cleanly without touching repo recipes
    repo_recipes_dir = Path(__file__).resolve().parents[2] / "recipes"
    repo_recipes_before = sorted(p.name for p in repo_recipes_dir.iterdir())
    for bad_name in ("../smoke-refactor", "a/b", "..", "nonexistent-recipe"):
        with pytest.raises(RecipeValidationError):
            remove_installed_recipe(bad_name, agenv_home=agenv_home)

    removed = remove_installed_recipe("ext-auditor", agenv_home=agenv_home)
    assert removed["ok"] is True
    assert removed["removed"] is True
    assert removed["name"] == "ext-auditor"
    assert removed["coord"] == record.coord
    assert not (installed_recipes_dir(agenv_home) / "ext-auditor").exists()
    assert list_installed_recipes(agenv_home=agenv_home) == []

    # Removed recipe is no longer discovered, while repo/bundled recipes remain untouched
    after_coords = {e.coord for e in discover_recipes(agenv_home=agenv_home)}
    assert record.coord not in after_coords
    assert "smoke::local::smoke-refactor::main" in after_coords
    assert sorted(p.name for p in repo_recipes_dir.iterdir()) == repo_recipes_before


def test_search_priority_and_missing_source_json_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agenv_home = tmp_path / "agenv-home"
    outside_cwd = tmp_path / "outside"
    outside_cwd.mkdir()
    monkeypatch.chdir(outside_cwd)
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))

    # Install recipe under custom alias name
    src_dir = _write_valid_recipe_dir(
        tmp_path / "src-priority",
        name="prio-agent",
        version="1.0.0",
        guide_text="# Installed Guide\nFrom installed channel.\n",
    )
    record = install_recipe(str(src_dir), name="prio-alias", agenv_home=agenv_home)
    assert resolve_recipe_ref("prio-alias", agenv_home=agenv_home) == Path(record.recipe_path)
    assert resolve_recipe_ref("prio-agent", agenv_home=agenv_home) == Path(record.recipe_path)

    # Manual $AGENV_HOME/recipes/<name> override takes precedence over installed/<name>
    override_dir = _write_valid_recipe_dir(
        agenv_home / "recipes" / "prio-agent",
        name="prio-agent",
        version="9.9.9",
        guide_text="# User Override Guide\nFrom AGENV_HOME/recipes.\n",
    )
    entries = [e for e in discover_recipes(agenv_home=agenv_home) if e.coord == record.coord]
    assert len(entries) == 1
    assert entries[0].recipe_path == str((override_dir / "agenv.toml").resolve())
    assert entries[0].version == "9.9.9"

    # Missing source.json in installed/<name> falls back gracefully to loading agenv.toml
    (installed_recipes_dir(agenv_home) / "prio-alias" / "source.json").unlink()
    listed = list_installed_recipes(agenv_home=agenv_home)
    assert len(listed) == 1
    assert listed[0].name == "prio-alias"
    assert listed[0].coord == record.coord
    assert listed[0].recipe_path == record.recipe_path


@pytest.mark.parametrize(
    ("cred_url", "secret", "expected_redacted"),
    [
        (
            "https://glpat-secretToken123456@gitlab.com/org/repo.git",
            "glpat-secretToken123456",
            "https://[REDACTED]@gitlab.com/org/repo.git",
        ),
        (
            "https://:emptyUserSecret987@example.com/org/repo.git",
            "emptyUserSecret987",
            "https://:[REDACTED]@example.com/org/repo.git",
        ),
        (
            "https://oauth2:passSecret654@example.com/org/repo.git",
            "passSecret654",
            "https://oauth2:[REDACTED]@example.com/org/repo.git",
        ),
        (
            "git://bot:gitSecret321@git.example.com/org/repo.git",
            "gitSecret321",
            "git://bot:[REDACTED]@git.example.com/org/repo.git",
        ),
    ],
)
def test_install_recipe_redacts_all_git_url_credentials_in_record_and_source_json(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    cred_url: str,
    secret: str,
    expected_redacted: str,
) -> None:
    agenv_home = tmp_path / "agenv-home"
    repo_dir = tmp_path / "local-git-origin"
    repo_dir.mkdir()
    _git_checked(["init", "-b", "main"], cwd=repo_dir, agenv_home=agenv_home)
    _write_valid_recipe_dir(repo_dir, name="cred-flow", version="1.0.0")
    _git_checked(["add", "."], cwd=repo_dir, agenv_home=agenv_home)
    _git_checked(["commit", "-m", "init"], cwd=repo_dir, agenv_home=agenv_home)

    real_run_git = run_git
    local_file_url = f"file://{repo_dir.resolve()}"

    def _redirect_clone(args: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        rewritten = [local_file_url if arg == cred_url else arg for arg in args]
        return real_run_git(rewritten, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr("agenv.recipe_store.run_git", _redirect_clone)

    rec = install_recipe(cred_url, name="cred-flow", agenv_home=agenv_home)
    assert secret not in rec.source
    assert rec.source == expected_redacted

    source_json_path = installed_recipes_dir(agenv_home) / "cred-flow" / "source.json"
    raw_source_json = source_json_path.read_text(encoding="utf-8")
    assert secret not in raw_source_json
    meta = json.loads(raw_source_json)
    assert meta["source"] == expected_redacted


def test_install_recipe_force_replaces_symlink_without_dereferencing_recipe_path(
    tmp_path: Path,
) -> None:
    agenv_home = tmp_path / "agenv-home"
    installed_root = installed_recipes_dir(agenv_home).resolve()
    installed_root.mkdir(parents=True, exist_ok=True)

    outside_decoy = tmp_path / "outside-decoy"
    outside_decoy.mkdir()
    decoy_marker = outside_decoy / "keep.txt"
    decoy_marker.write_text("DO_NOT_DELETE\n", encoding="utf-8")

    # Pre-existing symlink at installed_recipes_dir / "demo" pointing outside
    existing_link = installed_root / "demo"
    existing_link.symlink_to(outside_decoy)

    src_dir = _write_valid_recipe_dir(tmp_path / "src-demo", name="demo", version="1.0.0")
    rec = install_recipe(str(src_dir), name="demo", force=True, agenv_home=agenv_home)

    expected_recipe_path = str(installed_root / "demo" / "agenv.toml")
    assert rec.recipe_path == expected_recipe_path
    assert str(outside_decoy) not in rec.recipe_path

    installed_dir = installed_root / "demo"
    assert installed_dir.is_dir() and not installed_dir.is_symlink()
    assert (installed_dir / "agenv.toml").is_file()

    meta = json.loads((installed_dir / "source.json").read_text(encoding="utf-8"))
    assert meta["recipe_path"] == expected_recipe_path
    assert str(outside_decoy) not in meta["recipe_path"]

    # Outside decoy directory was unlinked as a symlink, never deleted.
    assert decoy_marker.read_text(encoding="utf-8") == "DO_NOT_DELETE\n"

