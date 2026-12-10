"""Prototype repository wrapper (`agenv wrap`) for drafting validated Schema v1 recipes."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import tomllib
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from agenv.adapters.agy import AntigravityAdapter
from agenv.adapters.claude import ClaudeCodeAdapter
from agenv.adapters.codex import CodexAdapter
from agenv.adapters.dsh import DshAdapter
from agenv.errors import AgenvError, RecipeValidationError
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
from agenv.store import isolated_git_env as _isolated_git_env
from agenv.store import run_git as _run_git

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


def sanitize_agent_name(raw: str, *, fallback: str = "wrapped-agent") -> str:
    """Sanitize an arbitrary repository or package name to match schema NAME_RE."""
    cleaned = raw.strip().lower().removesuffix(".git")
    cleaned = _NON_NAME_CHARS_RE.sub("-", cleaned).strip("-_")
    if len(cleaned) > 64:
        cleaned = cleaned[:64].rstrip("-_")
    return cleaned if cleaned and NAME_RE.match(cleaned) else fallback


def _extract_repo_basename(repo_ref: str) -> str:
    ref = repo_ref.strip().rstrip("/")
    if ref.startswith("git@") and ":" in ref:
        segment = ref.split(":", 1)[1].rstrip("/").rsplit("/", 1)[-1]
    elif _is_remote_ref(ref):
        path_part = urlparse(ref).path.rstrip("/")
        segment = path_part.rsplit("/", 1)[-1] if path_part else ""
    else:
        segment = Path(ref).expanduser().resolve().name
    return segment.removesuffix(".git")


def _clone_remote_for_inspection(repo_ref: str, *, agenv_home: Path | None = None) -> Path:
    """Clone a remote Git URL cleanly into ``$AGENV_HOME/cache/wrap-inspect/<slug>/``."""
    ensure_agenv_layout(agenv_home)
    inspect_root = get_cache_dir(agenv_home) / "wrap-inspect"
    inspect_root.mkdir(parents=True, exist_ok=True)
    base = sanitize_agent_name(_extract_repo_basename(repo_ref))
    slug = f"{base[:48]}-{hashlib.sha256(repo_ref.strip().encode()).hexdigest()[:10]}"
    target_dir = inspect_root / slug
    staging_dir = inspect_root / f".{slug}.tmp-{uuid.uuid4().hex[:8]}"
    env = _isolated_git_env(agenv_home)

    try:
        proc = _run_git(["clone", "--depth=1", repo_ref, str(staging_dir)], env=env)
        if proc.returncode != 0:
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
    return match.group(1).lower().replace("_", "-").replace(".", "-") if match else ""


def _inspect_pyproject(repo_dir: Path) -> dict[str, Any]:
    result: dict[str, Any] = {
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
        return result
    result["present"] = True
    try:
        data = tomllib.loads(pyproject_path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        result["parse_error"] = redact_secrets(str(exc))
        return result

    project = data.get("project") if isinstance(data.get("project"), dict) else {}
    tool = data.get("tool") if isinstance(data.get("tool"), dict) else {}
    poetry = tool.get("poetry") if isinstance(tool.get("poetry"), dict) else {}

    scripts: dict[str, str] = {}
    for src in (project.get("scripts"), poetry.get("scripts")):
        if isinstance(src, dict):
            for k, v in src.items():
                scripts.setdefault(str(k), str(v))

    all_deps: list[str] = []
    if isinstance(project.get("dependencies"), list):
        all_deps.extend(s for s in project["dependencies"] if isinstance(s, str))
    for group_map in (project.get("optional-dependencies"), data.get("dependency-groups")):
        if isinstance(group_map, dict):
            for items in group_map.values():
                if isinstance(items, list):
                    all_deps.extend(s for s in items if isinstance(s, str))
    poetry_deps = poetry.get("dependencies") if isinstance(poetry.get("dependencies"), dict) else {}
    all_deps.extend(str(k) for k in poetry_deps if str(k).lower() != "python")

    names = [_normalize_dep_name(spec) for spec in all_deps]
    requires_python = str(project.get("requires-python") or poetry_deps.get("python") or "").strip()
    result.update(
        {
            "name": str(project.get("name") or poetry.get("name") or "").strip(),
            "version": str(project.get("version") or poetry.get("version") or "").strip(),
            "description": redact_secrets(
                str(project.get("description") or poetry.get("description") or "").strip()
            ),
            "requires_python": requires_python,
            "console_scripts": scripts,
            "dependencies": all_deps,
            "detected_deps": {
                "mcp": any(
                    n in {"mcp", "fastmcp", "modelcontextprotocol"}
                    or n.startswith("mcp-")
                    or n.endswith("-mcp")
                    or "modelcontextprotocol" in n
                    for n in names
                ),
                "torch": any(n in {"torch", "pytorch"} or n.startswith("torch-") for n in names),
                "pytest": any(n == "pytest" or n.startswith("pytest-") for n in names),
            },
        }
    )
    return result


def _inspect_package_json(repo_dir: Path) -> dict[str, Any]:
    result: dict[str, Any] = {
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
        return result
    result["present"] = True
    try:
        data = json.loads(pkg_path.read_text(encoding="utf-8", errors="replace"))
        if not isinstance(data, dict):
            raise ValueError("package.json root must be an object")
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        result["parse_error"] = redact_secrets(str(exc))
        return result

    pkg_name = str(data.get("name", "")).strip()
    engines = data.get("engines")
    scripts = (
        {str(k): redact_secrets(str(v)) for k, v in data["scripts"].items()}
        if isinstance(data.get("scripts"), dict)
        else {}
    )
    bins: list[str] = []
    raw_bin = data.get("bin")
    if isinstance(raw_bin, str) and raw_bin.strip() and pkg_name:
        unscoped = pkg_name.rsplit("/", 1)[-1]
        if unscoped:
            bins.append(unscoped)
    elif isinstance(raw_bin, dict):
        bins = sorted(str(k) for k in raw_bin if str(k).strip())

    dep_names = sorted(
        {
            str(k)
            for field in (
                "dependencies",
                "devDependencies",
                "peerDependencies",
                "optionalDependencies",
            )
            if isinstance(data.get(field), dict)
            for k in data[field]
        }
    )
    mentions_mcp = any(
        "mcp" in d.lower() or "modelcontextprotocol" in d.lower() for d in dep_names
    ) or any("mcp" in f"{k} {v}".lower() for k, v in scripts.items())
    result.update(
        {
            "name": pkg_name,
            "version": str(data.get("version", "")).strip(),
            "description": redact_secrets(str(data.get("description", "")).strip()),
            "node_engine": str(engines.get("node", "")).strip()
            if isinstance(engines, dict)
            else "",
            "scripts": scripts,
            "bin": bins,
            "dependencies": dep_names,
            "mentions_mcp": mentions_mcp,
        }
    )
    return result


def _extract_readme_summary(repo_dir: Path) -> tuple[str | None, str]:
    readme_path = next(
        (
            repo_dir / name
            for name in ("README.md", "readme.md", "Readme.md", "README.rst", "README.txt")
            if (repo_dir / name).is_file()
        ),
        None,
    )
    if readme_path is None:
        return None, ""

    paragraph: list[str] = []
    in_fence = False
    in_comment = False
    for raw in readme_path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if line.startswith("```"):
            in_fence = not in_fence
            if paragraph:
                break
            continue
        if in_fence:
            continue
        if "<!--" in line:
            in_comment = "-->" not in line
            continue
        if in_comment:
            in_comment = "-->" not in line
            continue
        if not line or line.startswith(("#", "![", "[![", "<")) or set(line) <= {"-", "=", "*"}:
            if paragraph:
                break
            continue
        paragraph.append(line)

    summary = re.sub(r"\s+", " ", " ".join(paragraph)).strip()
    if len(summary) > 240:
        summary = summary[:237].rstrip() + "..."
    return readme_path.name, redact_secrets(summary)


def _is_within_repo(candidate: Path, repo_base: Path) -> bool:
    """Return True only if ``candidate`` resolves inside ``repo_base``."""
    try:
        resolved = candidate.resolve(strict=True)
    except OSError:
        return False
    return resolved.is_relative_to(repo_base)


def _iter_repo_files(repo_dir: Path) -> list[Path]:
    base = repo_dir.resolve()
    files: list[Path] = []
    for root, dirs, filenames in os.walk(base, followlinks=False):
        root_path = Path(root)
        dirs[:] = sorted(
            d
            for d in dirs
            if d not in _SKIP_DIRS
            and not (root_path / d).is_symlink()
        )
        for filename in sorted(filenames):
            candidate = root_path / filename
            if candidate.is_symlink() and not _is_within_repo(candidate, base):
                continue
            files.append(candidate)
            if len(files) >= _MAX_SCAN_FILES:
                return files
    return files


def inspect_repo_source(repo_ref: str, *, agenv_home: Path | None = None) -> dict[str, Any]:
    """Inspect a local Git repo or remote Git URL without polluting host configuration."""
    cleaned_ref = repo_ref.strip()
    if not cleaned_ref:
        raise AgenvError("Repository reference must not be empty.")

    env = _isolated_git_env(agenv_home)
    is_remote = _is_remote_ref(cleaned_ref)
    repo_dir = (
        _clone_remote_for_inspection(cleaned_ref, agenv_home=agenv_home)
        if is_remote
        else _resolve_local_git_repo(cleaned_ref, env=env)
    )
    repo_base = repo_dir.resolve()
    head_sha = _resolve_head_sha(repo_dir, env=env)
    pyproject = _inspect_pyproject(repo_dir)
    package_json = _inspect_package_json(repo_dir)
    readme_path, readme_summary = _extract_readme_summary(repo_dir)

    skill_paths = sorted(
        p.relative_to(repo_dir).as_posix()
        for p in repo_dir.glob("skills/*/SKILL.md")
        if p.is_file() and _is_within_repo(p, repo_base)
    )
    tests_dir = next((c for c in ("tests", "test") if (repo_dir / c).is_dir()), None)
    has_tests = tests_dir is not None
    has_bench = (repo_dir / "bench").is_dir()
    has_numerics = (repo_dir / "numerics").is_dir()
    has_bench_script = (repo_dir / "bench" / "bench.py").is_file()

    bwrap_refs: set[str] = set()
    formulator_files: set[str] = set()
    goal_files: set[str] = set()
    mcp_code_refs: set[str] = set()

    for path in _iter_repo_files(repo_dir):
        rel = path.relative_to(repo_dir).as_posix()
        rel_lower = rel.lower()
        if "formulator" in rel_lower:
            formulator_files.add(rel)
        if path.name.lower() == "goal.md" or rel_lower.startswith("goal/"):
            goal_files.add(rel)
        if not has_tests and (
            (path.name.startswith("test_") and path.suffix == ".py")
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
            bwrap_refs.add(rel)
        if _FORMULATOR_RE.search(content):
            formulator_files.add(rel)
        if _MCP_CODE_RE.search(content):
            mcp_code_refs.add(rel)

    sorted_formulators = sorted(formulator_files)
    sorted_goals = sorted(goal_files)
    sorted_bwrap = sorted(bwrap_refs)
    sorted_mcp = sorted(mcp_code_refs)

    signals: list[str] = []
    if has_bench:
        signals.append("dir:bench/")
    if has_numerics:
        signals.append("dir:numerics/")
    if sorted_formulators:
        signals.append(f"formulator:{sorted_formulators[0]}")
    if sorted_goals:
        signals.append(f"goal:{sorted_goals[0]}")

    name_candidate = _extract_repo_basename(cleaned_ref)
    if not name_candidate or not sanitize_agent_name(name_candidate, fallback=""):
        name_candidate = pyproject["name"] or package_json["name"] or "wrapped-agent"

    return sanitize_json_value(
        {
            "repo_ref": redact_secrets(cleaned_ref),
            "is_remote": is_remote,
            "local_path": str(repo_dir),
            "upstream_ref": head_sha,
            "agent_name": sanitize_agent_name(name_candidate),
            "pyproject": pyproject,
            "package_json": package_json,
            "skill_paths": skill_paths,
            "bwrap_references": sorted_bwrap,
            "uses_bwrap": bool(sorted_bwrap),
            "readme_path": readme_path,
            "readme_summary": readme_summary,
            "has_tests": has_tests,
            "tests_dir": tests_dir,
            "multi_phase_hints": {
                "has_bench": has_bench,
                "has_numerics": has_numerics,
                "has_bench_script": has_bench_script,
                "has_formulator": bool(sorted_formulators),
                "formulator_files": sorted_formulators,
                "goal_files": sorted_goals,
                "signals": signals,
            },
            "has_mcp": bool(
                pyproject["detected_deps"]["mcp"] or package_json["mentions_mcp"] or sorted_mcp
            ),
            "mcp_references": sorted_mcp,
        }
    )


def _toml_key(key: str) -> str:
    return key if _TOML_BARE_KEY_RE.match(key) else json.dumps(key, ensure_ascii=False)


def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, list):
        if not value:
            return "[]"
        items = [_toml_value(v) for v in value]
        inline = f"[{', '.join(items)}]"
        return inline if len(inline) <= 88 else "[\n" + "".join(f"  {i},\n" for i in items) + "]"
    if isinstance(value, dict):
        if not value:
            return "{}"
        return (
            "{ "
            + ", ".join(f"{_toml_key(str(k))} = {_toml_value(v)}" for k, v in value.items())
            + " }"
        )
    raise RecipeValidationError(f"Unsupported TOML value type: {type(value).__name__}")


def _emit_section(lines: list[str], header: str, fields: list[tuple[str, Any]]) -> None:
    lines.extend(["", header])
    for key, val in fields:
        if val is not None:
            lines.append(f"{key} = {_toml_value(val)}")


def _render_recipe_toml(recipe: Recipe) -> str:
    """Serialize a validated Recipe into clean, round-trip-valid agenv.toml text."""
    lines: list[str] = [f"schema_version = {_toml_value(recipe.schema_version)}"]
    _emit_section(
        lines,
        "[agent]",
        [
            ("name", recipe.agent.name),
            ("version", recipe.agent.version),
            ("description", recipe.agent.description),
            ("upstream_repo", recipe.agent.upstream_repo),
            ("upstream_ref", recipe.agent.upstream_ref),
            ("integration_mode", recipe.agent.integration_mode),
        ],
    )
    _emit_section(
        lines,
        "[runtime]",
        [
            ("python", recipe.runtime.python),
            ("node", recipe.runtime.node),
            ("system_bins", recipe.runtime.system_bins),
            ("install_steps", recipe.runtime.install_steps),
            ("shims", recipe.runtime.shims),
            ("env_passthrough", recipe.runtime.env_passthrough),
        ],
    )
    _emit_section(
        lines,
        "[isolation]",
        [
            ("workspace_mode", recipe.isolation.workspace_mode),
            ("sandbox", recipe.isolation.sandbox),
            ("readonly_paths", recipe.isolation.readonly_paths),
            ("hidden_paths", recipe.isolation.hidden_paths),
            ("gpu_passthrough", recipe.isolation.gpu_passthrough),
            ("extra_expose_paths", recipe.isolation.extra_expose_paths or None),
        ],
    )
    _emit_section(
        lines,
        "[fidelity]",
        [
            ("hash_protected_globs", recipe.fidelity.hash_protected_globs),
            ("verify_command", recipe.fidelity.verify_command),
            ("cleanup_command", recipe.fidelity.cleanup_command),
            ("preserve_roles", recipe.fidelity.preserve_roles),
        ],
    )
    _emit_section(
        lines,
        "[harness]",
        [
            ("capabilities", recipe.harness.capabilities),
            ("isolate_parent_context", recipe.harness.isolate_parent_context),
            ("model_tier", recipe.harness.model_tier),
            ("max_turns", recipe.harness.max_turns),
        ],
    )
    for mcp_spec in recipe.mcp:
        _emit_section(
            lines,
            "[[mcp]]",
            [
                ("name", mcp_spec.name),
                ("command", mcp_spec.command),
                ("args", mcp_spec.args),
                ("env", mcp_spec.env or None),
                (
                    "startup_timeout_s",
                    mcp_spec.startup_timeout_s if mcp_spec.startup_timeout_s != 15.0 else None,
                ),
            ],
        )
    for role in recipe.roles:
        _emit_section(
            lines,
            "[[roles]]",
            [
                ("id", role.id),
                ("phase", role.phase),
                ("description", role.description),
                ("prompt_source", role.prompt_source),
                ("readonly", role.readonly),
                ("readonly_paths", role.readonly_paths or None),
                ("hidden_paths", role.hidden_paths or None),
                ("allowed_tools", role.allowed_tools),
                ("model_tier", role.model_tier),
                ("max_turns", role.max_turns),
                ("skill_sources", role.skill_sources or None),
            ],
        )
    return "\n".join(lines).rstrip() + "\n"


def _infer_integration_mode(info: dict[str, Any]) -> IntegrationMode:
    if (
        info.get("has_mcp")
        or info.get("pyproject", {}).get("detected_deps", {}).get("mcp")
        or info.get("package_json", {}).get("mentions_mcp")
    ):
        return "mcp_orchestrated"
    mp = info.get("multi_phase_hints", {})
    if (
        mp.get("has_bench")
        or mp.get("has_numerics")
        or mp.get("has_formulator")
        or mp.get("signals")
    ):
        return "multi_phase_subagent"
    return "native_subagent"


def _render_worker_prompt(recipe: Recipe, info: dict[str, Any]) -> str:
    mode = recipe.agent.integration_mode
    if mode == "mcp_orchestrated":
        mcp_names = ", ".join(f"`{m.name}`" for m in recipe.mcp) or f"`{recipe.agent.name}`"
        workflow = [
            f"1. Drive upstream through scoped MCP server(s): {mcp_names}.",
            "2. Preserve upstream's role firewalls and `bwrap` confinement; do not bypass MCP.",
            "3. Never auto-merge or push delivery branches.",
        ]
    elif mode == "multi_phase_subagent":
        workflow = [
            "1. **Phase 1 (`formulator`)**: Prepare benchmark/judge assets, "
            "then stop for `agenv freeze`.",
            "2. **Phase 2 (`optimizer`)**: Optimize target code under read-only "
            "frozen judge mounts without reading hidden formulation notes.",
            "3. **Phase 3 (Accept Gate)**: Let `agenv verify <run_id>` check "
            "SHA-256 integrity and run final verification.",
        ]
    else:
        workflow = [
            "1. Inspect `workspace_dir` and apply minimal, focused changes.",
            "2. Run checks via `agenv exec <run_id> -- <cmd>` and report concise results.",
        ]

    lines = [
        f"# {recipe.agent.name} Isolated Worker Instructions",
        "",
        f"Wrapped upstream agent `{recipe.agent.name}` "
        f"(`integration_mode = {mode}`, commit `{recipe.agent.upstream_ref}`).",
        "",
        "## Hard Safety & Fidelity Rules",
        "1. Operate strictly inside `workspace_dir`; never mutate "
        "`~/.claude`, `~/.gemini`, or `~/.config`.",
        "2. Run shell commands via `agenv exec <run_id> -- <cmd>` "
        "so `bwrap` confinement stays active.",
        "3. Never edit read-only/SHA-256-protected files or read hidden paths.",
        "4. Never print or persist API keys or auth tokens.",
        "",
        "## Workflow",
        *workflow,
    ]
    if recipe.fidelity.verify_command:
        lines.extend(
            [
                "",
                "## Verification Command",
                f"```bash\nagenv exec <run_id> -- {recipe.fidelity.verify_command}\n```",
            ]
        )
    if summary := str(info.get("readme_summary", "")).strip():
        lines.extend(["", "## Upstream Summary", summary])
    return redact_secrets("\n".join(lines).rstrip() + "\n")


def _render_wrap_analysis(recipe: Recipe, info: dict[str, Any]) -> str:
    py = info.get("pyproject", {})
    pkg = info.get("package_json", {})
    mp = info.get("multi_phase_hints", {})
    deps = py.get("detected_deps", {})
    skills: list[str] = list(info.get("skill_paths", []))
    bwrap_refs: list[str] = list(info.get("bwrap_references", []))

    lines = [
        f"# WRAP_ANALYSIS: `{recipe.agent.name}`",
        "",
        "## 1. Automated Inspection Summary",
        f"- **Source Repository**: `{info.get('repo_ref', '')}`",
        f"- **Pinned Commit SHA**: `{recipe.agent.upstream_ref}`",
        f"- **Inferred Integration Mode**: `{recipe.agent.integration_mode}`",
        f"- **Python (`pyproject.toml`)**: `{py.get('present', False)}` "
        f"(`{recipe.runtime.python}`, scripts: `{list(py.get('console_scripts', {}))}`, "
        f"deps: `mcp={deps.get('mcp', False)} torch={deps.get('torch', False)} "
        f"pytest={deps.get('pytest', False)}`)",
        f"- **Node (`package.json`)**: `{pkg.get('present', False)}` "
        f"(bins: `{pkg.get('bin', [])}`, mentions_mcp: `{pkg.get('mentions_mcp', False)}`)",
        f"- **Skill Cards**: `{len(skills)}` | **Bubblewrap Refs**: `{len(bwrap_refs)}` | "
        f"**Tests**: `{info.get('has_tests', False)}` (`{info.get('tests_dir')}`)",
        f"- **Multi-Phase Signals**: `{mp.get('signals', [])}`",
    ]
    if info.get("readme_summary"):
        lines.append(f"- **README Summary**: {info['readme_summary']}")
    if skills:
        lines.extend(["", "### Discovered Skill Cards", *(f"- `upstream://{s}`" for s in skills)])
    if bwrap_refs:
        lines.extend(
            ["", "### Bubblewrap (`bwrap`) References", *(f"- `{r}`" for r in bwrap_refs[:15])]
        )

    lines.extend(
        [
            "",
            "## 2. Upstream Firewall & Isolation Audit",
            "- [ ] Confirm all upstream roles, `readonly_paths`, and `hidden_paths` "
            "match upstream context firewalls.",
            '- [ ] Keep `isolation.sandbox = "bwrap"`, `harness.isolate_parent_context = true`, '
            "and `gpu_passthrough = false` on CPU hosts.",
            "",
            "## 3. Frozen Checks & Deterministic Verification Audit",
            "- [ ] Populate `fidelity.hash_protected_globs`, `fidelity.verify_command`, "
            "and `fidelity.cleanup_command`.",
            "- [ ] Confirm worker prompts forbid auto-merging or pushing delivery branches.",
            "",
            "## 4. Smoke Verification Checklist",
            "```bash",
            "AGENV_HOME=/tmp/agenv-wrap-test agenv env create "
            f"./recipes/{recipe.agent.name}/agenv.toml",
            f"AGENV_HOME=/tmp/agenv-wrap-test agenv mount {recipe.agent.name} "
            "--target /path/to/fixture --harness claude,agy --model-profile deepseek-test",
            "AGENV_HOME=/tmp/agenv-wrap-test agenv verify <run_id>",
            "AGENV_HOME=/tmp/agenv-wrap-test agenv finish <run_id> --cleanup",
            "```",
            "- [ ] Confirm Claude & Antigravity adapters render valid frontmatter "
            "(no illegal `view_file`) and host `~/.claude`, `~/.gemini`, `~/.config` "
            "remain untouched.",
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
    mode = _infer_integration_mode(info)
    py = info.get("pyproject", {})
    pkg = info.get("package_json", {})
    mp = info.get("multi_phase_hints", {})
    deps = py.get("detected_deps", {})
    upstream_skills = [f"upstream://{p}" for p in info.get("skill_paths", [])]

    description = redact_secrets(
        re.sub(
            r"\s+",
            " ",
            str(
                py.get("description") or pkg.get("description") or info.get("readme_summary") or ""
            ).strip()
            or f"Wrapped {agent_name} specialized agent ({mode}).",
        )
    )
    if len(description) > 220:
        description = description[:217].rstrip() + "..."

    version = str(py.get("version") or pkg.get("version") or "0.1.0").strip()
    python_req = str(py.get("requires_python") or "").strip() or ">=3.11"
    node_req = (str(pkg.get("node_engine") or "").strip() or ">=22") if pkg.get("present") else None

    system_bins = ["git", "bwrap", *(["node", "npm"] if pkg.get("present") else [])]
    install_steps: list[str] = []
    if py.get("present"):
        install_steps.extend(
            ["uv venv .venv --python 3.12", "uv pip install --python .venv/bin/python {store_dir}"]
        )
    if pkg.get("present"):
        install_steps.append("npm --prefix {env_dir} install --no-audit --no-fund {store_dir}")

    shims = list(
        dict.fromkeys(s for s in [*py.get("console_scripts", {}).keys(), *pkg.get("bin", [])] if s)
    )
    env_passthrough = (
        [
            "DEEPSEEK_API_KEY",
            "ANTHROPIC_BASE_URL",
            "ANTHROPIC_AUTH_TOKEN",
            "OPENAI_API_KEY",
            "OPENAI_BASE_URL",
        ]
        if mode in ("mcp_orchestrated", "multi_phase_subagent")
        else ["DEEPSEEK_API_KEY", "OPENAI_API_KEY", "OPENAI_BASE_URL"]
    )

    hash_protected_globs: list[str] = []
    if mode == "multi_phase_subagent":
        if mp.get("has_bench"):
            hash_protected_globs.append("bench/**")
        if mp.get("has_numerics"):
            hash_protected_globs.append("numerics/**")
        hash_protected_globs = hash_protected_globs or ["bench/**", "numerics/**"]

    verify_command = ""
    if mode == "multi_phase_subagent" and mp.get("has_bench_script"):
        verify_command = "python3 bench/bench.py check --final"
    elif info.get("has_tests") and (py.get("present") or deps.get("pytest")):
        verify_command = "python3 -m pytest -q"
    elif pkg.get("present") and "test" in pkg.get("scripts", {}):
        verify_command = "npm test"

    capabilities = [
        "file_read",
        "file_write",
        "shell_exec",
        "search",
        *(["mcp"] if mode == "mcp_orchestrated" else []),
    ]

    mcp_entries: list[dict[str, Any]] = []
    if mode == "mcp_orchestrated":
        if shims:
            mcp_cmd, mcp_args = shims[0], ["serve"]
        elif py.get("present"):
            mcp_cmd, mcp_args = "python", ["-m", agent_name.replace("-", "_")]
        elif pkg.get("present"):
            mcp_cmd, mcp_args = "node", ["index.js"]
        else:
            mcp_cmd, mcp_args = agent_name, ["serve"]
        mcp_entries.append(
            {
                "name": agent_name,
                "command": mcp_cmd,
                "args": mcp_args,
                "env": {"XDG_CACHE_HOME": "{agenv_home}/cache"},
            }
        )

    if mode == "mcp_orchestrated":
        roles: list[dict[str, Any]] = [
            {
                "id": "orchestrator",
                "phase": 1,
                "description": (
                    f"Orchestrate {agent_name} via its scoped MCP server while preserving "
                    "upstream firewalls and bwrap confinement."
                ),
                "prompt_source": "local://prompts/worker.md",
                "readonly": False,
                "allowed_tools": list(capabilities),
                "skill_sources": upstream_skills,
            }
        ]
    elif mode == "multi_phase_subagent":
        ro_paths = [
            p
            for p, flag in (("bench", mp.get("has_bench")), ("numerics", mp.get("has_numerics")))
            if flag
        ] or ["bench", "numerics"]
        roles = [
            {
                "id": "formulator",
                "phase": 1,
                "description": (
                    f"Phase 1 Formulator for {agent_name}: build evaluation harness "
                    "and baseline before freeze."
                ),
                "prompt_source": "local://prompts/worker.md",
                "readonly": False,
                "allowed_tools": list(capabilities),
            },
            {
                "id": "optimizer",
                "phase": 2,
                "description": (
                    f"Phase 2 Optimizer for {agent_name}: iterate on target code "
                    "under bwrap read-only frozen judge paths."
                ),
                "prompt_source": "local://prompts/worker.md",
                "readonly": False,
                "readonly_paths": ro_paths,
                "hidden_paths": ["formulation", "prep"],
                "allowed_tools": list(capabilities),
                "skill_sources": upstream_skills,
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
                "skill_sources": upstream_skills,
            }
        ]

    recipe = Recipe.model_validate(
        {
            "schema_version": "1.0",
            "agent": {
                "name": agent_name,
                "version": version,
                "description": description,
                "upstream_repo": upstream_repo,
                "upstream_ref": upstream_ref,
                "integration_mode": mode,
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
                "max_turns": 30 if mode == "multi_phase_subagent" else 40,
            },
            "mcp": mcp_entries,
            "roles": roles,
        }
    )
    toml_text = redact_secrets(_render_recipe_toml(recipe))
    try:
        Recipe.model_validate(tomllib.loads(toml_text))
    except Exception as exc:  # pragma: no cover - defensive round-trip check
        raise RecipeValidationError(
            f"Generated agenv.toml failed round-trip validation: {exc}"
        ) from exc

    return (
        recipe,
        toml_text,
        _render_worker_prompt(recipe, info),
        _render_wrap_analysis(recipe, info),
    )


def _smoke_validate_recipe(*, recipe_dir: Path, toml_path: Path, store_dir: Path) -> None:
    """Load agenv.toml via load_recipe and dry-render all 4 harness adapters."""
    loaded_recipe, _ = load_recipe(toml_path)
    with tempfile.TemporaryDirectory(prefix="agenv-wrap-smoke-") as tmp_root_str:
        tmp_root = Path(tmp_root_str)
        smoke_home = tmp_root / "agenv-home"
        run_dir = smoke_home / "runs" / "wrap-smoke"
        target_repo = tmp_root / "target-repo"
        workspace_dir = run_dir / "workspace"
        shims_dir = smoke_home / "envs" / loaded_recipe.agent.name / "shims"
        for d in (run_dir, target_repo, workspace_dir, shims_dir):
            d.mkdir(parents=True, exist_ok=True)

        run_state = RunState(
            run_id="wrap-smoke",
            agent_name=loaded_recipe.agent.name,
            recipe_path=str(toml_path),
            harness=["claude", "agy", "codex", "dsh"],
            model_profile="deepseek-test",
            target_repo=str(target_repo),
            workspace_dir=str(workspace_dir),
            workspace_mode=loaded_recipe.isolation.workspace_mode,
            sandbox=loaded_recipe.isolation.sandbox,
            readonly_paths=list(loaded_recipe.isolation.readonly_paths),
            hidden_paths=list(loaded_recipe.isolation.hidden_paths),
            audit_log_path=str(run_dir / "audit.jsonl"),
        )
        adapters = (
            ClaudeCodeAdapter(),
            AntigravityAdapter(),
            CodexAdapter(),
            DshAdapter(),
        )
        artifacts_by_adapter = []
        for adapter in adapters:
            art = adapter.mount(
                loaded_recipe,
                run_state,
                target_root=target_repo,
                recipe_dir=recipe_dir,
                store_dir=store_dir,
                shims_dir=shims_dir,
            )
            if not art.generated_files:
                raise RecipeValidationError(
                    f"Smoke validation failed: {type(adapter).__name__} produced no subagent files."
                )
            for path in art.generated_files:
                content = path.read_text(encoding="utf-8")
                if path.suffix == ".md":
                    if not content.startswith("---\n"):
                        raise RecipeValidationError(
                            f"Smoke validation failed: missing frontmatter in {path}"
                        )
                    if isinstance(adapter, AntigravityAdapter) and "view_file" in content:
                        raise RecipeValidationError(
                            f"Smoke validation failed: illegal 'view_file' in {path}"
                        )
                elif path.suffix == ".toml":
                    parsed_toml = tomllib.loads(content)
                    for req_key in ("name", "description", "developer_instructions"):
                        if not parsed_toml.get(req_key):
                            raise RecipeValidationError(
                                f"Smoke validation failed: missing {req_key!r} in {path}"
                            )
                elif (
                    path.suffix in (".yml", ".yaml")
                    and "@deepseek-ai/dsh-agent-preset" not in content
                ):
                    raise RecipeValidationError(
                        f"Smoke validation failed: missing dsh-agent-preset in {path}"
                    )
            artifacts_by_adapter.append(art)

        if loaded_recipe.mcp and not all(a.mcp_configs for a in artifacts_by_adapter):
            raise RecipeValidationError(
                "Smoke validation failed: MCP recipe did not generate MCP configs "
                "for all 4 adapters."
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
        info, name_override=name_override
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
                    recipe_dir=stage_dir, toml_path=stage_toml, store_dir=store_dir
                )
        else:
            _smoke_validate_recipe(
                recipe_dir=target_out_dir,
                toml_path=target_out_dir / "agenv.toml",
                store_dir=store_dir,
            )
        smoke_validated = True

    return sanitize_json_value(
        {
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
    )
