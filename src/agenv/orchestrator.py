"""One-command isolated workflow orchestrator (`agenv run`).

Wraps the full agenv lifecycle (`prepare -> freeze -> harness exec -> verify -> finish`)
into a single conda-like ergonomic entrypoint while preserving strict zero-global-pollution,
minimal child-env allowlisting, OS sandbox boundaries, platform compatibility checks, and
fail-closed verification.
"""

from __future__ import annotations

import contextlib
import ipaddress
import os
import subprocess
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from agenv.adapters.base import guard_not_home_target, resolve_model
from agenv.adapters.codex import build_codex_exec_command, render_codex_multi_agent_config
from agenv.adapters.dsh import build_dsh_headless_command, render_dsh_runner_overlay_yaml
from agenv.bootloader import render_boot_md
from agenv.env_manager import create_env, inspect_env
from agenv.errors import AgenvError, RecipeValidationError
from agenv.integrations.nanolize import (
    cleanup_nanolize_run,
    provision_nanolize_cli_run,
    verify_nanolize_run,
)
from agenv.integrations.researchboost import freeze_rba_phase1, verify_rba_accept_gate
from agenv.paths import (
    atomic_write_text,
    current_host_platform,
    get_agenv_home,
    get_envs_dir,
    run_dir_for,
)
from agenv.profiles import (
    ModelProfileSpec,
    get_active_profile_name,
    resolve_custom_profile_spec,
)
from agenv.project import DEFAULT_MANIFEST_FILENAME, load_project_manifest
from agenv.quickstart import ALL_HARNESSES, detect_installed_harnesses
from agenv.redaction import redact_secrets
from agenv.runner import (
    append_audit_log,
    create_run,
    finish_run,
    freeze_run,
    inspect_run,
    load_run_state,
    save_run_state,
    verify_run,
)
from agenv.sandbox import VALID_SANDBOX_MODES, resolve_effective_sandbox
from agenv.schema import HarnessName, ModelTier, Recipe, SandboxMode, load_recipe, parse_agent_coord

# Strict non-secret OS environment allowlist forwarded into harness subprocesses.
_SAFE_BASE_ENV_KEYS: tuple[str, ...] = (
    "PATH",
    "HOME",
    "USER",
    "LOGNAME",
    "SHELL",
    "TERM",
    "COLORTERM",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TMPDIR",
    "TZ",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "NO_PROXY",
    "http_proxy",
    "https_proxy",
    "no_proxy",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "REQUESTS_CA_BUNDLE",
    "NODE_EXTRA_CA_CERTS",
    "UV_PYTHON",
    "UV_CACHE_DIR",
)

# Default provider auth env vars per harness when using built-in profiles.
_BUILTIN_HARNESS_AUTH_VARS: dict[HarnessName, tuple[str, ...]] = {
    "claude": ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL"),
    "codex": ("OPENAI_API_KEY", "OPENAI_BASE_URL", "DEEPSEEK_API_KEY"),
    "dsh": ("DEEPSEEK_API_KEY", "DEEPSEEK_BASE_URL", "OPENAI_API_KEY"),
    "agy": ("GEMINI_API_KEY", "GOOGLE_API_KEY", "DEEPSEEK_API_KEY"),
}

_ALL_PROVIDER_AUTH_VARS: frozenset[str] = frozenset(
    {
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
        "ANTHROPIC_BASE_URL",
        "OPENAI_API_KEY",
        "OPENAI_BASE_URL",
        "DEEPSEEK_API_KEY",
        "DEEPSEEK_BASE_URL",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "GOOGLE_GEMINI_BASE_URL",
    }
)


def _decode_timeout_stream(data: str | bytes | None) -> str:
    if data is None:
        return ""
    if isinstance(data, bytes):
        return data.decode("utf-8", errors="replace")
    return data


def _resolve_project_defaults(target_root: Path) -> dict[str, Any]:
    """Read optional `agenv.project.toml` defaults (fails closed if file exists and is invalid)."""
    manifest_path = target_root / DEFAULT_MANIFEST_FILENAME
    if not manifest_path.exists() and not manifest_path.is_symlink():
        return {}
    manifest = load_project_manifest(manifest_path)
    return {
        "manifest_path": str(manifest_path),
        "harnesses": list(manifest.defaults.harnesses),
        "model_profile": manifest.defaults.model_profile,
        "sandbox": manifest.defaults.sandbox,
    }


