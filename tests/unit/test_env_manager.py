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
)
from agenv.errors import AgenvError, MissingDependencyError, RecipeValidationError
from agenv.schema import AgentMeta, Recipe
from agenv.store import fetch_upstream


def _git(args: list[str], cwd: Path) -> str:
    env = os.environ.copy()
    env["GIT_CONFIG_GLOBAL"] = os.devnull
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_TERMINAL_PROMPT"] = "0"
    proc = subprocess.run(
        [
            "git",
            "-c",
            "user.name=Agenv Test",
            "-c",
            "user.email=test@agenv.local",
            *args,
        ],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _build_pure_python_wheel(dest_dir: Path, marker: str) -> Path:
    """Create a tiny valid wheel with console_script 'demo-tool' using stdlib zipfile."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    wheel_path = dest_dir / "demo_tool-0.1.0-py3-none-any.whl"
    dist_info = "demo_tool-0.1.0.dist-info"

    module_code = f"""from __future__ import annotations
import json
import os
import sys

def main() -> None:
    payload = {{
        "marker": {marker!r},
        "args": sys.argv[1:],
        "sys_prefix": os.path.realpath(sys.prefix),
        "virtual_env": os.path.realpath(os.environ.get("VIRTUAL_ENV", "")),
        "agenv_env_dir": os.environ.get("AGENV_ENV_DIR", ""),
        "agenv_store_dir": os.environ.get("AGENV_STORE_DIR", ""),
        "xdg_cache_home": os.environ.get("XDG_CACHE_HOME", ""),
    }}
    print(json.dumps(payload))
"""

    metadata = (
        "Metadata-Version: 2.1\n"
        "Name: demo-tool\n"
        "Version: 0.1.0\n"
    )
    wheel_meta = (
        "Wheel-Version: 1.0\n"
        "Generator: agenv-test\n"
        "Root-Is-Purelib: true\n"
        "Tag: py3-none-any\n"
    )
    entry_points = "[console_scripts]\ndemo-tool = demo_tool:main\n"

    files = {
        "demo_tool/__init__.py": module_code,
        f"{dist_info}/METADATA": metadata,
        f"{dist_info}/WHEEL": wheel_meta,
        f"{dist_info}/entry_points.txt": entry_points,
    }
    record_lines = [f"{name},," for name in files]
    record_lines.append(f"{dist_info}/RECORD,,")
    files[f"{dist_info}/RECORD"] = "\n".join(record_lines) + "\n"

    with zipfile.ZipFile(wheel_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for arcname, content in files.items():
            zf.writestr(arcname, content)
    return wheel_path


def _create_temp_upstream_repo(tmp_path: Path) -> tuple[Path, str, str]:
    """Create a local git repo with two commits and return (repo_dir, sha1, sha2)."""
    repo_dir = tmp_path / "upstream-repo"
    repo_dir.mkdir()
    _git(["init", "-b", "main"], cwd=repo_dir)

    (repo_dir / "VERSION").write_text("1.0.0\n", encoding="utf-8")
    _build_pure_python_wheel(repo_dir / "dist", marker="commit-1")
    _git(["add", "."], cwd=repo_dir)
    _git(["commit", "-m", "commit 1"], cwd=repo_dir)
    sha1 = _git(["rev-parse", "HEAD"], cwd=repo_dir)

    (repo_dir / "VERSION").write_text("2.0.0\n", encoding="utf-8")
    (repo_dir / "COMMIT2_ONLY.txt").write_text("only in commit 2\n", encoding="utf-8")
    _build_pure_python_wheel(repo_dir / "dist", marker="commit-2")
    _git(["add", "."], cwd=repo_dir)
    _git(["commit", "-m", "commit 2"], cwd=repo_dir)
    sha2 = _git(["rev-parse", "HEAD"], cwd=repo_dir)

    assert sha1 != sha2
    return repo_dir, sha1, sha2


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
    bins = system_bins if system_bins is not None else ["git", "uv"]
    steps = install_steps if install_steps is not None else []
    shim_list = shims if shims is not None else []

    toml_content = (
        'schema_version = "1.0"\n\n'
        "[agent]\n"
        f'name = "{name}"\n'
        'version = "0.1.0"\n'
        'description = "Test demo agent"\n'
        f'upstream_repo = "{upstream_repo}"\n'
        f'upstream_ref = "{upstream_ref}"\n\n'
        "[runtime]\n"
        f"system_bins = {json.dumps(bins)}\n"
        f"install_steps = {json.dumps(steps)}\n"
        f"shims = {json.dumps(shim_list)}\n"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(toml_content, encoding="utf-8")
    return path


def test_create_inspect_list_remove_env_with_upstream_sha_and_shim(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agenv_home = tmp_path / "agenv-home"
    fake_secret = "sk-secret-env-manager-test-999999"
    monkeypatch.setenv("DEEPSEEK_API_KEY", fake_secret)

    repo_dir, sha1, _sha2 = _create_temp_upstream_repo(tmp_path)
    recipe_path = _write_recipe(
        tmp_path / "recipes" / "demo-agent" / "agenv.toml",
        name="demo-agent",
        upstream_repo=str(repo_dir),
        upstream_ref=sha1,
        system_bins=["git", "uv"],
        install_steps=[
            "uv venv .venv",
            "uv pip install --no-deps {store_dir}/dist/demo_tool-0.1.0-py3-none-any.whl",
        ],
        shims=["demo-tool"],
    )

    meta = create_env(recipe_path, agenv_home=agenv_home)

    expected_store = agenv_home / "store" / f"demo-agent-{sha1[:12]}"
    expected_env = agenv_home / "envs" / "demo-agent"
    assert meta.name == "demo-agent"
    assert meta.store_dir == str(expected_store)
    assert meta.env_dir == str(expected_env)
    assert meta.venv_dir == str(expected_env / ".venv")
    assert meta.shims == ["demo-tool"]

    # Upstream checkout must be pinned strictly to commit 1, not commit 2.
    assert (expected_store / "VERSION").read_text(encoding="utf-8").strip() == "1.0.0"
    assert not (expected_store / "COMMIT2_ONLY.txt").exists()
    assert _git(["rev-parse", "HEAD"], cwd=expected_store) == sha1

    # Persisted metadata and shim scripts must never contain secret values.
    env_json_text = (expected_env / "env.json").read_text(encoding="utf-8")
    shim_path = expected_env / "shims" / "demo-tool"
    shim_text = shim_path.read_text(encoding="utf-8")
    assert fake_secret not in env_json_text
    assert fake_secret not in shim_text
    assert os.access(shim_path, os.X_OK)

    # Execute shim (even with shims_dir on PATH to ensure zero recursion).
    run_env = os.environ.copy()
    run_env["PATH"] = f"{meta.shims_dir}{os.pathsep}{run_env.get('PATH', '')}"
    proc = subprocess.run(
        [str(shim_path), "--alpha", "42"],
        env=run_env,
        capture_output=True,
        text=True,
        check=True,
    )
    payload = json.loads(proc.stdout)
    assert payload["marker"] == "commit-1"
    assert payload["args"] == ["--alpha", "42"]
    assert payload["sys_prefix"] == os.path.realpath(meta.venv_dir or "")
    assert payload["virtual_env"] == os.path.realpath(meta.venv_dir or "")
    assert payload["agenv_env_dir"] == meta.env_dir
    assert payload["agenv_store_dir"] == meta.store_dir
    assert payload["xdg_cache_home"] == str(agenv_home / "cache")

    # list_envs & inspect_env
    listed = list_envs(agenv_home)
    assert [item.name for item in listed] == ["demo-agent"]
    inspected = inspect_env("demo-agent", agenv_home)
    assert inspected.model_dump() == meta.model_dump()

    # Duplicate create without force must fail; force=True must rebuild cleanly.
    with pytest.raises(AgenvError, match="already exists"):
        create_env(recipe_path, agenv_home=agenv_home, force=False)

    rebuilt = create_env(recipe_path, agenv_home=agenv_home, force=True)
    assert rebuilt.env_dir == meta.env_dir
    assert rebuilt.store_dir == meta.store_dir

    # remove_env cleans up environment directory.
    removed = remove_env("demo-agent", agenv_home)
    assert removed["removed"] is True
    assert removed["name"] == "demo-agent"
    assert not expected_env.exists()
    assert list_envs(agenv_home) == []

    with pytest.raises(AgenvError, match="not found"):
        inspect_env("demo-agent", agenv_home)
    with pytest.raises(AgenvError, match="not found"):
        remove_env("demo-agent", agenv_home)


def test_create_env_without_upstream_and_node_bin_shim(tmp_path: Path) -> None:
    agenv_home = tmp_path / "agenv-home"
    recipe_path = _write_recipe(
        tmp_path / "local-only" / "agenv.toml",
        name="local-only",
        upstream_repo="",
        upstream_ref="",
        system_bins=["git"],
        install_steps=[
            "mkdir -p {env_dir}/node_modules/.bin",
            (
                "cat <<'EOF' > {env_dir}/node_modules/.bin/node-helper\n"
                "#!/usr/bin/env bash\n"
                'printf "%s|%s|%s\\n" "$AGENV_ENV_DIR" "$XDG_CACHE_HOME" "$*"\n'
                "EOF\n"
                "chmod +x {env_dir}/node_modules/.bin/node-helper"
            ),
        ],
        shims=["node-helper"],
    )

    meta = create_env(recipe_path, agenv_home=agenv_home)
    assert meta.store_dir is None
    assert meta.venv_dir is None
    assert meta.shims == ["node-helper"]

    shim_path = Path(meta.shims_dir) / "node-helper"
    proc = subprocess.run(
        [str(shim_path), "hello", "world"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert proc.stdout.strip() == f"{meta.env_dir}|{agenv_home / 'cache'}|hello world"


def test_check_system_bins_missing_raises(tmp_path: Path) -> None:
    check_system_bins(["git"])

    with pytest.raises(MissingDependencyError) as exc_info:
        check_system_bins(
            ["git", "nonexistent-bin-alpha-999", "nonexistent-bin-beta-999"]
        )
    message = str(exc_info.value)
    assert "nonexistent-bin-alpha-999" in message
    assert "nonexistent-bin-beta-999" in message

    agenv_home = tmp_path / "agenv-home"
    recipe_path = _write_recipe(
        tmp_path / "missing-dep" / "agenv.toml",
        name="missing-dep",
        system_bins=["git", "definitely-missing-tool-404"],
    )
    with pytest.raises(MissingDependencyError, match="definitely-missing-tool-404"):
        create_env(recipe_path, agenv_home=agenv_home)
    assert not (agenv_home / "envs" / "missing-dep").exists()


def test_check_system_bins_reports_missing_binary() -> None:
    check_system_bins(["git"])
    with pytest.raises(MissingDependencyError, match="definitely-missing-bin-999"):
        check_system_bins(["git", "definitely-missing-bin-999"])


def test_fetch_upstream_mismatched_sha_raises(tmp_path: Path) -> None:
    agenv_home = tmp_path / "agenv-home"
    repo_dir, sha1, sha2 = _create_temp_upstream_repo(tmp_path)

    # 1. Non-existent 40-char SHA must fail with RecipeValidationError.
    missing_sha = "0" * 40
    recipe_missing = Recipe(
        agent=AgentMeta(
            name="bad-sha",
            description="Bad SHA test",
            upstream_repo=str(repo_dir),
            upstream_ref=missing_sha,
        )
    )
    with pytest.raises(RecipeValidationError):
        fetch_upstream(recipe_missing, agenv_home=agenv_home)
    assert list((agenv_home / "store").iterdir()) == []

    # 2. A branch disguised as a 40-char SHA pointing to a different commit must fail.
    fake_sha_branch = "f" * 40
    assert fake_sha_branch != sha2
    _git(["branch", fake_sha_branch, sha2], cwd=repo_dir)
    recipe_spoofed = Recipe(
        agent=AgentMeta(
            name="spoofed-sha",
            description="Spoofed branch test",
            upstream_repo=str(repo_dir),
            upstream_ref=fake_sha_branch,
        )
    )
    with pytest.raises(RecipeValidationError):
        fetch_upstream(recipe_spoofed, agenv_home=agenv_home)
    assert not (agenv_home / "store" / f"spoofed-sha-{fake_sha_branch[:12]}").exists()

    # 3. Tampered cached store dir whose HEAD no longer matches pinned SHA must fail.
    recipe_valid = Recipe(
        agent=AgentMeta(
            name="tamper-check",
            description="Tampered cache test",
            upstream_repo=str(repo_dir),
            upstream_ref=sha1,
        )
    )
    cached_dir = fetch_upstream(recipe_valid, agenv_home=agenv_home)
    assert cached_dir is not None
    _git(["checkout", "--detach", sha2], cwd=cached_dir)
    with pytest.raises(RecipeValidationError, match="SHA mismatch"):
        fetch_upstream(recipe_valid, agenv_home=agenv_home)


def test_fetch_upstream_reuses_cached_store_without_touching_host_gitconfig(
    tmp_path: Path,
) -> None:
    agenv_home = tmp_path / "agenv-home"
    host_gitconfig = Path.home() / ".gitconfig"
    gitconfig_before = host_gitconfig.stat().st_mtime_ns if host_gitconfig.exists() else None

    repo_dir, sha1, _sha2 = _create_temp_upstream_repo(tmp_path)
    recipe = Recipe(
        agent=AgentMeta(
            name="cached-agent",
            description="Cache reuse test",
            upstream_repo=str(repo_dir),
            upstream_ref=sha1,
        )
    )

    first = fetch_upstream(recipe, agenv_home=agenv_home)
    assert first is not None
    assert first == agenv_home / "store" / f"cached-agent-{sha1[:12]}"

    # Delete the source repo and re-run fetch_upstream to prove cached store reuse.
    shutil.rmtree(repo_dir)
    second = fetch_upstream(recipe, agenv_home=agenv_home)
    assert second == first

    gitconfig_after = host_gitconfig.stat().st_mtime_ns if host_gitconfig.exists() else None
    assert gitconfig_after == gitconfig_before


def test_create_env_cleans_up_on_failed_install_step_and_redacts_secrets(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agenv_home = tmp_path / "agenv-home"
    fake_secret = "sk-fail-step-secret-1234567890"
    monkeypatch.setenv("DEEPSEEK_API_KEY", fake_secret)

    recipe_path = _write_recipe(
        tmp_path / "broken" / "agenv.toml",
        name="broken-env",
        system_bins=["git"],
        install_steps=[f'echo "boom {fake_secret}" >&2; exit 1'],
    )

    with pytest.raises(AgenvError) as exc_info:
        create_env(recipe_path, agenv_home=agenv_home)

    assert fake_secret not in str(exc_info.value)
    assert "[REDACTED]" in str(exc_info.value)
    assert not (agenv_home / "envs" / "broken-env").exists()


def test_store_remote_prefixes_include_git_scheme_and_remove_env_handles_readonly(
    tmp_path: Path,
) -> None:
    from agenv.store import _REMOTE_PREFIXES

    assert "git://" in _REMOTE_PREFIXES
    assert "file://" in _REMOTE_PREFIXES

    agenv_home = tmp_path / "agenv-home"
    recipe_path = _write_recipe(
        tmp_path / "ro-env" / "agenv.toml",
        name="ro-env",
        system_bins=["git"],
    )
    meta = create_env(recipe_path, agenv_home=agenv_home)
    env_dir = Path(meta.env_dir)

    ro_dir = env_dir / "locked-dir"
    ro_dir.mkdir()
    ro_file = ro_dir / "locked.txt"
    ro_file.write_text("readonly\n", encoding="utf-8")
    ro_file.chmod(0o444)
    ro_dir.chmod(0o555)

    removed = remove_env("ro-env", agenv_home=agenv_home)
    assert removed["removed"] is True
    assert not env_dir.exists()


def test_resolve_recipe_env_paths_derivative_and_parent_fallback(tmp_path: Path) -> None:
    """resolve_recipe_env_paths checks derivative env first, then falls back to parent env."""
    from agenv.env_manager import resolve_recipe_env_paths
    from agenv.schema import AgentMeta, LineageSpec, Recipe

    agenv_home = tmp_path / "agenv-home"
    deriv_recipe = Recipe(
        schema_version="1.1",
        agent=AgentMeta(name="my-agent", description="Derivative recipe"),
        lineage=LineageSpec(kind="build", source="local", branch="custom"),
    )

    # Neither parent nor derivative installed -> (None, None)
    assert resolve_recipe_env_paths(deriv_recipe, agenv_home=agenv_home) == (None, None)

    # Only parent env installed -> falls back to parent env shims
    parent_toml = _write_recipe(
        tmp_path / "parent" / "agenv.toml",
        name="my-agent",
        system_bins=["git"],
    )
    parent_meta = create_env(parent_toml, agenv_home=agenv_home)
    store_p, shims_p = resolve_recipe_env_paths(deriv_recipe, agenv_home=agenv_home)
    assert store_p is None
    assert shims_p == Path(parent_meta.shims_dir)

    # Derivative env installed -> prefers derivative env over parent
    deriv_toml = tmp_path / "deriv" / "agenv.toml"
    deriv_toml.parent.mkdir(parents=True, exist_ok=True)
    deriv_toml.write_text(
        """\
schema_version = "1.1"

[agent]
name = "my-agent"
description = "Derivative env"

[lineage]
kind = "build"
source = "local"
branch = "custom"

[runtime]
system_bins = ["git"]
""",
        encoding="utf-8",
    )
    deriv_meta = create_env(deriv_toml, agenv_home=agenv_home)
    store_d, shims_d = resolve_recipe_env_paths(deriv_recipe, agenv_home=agenv_home)
    assert store_d is None
    assert shims_d == Path(deriv_meta.shims_dir)
    assert shims_d != shims_p


def test_resolve_installed_env_paths_rejects_traversal_and_symlink_env_json(
    tmp_path: Path,
) -> None:
    """Security P1 regression: invalid/traversing env names never read outside $AGENV_HOME/envs."""
    import json

    from agenv.env_manager import resolve_installed_env_paths

    agenv_home = tmp_path / "agenv-home"
    (agenv_home / "envs").mkdir(parents=True)

    # Plant an attacker-controlled env.json outside $AGENV_HOME/envs/
    evil_dir = agenv_home / "evil"
    evil_dir.mkdir(parents=True)
    evil_meta = evil_dir / "env.json"
    evil_meta.write_text(
        json.dumps({"store_dir": "/tmp/pwn-store", "shims_dir": "/tmp/pwn-shims"}),
        encoding="utf-8",
    )

    assert resolve_installed_env_paths("../evil", agenv_home=agenv_home) == (None, None)
    assert resolve_installed_env_paths(str(evil_dir), agenv_home=agenv_home) == (None, None)
    assert resolve_installed_env_paths("foo/../../evil", agenv_home=agenv_home) == (None, None)

    # Symlinked env.json inside a valid env name must also be rejected fail-closed.
    sym_env = agenv_home / "envs" / "sym-env"
    sym_env.mkdir(parents=True)
    (sym_env / "env.json").symlink_to(evil_meta)
    assert resolve_installed_env_paths("sym-env", agenv_home=agenv_home) == (None, None)



