"""Prototype repository wrapper (`agenv wrap`) for drafting validated Schema v1 recipes."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import tomllib
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from agenv.adapters.agy import AntigravityAdapter
from agenv.adapters.claude import ClaudeCodeAdapter
from agenv.errors import AgenvError, MissingDependencyError, RecipeValidationError
from agenv.paths import (
    ensure_agenv_layout,
    get_cache_dir,
    sanitize_json_value,
    write_redacted_text,
)
from agenv.redaction import redact_secrets
from agenv.schema import (
    NAME_RE,
    SHA40_RE,
    IntegrationMode,
    Recipe,
    RunState,
    load_recipe,
)

_REMOTE_PREFIXES = ("http://", "https://", "git@", "ssh://", "file://")
_SKIP_DIRS = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "node_modules",
        "__pycache__",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        "dist",
        "build",
        ".tox",
    }
)
_TEXT_EXTENSIONS = frozenset(
    {
        ".py",
        ".sh",
        ".bash",
        ".zsh",
        ".md",
        ".rst",
        ".txt",
        ".toml",
        ".json",
        ".yaml",
        ".yml",
        ".js",
        ".ts",
        ".mjs",
        ".cjs",
        ".jsx",
        ".tsx",
        ".cfg",
        ".ini",
    }
)
_MAX_SCAN_FILES = 500
_MAX_SCAN_BYTES = 256 * 1024

_DEP_NAME_RE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9_.-]*)")
_BWRAP_RE = re.compile(r"\b(?:bwrap|bubblewrap)\b", re.IGNORECASE)
_FORMULATOR_RE = re.compile(r"\bformulator\b", re.IGNORECASE)
_MCP_CODE_RE = re.compile(
    r"(?:\bFastMCP\b|\bmcp\.server\b|@modelcontextprotocol/|\bmcpServers\b|"
    r"\bfrom\s+mcp\b|\bimport\s+mcp\b)"
)
_TOML_BARE_KEY_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_NON_NAME_CHARS_RE = re.compile(r"[^a-z0-9_-]+")


def _is_remote_ref(repo_ref: str) -> bool:
    return repo_ref.strip().startswith(_REMOTE_PREFIXES)


def _isolated_git_env(agenv_home: Path | None = None) -> dict[str, str]:
    """Build a git subprocess environment isolated from host ~/.gitconfig and ~/.config."""
    cache_dir = get_cache_dir(agenv_home)
    xdg_config = cache_dir / "xdg-config"
    xdg_config.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["GIT_CONFIG_GLOBAL"] = os.devnull
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["XDG_CONFIG_HOME"] = str(xdg_config)
    env["XDG_CACHE_HOME"] = str(cache_dir)
    return env


def _run_git(
    args: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str],
) -> subprocess.CompletedProcess[str]:
    git_bin = shutil.which("git")
    if not git_bin:
        raise MissingDependencyError("Missing required system binary: git")
    return subprocess.run(
        [git_bin, *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def sanitize_agent_name(raw: str, *, fallback: str = "wrapped-agent") -> str:
    """Sanitize an arbitrary repository or package name to match schema NAME_RE."""
    cleaned = raw.strip().lower()
    if cleaned.endswith(".git"):
        cleaned = cleaned[:-4]
    cleaned = _NON_NAME_CHARS_RE.sub("-", cleaned)
    cleaned = cleaned.strip("-_")
    if len(cleaned) > 64:
        cleaned = cleaned[:64].rstrip("-_")
    if cleaned and NAME_RE.match(cleaned):
        return cleaned
    return fallback


def _extract_repo_basename(repo_ref: str) -> str:
    ref = repo_ref.strip().rstrip("/")
    if ref.startswith("git@") and ":" in ref:
        path_part = ref.split(":", 1)[1]
        segment = path_part.rstrip("/").rsplit("/", 1)[-1]
    elif _is_remote_ref(ref):
        parsed = urlparse(ref)
        path_part = parsed.path.rstrip("/")
        segment = path_part.rsplit("/", 1)[-1] if path_part else ""
    else:
        segment = Path(ref).expanduser().resolve().name

    if segment.endswith(".git"):
        segment = segment[:-4]
    return segment


def _remote_cache_slug(repo_ref: str) -> str:
    base = sanitize_agent_name(_extract_repo_basename(repo_ref))
    digest = hashlib.sha256(repo_ref.strip().encode("utf-8")).hexdigest()[:10]
    return f"{base[:48]}-{digest}"


def _clone_remote_for_inspection(
    repo_ref: str,
    *,
    agenv_home: Path | None = None,
) -> Path:
    """Clone a remote Git URL cleanly into $AGENV_HOME/cache/wrap-inspect/<slug>/."""
    ensure_agenv_layout(agenv_home)
    inspect_root = get_cache_dir(agenv_home) / "wrap-inspect"
    inspect_root.mkdir(parents=True, exist_ok=True)
    slug = _remote_cache_slug(repo_ref)
    target_dir = inspect_root / slug
    staging_dir = inspect_root / f".{slug}.tmp-{uuid.uuid4().hex[:8]}"
    env = _isolated_git_env(agenv_home)

    try:
        proc = _run_git(["clone", "--depth=1", repo_ref, str(staging_dir)], env=env)
        if proc.returncode != 0:
            if staging_dir.exists():
                shutil.rmtree(staging_dir, ignore_errors=True)
            proc = _run_git(["clone", repo_ref, str(staging_dir)], env=env)
        if proc.returncode != 0:
            detail = redact_secrets((proc.stderr or proc.stdout).strip())
            raise AgenvError(
                f"Failed to clone repository {redact_secrets(repo_ref)} for inspection: {detail}"
            )

        if target_dir.exists():
            shutil.rmtree(target_dir)
        staging_dir.rename(target_dir)
        return target_dir
    except Exception:
        if staging_dir.exists():
            shutil.rmtree(staging_dir, ignore_errors=True)
        raise


def _resolve_local_git_repo(repo_ref: str, *, env: dict[str, str]) -> Path:
    local_path = Path(repo_ref).expanduser().resolve()
    if not local_path.is_dir():
        raise AgenvError(f"Repository path does not exist or is not a directory: {local_path}")

    top_proc = _run_git(["rev-parse", "--show-toplevel"], cwd=local_path, env=env)
    if top_proc.returncode != 0:
        detail = redact_secrets((top_proc.stderr or top_proc.stdout).strip())
        raise AgenvError(f"Path is not a valid Git repository: {local_path} ({detail})")

    toplevel = Path(top_proc.stdout.strip()).resolve()
    if toplevel != local_path and not (local_path / ".git").exists():
        raise AgenvError(
            f"Path is not a Git repository root: {local_path} (parent repo: {toplevel})"
        )
    return local_path


def _resolve_head_sha(repo_dir: Path, *, env: dict[str, str]) -> str:
    proc = _run_git(["rev-parse", "HEAD"], cwd=repo_dir, env=env)
    if proc.returncode != 0:
        detail = redact_secrets((proc.stderr or proc.stdout).strip())
        raise AgenvError(f"Failed to resolve HEAD commit SHA in {repo_dir}: {detail}")

    head_sha = proc.stdout.strip()
    if not SHA40_RE.match(head_sha):
        raise AgenvError(f"Invalid HEAD SHA resolved in {repo_dir}: {head_sha!r}")
    return head_sha.lower()


def _normalize_dep_name(spec: str) -> str:
    match = _DEP_NAME_RE.match(spec)
    if not match:
        return ""
    return match.group(1).lower().replace("_", "-").replace(".", "-")


def _is_mcp_dep_name(dep_name: str) -> bool:
    return (
        dep_name in {"mcp", "fastmcp", "modelcontextprotocol"}
        or dep_name.startswith("mcp-")
        or dep_name.endswith("-mcp")
        or "modelcontextprotocol" in dep_name
    )


def _is_torch_dep_name(dep_name: str) -> bool:
    return dep_name in {"torch", "pytorch"} or dep_name.startswith("torch-")


def _is_pytest_dep_name(dep_name: str) -> bool:
    return dep_name == "pytest" or dep_name.startswith("pytest-")


def _inspect_pyproject(repo_dir: Path) -> dict[str, Any]:
    empty: dict[str, Any] = {
        "present": False,
        "name": "",
        "version": "",
        "description": "",
        "requires_python": "",
        "console_scripts": {},
        "dependencies": [],
        "detected_deps": {"mcp": False, "torch": False, "pytest": False},
    }
    pyproject_path = repo_dir / "pyproject.toml"
    if not pyproject_path.is_file():
        return empty

    try:
        data = tomllib.loads(pyproject_path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        empty["present"] = True
        empty["parse_error"] = redact_secrets(str(exc))
        return empty

    project = data.get("project", {}) if isinstance(data.get("project"), dict) else {}
    tool_poetry = (
        data.get("tool", {}).get("poetry", {})
        if isinstance(data.get("tool"), dict) and isinstance(data["tool"].get("poetry"), dict)
        else {}
    )

    console_scripts: dict[str, str] = {}
    raw_scripts = project.get("scripts")
    if isinstance(raw_scripts, dict):
        for k, v in raw_scripts.items():
            console_scripts[str(k)] = str(v)
    poetry_scripts = tool_poetry.get("scripts")
    if isinstance(poetry_scripts, dict):
        for k, v in poetry_scripts.items():
            console_scripts.setdefault(str(k), str(v))

    all_deps: list[str] = []
    raw_deps = project.get("dependencies")
    if isinstance(raw_deps, list):
        all_deps.extend(str(item) for item in raw_deps if isinstance(item, str))

    opt_deps = project.get("optional-dependencies")
    if isinstance(opt_deps, dict):
        for group_items in opt_deps.values():
            if isinstance(group_items, list):
                all_deps.extend(str(item) for item in group_items if isinstance(item, str))

    dep_groups = data.get("dependency-groups")
    if isinstance(dep_groups, dict):
        for group_items in dep_groups.values():
            if isinstance(group_items, list):
                all_deps.extend(str(item) for item in group_items if isinstance(item, str))

    poetry_deps = tool_poetry.get("dependencies")
    if isinstance(poetry_deps, dict):
        for dep_name in poetry_deps:
            if str(dep_name).lower() != "python":
                all_deps.append(str(dep_name))

    normalized_names = [_normalize_dep_name(spec) for spec in all_deps]
    detected_deps = {
        "mcp": any(_is_mcp_dep_name(name) for name in normalized_names),
        "torch": any(_is_torch_dep_name(name) for name in normalized_names),
        "pytest": any(_is_pytest_dep_name(name) for name in normalized_names),
    }

    requires_python = str(project.get("requires-python", "")).strip()
    if not requires_python and isinstance(poetry_deps, dict) and "python" in poetry_deps:
        requires_python = str(poetry_deps["python"]).strip()

    return {
        "present": True,
        "name": str(project.get("name") or tool_poetry.get("name") or "").strip(),
        "version": str(project.get("version") or tool_poetry.get("version") or "").strip(),
        "description": redact_secrets(
            str(project.get("description") or tool_poetry.get("description") or "").strip()
        ),
        "requires_python": requires_python,
        "console_scripts": console_scripts,
        "dependencies": all_deps,
        "detected_deps": detected_deps,
    }


def _inspect_package_json(repo_dir: Path) -> dict[str, Any]:
    empty: dict[str, Any] = {
        "present": False,
        "name": "",
        "version": "",
        "description": "",
        "node_engine": "",
        "scripts": {},
        "bin": [],
        "dependencies": [],
        "mentions_mcp": False,
    }
    pkg_path = repo_dir / "package.json"
    if not pkg_path.is_file():
        return empty

    try:
        data = json.loads(pkg_path.read_text(encoding="utf-8", errors="replace"))
        if not isinstance(data, dict):
            raise ValueError("package.json root must be an object")
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        empty["present"] = True
        empty["parse_error"] = redact_secrets(str(exc))
        return empty

    pkg_name = str(data.get("name", "")).strip()
    engines = data.get("engines")
    node_engine = str(engines.get("node", "")).strip() if isinstance(engines, dict) else ""

    scripts: dict[str, str] = {}
    raw_scripts = data.get("scripts")
    if isinstance(raw_scripts, dict):
        for k, v in raw_scripts.items():
            scripts[str(k)] = redact_secrets(str(v))

    bins: list[str] = []
    raw_bin = data.get("bin")
    if isinstance(raw_bin, str) and raw_bin.strip():
        unscoped = pkg_name.rsplit("/", 1)[-1] if pkg_name else ""
        if unscoped:
            bins.append(unscoped)
    elif isinstance(raw_bin, dict):
        bins.extend(sorted(str(k) for k in raw_bin if str(k).strip()))

    dep_names: list[str] = []
    dep_sections = (
        "dependencies",
        "devDependencies",
        "peerDependencies",
        "optionalDependencies",
    )
    for field_name in dep_sections:
        section = data.get(field_name)
        if isinstance(section, dict):
            dep_names.extend(str(k) for k in section)
    dep_names = sorted(set(dep_names))

    mentions_mcp = any(
        "mcp" in dep.lower() or "modelcontextprotocol" in dep.lower() for dep in dep_names
    ) or any("mcp" in f"{k} {v}".lower() for k, v in scripts.items())

    return {
        "present": True,
        "name": pkg_name,
        "version": str(data.get("version", "")).strip(),
        "description": redact_secrets(str(data.get("description", "")).strip()),
        "node_engine": node_engine,
        "scripts": scripts,
        "bin": bins,
        "dependencies": dep_names,
        "mentions_mcp": mentions_mcp,
    }


def _extract_readme_summary(repo_dir: Path) -> tuple[str | None, str]:
    readme_candidates = ("README.md", "readme.md", "Readme.md", "README.rst", "README.txt")
    readme_path: Path | None = None
    for candidate in readme_candidates:
        path = repo_dir / candidate
        if path.is_file():
            readme_path = path
            break
    if readme_path is None:
        return None, ""

    text = readme_path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    paragraph: list[str] = []
    in_code_fence = False
    in_html_comment = False

    for raw_line in lines:
        line = raw_line.strip()
        if line.startswith("```"):
            in_code_fence = not in_code_fence
            if paragraph:
                break
            continue
        if in_code_fence:
            continue
        if "<!--" in line:
            in_html_comment = "-->" not in line
            continue
        if in_html_comment:
            if "-->" in line:
                in_html_comment = False
            continue
        if not line:
            if paragraph:
                break
            continue
        if (
            line.startswith("#")
            or line.startswith("![")
            or line.startswith("[![")
            or line.startswith("<")
            or set(line) <= {"-", "=", "*"}
        ):
            if paragraph:
                break
            continue
        paragraph.append(line)

    summary = re.sub(r"\s+", " ", " ".join(paragraph)).strip()
    if len(summary) > 240:
        summary = summary[:237].rstrip() + "..."
    return readme_path.name, redact_secrets(summary)


def _iter_repo_files(repo_dir: Path) -> list[Path]:
    files: list[Path] = []
    for root, dirs, filenames in os.walk(repo_dir):
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS)
        for filename in sorted(filenames):
            files.append(Path(root) / filename)
            if len(files) >= _MAX_SCAN_FILES:
                return files
    return files


def inspect_repo_source(
    repo_ref: str,
    *,
    agenv_home: Path | None = None,
) -> dict[str, Any]:
    """Inspect a local Git repo or remote Git URL without polluting host configuration.

    Remote URLs are cloned cleanly under ``$AGENV_HOME/cache/wrap-inspect/<slug>/``
    using an isolated Git environment.
    """
    cleaned_ref = repo_ref.strip()
    if not cleaned_ref:
        raise AgenvError("Repository reference must not be empty.")

    env = _isolated_git_env(agenv_home)
    is_remote = _is_remote_ref(cleaned_ref)
    if is_remote:
        repo_dir = _clone_remote_for_inspection(cleaned_ref, agenv_home=agenv_home)
    else:
        repo_dir = _resolve_local_git_repo(cleaned_ref, env=env)

    head_sha = _resolve_head_sha(repo_dir, env=env)
    pyproject = _inspect_pyproject(repo_dir)
    package_json = _inspect_package_json(repo_dir)
    readme_path, readme_summary = _extract_readme_summary(repo_dir)

    skill_paths = sorted(
        p.relative_to(repo_dir).as_posix()
        for p in repo_dir.glob("skills/*/SKILL.md")
        if p.is_file()
    )

    tests_dir: str | None = None
    for candidate in ("tests", "test"):
        if (repo_dir / candidate).is_dir():
            tests_dir = candidate
            break
    has_tests = tests_dir is not None

    has_bench = (repo_dir / "bench").is_dir()
    has_numerics = (repo_dir / "numerics").is_dir()
    has_bench_script = (repo_dir / "bench" / "bench.py").is_file()

    bwrap_refs: list[str] = []
    formulator_files: list[str] = []
    goal_files: list[str] = []
    mcp_code_refs: list[str] = []

    for path in _iter_repo_files(repo_dir):
        rel = path.relative_to(repo_dir).as_posix()
        rel_lower = rel.lower()

        if "formulator" in rel_lower:
            formulator_files.append(rel)
        if path.name.lower() == "goal.md" or rel_lower.startswith("goal/"):
            goal_files.append(rel)
        if not has_tests and (
            path.name.startswith("test_")
            and path.suffix == ".py"
            or path.name.endswith((".test.js", ".test.ts"))
        ):
            has_tests = True

        if path.suffix.lower() not in _TEXT_EXTENSIONS:
            continue
        try:
            if path.stat().st_size > _MAX_SCAN_BYTES:
                continue
            content = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue

        if _BWRAP_RE.search(content):
            bwrap_refs.append(rel)
        if _FORMULATOR_RE.search(content) and rel not in formulator_files:
            formulator_files.append(rel)
        if _MCP_CODE_RE.search(content):
            mcp_code_refs.append(rel)

    formulator_files = sorted(set(formulator_files))
    goal_files = sorted(set(goal_files))
    bwrap_refs = sorted(set(bwrap_refs))
    mcp_code_refs = sorted(set(mcp_code_refs))

    multi_phase_signals: list[str] = []
    if has_bench:
        multi_phase_signals.append("dir:bench/")
    if has_numerics:
        multi_phase_signals.append("dir:numerics/")
    if formulator_files:
        multi_phase_signals.append(f"formulator:{formulator_files[0]}")
    if goal_files:
        multi_phase_signals.append(f"goal:{goal_files[0]}")

    has_mcp = bool(
        pyproject["detected_deps"]["mcp"]
        or package_json["mentions_mcp"]
        or mcp_code_refs
    )

    name_candidate = _extract_repo_basename(cleaned_ref)
    if not name_candidate or not sanitize_agent_name(name_candidate, fallback=""):
        name_candidate = pyproject["name"] or package_json["name"] or "wrapped-agent"
    agent_name = sanitize_agent_name(name_candidate)

    info: dict[str, Any] = {
        "repo_ref": redact_secrets(cleaned_ref),
        "is_remote": is_remote,
        "local_path": str(repo_dir),
        "upstream_ref": head_sha,
        "agent_name": agent_name,
        "pyproject": pyproject,
        "package_json": package_json,
        "skill_paths": skill_paths,
        "bwrap_references": bwrap_refs,
        "uses_bwrap": bool(bwrap_refs),
        "readme_path": readme_path,
        "readme_summary": readme_summary,
        "has_tests": has_tests,
        "tests_dir": tests_dir,
        "multi_phase_hints": {
            "has_bench": has_bench,
            "has_numerics": has_numerics,
            "has_bench_script": has_bench_script,
            "has_formulator": bool(formulator_files),
            "formulator_files": formulator_files,
            "goal_files": goal_files,
            "signals": multi_phase_signals,
        },
        "has_mcp": has_mcp,
        "mcp_references": mcp_code_refs,
    }
    return sanitize_json_value(info)


def _toml_str(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _toml_key(key: str) -> str:
    if _TOML_BARE_KEY_RE.match(key):
        return key
    return _toml_str(key)


def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        return _toml_str(value)
    if isinstance(value, list):
        if not value:
            return "[]"
        rendered_items = [_toml_value(item) for item in value]
        inline = f"[{', '.join(rendered_items)}]"
        if len(inline) <= 88:
            return inline
        lines = ["["]
        for item in rendered_items:
            lines.append(f"  {item},")
        lines.append("]")
        return "\n".join(lines)
    if isinstance(value, dict):
        if not value:
            return "{}"
        pairs = [f"{_toml_key(str(k))} = {_toml_value(v)}" for k, v in value.items()]
        return "{ " + ", ".join(pairs) + " }"
    raise RecipeValidationError(f"Unsupported TOML value type: {type(value).__name__}")


def _render_recipe_toml(recipe: Recipe) -> str:
    """Serialize a validated Recipe into clean, round-trip-valid agenv.toml text."""
    lines: list[str] = [
        f"schema_version = {_toml_value(recipe.schema_version)}",
        "",
        "[agent]",
        f"name = {_toml_value(recipe.agent.name)}",
        f"version = {_toml_value(recipe.agent.version)}",
        f"description = {_toml_value(recipe.agent.description)}",
        f"upstream_repo = {_toml_value(recipe.agent.upstream_repo)}",
        f"upstream_ref = {_toml_value(recipe.agent.upstream_ref)}",
        f"integration_mode = {_toml_value(recipe.agent.integration_mode)}",
        "",
        "[runtime]",
        f"python = {_toml_value(recipe.runtime.python)}",
    ]
    if recipe.runtime.node is not None:
        lines.append(f"node = {_toml_value(recipe.runtime.node)}")
    lines.extend(
        [
            f"system_bins = {_toml_value(recipe.runtime.system_bins)}",
            f"install_steps = {_toml_value(recipe.runtime.install_steps)}",
            f"shims = {_toml_value(recipe.runtime.shims)}",
            f"env_passthrough = {_toml_value(recipe.runtime.env_passthrough)}",
            "",
            "[isolation]",
            f"workspace_mode = {_toml_value(recipe.isolation.workspace_mode)}",
            f"sandbox = {_toml_value(recipe.isolation.sandbox)}",
            f"readonly_paths = {_toml_value(recipe.isolation.readonly_paths)}",
            f"hidden_paths = {_toml_value(recipe.isolation.hidden_paths)}",
            f"gpu_passthrough = {_toml_value(recipe.isolation.gpu_passthrough)}",
        ]
    )
    if recipe.isolation.extra_expose_paths:
        lines.append(
            f"extra_expose_paths = {_toml_value(recipe.isolation.extra_expose_paths)}"
        )

    lines.extend(
        [
            "",
            "[fidelity]",
            f"hash_protected_globs = {_toml_value(recipe.fidelity.hash_protected_globs)}",
            f"verify_command = {_toml_value(recipe.fidelity.verify_command)}",
            f"cleanup_command = {_toml_value(recipe.fidelity.cleanup_command)}",
            f"preserve_roles = {_toml_value(recipe.fidelity.preserve_roles)}",
            "",
            "[harness]",
            f"capabilities = {_toml_value(recipe.harness.capabilities)}",
            f"isolate_parent_context = {_toml_value(recipe.harness.isolate_parent_context)}",
            f"model_tier = {_toml_value(recipe.harness.model_tier)}",
            f"max_turns = {_toml_value(recipe.harness.max_turns)}",
        ]
    )

    for mcp_spec in recipe.mcp:
        lines.extend(
            [
                "",
                "[[mcp]]",
                f"name = {_toml_value(mcp_spec.name)}",
                f"command = {_toml_value(mcp_spec.command)}",
                f"args = {_toml_value(mcp_spec.args)}",
            ]
        )
        if mcp_spec.env:
            lines.append(f"env = {_toml_value(mcp_spec.env)}")
        if mcp_spec.startup_timeout_s != 15.0:
            lines.append(f"startup_timeout_s = {_toml_value(mcp_spec.startup_timeout_s)}")

    for role in recipe.roles:
        lines.extend(
            [
                "",
                "[[roles]]",
                f"id = {_toml_value(role.id)}",
                f"phase = {_toml_value(role.phase)}",
                f"description = {_toml_value(role.description)}",
                f"prompt_source = {_toml_value(role.prompt_source)}",
                f"readonly = {_toml_value(role.readonly)}",
            ]
        )
        if role.readonly_paths:
            lines.append(f"readonly_paths = {_toml_value(role.readonly_paths)}")
        if role.hidden_paths:
            lines.append(f"hidden_paths = {_toml_value(role.hidden_paths)}")
        lines.append(f"allowed_tools = {_toml_value(role.allowed_tools)}")
        if role.model_tier is not None:
            lines.append(f"model_tier = {_toml_value(role.model_tier)}")
        if role.max_turns is not None:
            lines.append(f"max_turns = {_toml_value(role.max_turns)}")
        if role.skill_sources:
            lines.append(f"skill_sources = {_toml_value(role.skill_sources)}")

    return "\n".join(lines).rstrip() + "\n"


def _infer_integration_mode(info: dict[str, Any]) -> IntegrationMode:
    pyproject = info.get("pyproject", {})
    package_json = info.get("package_json", {})
    detected_deps = pyproject.get("detected_deps", {})
    mp = info.get("multi_phase_hints", {})

    if info.get("has_mcp") or detected_deps.get("mcp") or package_json.get("mentions_mcp"):
        return "mcp_orchestrated"
    if (
        mp.get("has_bench")
        or mp.get("has_numerics")
        or mp.get("has_formulator")
        or bool(mp.get("signals"))
    ):
        return "multi_phase_subagent"
    return "native_subagent"


def _render_worker_prompt(recipe: Recipe, info: dict[str, Any]) -> str:
    mode = recipe.agent.integration_mode
    lines: list[str] = [
        f"# {recipe.agent.name} Isolated Worker Instructions",
        "",
        f"You are executing the wrapped upstream agent `{recipe.agent.name}` "
        f"(`integration_mode = {mode}`, pinned commit `{recipe.agent.upstream_ref}`).",
        "",
        "## Hard Safety & Fidelity Rules",
        "",
        "1. **Workspace isolation**: Operate strictly inside the isolated `workspace_dir` "
        "assigned to this run. Never edit files directly in the user's target repository "
        "outside `workspace_dir`, and never modify `~/.claude`, `~/.gemini`, or `~/.config`.",
        "2. **Sandboxed execution**: Run all shell commands through "
        "`agenv exec <run_id> -- <cmd>` so `bwrap` confinement and command auditing stay active.",
        "3. **Respect firewalls and frozen checks**: Never modify read-only or "
        "SHA-256 hash-protected paths, and never access hidden/firewalled paths.",
        "4. **Secret hygiene**: Never print, log, or write API keys or auth tokens "
        "(`DEEPSEEK_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `OPENAI_API_KEY`) into files or outputs.",
        "",
        "## Workflow",
        "",
    ]

    if mode == "mcp_orchestrated":
        mcp_names = ", ".join(f"`{m.name}`" for m in recipe.mcp) or f"`{recipe.agent.name}`"
        lines.extend(
            [
                f"1. Drive the upstream workflow through its scoped MCP server(s): {mcp_names}.",
                "2. Preserve upstream's internal state machine, role firewalls, and sandboxing; "
                "do not manually bypass the MCP server.",
                "3. When finished, summarize produced artifacts and confirm delivery branches "
                "have NOT been auto-merged.",
            ]
        )
    elif mode == "multi_phase_subagent":
        lines.extend(
            [
                "1. **Phase 1 (`formulator`)**: Prepare benchmark/evaluation assets and baseline "
                "metrics inside the isolated workspace, then stop so `agenv freeze <run_id>` "
                "locks SHA-256 manifests before optimization begins.",
                "2. **Phase 2 (`optimizer`)**: Iterate on target code under read-only frozen "
                "judge mounts without modifying `bench/` or `numerics/` or reading hidden "
                "formulation notes.",
                "3. **Phase 3 (Accept Gate)**: Let `agenv verify <run_id>` independently check "
                "SHA-256 integrity and run the final verification command.",
            ]
        )
    else:
        lines.extend(
            [
                "1. Inspect the assigned workspace and understand the requested task.",
                "2. Apply focused, minimal changes inside `workspace_dir`.",
                "3. Run verification commands through `agenv exec <run_id> -- <cmd>` and report "
                "concise results.",
            ]
        )

    if recipe.fidelity.verify_command:
        lines.extend(
            [
                "",
                "## Verification Command",
                "",
                f"```bash\nagenv exec <run_id> -- {recipe.fidelity.verify_command}\n```",
            ]
        )

    readme_summary = str(info.get("readme_summary", "")).strip()
    if readme_summary:
        lines.extend(["", "## Upstream Summary", "", readme_summary])

    return redact_secrets("\n".join(lines).rstrip() + "\n")


def _render_wrap_analysis(recipe: Recipe, info: dict[str, Any]) -> str:
    pyproject = info.get("pyproject", {})
    package_json = info.get("package_json", {})
    mp = info.get("multi_phase_hints", {})
    detected_deps = pyproject.get("detected_deps", {})
    skill_paths: list[str] = list(info.get("skill_paths", []))
    bwrap_refs: list[str] = list(info.get("bwrap_references", []))

    lines: list[str] = [
        f"# WRAP_ANALYSIS: `{recipe.agent.name}`",
        "",
        "This standardized audit guide was generated by `agenv wrap` to help the main agent "
        "verify high-fidelity alignment before promoting this draft recipe.",
        "",
        "## 1. Automated Inspection Summary",
        "",
        f"- **Source Repository**: `{info.get('repo_ref', '')}`",
        f"- **Pinned Commit SHA**: `{recipe.agent.upstream_ref}`",
        f"- **Inferred Integration Mode**: `{recipe.agent.integration_mode}`",
        f"- **Python Project (`pyproject.toml`)**: `{pyproject.get('present', False)}` "
        f"(requires `{recipe.runtime.python}`, "
        f"scripts: `{list(pyproject.get('console_scripts', {}))}`)",
        f"- **Detected Python Signals**: `mcp={detected_deps.get('mcp', False)}`, "
        f"`torch={detected_deps.get('torch', False)}`, "
        f"`pytest={detected_deps.get('pytest', False)}`",
        f"- **Node Project (`package.json`)**: `{package_json.get('present', False)}` "
        f"(bins: `{package_json.get('bin', [])}`, "
        f"mentions_mcp: `{package_json.get('mentions_mcp', False)}`)",
        f"- **Skill Cards Discovered (`skills/*/SKILL.md`)**: `{len(skill_paths)}`",
        f"- **Bubblewrap (`bwrap`) References**: `{len(bwrap_refs)}`",
        f"- **Tests Present**: `{info.get('has_tests', False)}` (dir: `{info.get('tests_dir')}`)",
        f"- **Multi-Phase / Judge Signals**: `{mp.get('signals', [])}`",
    ]

    if info.get("readme_summary"):
        lines.append(f"- **README Summary**: {info['readme_summary']}")

    if skill_paths:
        lines.extend(["", "### Discovered Skill Cards", ""])
        for sp in skill_paths:
            lines.append(f"- `upstream://{sp}`")

    if bwrap_refs:
        lines.extend(["", "### Bubblewrap (`bwrap`) References", ""])
        for ref in bwrap_refs[:15]:
            lines.append(f"- `{ref}`")

    lines.extend(
        [
            "",
            "## 2. Upstream Firewall & Isolation Audit (Mandatory)",
            "",
            "- [ ] Identify all upstream roles and context boundaries (e.g. Author vs Test "
            "Designer, Formulator vs Optimizer). Confirm no role can read firewalled paths.",
            "- [ ] Audit `isolation.readonly_paths` and per-role `readonly_paths` / "
            "`hidden_paths` so judge, test, and benchmark files are hard read-only in `bwrap`.",
            "- [ ] Keep `isolation.sandbox = \"bwrap\"` and `system_bins` strict; NEVER "
            "silently downgrade to `none`.",
            "- [ ] Review `isolation.gpu_passthrough` (defaults to `false` for CPU/CI testing; "
            "enable only on verified GPU hosts).",
            "- [ ] Ensure `harness.isolate_parent_context = true` so parent project rules and "
            "global skills do not leak into the subagent.",
            "",
            "## 3. Frozen Checks & Deterministic Verification Audit",
            "",
            "- [ ] Populate `fidelity.hash_protected_globs` with every judge, benchmark, "
            "numerics, or contract-test file that must remain byte-for-byte unchanged.",
            "- [ ] Verify `fidelity.verify_command` runs deterministically outside the subagent "
            "via `agenv verify <run_id>` (never rely on LLM self-evaluation).",
            "- [ ] Set `fidelity.cleanup_command` if the upstream agent spawns background "
            "processes or daemons (e.g., `<cli> stop --all`).",
            "- [ ] Confirm `prompts/worker.md` (or role-specific prompts) forbids auto-merging "
            "or pushing delivery branches without explicit user approval.",
            "",
            "## 4. Prompt, MCP & Runtime Refinement",
            "",
            "- [ ] Review `runtime.install_steps` and `runtime.shims` against the upstream "
            "repository's actual build/install workflow (consider CPU wheel index for `torch`).",
            "- [ ] If `integration_mode = \"mcp_orchestrated\"`, verify `[[mcp]]` command, "
            "arguments, and isolated env vars (`XDG_CACHE_HOME`, state dirs) match upstream.",
            "- [ ] Replace starter `local://prompts/worker.md` with upstream prompt sources "
            "(`upstream://...`) or audited role-specific prompts (`local://prompts/<role>.md`).",
            "",
            "## 5. Smoke Verification Checklist",
            "",
            "Run the following isolated verification sequence with `AGENV_HOME` pointed at a "
            "temporary directory (zero global pollution):",
            "",
            "```bash",
            "AGENV_HOME=/tmp/agenv-wrap-test agenv env create "
            f"./recipes/{recipe.agent.name}/agenv.toml",
            f"AGENV_HOME=/tmp/agenv-wrap-test agenv mount {recipe.agent.name} "
            "--target /path/to/fixture-repo --harness claude,agy --model-profile deepseek-test",
            "AGENV_HOME=/tmp/agenv-wrap-test agenv verify <run_id>",
            "AGENV_HOME=/tmp/agenv-wrap-test agenv finish <run_id> --cleanup",
            "```",
            "",
            "- [ ] Confirm `ClaudeCodeAdapter` renders valid `.claude/agents/agenv-*.md`.",
            "- [ ] Confirm `AntigravityAdapter` renders valid `.agents/agents/agenv-*/agent.md` "
            "with ONLY legal tools (`read_file`, `edit_file`, `write_file`, `run_command`, "
            "`send_message`) and zero illegal tool names.",
            "- [ ] Confirm `~/.claude`, `~/.gemini`, and `~/.config` remain completely untouched.",
        ]
    )

    return redact_secrets("\n".join(lines).rstrip() + "\n")


def draft_recipe_from_inspection(
    info: dict[str, Any],
    *,
    name_override: str | None = None,
) -> tuple[Recipe, str, str, str]:
    """Draft a validated Schema v1 Recipe, agenv.toml text, worker prompt, and WRAP_ANALYSIS.md."""
    if name_override is not None:
        raw_override = name_override.strip()
        if not raw_override:
            raise RecipeValidationError("name_override must not be empty.")
        agent_name = sanitize_agent_name(raw_override, fallback="")
        if not agent_name or not NAME_RE.match(agent_name):
            raise RecipeValidationError(
                f"Invalid name_override {name_override!r}: cannot sanitize to NAME_RE"
            )
    else:
        agent_name = sanitize_agent_name(str(info.get("agent_name", "")))

    upstream_ref = str(info.get("upstream_ref", "")).strip()
    if not SHA40_RE.match(upstream_ref):
        raise RecipeValidationError(
            f"Inspection info must contain a pinned 40-char commit SHA (got {upstream_ref!r})"
        )

    upstream_repo = redact_secrets(str(info.get("repo_ref", "")).strip())
    integration_mode = _infer_integration_mode(info)

    pyproject = info.get("pyproject", {})
    package_json = info.get("package_json", {})
    mp = info.get("multi_phase_hints", {})
    detected_deps = pyproject.get("detected_deps", {})
    skill_paths = list(info.get("skill_paths", []))

    description = (
        str(pyproject.get("description", "")).strip()
        or str(package_json.get("description", "")).strip()
        or str(info.get("readme_summary", "")).strip()
        or f"Wrapped {agent_name} specialized agent ({integration_mode})."
    )
    description = redact_secrets(re.sub(r"\s+", " ", description))
    if len(description) > 220:
        description = description[:217].rstrip() + "..."

    version = (
        str(pyproject.get("version", "")).strip()
        or str(package_json.get("version", "")).strip()
        or "0.1.0"
    )

    python_req = str(pyproject.get("requires_python", "")).strip() or ">=3.11"
    node_req: str | None = None
    if package_json.get("present"):
        node_req = str(package_json.get("node_engine", "")).strip() or ">=22"

    system_bins: list[str] = ["git", "bwrap"]
    if package_json.get("present"):
        system_bins.extend(["node", "npm"])

    install_steps: list[str] = []
    if pyproject.get("present"):
        install_steps.extend(
            [
                "uv venv .venv --python 3.12",
                "uv pip install --python .venv/bin/python {store_dir}",
            ]
        )
    if package_json.get("present"):
        install_steps.append("npm --prefix {env_dir} install --no-audit --no-fund {store_dir}")

    console_scripts = list(pyproject.get("console_scripts", {}).keys())
    node_bins = list(package_json.get("bin", []))
    shims: list[str] = []
    for candidate in [*console_scripts, *node_bins]:
        if candidate and candidate not in shims:
            shims.append(candidate)

    if integration_mode in ("mcp_orchestrated", "multi_phase_subagent"):
        env_passthrough = [
            "DEEPSEEK_API_KEY",
            "ANTHROPIC_BASE_URL",
            "ANTHROPIC_AUTH_TOKEN",
            "OPENAI_API_KEY",
            "OPENAI_BASE_URL",
        ]
    else:
        env_passthrough = [
            "DEEPSEEK_API_KEY",
            "OPENAI_API_KEY",
            "OPENAI_BASE_URL",
        ]

    hash_protected_globs: list[str] = []
    if integration_mode == "multi_phase_subagent":
        if mp.get("has_bench"):
            hash_protected_globs.append("bench/**")
        if mp.get("has_numerics"):
            hash_protected_globs.append("numerics/**")
        if not hash_protected_globs:
            hash_protected_globs = ["bench/**", "numerics/**"]

    verify_command = ""
    if integration_mode == "multi_phase_subagent" and mp.get("has_bench_script"):
        verify_command = "python3 bench/bench.py check --final"
    elif info.get("has_tests") and (pyproject.get("present") or detected_deps.get("pytest")):
        verify_command = "python3 -m pytest -q"
    elif package_json.get("present") and "test" in package_json.get("scripts", {}):
        verify_command = "npm test"

    capabilities: list[str] = ["file_read", "file_write", "shell_exec", "search"]
    if integration_mode == "mcp_orchestrated":
        capabilities.append("mcp")

    upstream_skill_sources = [f"upstream://{p}" for p in skill_paths]

    mcp_entries: list[dict[str, Any]] = []
    if integration_mode == "mcp_orchestrated":
        if shims:
            mcp_command = shims[0]
            mcp_args = ["serve"]
        elif pyproject.get("present"):
            mcp_command = "python"
            mcp_args = ["-m", agent_name.replace("-", "_")]
        elif package_json.get("present"):
            mcp_command = "node"
            mcp_args = ["index.js"]
        else:
            mcp_command = agent_name
            mcp_args = ["serve"]

        mcp_entries.append(
            {
                "name": agent_name,
                "command": mcp_command,
                "args": mcp_args,
                "env": {"XDG_CACHE_HOME": "{agenv_home}/cache"},
            }
        )

    roles: list[dict[str, Any]]
    if integration_mode == "mcp_orchestrated":
        roles = [
            {
                "id": "orchestrator",
                "phase": 1,
                "description": f"Orchestrate {agent_name} via its scoped MCP server while "
                "preserving upstream firewalls and bwrap confinement.",
                "prompt_source": "local://prompts/worker.md",
                "readonly": False,
                "allowed_tools": list(capabilities),
                "skill_sources": upstream_skill_sources,
            }
        ]
    elif integration_mode == "multi_phase_subagent":
        optimizer_ro_paths: list[str] = []
        if mp.get("has_bench"):
            optimizer_ro_paths.append("bench")
        if mp.get("has_numerics"):
            optimizer_ro_paths.append("numerics")
        if not optimizer_ro_paths:
            optimizer_ro_paths = ["bench", "numerics"]

        roles = [
            {
                "id": "formulator",
                "phase": 1,
                "description": f"Phase 1 Formulator for {agent_name}: build evaluation harness "
                "and baseline before freeze.",
                "prompt_source": "local://prompts/worker.md",
                "readonly": False,
                "allowed_tools": list(capabilities),
            },
            {
                "id": "optimizer",
                "phase": 2,
                "description": f"Phase 2 Optimizer for {agent_name}: iterate on target code "
                "under bwrap read-only frozen judge paths.",
                "prompt_source": "local://prompts/worker.md",
                "readonly": False,
                "readonly_paths": optimizer_ro_paths,
                "hidden_paths": ["formulation", "prep"],
                "allowed_tools": list(capabilities),
                "skill_sources": upstream_skill_sources,
            },
        ]
    else:
        roles = [
            {
                "id": "worker",
                "phase": 1,
                "description": description,
                "prompt_source": "local://prompts/worker.md",
                "readonly": False,
                "allowed_tools": list(capabilities),
                "skill_sources": upstream_skill_sources,
            }
        ]

    raw_recipe: dict[str, Any] = {
        "schema_version": "1.0",
        "agent": {
            "name": agent_name,
            "version": version,
            "description": description,
            "upstream_repo": upstream_repo,
            "upstream_ref": upstream_ref,
            "integration_mode": integration_mode,
        },
        "runtime": {
            "python": python_req,
            "node": node_req,
            "system_bins": system_bins,
            "install_steps": install_steps,
            "shims": shims,
            "env_passthrough": env_passthrough,
        },
        "isolation": {
            "workspace_mode": "git-worktree",
            "sandbox": "bwrap",
            "readonly_paths": [],
            "hidden_paths": [],
            "gpu_passthrough": False,
        },
        "fidelity": {
            "hash_protected_globs": hash_protected_globs,
            "verify_command": verify_command,
            "cleanup_command": "",
            "preserve_roles": True,
        },
        "harness": {
            "capabilities": capabilities,
            "isolate_parent_context": True,
            "model_tier": "balanced",
            "max_turns": 30 if integration_mode == "multi_phase_subagent" else 40,
        },
        "mcp": mcp_entries,
        "roles": roles,
    }

    recipe = Recipe.model_validate(raw_recipe)
    toml_text = redact_secrets(_render_recipe_toml(recipe))

    # Guarantee clean round-trip validity before returning.
    try:
        parsed_roundtrip = tomllib.loads(toml_text)
        Recipe.model_validate(parsed_roundtrip)
    except Exception as exc:  # pragma: no cover - defensive invariant check
        raise RecipeValidationError(
            f"Generated agenv.toml failed round-trip validation: {exc}"
        ) from exc

    worker_prompt_md = _render_worker_prompt(recipe, info)
    wrap_analysis_md = _render_wrap_analysis(recipe, info)
    return recipe, toml_text, worker_prompt_md, wrap_analysis_md


def _smoke_validate_recipe(
    *,
    recipe_dir: Path,
    toml_path: Path,
    store_dir: Path,
) -> None:
    """Load agenv.toml via load_recipe and dry-render ClaudeCodeAdapter + AntigravityAdapter."""
    loaded_recipe, _ = load_recipe(toml_path)

    with tempfile.TemporaryDirectory(prefix="agenv-wrap-smoke-") as tmp_root_str:
        tmp_root = Path(tmp_root_str)
        smoke_home = tmp_root / "agenv-home"
        run_id = "wrap-smoke"
        run_dir = smoke_home / "runs" / run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        target_repo = tmp_root / "target-repo"
        target_repo.mkdir(parents=True, exist_ok=True)
        workspace_dir = run_dir / "workspace"
        workspace_dir.mkdir(parents=True, exist_ok=True)
        shims_dir = smoke_home / "envs" / loaded_recipe.agent.name / "shims"
        shims_dir.mkdir(parents=True, exist_ok=True)

        run_state = RunState(
            run_id=run_id,
            agent_name=loaded_recipe.agent.name,
            recipe_path=str(toml_path),
            harness=["claude", "agy"],
            model_profile="deepseek-test",
            target_repo=str(target_repo),
            workspace_dir=str(workspace_dir),
            workspace_mode=loaded_recipe.isolation.workspace_mode,
            sandbox=loaded_recipe.isolation.sandbox,
            readonly_paths=list(loaded_recipe.isolation.readonly_paths),
            hidden_paths=list(loaded_recipe.isolation.hidden_paths),
            audit_log_path=str(run_dir / "audit.jsonl"),
        )

        claude_artifacts = ClaudeCodeAdapter().mount(
            loaded_recipe,
            run_state,
            target_root=target_repo,
            recipe_dir=recipe_dir,
            store_dir=store_dir,
            shims_dir=shims_dir,
        )
        if not claude_artifacts.generated_files:
            raise RecipeValidationError(
                "Smoke validation failed: ClaudeCodeAdapter produced no subagent files."
            )
        for path in claude_artifacts.generated_files:
            content = path.read_text(encoding="utf-8")
            if not content.startswith("---\n"):
                raise RecipeValidationError(
                    f"Smoke validation failed: missing YAML frontmatter in {path}"
                )

        agy_artifacts = AntigravityAdapter().mount(
            loaded_recipe,
            run_state,
            target_root=target_repo,
            recipe_dir=recipe_dir,
            store_dir=store_dir,
            shims_dir=shims_dir,
        )
        if not agy_artifacts.generated_files:
            raise RecipeValidationError(
                "Smoke validation failed: AntigravityAdapter produced no subagent files."
            )
        for path in agy_artifacts.generated_files:
            content = path.read_text(encoding="utf-8")
            if not content.startswith("---\n"):
                raise RecipeValidationError(
                    f"Smoke validation failed: missing YAML frontmatter in {path}"
                )
            if "view_file" in content:
                raise RecipeValidationError(
                    f"Smoke validation failed: illegal 'view_file' detected in {path}"
                )

        if loaded_recipe.mcp and not (claude_artifacts.mcp_configs and agy_artifacts.mcp_configs):
            raise RecipeValidationError(
                "Smoke validation failed: MCP recipe did not generate MCP configs "
                "for both adapters."
            )


def wrap_repository(
    repo_ref: str,
    *,
    out_dir: Path | None = None,
    name_override: str | None = None,
    agenv_home: Path | None = None,
    smoke_validate: bool = True,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Inspect a Git repo, draft a Schema v1 recipe scaffold, and optionally smoke-validate it."""
    info = inspect_repo_source(repo_ref, agenv_home=agenv_home)
    recipe, toml_text, worker_prompt_md, wrap_analysis_md = draft_recipe_from_inspection(
        info,
        name_override=name_override,
    )

    target_out_dir = (
        out_dir.expanduser().resolve()
        if out_dir is not None
        else (Path.cwd() / "recipes" / recipe.agent.name).resolve()
    )

    files_written: list[str] = []
    if not dry_run:
        toml_path = target_out_dir / "agenv.toml"
        prompt_path = target_out_dir / "prompts" / "worker.md"
        analysis_path = target_out_dir / "WRAP_ANALYSIS.md"

        write_redacted_text(toml_path, toml_text)
        write_redacted_text(prompt_path, worker_prompt_md)
        write_redacted_text(analysis_path, wrap_analysis_md)
        files_written = [str(toml_path), str(prompt_path), str(analysis_path)]

    smoke_validated = False
    if smoke_validate:
        store_dir = Path(info["local_path"])
        if dry_run:
            with tempfile.TemporaryDirectory(prefix="agenv-wrap-stage-") as stage_str:
                stage_dir = Path(stage_str)
                stage_toml = stage_dir / "agenv.toml"
                write_redacted_text(stage_toml, toml_text)
                write_redacted_text(stage_dir / "prompts" / "worker.md", worker_prompt_md)
                _smoke_validate_recipe(
                    recipe_dir=stage_dir,
                    toml_path=stage_toml,
                    store_dir=store_dir,
                )
        else:
            _smoke_validate_recipe(
                recipe_dir=target_out_dir,
                toml_path=target_out_dir / "agenv.toml",
                store_dir=store_dir,
            )
        smoke_validated = True

    summary: dict[str, Any] = {
        "ok": True,
        "agent_name": recipe.agent.name,
        "upstream_ref": recipe.agent.upstream_ref,
        "integration_mode": recipe.agent.integration_mode,
        "output_dir": str(target_out_dir),
        "files_written": files_written,
        "smoke_validated": smoke_validated,
        "dry_run": dry_run,
        "recipe_preview": toml_text,
    }
    return sanitize_json_value(summary)