def _resolve_installed_env_paths(
    agent_name: str,
    *,
    agenv_home: Path | None = None,
) -> tuple[Path | None, Path | None]:
    env_meta_file = get_envs_dir(agenv_home) / agent_name / "env.json"
    if not env_meta_file.is_file():
        return None, None
    try:
        meta = inspect_env(agent_name, agenv_home=agenv_home)
    except AgenvError:
        return None, None
    store_dir = Path(meta.store_dir) if meta.store_dir else None
    shims_dir = Path(meta.shims_dir) if meta.shims_dir else None
    return store_dir, shims_dir


def _build_orchestrator_prompt(
    *,
    boot_doc_path: str,
    run_id: str,
    role_id: str | None,
    workspace_dir: str,
    task: str,
) -> str:
    role_clause = f" --role {role_id}" if role_id else ""
    parts = [
        f"Read the agenv execution contract at `{boot_doc_path}` FIRST before taking any action.",
        f"Operate strictly inside `{workspace_dir}` and run ALL shell commands via "
        f"`agenv exec {run_id}{role_clause} -- <cmd>`.",
        "Do NOT touch host global directories (~/.claude, ~/.codex, ~/.dsh, ~/.gemini) or "
        "protected/hidden paths.",
    ]
    if task.strip():
        parts.append(f"Task: {task.strip()}")
    return "\n\n".join(parts)


def _merge_no_proxy(*existing_values: str) -> str:
    """Merge NO_PROXY values and append loopback hosts without clobbering wildcards or entries."""
    tokens: list[str] = []
    seen: set[str] = set()
    for raw in existing_values:
        for tok in raw.split(","):
            cleaned = tok.strip()
            if not cleaned:
                continue
            if cleaned == "*":
                return "*"
            key = cleaned.lower()
            if key not in seen:
                tokens.append(cleaned)
                seen.add(key)
    for host in ("127.0.0.1", "localhost", "::1"):
        if host not in seen:
            tokens.append(host)
            seen.add(host)
    return ",".join(tokens)


def _is_loopback_host(host: str) -> bool:
    """Return True for localhost and any IPv4/IPv6 loopback address."""
    normalized = host.strip().lower().rstrip(".")
    if not normalized:
        return False
    if normalized == "localhost":
        return True
    try:
        return ipaddress.ip_address(normalized).is_loopback
    except ValueError:
        return False


def _is_official_deepseek_url(url: str) -> bool:
    """Return True for official DeepSeek root/v1 HTTPS URLs where dsh uses built-in routing."""
    parsed = urlparse(url.strip())
    return (
        parsed.scheme.lower() == "https"
        and (parsed.hostname or "").lower() == "api.deepseek.com"
        and parsed.port in (None, 443)
        and parsed.path.rstrip("/") in ("", "/v1")
    )


def _is_official_anthropic_url(url: str) -> bool:
    """Return True for official Anthropic API URLs where Bearer ANTHROPIC_AUTH_TOKEN conflicts."""
    parsed = urlparse(url.strip())
    return (
        parsed.scheme.lower() == "https"
        and (parsed.hostname or "").lower() == "api.anthropic.com"
        and parsed.port in (None, 443)
    )


def _claude_needs_auth_token(harness: HarnessName, custom: ModelProfileSpec) -> bool:
    """Return True when a custom Anthropic-compatible gateway expects ANTHROPIC_AUTH_TOKEN."""
    return (
        harness == "claude"
        and bool(custom.base_url.strip())
        and not _is_official_anthropic_url(custom.base_url)
    )


def _target_auth_and_url_vars(
    harness: HarnessName,
    custom: ModelProfileSpec,
) -> tuple[str, str]:
    """Choose the harness-appropriate `(api_key_target_var, base_url_target_var)` pair."""
    if harness == "claude":
        return "ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL"
    if harness == "codex":
        return "OPENAI_API_KEY", "OPENAI_BASE_URL"
    if harness == "dsh":
        return "DEEPSEEK_API_KEY", "DEEPSEEK_BASE_URL"
    if harness == "agy":
        return "GEMINI_API_KEY", "GOOGLE_GEMINI_BASE_URL"
    if custom.provider == "anthropic":
        return "ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL"
    if custom.provider == "deepseek":
        return "DEEPSEEK_API_KEY", "DEEPSEEK_BASE_URL"
    return "OPENAI_API_KEY", "OPENAI_BASE_URL"


