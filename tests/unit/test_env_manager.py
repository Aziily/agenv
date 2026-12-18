"""Unit tests for agenv.store and agenv.env_manager (offline, zero host pollution)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

from agenv.env_manager import (
    check_system_bins,
    create_env,
    inspect_env,
    list_envs,
    remove_env,
    resolve_installed_env_paths,
    resolve_recipe_env_paths,
)
from agenv.errors import AgenvError, MissingDependencyError, RecipeValidationError
from agenv.schema import AgentMeta, LineageSpec, Recipe
from agenv.store import _REMOTE_PREFIXES, fetch_upstream
from tests.helpers.git import git as _git_helper


def _git(args: list[str], cwd: Path) -> str:
    return _git_helper(cwd, *args).stdout.strip()


def _build_wheel(dest_dir: Path, marker: str) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    wheel = dest_dir / "demo_tool-0.1.0-py3-none-any.whl"
    di = "demo_tool-0.1.0.dist-info"
    files = {
        "demo_tool/__init__.py": (
            "import json, os, sys\ndef main():\n    print(json.dumps({"
            f"'marker': {marker!r}, 'args': sys.argv[1:], "
            "'venv': os.path.realpath(os.environ.get('VIRTUAL_ENV', '')), "
            "'xdg': os.environ.get('XDG_CACHE_HOME', '')}))\n"
        ),
        f"{di}/METADATA": "Metadata-Version: 2.1\nName: demo-tool\nVersion: 0.1.0\n",
        f"{di}/WHEEL": (
            "Wheel-Version: 1.0\nGenerator: t\nRoot-Is-Purelib: true\nTag: py3-none-any\n"
        ),
        f"{di}/entry_points.txt": "[console_scripts]\ndemo-tool = demo_tool:main\n",
    }
    files[f"{di}/RECORD"] = "\n".join([*(f"{n},," for n in files), f"{di}/RECORD,,"]) + "\n"
    with zipfile.ZipFile(wheel, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for k, v in files.items():
            zf.writestr(k, v)
    return wheel


def _create_upstream_repo(tmp_path: Path) -> tuple[Path, str, str]:
    repo = tmp_path / "upstream-repo"
    repo.mkdir()
    _git(["init", "-b", "main"], cwd=repo)
    _git(["config", "user.name", "T"], cwd=repo)
    _git(["config", "user.email", "t@local"], cwd=repo)
    (repo / "VERSION").write_text("1.0.0\n", encoding="utf-8")
    _build_wheel(repo / "dist", marker="commit-1")
    _git(["add", "."], cwd=repo)
    _git(["commit", "-m", "c1"], cwd=repo)
    sha1 = _git(["rev-parse", "HEAD"], cwd=repo)

    (repo / "VERSION").write_text("2.0.0\n", encoding="utf-8")
    _git(["add", "."], cwd=repo)
    _git(["commit", "-m", "c2"], cwd=repo)
    sha2 = _git(["rev-parse", "HEAD"], cwd=repo)
    return repo, sha1, sha2


def _write_recipe(
    path: Path,
    *,
    name: str = "demo-agent",
    upstream_repo: str = "",
    upstream_ref: str = "",
    system_bins: list[str] | None = None,
    install_steps: list[str] | None = None,
    shims: list[str] | None = None,
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f'schema_version = "1.0"\n[agent]\nname = "{name}"\nversion = "0.1.0"\ndescription = "d"\n'
        f'upstream_repo = "{upstream_repo}"\nupstream_ref = "{upstream_ref}"\n'
        f"[runtime]\nsystem_bins = {json.dumps(system_bins or ['git'])}\n"
        f"install_steps = {json.dumps(install_steps or [])}\nshims = {json.dumps(shims or [])}\n",
        encoding="utf-8",
    )
    return path


def test_create_inspect_list_remove_env_with_wheel_and_node_shims(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "agenv-home"
    secret = "sk-secret-env-manager-test-999999"
    monkeypatch.setenv("DEEPSEEK_API_KEY", secret)

    repo, sha1, _ = _create_upstream_repo(tmp_path)
    rpath = _write_recipe(
        tmp_path / "recipes" / "demo-agent" / "agenv.toml",
        upstream_repo=str(repo),
        upstream_ref=sha1,
        system_bins=["git", "uv"],
        install_steps=[
            "uv venv .venv",
            "uv pip install --no-deps {store_dir}/dist/demo_tool-0.1.0-py3-none-any.whl",
        ],
        shims=["demo-tool"],
    )
    meta = create_env(rpath, agenv_home=home)
    assert (
        meta.name == "demo-agent"
        and _git(["rev-parse", "HEAD"], cwd=Path(meta.store_dir or "")) == sha1
    )
    assert secret not in (Path(meta.env_dir) / "env.json").read_text(encoding="utf-8")

    # Execute shim with shims_dir on PATH -> zero recursion & isolated venv/cache
    shim = Path(meta.shims_dir) / "demo-tool"
    proc = subprocess.run(
        [str(shim), "--alpha", "42"],
        env={**os.environ, "PATH": f"{meta.shims_dir}{os.pathsep}{os.environ.get('PATH', '')}"},
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc.stdout)
    assert out["marker"] == "commit-1" and out["args"] == ["--alpha", "42"]
    assert out["venv"] == os.path.realpath(meta.venv_dir or "")
    assert out["xdg"] == str(home / "cache")

    assert [e.name for e in list_envs(home)] == ["demo-agent"]
    assert inspect_env("demo-agent", home).model_dump() == meta.model_dump()
    with pytest.raises(AgenvError, match="already exists"):
        create_env(rpath, agenv_home=home, force=False)

    # remove_env handles 0555/0444 read-only subdirs cleanly
    ro_dir = Path(meta.env_dir) / "locked"
    ro_dir.mkdir()
    (ro_dir / "f.txt").write_text("ro\n", encoding="utf-8")
    (ro_dir / "f.txt").chmod(0o444)
    ro_dir.chmod(0o555)
    assert remove_env("demo-agent", home)["removed"] is True and not Path(meta.env_dir).exists()

    # Local node_modules/.bin shim without upstream repo
    node_r = _write_recipe(
        tmp_path / "node-only" / "agenv.toml",
        name="node-only",
        install_steps=[
            "mkdir -p {env_dir}/node_modules/.bin",
            (
                "printf '#!/bin/sh\\necho NODE_OK:$1\\n' > {env_dir}/node_modules/.bin/nbin"
                " && chmod +x {env_dir}/node_modules/.bin/nbin"
            ),
        ],
        shims=["nbin"],
    )
    nmeta = create_env(node_r, agenv_home=home)
    assert (
        subprocess.run(
            [str(Path(nmeta.shims_dir) / "nbin"), "hi"], capture_output=True, text=True, check=True
        ).stdout.strip()
        == "NODE_OK:hi"
    )


def test_fetch_upstream_sha_verification_cache_reuse_and_bin_checks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert "git://" in _REMOTE_PREFIXES and "file://" in _REMOTE_PREFIXES
    check_system_bins(["git"])
    with pytest.raises(MissingDependencyError, match="missing-bin-999"):
        check_system_bins(["git", "missing-bin-999"])

    home = tmp_path / "agenv-home"
    repo, sha1, sha2 = _create_upstream_repo(tmp_path)

    # Missing SHA and spoofed branch named as 40-char SHA fail closed
    with pytest.raises(RecipeValidationError):
        fetch_upstream(
            Recipe(
                agent=AgentMeta(
                    name="bad", description="d", upstream_repo=str(repo), upstream_ref="0" * 40
                )
            ),
            agenv_home=home,
        )
    spoof = "f" * 40
    _git(["branch", spoof, sha2], cwd=repo)
    with pytest.raises(RecipeValidationError):
        fetch_upstream(
            Recipe(
                agent=AgentMeta(
                    name="spoof", description="d", upstream_repo=str(repo), upstream_ref=spoof
                )
            ),
            agenv_home=home,
        )

    # Valid fetch reuses cache even after source repo deleted, and detects tampered cache HEAD
    rec = Recipe(
        agent=AgentMeta(name="cached", description="d", upstream_repo=str(repo), upstream_ref=sha1)
    )
    cached = fetch_upstream(rec, agenv_home=home)
    assert cached is not None
    shutil.rmtree(repo)
    assert fetch_upstream(rec, agenv_home=home) == cached
    _git(["checkout", "--detach", sha2], cwd=cached)
    with pytest.raises(RecipeValidationError, match="SHA mismatch"):
        fetch_upstream(rec, agenv_home=home)

    # Failed install step cleans up and redacts secrets
    secret = "sk-fail-step-secret-1234567890"
    monkeypatch.setenv("DEEPSEEK_API_KEY", secret)
    bad_r = _write_recipe(
        tmp_path / "bad" / "agenv.toml",
        name="broken",
        install_steps=[f'echo "boom {secret}" >&2; exit 1'],
    )
    with pytest.raises(AgenvError) as exc:
        create_env(bad_r, agenv_home=home)
    assert secret not in str(exc.value) and not (home / "envs" / "broken").exists()


def test_resolve_env_paths_derivative_fallback_and_symlink_traversal_guards(tmp_path: Path) -> None:
    home = tmp_path / "agenv-home"
    deriv_rec = Recipe(
        schema_version="1.1",
        agent=AgentMeta(name="my-agent", description="d"),
        lineage=LineageSpec(kind="build", source="local", branch="custom"),
    )
    assert resolve_recipe_env_paths(deriv_rec, agenv_home=home) == (None, None)

    parent_meta = create_env(
        _write_recipe(tmp_path / "p" / "agenv.toml", name="my-agent"), agenv_home=home
    )
    assert resolve_recipe_env_paths(deriv_rec, agenv_home=home)[1] == Path(parent_meta.shims_dir)

    deriv_toml = tmp_path / "d" / "agenv.toml"
    deriv_toml.parent.mkdir()
    deriv_toml.write_text(
        'schema_version = "1.1"\n[agent]\nname = "my-agent"\ndescription = "d"\n'
        '[lineage]\nkind = "build"\nsource = "local"\nbranch = "custom"\n'
        '[runtime]\nsystem_bins = ["git"]\n',
        encoding="utf-8",
    )
    deriv_meta = create_env(deriv_toml, agenv_home=home)
    assert resolve_recipe_env_paths(deriv_rec, agenv_home=home)[1] == Path(deriv_meta.shims_dir)

    # Traversal & symlinked env.json rejected fail-closed
    evil_dir = home / "evil"
    evil_dir.mkdir(parents=True)
    evil_meta = evil_dir / "env.json"
    evil_meta.write_text(
        json.dumps({"store_dir": "/tmp/pwn", "shims_dir": "/tmp/pwn"}), encoding="utf-8"
    )
    for bad in ("../evil", str(evil_dir), "foo/../../evil"):
        assert resolve_installed_env_paths(bad, agenv_home=home) == (None, None)
    sym_env = home / "envs" / "sym-env"
    sym_env.mkdir(parents=True)
    (sym_env / "env.json").symlink_to(evil_meta)
    assert resolve_installed_env_paths("sym-env", agenv_home=home) == (None, None)
