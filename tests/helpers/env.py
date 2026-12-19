"""Shared environment, credential resolution, and repo-root helpers for tests."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
ENV_LOCAL_FILE = REPO_ROOT / ".env.local"


def _resolve_local_launcher(name: str) -> Path:
    project_local = REPO_ROOT / ".harness" / "bin" / name
    if project_local.is_file():
        return project_local
    return Path.home() / "bin" / name


def _resolve_node_bin() -> Path:
    project_node = REPO_ROOT / ".harness" / "node24" / "bin" / "node"
    if project_node.is_file():
        return project_node
    harness_node = Path.home() / ".harness" / "node24" / "bin" / "node"
    if harness_node.is_file():
        return harness_node
    found = shutil.which("node")
    return Path(found) if found else harness_node


def _resolve_dsh_harness_root() -> Path:
    project_dsh = REPO_ROOT / ".harness" / "dsh"
    if project_dsh.is_dir():
        return project_dsh
    return Path.home() / ".harness" / "dsh"


CLAUDE_LOCAL_BIN = _resolve_local_launcher("claude-local")
AGY_LOCAL_BIN = _resolve_local_launcher("agy-local")
CODEX_LOCAL_BIN = _resolve_local_launcher("codex-local")
DSH_LOCAL_BIN = _resolve_local_launcher("dsh-local")
NODE24_BIN = _resolve_node_bin()
DSH_HARNESS_ROOT = _resolve_dsh_harness_root()

DEFAULT_DEEPSEEK_BASE_URL = "https://api.deepseek.com"
DEFAULT_DEEPSEEK_MODEL = "deepseek-flash"


def parse_dsh_yaml_if_available(yaml_text: str) -> object | None:
    """Validate Cordis YAML (including !!js tags) using dsh's bundled js-yaml when installed."""
    if not (NODE24_BIN.is_file() and (DSH_HARNESS_ROOT / "node_modules" / "js-yaml").is_dir()):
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
        [str(NODE24_BIN), "--input-type=module", "-e", script],
        input=yaml_text,
        text=True,
        capture_output=True,
        cwd=str(DSH_HARNESS_ROOT),
        check=True,
    )
    return json.loads(proc.stdout)


def load_env_file_vars(path: Path = ENV_LOCAL_FILE) -> dict[str, str]:
    """Parse KEY=VALUE pairs from `.env.local` without printing or mutating `os.environ`."""
    parsed: dict[str, str] = {}
    if not path.is_file():
        return parsed
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if value.startswith("${") and value.endswith("}"):
            ref = value[2:-1]
            value = parsed.get(ref, os.environ.get(ref, value))
        parsed[key] = value
    return parsed


def resolve_deepseek_api_key(env_file: Path = ENV_LOCAL_FILE) -> str | None:
    """Resolve `DEEPSEEK_API_KEY` from process env or `.env.local` without logging secrets."""
    key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if key:
        return key
    file_vars = load_env_file_vars(env_file)
    file_key = file_vars.get("DEEPSEEK_API_KEY", "").strip()
    return file_key or None


def resolve_deepseek_config(env_file: Path = ENV_LOCAL_FILE) -> tuple[str | None, str, str]:
    """Return `(api_key, base_url, model)` for OpenAI-compatible DeepSeek endpoints."""
    file_vars = load_env_file_vars(env_file)
    api_key = (
        os.environ.get("DEEPSEEK_API_KEY", "").strip()
        or file_vars.get("DEEPSEEK_API_KEY", "").strip()
        or None
    )
    base_url = (
        os.environ.get("OPENAI_BASE_URL", "").strip()
        or file_vars.get("OPENAI_BASE_URL", "").strip()
        or DEFAULT_DEEPSEEK_BASE_URL
    )
    model = (
        os.environ.get("AGPKG_TEST_MODEL", "").strip()
        or file_vars.get("AGPKG_TEST_MODEL", "").strip()
        or DEFAULT_DEEPSEEK_MODEL
    )
    return api_key, base_url, model


def require_live_prereqs(
    claude_bin: Path = CLAUDE_LOCAL_BIN,
    env_file: Path = ENV_LOCAL_FILE,
) -> str:
    """Skip test if `claude-local` or `DEEPSEEK_API_KEY` is unavailable; return API key."""
    if not claude_bin.is_file():
        pytest.skip(f"Standalone claude-local not found at {claude_bin}")
    api_key = resolve_deepseek_api_key(env_file)
    if not api_key:
        pytest.skip("DEEPSEEK_API_KEY not configured in environment or .env.local")
    return api_key


def isolated_env(
    agpkg_home: Path,
    *,
    claude_cfg: Path | None = None,
    xdg_cache_home: Path | None = None,
    codex_home: Path | None = None,
    dsh_home: Path | None = None,
    extra: dict[str, str] | None = None,
) -> dict[str, str]:
    """Build a subprocess environment strictly isolated under `tmp_path`."""
    cache_dir = xdg_cache_home or (agpkg_home / "cache")
    codex_dir = codex_home or (agpkg_home / "codex-home")
    dsh_dir = dsh_home or (agpkg_home / "dsh-home")
    cache_dir.mkdir(parents=True, exist_ok=True)
    codex_dir.mkdir(parents=True, exist_ok=True)

    env = os.environ.copy()
    venv_bin = str(Path(sys.executable).parent)
    env["PATH"] = f"{venv_bin}{os.pathsep}{env.get('PATH', '')}"
    env["AGPKG_HOME"] = str(agpkg_home)
    env["XDG_CACHE_HOME"] = str(cache_dir)
    env["CODEX_HOME"] = str(codex_dir)
    env["DSH_HOME"] = str(dsh_dir)
    if claude_cfg is not None:
        env["CLAUDE_CONFIG_DIR"] = str(claude_cfg)
    if extra:
        env.update(extra)
    return env


def deepseek_isolated_env(
    agpkg_home: Path,
    claude_cfg: Path,
    api_key: str,
    *,
    extra: dict[str, str] | None = None,
) -> dict[str, str]:
    """Build an isolated DeepSeek (Anthropic + OpenAI) test environment for Claude Code."""
    deepseek_vars = {
        "DEEPSEEK_API_KEY": api_key,
        "ANTHROPIC_BASE_URL": "https://api.deepseek.com/anthropic",
        "ANTHROPIC_AUTH_TOKEN": api_key,
        "ANTHROPIC_MODEL": "deepseek-flash[1m]",
        "ANTHROPIC_DEFAULT_OPUS_MODEL": "deepseek-flash[1m]",
        "ANTHROPIC_DEFAULT_SONNET_MODEL": "deepseek-flash[1m]",
        "ANTHROPIC_DEFAULT_HAIKU_MODEL": "deepseek-flash",
        "CLAUDE_CODE_SUBAGENT_MODEL": "deepseek-flash",
        "OPENAI_BASE_URL": DEFAULT_DEEPSEEK_BASE_URL,
        "OPENAI_API_KEY": api_key,
        "AGPKG_TEST_MODEL": DEFAULT_DEEPSEEK_MODEL,
    }
    if extra:
        deepseek_vars.update(extra)
    return isolated_env(agpkg_home, claude_cfg=claude_cfg, extra=deepseek_vars)


deepseek_claude_env = deepseek_isolated_env