def _build_harness_invocation(
    *,
    harness: HarnessName,
    binary: str,
    prompt: str,
    model: str,
    is_readonly: bool,
    run_dir: Path,
    harness_home: Path,
    agenv_home: Path,
    model_profile: str,
    requested_sandbox: SandboxMode,
    effective_sandbox: SandboxMode,
) -> tuple[list[str], dict[str, str], list[str], dict[str, str]]:
    """Build harness CLI argv, non-secret env overrides, referenced key vars, and key mappings."""
    xdg_root = harness_home / ".xdg"
    env_overrides: dict[str, str] = {
        "AGENV_HOME": str(agenv_home),
        "AGENV_SANDBOX": requested_sandbox,
        "XDG_CONFIG_HOME": str(xdg_root / "config"),
        "XDG_CACHE_HOME": str(xdg_root / "cache"),
        "XDG_DATA_HOME": str(xdg_root / "data"),
        "XDG_STATE_HOME": str(xdg_root / "state"),
    }
    env_var_refs: list[str] = []
    runtime_key_mappings: dict[str, str] = {}

    custom = resolve_custom_profile_spec(model_profile, agenv_home=agenv_home)
    if custom is not None:
        key_target_var, url_target_var = _target_auth_and_url_vars(harness, custom)
        if custom.base_url:
            # dsh's built-in deepseek-official provider already routes to api.deepseek.com;
            # setting DEEPSEEK_BASE_URL to root/v1 overrides its native endpoint path (404).
            skip_default_dsh_url = (
                harness == "dsh"
                and custom.provider == "deepseek"
                and _is_official_deepseek_url(custom.base_url)
            )
            if not skip_default_dsh_url:
                env_overrides[url_target_var] = custom.base_url
            parsed_host = (urlparse(custom.base_url).hostname or "").lower()
            if _is_loopback_host(parsed_host):
                merged_np = _merge_no_proxy(
                    os.environ.get("NO_PROXY", ""),
                    os.environ.get("no_proxy", ""),
                    parsed_host,
                )
                env_overrides["NO_PROXY"] = merged_np
                env_overrides["no_proxy"] = merged_np
            if harness == "claude":
                env_overrides["ANTHROPIC_MODEL"] = model
                env_overrides["ANTHROPIC_DEFAULT_OPUS_MODEL"] = custom.strong_model
                env_overrides["ANTHROPIC_DEFAULT_SONNET_MODEL"] = custom.balanced_model
                env_overrides["ANTHROPIC_DEFAULT_HAIKU_MODEL"] = custom.fast_model
                env_overrides["CLAUDE_CODE_SUBAGENT_MODEL"] = model
        if custom.api_key_env:
            env_var_refs.append(custom.api_key_env)
            if _claude_needs_auth_token(harness, custom):
                runtime_key_mappings["ANTHROPIC_AUTH_TOKEN"] = f"${custom.api_key_env}"
            else:
                runtime_key_mappings[key_target_var] = f"${custom.api_key_env}"

    # On macOS, Apple Seatbelt forbids nesting `sandbox-exec` inside an outer Seatbelt
    # sandbox; let `agenv exec` enforce the per-path Seatbelt boundary for writable runs.
    mac_nested_seatbelt = (
        current_host_platform() == "darwin"
        and effective_sandbox == "seatbelt"
        and not is_readonly
    )
    outer_writable_mode = "danger-full-access" if mac_nested_seatbelt else "workspace-write"

    if harness == "claude":
        env_overrides["CLAUDE_CONFIG_DIR"] = str(harness_home / ".claude")
        argv = [
            binary,
            "-p",
            prompt,
            "--model",
            model,
            "--dangerously-skip-permissions",
            "--output-format",
            "json",
        ]
        if is_readonly:
            argv.extend(["--disallowedTools", "Edit,Write,NotebookEdit"])
    elif harness == "codex":
        codex_home = harness_home / ".codex"
        env_overrides["CODEX_HOME"] = str(codex_home)
        argv = build_codex_exec_command(
            prompt=prompt,
            codex_bin=binary,
            sandbox_mode="read-only" if is_readonly else outer_writable_mode,
            approval_policy="never",
            ephemeral=True,
            json_output=True,
            model=model,
        )
    elif harness == "dsh":
        env_overrides["DSH_HOME"] = str(harness_home / ".dsh")
        env_overrides["DSH_AGENTS_HOME"] = str(harness_home / ".agents")
        overlay_path = run_dir / "dsh-runner.yml"
        argv = build_dsh_headless_command(
            overlay_path=overlay_path,
            prompt=prompt,
            dsh_bin=binary,
            permission_mode="read-only" if is_readonly else outer_writable_mode,
            approval_policy="never",
            json_output=True,
        )
    elif harness == "agy":
        # Stock `agy` reads/writes $HOME/.gemini/antigravity-cli; override HOME directly so
        # both stock `agy` and `agy-local` wrappers stay strictly inside run-scoped harness_home.
        env_overrides["HOME"] = str(harness_home)
        env_overrides["GEMINI_CLI_HOME"] = str(harness_home / ".gemini")
        env_overrides["AGY_ISOLATED_HOME"] = str(harness_home)
        argv = [binary, "-p", prompt]
        if custom is not None:
            argv.extend(["--settings", '{"modelProvider":"gemini"}'])
        if is_readonly:
            argv.extend(["--mode", "plan", "--output-format", "json"])
        else:
            argv.extend(["--dangerously-skip-permissions", "--output-format", "json"])
    else:
        raise RecipeValidationError(f"Unsupported harness: {harness!r}")

    return argv, env_overrides, env_var_refs, runtime_key_mappings


