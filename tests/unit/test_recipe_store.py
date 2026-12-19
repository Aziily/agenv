"""Unit tests for decoupled remote/local recipe channel management (agpkg.recipe_store)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from agpkg.errors import RecipeValidationError
from agpkg.lineage import (
    derive_recipe,
    discover_recipes,
    list_registry,
    load_workflow_playbook,
    resolve_coord,
    resolve_recipe_ref,
)
from agpkg.paths import installed_recipes_dir
from agpkg.recipe_store import (
    install_recipe,
    list_installed_recipes,
    parse_recipe_source,
    remove_installed_recipe,
)
from agpkg.store import isolated_git_env, run_git

SAMPLE_SHA = "1111111111111111111111111111111111111111"


def _make_recipe_toml(
    *,
    name: str = "my-flow",
    version: str = "1.0.0",
    guide: str = "local://workflow.md",
    prompt_source: str = "local://prompts/worker.md",
    upstream_repo: str = "",
    upstream_ref: str = "",
) -> str:
    up = (f'upstream_repo = "{upstream_repo}"\n' if upstream_repo else "") + (
        f'upstream_ref = "{upstream_ref}"\n' if upstream_ref else ""
    )
    return (
        f'schema_version = "1.1"\n[agent]\nname = "{name}"\nversion = "{version}"\n'
        f'description = "Third-party"\n{up}[lineage]\nkind = "review"\nsource = "thirdparty"\n'
        f'branch = "main"\ntier = "install_tested"\n[workflow]\nguide = "{guide}"\n'
        'recommended_flow = ["worker", "verify"]\n[[roles]]\nid = "worker"\n'
        f'prompt_source = "{prompt_source}"\n'
    )


def _write_valid_recipe(
    recipe_dir: Path,
    *,
    name: str = "my-flow",
    version: str = "1.0.0",
    guide_text: str = "# Guide\n",
) -> Path:
    (recipe_dir / "prompts").mkdir(parents=True, exist_ok=True)
    (recipe_dir / "agpkg.toml").write_text(
        _make_recipe_toml(name=name, version=version), encoding="utf-8"
    )
    (recipe_dir / "workflow.md").write_text(guide_text, encoding="utf-8")
    (recipe_dir / "prompts" / "worker.md").write_text("Worker prompt.\n", encoding="utf-8")
    return recipe_dir


def _git_checked(
    args: list[str], *, cwd: Path, agpkg_home: Path
) -> subprocess.CompletedProcess[str]:
    env = {
        **isolated_git_env(agpkg_home),
        "GIT_AUTHOR_NAME": "T",
        "GIT_AUTHOR_EMAIL": "t@e.com",
        "GIT_COMMITTER_NAME": "T",
        "GIT_COMMITTER_EMAIL": "t@e.com",
    }
    proc = run_git(args, cwd=cwd, env=env)
    assert proc.returncode == 0, proc.stderr or proc.stdout
    return proc


def test_parse_recipe_source_valid_and_security_rejections(tmp_path: Path) -> None:
    assert (
        installed_recipes_dir(tmp_path / "h")
        == (tmp_path / "h" / "recipes" / "installed").resolve()
    )
    local_dir = _write_valid_recipe(tmp_path / "local-flow", name="local-flow")
    assert parse_recipe_source(str(local_dir)).kind == "local"
    assert parse_recipe_source(str(local_dir / "agpkg.toml")).suggested_name == "local-flow"

    gh = parse_recipe_source("github:acme/pack//recipes/foo")
    assert gh.url == "https://github.com/acme/pack.git" and gh.subpath == "recipes/foo"
    assert parse_recipe_source("https://example.com/t/r.git//recipes/sub").subpath == "recipes/sub"
    assert parse_recipe_source("file:///tmp/my-repo//recipes/f").suggested_name == "f"
    assert parse_recipe_source("git@github.com:org/repo.git//packs/beta").suggested_name == "beta"

    for bad in (
        "",
        "--upload-pack=evil",
        "github:o/r//../etc",
        "github:o/r///etc/passwd",
        "github:o/r/extra-no-double-slash",
        "file:///tmp/r//../etc",
        "git@-oProxyCommand=evil:o/r.git",
        "ssh://git@-evil.example.com:22/o/r.git",
        "ftp://example.com/r",
    ):
        with pytest.raises(RecipeValidationError):
            parse_recipe_source(bad)


def test_install_from_local_and_file_git_with_subpath_ref_and_force(tmp_path: Path) -> None:
    agpkg_home = tmp_path / "agpkg-home"
    src_dir = _write_valid_recipe(tmp_path / "src-local", name="local-kit", version="1.2.0")
    (src_dir / ".git").mkdir()
    (src_dir / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")

    rec = install_recipe(str(src_dir), agpkg_home=agpkg_home)
    inst = installed_recipes_dir(agpkg_home) / "local-kit"
    assert rec.coord == "review::thirdparty::local-kit::main" and not (inst / ".git").exists()
    assert (
        install_recipe(str(src_dir / "agpkg.toml"), name="local-kit.v1", agpkg_home=agpkg_home).name
        == "local-kit.v1"
    )

    # file:// git repo with //subpath + pinned commit SHA + force upgrade
    repo = tmp_path / "remote-pack"
    repo.mkdir()
    _git_checked(["init", "-b", "main"], cwd=repo, agpkg_home=agpkg_home)
    _write_valid_recipe(
        repo / "recipes" / "my-flow", name="my-flow", version="1.0.0", guide_text="# V1\n"
    )
    _git_checked(["add", "."], cwd=repo, agpkg_home=agpkg_home)
    _git_checked(["commit", "-m", "v1"], cwd=repo, agpkg_home=agpkg_home)
    sha1 = _git_checked(["rev-parse", "HEAD"], cwd=repo, agpkg_home=agpkg_home).stdout.strip()

    _write_valid_recipe(
        repo / "recipes" / "my-flow", name="my-flow", version="2.0.0", guide_text="# V2\n"
    )
    _git_checked(["add", "."], cwd=repo, agpkg_home=agpkg_home)
    _git_checked(["commit", "-m", "v2"], cwd=repo, agpkg_home=agpkg_home)
    sha2 = _git_checked(["rev-parse", "HEAD"], cwd=repo, agpkg_home=agpkg_home).stdout.strip()

    url = f"file://{repo.resolve()}//recipes/my-flow"
    r1 = install_recipe(url, ref=sha1, agpkg_home=agpkg_home)
    assert (
        r1.source_commit == sha1
        and "# V1" in (installed_recipes_dir(agpkg_home) / "my-flow" / "workflow.md").read_text()
    )
    with pytest.raises(RecipeValidationError, match="already installed"):
        install_recipe(url, ref=sha2, agpkg_home=agpkg_home)
    r2 = install_recipe(url, ref=sha2, force=True, agpkg_home=agpkg_home)
    assert (
        r2.source_commit == sha2
        and "# V2" in (installed_recipes_dir(agpkg_home) / "my-flow" / "workflow.md").read_text()
    )


def test_install_security_escapes_symlinks_invalid_toml_and_cred_redaction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    agpkg_home = tmp_path / "agpkg-home"
    secret = tmp_path / "host-secret.txt"
    secret.write_text("TOP_SECRET\n", encoding="utf-8")

    # Malformed TOML & unpinned remote upstream rejected
    bad_toml = tmp_path / "bad-toml"
    bad_toml.mkdir()
    (bad_toml / "agpkg.toml").write_text("schema_version = [broken\n", encoding="utf-8")
    with pytest.raises(RecipeValidationError, match="Failed to parse TOML"):
        install_recipe(str(bad_toml), agpkg_home=agpkg_home)

    unpinned = tmp_path / "unpinned"
    unpinned.mkdir()
    (unpinned / "agpkg.toml").write_text(
        _make_recipe_toml(
            name="u",
            guide="inline://ok",
            prompt_source="inline://ok",
            upstream_repo="https://github.com/a/b",
            upstream_ref="main",
        ),
        encoding="utf-8",
    )
    with pytest.raises(RecipeValidationError, match="40-char commit SHA"):
        install_recipe(str(unpinned), agpkg_home=agpkg_home)

    # Parent traversal & symlink escapes rejected; unsafe names rejected
    for label, prompt, guide in (
        ("p-esc", "local://../host-secret.txt", "inline://ok"),
        ("g-esc", "inline://ok", "local://../host-secret.txt"),
    ):
        d = tmp_path / label
        d.mkdir()
        (d / "agpkg.toml").write_text(
            _make_recipe_toml(name=label, guide=guide, prompt_source=prompt), encoding="utf-8"
        )
        with pytest.raises(RecipeValidationError, match="escapes recipe root"):
            install_recipe(str(d), agpkg_home=agpkg_home)

    sym_dir = _write_valid_recipe(tmp_path / "sym-dir", name="sym-dir")
    (sym_dir / "leak.txt").symlink_to(secret)
    with pytest.raises(RecipeValidationError, match="Symlink escapes recipe root"):
        install_recipe(str(sym_dir), agpkg_home=agpkg_home)

    valid_dir = _write_valid_recipe(tmp_path / "valid", name="valid")
    for bad_name in ("../escape", "BadUpper", "a/b", ".hidden", ""):
        with pytest.raises(RecipeValidationError):
            install_recipe(str(valid_dir), name=bad_name, agpkg_home=agpkg_home)

    # Force-replacing a pre-existing symlink unlinks symlink without deleting decoy target
    decoy = tmp_path / "decoy"
    decoy.mkdir()
    (decoy / "keep.txt").write_text("KEEP\n", encoding="utf-8")
    inst_root = installed_recipes_dir(agpkg_home).resolve()
    inst_root.mkdir(parents=True, exist_ok=True)
    (inst_root / "demo").symlink_to(decoy)
    rec = install_recipe(str(valid_dir), name="demo", force=True, agpkg_home=agpkg_home)
    assert str(decoy) not in rec.recipe_path and (decoy / "keep.txt").read_text() == "KEEP\n"

    # Git URL credential redaction in record & source.json
    repo = tmp_path / "origin"
    repo.mkdir()
    _git_checked(["init", "-b", "main"], cwd=repo, agpkg_home=agpkg_home)
    _write_valid_recipe(repo, name="cred-flow")
    _git_checked(["add", "."], cwd=repo, agpkg_home=agpkg_home)
    _git_checked(["commit", "-m", "init"], cwd=repo, agpkg_home=agpkg_home)

    real_run_git = run_git
    cred_url = "https://oauth2:passSecret654@example.com/org/repo.git"
    monkeypatch.setattr(
        "agpkg.recipe_store.run_git",
        lambda args, **kw: real_run_git(
            [f"file://{repo.resolve()}" if a == cred_url else a for a in args], **kw
        ),
    )
    crec = install_recipe(cred_url, name="cred-flow", agpkg_home=agpkg_home)
    assert (
        "passSecret654" not in crec.source
        and crec.source == "https://oauth2:[REDACTED]@example.com/org/repo.git"
    )
    assert "passSecret654" not in (inst_root / "cred-flow" / "source.json").read_text()


def test_discovery_priority_playbook_derive_fallback_and_removal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    agpkg_home = tmp_path / "agpkg-home"
    out_cwd = tmp_path / "cwd"
    out_cwd.mkdir()
    monkeypatch.chdir(out_cwd)
    monkeypatch.setenv("AGPKG_HOME", str(agpkg_home))

    src = _write_valid_recipe(
        tmp_path / "src", name="ext-auditor", guide_text="# External Playbook\n"
    )
    rec = install_recipe(str(src), agpkg_home=agpkg_home)
    assert any(e.coord == rec.coord for e in list_registry(agpkg_home=agpkg_home))
    assert resolve_coord("ext-auditor", agpkg_home=agpkg_home).recipe_path == rec.recipe_path
    assert resolve_recipe_ref(rec.coord, agpkg_home=agpkg_home) == Path(rec.recipe_path)
    assert (
        "External Playbook"
        in load_workflow_playbook("ext-auditor", agpkg_home=agpkg_home)["markdown"]
    )
    assert (
        derive_recipe("ext-auditor", branch="strict", agpkg_home=agpkg_home).parent_coord
        == rec.coord
    )

    # $AGPKG_HOME/recipes/<name> overrides installed/<name>; missing source.json falls back cleanly
    override = _write_valid_recipe(
        agpkg_home / "recipes" / "ext-auditor", name="ext-auditor", version="9.9.9"
    )
    matched = [e for e in discover_recipes(agpkg_home=agpkg_home) if e.coord == rec.coord]
    assert len(matched) == 1 and matched[0].recipe_path == str((override / "agpkg.toml").resolve())

    (installed_recipes_dir(agpkg_home) / "ext-auditor" / "source.json").unlink()
    assert [r.name for r in list_installed_recipes(agpkg_home=agpkg_home)] == ["ext-auditor"]

    for bad in ("../smoke-refactor", "a/b", "nonexistent"):
        with pytest.raises(RecipeValidationError):
            remove_installed_recipe(bad, agpkg_home=agpkg_home)
    assert remove_installed_recipe("ext-auditor", agpkg_home=agpkg_home)["removed"] is True
    assert list_installed_recipes(agpkg_home=agpkg_home) == []