def _build_isolated_child_env(
    *,
    harness: HarnessName,
    recipe: Recipe,
    env_overrides: dict[str, str],
    model_profile: str,
    agenv_home: Path,
) -> tuple[dict[str, str], list[str]]:
    """Build a minimal allowlisted subprocess env and collect secret values for redaction.

    Never copies unrelated ambient secrets (AWS/GH/etc.), never sends another provider's
    ambient key to a custom profile's `base_url`, and maps `custom.api_key_env` in-memory
    only after verifying it is set.
    """
    child_env: dict[str, str] = {}
    extra_secrets: list[str] = []

    for key in _SAFE_BASE_ENV_KEYS:
        val = os.environ.get(key)
        if val is not None:
            child_env[key] = val

    # Forward explicit recipe env_passthrough vars (except conflicting provider auth vars
    # when a custom profile overrides them).
    custom = resolve_custom_profile_spec(model_profile, agenv_home=agenv_home)
    for key in recipe.runtime.env_passthrough:
        if custom is not None and key in _ALL_PROVIDER_AUTH_VARS and key != custom.api_key_env:
            continue
        val = os.environ.get(key)
        if val is not None:
            child_env[key] = val

    if custom is not None:
        if custom.api_key_env:
            secret_val = os.environ.get(custom.api_key_env, "").strip()
            if not secret_val:
                raise AgenvError(
                    f"Active profile {custom.name!r} requires environment variable "
                    f"{custom.api_key_env!r}, which is not set. Run "
                    f"`agenv profile check {custom.name}` after exporting it."
                )
            key_target_var, _ = _target_auth_and_url_vars(harness, custom)
            child_env[custom.api_key_env] = secret_val
            if _claude_needs_auth_token(harness, custom):
                # Anthropic-compatible third-party gateways (e.g., DeepSeek Anthropic API)
                # authenticate headless Claude Code via ANTHROPIC_AUTH_TOKEN without conflicting
                # with ANTHROPIC_API_KEY.
                child_env["ANTHROPIC_AUTH_TOKEN"] = secret_val
            else:
                child_env[key_target_var] = secret_val
            extra_secrets.append(secret_val)
    elif model_profile == "deepseek-test":
        ds_val = os.environ.get("DEEPSEEK_API_KEY", "").strip()
        if ds_val:
            child_env["DEEPSEEK_API_KEY"] = ds_val
            extra_secrets.append(ds_val)
    else:
        for auth_key in _BUILTIN_HARNESS_AUTH_VARS.get(harness, ()):
            val = os.environ.get(auth_key)
            if val:
                child_env[auth_key] = val
                if auth_key.endswith(("_KEY", "_TOKEN")):
                    extra_secrets.append(val)

    child_env.update(env_overrides)
    return child_env, extra_secrets


def _check_platform_compatibility(
    recipe: Recipe,
    *,
    strict_platform: bool,
) -> list[dict[str, str]]:
    host_plat = current_host_platform()
    warnings: list[dict[str, str]] = []
    if host_plat not in recipe.runtime.platforms:
        note = recipe.runtime.platform_notes or (
            f"Recipe {recipe.canonical_coord()} declares platforms={recipe.runtime.platforms}, "
            f"but current host is {host_plat}."
        )
        warnings.append(
            {
                "coord": recipe.canonical_coord(),
                "name": recipe.agent.name,
                "host_platform": host_plat,
                "supported_platforms": ",".join(recipe.runtime.platforms),
                "requires_linux_bwrap_internal": str(
                    recipe.runtime.requires_linux_bwrap_internal
                ).lower(),
                "note": note,
            }
        )
        if strict_platform:
            raise AgenvError(
                f"Platform mismatch for {recipe.canonical_coord()} on host {host_plat!r}: {note}"
            )
    return warnings


def plan_agent_run(
    ref: str,
    *,
    target_root: Path,
    task: str = "",
    harness: str | None = None,
    model_profile: str | None = None,
    sandbox: str | None = None,
    auto_env: bool = False,
    no_freeze: bool = False,
    no_verify: bool = False,
    keep_workspace: bool = False,
    strict_platform: bool = False,
    run_id: str | None = None,
    agenv_home: Path | None = None,
    recipes_dir: Path | None = None,
) -> dict[str, Any]:
    """Compute a side-effect-free execution plan for `agenv run` (powers `--dry-run`)."""
    resolved_target = guard_not_home_target(target_root)
    if not resolved_target.is_dir():
        raise AgenvError(f"Target project directory does not exist: {resolved_target}")

    resolved_home = get_agenv_home(agenv_home).resolve()
    proj_defaults = _resolve_project_defaults(resolved_target)

    pkg_ref, role_id, _ = parse_agent_coord(ref)
    recipe, recipe_path = load_recipe(pkg_ref, recipes_dir=recipes_dir, agenv_home=resolved_home)
    selected_role = recipe.get_role(role_id) if role_id is not None else None
    is_readonly = (
        selected_role.readonly
        if selected_role is not None
        else (bool(recipe.roles) and all(r.readonly for r in recipe.roles))
    )

    platform_warnings = _check_platform_compatibility(recipe, strict_platform=strict_platform)

    # Resolve harness: explicit CLI flag > agenv.project.toml > first detected > "claude"
    probes = detect_installed_harnesses(workspace_root=resolved_target)
    if harness:
        chosen_harness = harness.strip().lower()
        if chosen_harness not in ALL_HARNESSES:
            allowed = ", ".join(ALL_HARNESSES)
            raise RecipeValidationError(
                f"Unsupported harness {harness!r}; expected one of: {allowed}"
            )
        selected_harness: HarnessName = chosen_harness  # type: ignore[assignment]
    elif proj_defaults.get("harnesses"):
        selected_harness = proj_defaults["harnesses"][0]
    else:
        detected = [h for h in ALL_HARNESSES if probes[h]["available"]]
        selected_harness = detected[0] if detected else "claude"

    resolved_profile = (
        (model_profile.strip() if model_profile else "")
        or str(proj_defaults.get("model_profile") or "")
        or get_active_profile_name(resolved_home)
    )

    tier: ModelTier = (
        selected_role.model_tier if selected_role and selected_role.model_tier else None
    ) or recipe.harness.model_tier
    resolved_model = resolve_model(
        tier,
        selected_harness,
        resolved_profile,
        agenv_home=resolved_home,
    )

    requested_sandbox_raw: str = (
        (sandbox.strip() if sandbox else "")
        or str(proj_defaults.get("sandbox") or "")
        or recipe.isolation.sandbox
    )
    if requested_sandbox_raw not in VALID_SANDBOX_MODES:
        allowed_sb = ", ".join(sorted(VALID_SANDBOX_MODES))
        raise RecipeValidationError(
            f"Unsupported sandbox {requested_sandbox_raw!r}; expected one of: {allowed_sb}"
        )
    requested_sandbox: SandboxMode = requested_sandbox_raw  # type: ignore[assignment]
    effective_sandbox, sandbox_reason = resolve_effective_sandbox(requested_sandbox)

    store_dir, shims_dir = _resolve_installed_env_paths(
        recipe.agent.name,
        agenv_home=resolved_home,
    )
    needs_env = bool(recipe.agent.upstream_repo or recipe.runtime.install_steps)
    env_installed = store_dir is not None or (
        get_envs_dir(resolved_home) / recipe.agent.name / "env.json"
    ).is_file()
    env_needs_install = needs_env and not env_installed

    probe = probes[selected_harness]
    harness_bin = str(probe["binary"] or selected_harness)
    preview_run_id = run_id or "<generated-run-id>"
    preview_run_dir = resolved_home / "runs" / preview_run_id
    preview_boot = (
        str(preview_run_dir / f"BOOT-{role_id}.md")
        if role_id
        else str(preview_run_dir / "BOOT.md")
    )
    preview_ws = str(preview_run_dir / "workspace")
    preview_prompt = _build_orchestrator_prompt(
        boot_doc_path=preview_boot,
        run_id=preview_run_id,
        role_id=role_id,
        workspace_dir=preview_ws,
        task=task,
    )
    argv, env_overrides, api_key_envs, key_mappings = _build_harness_invocation(
        harness=selected_harness,
        binary=harness_bin,
        prompt=preview_prompt,
        model=resolved_model,
        is_readonly=is_readonly,
        run_dir=preview_run_dir,
        harness_home=preview_run_dir / "harness-home",
        agenv_home=resolved_home,
        model_profile=resolved_profile,
        requested_sandbox=requested_sandbox,
        effective_sandbox=effective_sandbox,
    )

    steps: list[str] = []
    if env_needs_install:
        steps.append(
            f"env_create:{recipe.agent.name}"
            if auto_env
            else (
                f"require_env:{recipe.agent.name} "
                "(missing; pass --auto-env or run agenv env create)"
            )
        )
    steps.append(f"prepare:{recipe.canonical_coord()}{f'@{role_id}' if role_id else ''}")
    if not no_freeze:
        steps.append("freeze")
    steps.append(f"harness_exec:{selected_harness}")
    if not no_verify:
        steps.append("verify")
    steps.append("finish:keep" if keep_workspace else "finish:cleanup")

    return {
        "ok": True,
        "dry_run": True,
        "ref": ref,
        "coord": recipe.canonical_coord(),
        "agent_name": recipe.agent.name,
        "role": role_id,
        "readonly": is_readonly,
        "target_root": str(resolved_target),
        "project_manifest": proj_defaults.get("manifest_path"),
        "agenv_home": str(resolved_home),
        "recipe_path": str(recipe_path),
        "harness": selected_harness,
        "harness_available": bool(probe["available"]),
        "harness_binary": probe["binary"],
        "bootloader_installed": bool(probe["bootloader_installed"]),
        "model_profile": resolved_profile,
        "model_tier": tier,
        "resolved_model": resolved_model,
        "requested_sandbox": requested_sandbox,
        "effective_sandbox": effective_sandbox,
        "sandbox_reason": sandbox_reason,
        "env_required": needs_env,
        "env_installed": env_installed,
        "env_needs_install": env_needs_install,
        "auto_env": auto_env,
        "command": argv,
        "isolated_env_vars": env_overrides,
        "referenced_api_key_envs": api_key_envs,
        "runtime_key_mappings": key_mappings,
        "platform_warnings": platform_warnings,
        "steps": steps,
    }


def execute_agent_run(
    ref: str,
    *,
    target_root: Path,
    task: str = "",
    harness: str | None = None,
    model_profile: str | None = None,
    sandbox: str | None = None,
    auto_env: bool = False,
    no_freeze: bool = False,
    no_verify: bool = False,
    keep_workspace: bool = False,
    strict_platform: bool = False,
    timeout_s: float = 600.0,
    dry_run: bool = False,
    run_id: str | None = None,
    agenv_home: Path | None = None,
    recipes_dir: Path | None = None,
) -> dict[str, Any]:
    """Execute an isolated workflow run (`prepare -> freeze -> harness -> verify -> finish`)."""
    if timeout_s <= 0:
        raise AgenvError(f"Timeout must be > 0 seconds, got {timeout_s}")

    plan = plan_agent_run(
        ref,
        target_root=target_root,
        task=task,
        harness=harness,
        model_profile=model_profile,
        sandbox=sandbox,
        auto_env=auto_env,
        no_freeze=no_freeze,
        no_verify=no_verify,
        keep_workspace=keep_workspace,
        strict_platform=strict_platform,
        run_id=run_id,
        agenv_home=agenv_home,
        recipes_dir=recipes_dir,
    )
    if dry_run:
        return plan

    resolved_target = Path(plan["target_root"])
    if not plan["harness_available"] or not plan["harness_binary"]:
        raise AgenvError(
            f"Selected harness {plan['harness']!r} is not installed or not on PATH. "
            "Install the harness CLI or select an installed one with `--harness`."
        )

    resolved_home = Path(plan["agenv_home"])
    recipe_path = Path(plan["recipe_path"])
    recipe, _ = load_recipe(recipe_path, recipes_dir=recipes_dir, agenv_home=resolved_home)
    role_id: str | None = plan["role"]
    selected_role = recipe.get_role(role_id) if role_id is not None else None
    selected_harness: HarnessName = plan["harness"]
    resolved_profile: str = plan["model_profile"]
    requested_sandbox: SandboxMode = plan["requested_sandbox"]
    tier: ModelTier = plan["model_tier"]

    # Validate custom profile API key env var BEFORE creating worktree / run artifacts.
    custom = resolve_custom_profile_spec(resolved_profile, agenv_home=resolved_home)
    if custom is not None and custom.api_key_env and not os.environ.get(
        custom.api_key_env, ""
    ).strip():
        raise AgenvError(
            f"Active profile {custom.name!r} requires environment variable "
            f"{custom.api_key_env!r}, which is not set. Run "
            f"`agenv profile check {custom.name}` after exporting it."
        )

    if plan["env_needs_install"]:
        if not auto_env:
            raise AgenvError(
                f"Upstream environment for {recipe.agent.name!r} is not installed. "
                f"Run `agenv env create {recipe.agent.name}` first or pass `--auto-env`."
            )
        create_env(
            recipe_path,
            agenv_home=resolved_home,
            force=False,
            recipes_dir=recipes_dir,
        )

    store_dir, shims_dir = _resolve_installed_env_paths(
        recipe.agent.name,
        agenv_home=resolved_home,
    )
    effective_phase = selected_role.phase if selected_role is not None else 1

    # Apply requested sandbox override on an in-memory recipe copy so create_run records it.
    run_recipe = recipe
    if requested_sandbox != recipe.isolation.sandbox:
        iso_copy = recipe.isolation.model_copy(update={"sandbox": requested_sandbox})
        run_recipe = recipe.model_copy(update={"isolation": iso_copy})

    state = create_run(
        run_recipe,
        recipe_path,
        resolved_target,
        run_id=run_id,
        harness=[selected_harness],
        model_profile=resolved_profile,
        mode="bootloader",
        phase=effective_phase,
        agenv_home=resolved_home,
    )

    cleanup_summary: dict[str, Any] | None = None
    verification_payload: dict[str, Any] | None = None
    audit_summary: dict[str, Any] | None = None
    harness_rc = -1
    stdout_text = ""
    stderr_text = ""

    try:
        if (
            recipe.agent.name == "nanolize"
            and "provisioned_assets" not in state.metadata
            and (get_envs_dir(resolved_home) / "nanolize" / "env.json").is_file()
        ):
            env_meta = inspect_env("nanolize", agenv_home=resolved_home)
            state.metadata["provisioned_assets"] = provision_nanolize_cli_run(
                state,
                env_meta,
                model_profile=state.model_profile,
            )

        boot_path = render_boot_md(
            run_recipe,
            state,
            recipe_dir=recipe_path.parent,
            store_dir=store_dir,
            shims_dir=shims_dir,
            phase=None if role_id is not None else effective_phase,
            role_id=role_id,
        )
        state.boot_doc_path = str(boot_path)
        if role_id is not None:
            state.metadata["active_role"] = role_id
        save_run_state(state, agenv_home=resolved_home)

        if not no_freeze:
            ws = Path(state.workspace_dir)
            if (
                state.agent_name == "researchboost"
                and (ws / "bench").is_dir()
                and (ws / "numerics").is_dir()
                and (ws / "task").is_dir()
            ):
                freeze_rba_phase1(state.run_id, agenv_home=resolved_home)
            else:
                freeze_run(state.run_id, agenv_home=resolved_home)
            # Reload persisted run state so metadata (e.g. rba_judge_manifest_path) stays fresh.
            state = load_run_state(state.run_id, agenv_home=resolved_home)

        run_dir = run_dir_for(state.run_id, agenv_home=resolved_home).resolve()
        harness_home = run_dir / "harness-home"
        harness_home.mkdir(parents=True, exist_ok=True)
        with contextlib.suppress(OSError):
            os.chmod(harness_home, 0o700)

        for xdg_sub in ("config", "cache", "data", "state"):
            (harness_home / ".xdg" / xdg_sub).mkdir(parents=True, exist_ok=True)

        if selected_harness == "codex":
            codex_cfg_path = harness_home / ".codex" / "config.toml"
            codex_cfg = render_codex_multi_agent_config(
                trusted_paths=[resolved_target, Path(state.workspace_dir)],
            )
            atomic_write_text(codex_cfg_path, codex_cfg)
        elif selected_harness == "dsh":
            dsh_overlay_yaml = render_dsh_runner_overlay_yaml(
                model_profile=resolved_profile,
                tier=tier,
                default_preset="agenv-runner-ro" if plan["readonly"] else "agenv-runner",
                agenv_home=resolved_home,
            )
            atomic_write_text(run_dir / "dsh-runner.yml", dsh_overlay_yaml)

        prompt = _build_orchestrator_prompt(
            boot_doc_path=str(boot_path),
            run_id=state.run_id,
            role_id=role_id,
            workspace_dir=state.workspace_dir,
            task=task,
        )
        argv, env_overrides, _, _ = _build_harness_invocation(
            harness=selected_harness,
            binary=str(plan["harness_binary"]),
            prompt=prompt,
            model=str(plan["resolved_model"]),
            is_readonly=bool(plan["readonly"]),
            run_dir=run_dir,
            harness_home=harness_home,
            agenv_home=resolved_home,
            model_profile=resolved_profile,
            requested_sandbox=requested_sandbox,
            effective_sandbox=plan["effective_sandbox"],
        )
        child_env, extra_secrets = _build_isolated_child_env(
            harness=selected_harness,
            recipe=run_recipe,
            env_overrides=env_overrides,
            model_profile=resolved_profile,
            agenv_home=resolved_home,
        )

        try:
            proc = subprocess.run(
                argv,
                cwd=state.workspace_dir,
                env=child_env,
                capture_output=True,
                text=True,
                timeout=timeout_s,
                check=False,
            )
            harness_rc = proc.returncode
            stdout_text = redact_secrets(proc.stdout or "", extra_secrets=extra_secrets)
            stderr_text = redact_secrets(proc.stderr or "", extra_secrets=extra_secrets)
        except subprocess.TimeoutExpired as exc:
            harness_rc = 124
            stdout_text = redact_secrets(
                _decode_timeout_stream(exc.stdout),
                extra_secrets=extra_secrets,
            )
            timeout_stderr = _decode_timeout_stream(exc.stderr)
            suffix = f"\n{timeout_stderr}" if timeout_stderr.strip() else ""
            stderr_text = redact_secrets(
                f"Harness subprocess timed out after {timeout_s}s{suffix}",
                extra_secrets=extra_secrets,
            )
        except OSError as exc:
            raise AgenvError(
                f"Failed to launch harness binary {plan['harness_binary']!r}: {exc}"
            ) from exc

        append_audit_log(
            state,
            {
                "event": "orchestrator_harness_exec",
                "run_id": state.run_id,
                "harness": selected_harness,
                "role": role_id,
                "returncode": harness_rc,
                "model": plan["resolved_model"],
                "model_profile": resolved_profile,
            },
        )

        if not no_verify:
            if state.agent_name == "researchboost":
                if not state.metadata.get("rba_judge_manifest_path"):
                    verification_payload = {
                        "run_id": state.run_id,
                        "ok": False,
                        "status": "FAIL_ERROR",
                        "detail": (
                            "ResearchBoost run has not been frozen "
                            "(missing rba_judge_manifest_path); refusing unverified pass."
                        ),
                    }
                else:
                    verification_payload = verify_rba_accept_gate(
                        state.run_id,
                        agenv_home=resolved_home,
                    )
            elif state.agent_name == "nanolize":
                verification_payload = verify_nanolize_run(
                    state.run_id,
                    state,
                    agenv_home=resolved_home,
                )
            else:
                ver_result = verify_run(
                    state.run_id,
                    sandbox_override=requested_sandbox,
                    agenv_home=resolved_home,
                )
                verification_payload = ver_result.model_dump(mode="json")

        audit_summary = inspect_run(state.run_id, agenv_home=resolved_home)
    finally:
        if (
            not keep_workspace
            and state.agent_name == "nanolize"
            and (get_envs_dir(resolved_home) / "nanolize" / "env.json").is_file()
        ):
            with contextlib.suppress(AgenvError):
                cleanup_nanolize_run(inspect_env("nanolize", agenv_home=resolved_home), state)
        try:
            cleanup_summary = finish_run(
                state.run_id,
                cleanup=not keep_workspace,
                agenv_home=resolved_home,
            )
        except AgenvError as exc:
            cleanup_summary = {"ok": False, "error": redact_secrets(str(exc))}

    verify_ok = True if no_verify else bool(verification_payload and verification_payload.get("ok"))
    overall_ok = (harness_rc == 0) and verify_ok

    return {
        "ok": overall_ok,
        "dry_run": False,
        "run_id": state.run_id,
        "coord": recipe.canonical_coord(),
        "agent_name": recipe.agent.name,
        "role": role_id,
        "harness": selected_harness,
        "model_profile": resolved_profile,
        "resolved_model": plan["resolved_model"],
        "effective_sandbox": plan["effective_sandbox"],
        "harness_returncode": harness_rc,
        "verification": verification_payload,
        "audit_summary": audit_summary,
        "cleanup": cleanup_summary,
        "platform_warnings": plan["platform_warnings"],
        "stdout_excerpt": stdout_text[-4000:],
        "stderr_excerpt": stderr_text[-2000:],
    }
