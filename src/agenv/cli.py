"""Control-plane CLI entrypoint for agenv."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Annotated, Any, Literal

import typer

from agenv import __version__
from agenv.adapters import get_adapter
from agenv.adapters.base import dedupe_preserve_order, restore_mcp_config
from agenv.bootloader import init_harness, render_boot_md
from agenv.bridges.responses_proxy import run_responses_bridge
from agenv.env_manager import create_env, inspect_env, list_envs, remove_env
from agenv.errors import AgenvError, RunStateError
from agenv.integrations.nanolize import (
    cleanup_nanolize_run,
    provision_nanolize_cli_run,
    validate_nanolize_job_id,
    verify_nanolize_job,
)
from agenv.integrations.researchboost import (
    freeze_rba_phase1,
    verify_rba_accept_gate,
)
from agenv.lineage import (
    check_derivative_drift,
    derive_recipe,
    get_lineage_tree,
    list_registry,
    load_workflow_playbook,
    rebase_derivative,
)
from agenv.paths import (
    get_agenv_home,
    get_envs_dir,
    run_dir_for,
    sanitize_json_value,
    validate_run_id,
    write_redacted_json,
)
from agenv.quickstart import ALL_HARNESSES, detect_installed_harnesses, run_quickstart
from agenv.redaction import redact_secrets
from agenv.runner import (
    append_audit_log,
    create_run,
    exec_in_run,
    finish_run,
    freeze_run,
    load_run_state,
    save_run_state,
    verify_run,
)
from agenv.schema import HarnessName, RunStatus, load_recipe, parse_agent_coord
from agenv.wrap import wrap_repository

_VALID_RECIPE_TIERS: tuple[str, ...] = ("verified_live", "install_tested", "experimental")

app = typer.Typer(
    name="agenv",
    help="Declarative agent environment manager & native subagent runtime adapter.",
    no_args_is_help=True,
)
env_app = typer.Typer(
    name="env",
    help="Manage isolated agent environments under $AGENV_HOME.",
    no_args_is_help=True,
)
bridge_app = typer.Typer(
    name="bridge",
    help="Run local loopback API compatibility bridges.",
    no_args_is_help=True,
)
app.add_typer(env_app, name="env")
app.add_typer(bridge_app, name="bridge")


def _emit_json(payload: Any) -> None:
    sanitized = sanitize_json_value(payload)
    typer.echo(json.dumps(sanitized, indent=2, ensure_ascii=False))


def _handle_error(exc: AgenvError, *, json_output: bool) -> None:
    msg = redact_secrets(str(exc))
    if json_output:
        _emit_json({"ok": False, "error": type(exc).__name__, "message": msg})
    else:
        typer.echo(f"[ERROR] {type(exc).__name__}: {msg}", err=True)
    raise typer.Exit(code=exc.exit_code) from exc


def _parse_harnesses(raw: str) -> list[HarnessName]:
    items = [part.strip().lower() for part in raw.split(",") if part.strip()]
    if not items:
        return ["claude"]
    valid: list[HarnessName] = []
    for item in items:
        if item == "all":
            for h in ALL_HARNESSES:
                if h not in valid:
                    valid.append(h)
            continue
        if item not in ALL_HARNESSES:
            allowed = ", ".join(ALL_HARNESSES)
            raise typer.BadParameter(
                f"Unsupported harness {item!r}; expected one of {allowed}, or 'all'."
            )
        if item not in valid:
            valid.append(item)  # type: ignore[arg-type]
    return valid


def _resolve_env_paths(agent_name: str) -> tuple[Path | None, Path | None]:
    """Return (store_dir, shims_dir) if the agent environment is already installed."""
    env_dir = get_envs_dir() / agent_name
    env_meta_file = env_dir / "env.json"
    if not env_meta_file.is_file():
        return None, None
    try:
        meta = inspect_env(agent_name)
    except AgenvError:
        return None, None
    store_dir = Path(meta.store_dir) if meta.store_dir else None
    shims_dir = Path(meta.shims_dir) if meta.shims_dir else None
    return store_dir, shims_dir


def _probe_binary(name: str) -> dict[str, object]:
    found = shutil.which(name)
    return {"available": found is not None, "path": found}


def _probe_bwrap_ro_isolation() -> dict[str, object]:
    bwrap = shutil.which("bwrap")
    if not bwrap:
        return {"ok": False, "detail": "bwrap binary not found"}
    try:
        proc = subprocess.run(
            [bwrap, "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--", "true"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        return {
            "ok": proc.returncode == 0,
            "detail": "ok" if proc.returncode == 0 else proc.stderr.strip(),
        }
    except Exception as exc:  # pragma: no cover - defensive
        return {"ok": False, "detail": str(exc)}


@app.command()
def version() -> None:
    """Show the agenv version."""
    typer.echo(f"agenv {__version__}")


@app.command()
def doctor(
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON output."),
) -> None:
    """Verify host prerequisites and isolation invariants for agenv development."""
    parents = Path(__file__).resolve().parents
    workspace_root = parents[3] if len(parents) > 3 else None
    home = Path.home()
    harness_probes = detect_installed_harnesses(workspace_root=workspace_root)

    checks = {
        "agenv_version": __version__,
        "python_version": sys.version.split()[0],
        "agenv_home": str(get_agenv_home()),
        "claude_config_dir": os.environ.get("CLAUDE_CONFIG_DIR"),
        "binaries": {
            "git": _probe_binary("git"),
            "uv": _probe_binary("uv"),
            "node": _probe_binary("node"),
            "bwrap": _probe_binary("bwrap"),
            "rg": _probe_binary("rg"),
            **{
                h: {
                    "available": harness_probes[h]["available"],
                    "path": harness_probes[h]["binary"],
                }
                for h in ALL_HARNESSES
            },
        },
        "bwrap_sandbox": _probe_bwrap_ro_isolation(),
        "global_pollution_guard": {
            "host_dot_claude_exists": (home / ".claude").exists(),
            "host_gemini_config_exists": (home / ".gemini" / "config").exists(),
            "host_agy_cli_settings_exists": (
                home / ".gemini" / "antigravity-cli" / "settings.json"
            ).exists(),
            "host_dot_codex_exists": (home / ".codex").exists(),
            "host_dot_dsh_exists": (home / ".dsh").exists(),
        },
    }

    required_bins = ("git", "uv", "node", "bwrap", "rg")
    all_ok = all(checks["binaries"][b]["available"] for b in required_bins) and bool(
        checks["bwrap_sandbox"]["ok"]
    )
    checks["ok"] = all_ok

    if json_output:
        _emit_json(checks)
    else:
        typer.echo(f"agenv {__version__} (Python {checks['python_version']})")
        for name, info in checks["binaries"].items():
            status = "OK" if info["available"] else "MISSING"
            typer.echo(f"  [{status}] {name}: {info['path'] or '-'}")
        bwrap_state = "OK" if checks["bwrap_sandbox"]["ok"] else "FAIL"
        typer.echo(f"  [{bwrap_state}] bwrap sandbox: {checks['bwrap_sandbox']['detail']}")

    if not all_ok:
        raise typer.Exit(code=1)


# ---------------------------------------------------------------------------
# agenv env {create, list, inspect, rm}
# ---------------------------------------------------------------------------


@env_app.command("create")
def env_create_cmd(
    recipe: str = typer.Argument(..., help="Recipe name, 4-level coord, or path to agenv.toml."),
    force: bool = typer.Option(False, "--force", help="Rebuild environment if it already exists."),
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON output."),
) -> None:
    """Install an isolated agent environment under $AGENV_HOME/envs/<name>."""
    try:
        meta = create_env(recipe, force=force)
    except AgenvError as exc:
        _handle_error(exc, json_output=json_output)
        return
    if json_output:
        _emit_json({"ok": True, **meta.model_dump(mode="json")})
    else:
        typer.echo(f"Created env {meta.name!r} at {meta.env_dir}")


@env_app.command("list")
def env_list_cmd(
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON output."),
) -> None:
    """List installed environments under $AGENV_HOME/envs."""
    try:
        envs = list_envs()
    except AgenvError as exc:
        _handle_error(exc, json_output=json_output)
        return
    if json_output:
        _emit_json({"ok": True, "envs": [e.model_dump(mode="json") for e in envs]})
    else:
        if not envs:
            typer.echo("No environments installed.")
        for meta in envs:
            typer.echo(f"{meta.name}\t{meta.version}\t{meta.env_dir}")


@env_app.command("inspect")
def env_inspect_cmd(
    name: str = typer.Argument(..., help="Installed environment name."),
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON output."),
) -> None:
    """Show metadata for an installed environment."""
    try:
        meta = inspect_env(name)
    except AgenvError as exc:
        _handle_error(exc, json_output=json_output)
        return
    if json_output:
        _emit_json({"ok": True, **meta.model_dump(mode="json")})
    else:
        _emit_json(meta.model_dump(mode="json"))


@env_app.command("rm")
def env_rm_cmd(
    name: str = typer.Argument(..., help="Installed environment name to remove."),
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON output."),
) -> None:
    """Remove an installed environment from $AGENV_HOME/envs."""
    try:
        result = remove_env(name)
    except AgenvError as exc:
        _handle_error(exc, json_output=json_output)
        return
    if json_output:
        _emit_json({"ok": True, **result})
    else:
        typer.echo(f"Removed env {name!r}")


# ---------------------------------------------------------------------------
# agenv init / mount / prepare / exec / freeze / verify / finish
# ---------------------------------------------------------------------------


@app.command("init")
def init_cmd(
    target: Annotated[
        Path,
        typer.Option("--target", help="Target project root to install project-local entry files."),
    ] = Path("."),
    harness: str = typer.Option(
        "claude,agy",
        "--harness",
        help="Comma-separated harnesses: claude,agy,codex,dsh or 'all'.",
    ),
    bootloader: bool = typer.Option(
        True, "--bootloader/--no-bootloader", help="Also generate reusable agenv-runner subagent."
    ),
    model_profile: str = typer.Option(
        "default", "--model-profile", help="Model mapping profile (default | deepseek-test)."
    ),
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON output."),
) -> None:
    """Initialize thin main-agent entry guidance and optional agenv-runner Bootloader."""
    harnesses = _parse_harnesses(harness)
    try:
        created = init_harness(
            target.resolve(),
            harnesses,
            bootloader=bootloader,
            model_profile=model_profile,
        )
    except AgenvError as exc:
        _handle_error(exc, json_output=json_output)
        return
    if json_output:
        _emit_json({"ok": True, "target": str(target.resolve()), "files": created})
    else:
        typer.echo(f"Initialized agenv entry files under {target.resolve()}")


@app.command("roles")
def roles_cmd(
    recipe: str = typer.Argument(
        ...,
        help="Recipe name, 2-part <pkg>::<role>, 4-part coord, or path to agenv.toml.",
    ),
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON output."),
) -> None:
    """List hierarchical <pkg>::<role> sub-roles, phases, skills, and recommended dispatch order."""
    try:
        pkg_ref, _, _ = parse_agent_coord(recipe)
        loaded, recipe_path = load_recipe(pkg_ref)
    except AgenvError as exc:
        _handle_error(exc, json_output=json_output)
        return

    canonical_coord = loaded.canonical_coord()
    sorted_roles = sorted(loaded.roles, key=lambda r: (r.phase, r.id))
    entries = [
        {
            "ref": f"{loaded.agent.name}::{role.id}",
            "coord_ref": f"{canonical_coord}@{role.id}",
            "role_id": role.id,
            "phase": role.phase,
            "readonly": role.readonly,
            "description": role.description,
            "allowed_tools": list(role.allowed_tools),
            "readonly_paths": list(role.readonly_paths),
            "hidden_paths": list(role.hidden_paths),
            "skill_sources": list(role.skill_sources),
        }
        for role in sorted_roles
    ]
    payload = {
        "ok": True,
        "agent_name": loaded.agent.name,
        "coord": canonical_coord,
        "integration_mode": loaded.agent.integration_mode,
        "recipe_path": str(recipe_path),
        "roles": entries,
    }
    if json_output:
        _emit_json(payload)
    else:
        typer.echo(f"{loaded.agent.name} [{canonical_coord}] ({loaded.agent.integration_mode}):")
        for item in entries:
            typer.echo(f"  [phase {item['phase']}] {item['ref']}: {item['description']}")


@app.command("playbook")
def playbook_cmd(
    ref: str = typer.Argument(
        ...,
        help="Recipe ref (<pkg>, <pkg>::<role>, 4-part coord[@<role>], or path to agenv.toml).",
    ),
    recipes_dir: Annotated[
        Path | None,
        typer.Option("--recipes-dir", help="Optional override for recipes/ root directory."),
    ] = None,
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON output."),
) -> None:
    """Display a workflow's original playbook, role topology, and orchestration checkpoints."""
    try:
        playbook = load_workflow_playbook(ref, recipes_dir=recipes_dir)
    except AgenvError as exc:
        _handle_error(exc, json_output=json_output)
        return

    if json_output:
        _emit_json({"ok": True, **playbook})
    else:
        typer.echo(playbook["markdown"].rstrip("\n"))


def _existing_run_state(run_id: str | None) -> Any | None:
    if not run_id:
        return None
    validated_id = validate_run_id(run_id)
    state_file = run_dir_for(validated_id) / "state.json"
    if not state_file.is_file():
        return None
    return load_run_state(validated_id)


def _mount_impl(
    recipe_ref: str,
    *,
    target: Path,
    harness_raw: str,
    model_profile: str,
    mode: Literal["static", "bootloader"],
    run_id: str | None,
    phase: int | None,
    json_output: bool,
) -> None:
    harnesses = _parse_harnesses(harness_raw)
    target_root = target.resolve()

    try:
        validated_run_id = validate_run_id(run_id) if run_id else None
        pkg_ref, role_id, _ = parse_agent_coord(recipe_ref)
        recipe, recipe_path = load_recipe(pkg_ref)
        store_dir, shims_dir = _resolve_env_paths(recipe.agent.name)

        selected_role = recipe.get_role(role_id) if role_id is not None else None
        effective_phase = selected_role.phase if selected_role is not None else (phase or 1)

        existing_state = _existing_run_state(validated_run_id)
        if existing_state is not None:
            if existing_state.status in (
                RunStatus.CLEANED,
                RunStatus.FAILED,
                RunStatus.COMPLETED,
            ):
                raise RunStateError(
                    f"Cannot re-attach to run {validated_run_id!r} in terminal state "
                    f"{existing_state.status.value}"
                )
            if Path(existing_state.target_repo).resolve() != target_root:
                raise RunStateError(
                    f"Run {validated_run_id!r} targets {existing_state.target_repo!r}, "
                    f"not {str(target_root)!r}"
                )
            if existing_state.agent_name != recipe.agent.name:
                raise RunStateError(
                    f"Run {validated_run_id!r} belongs to agent {existing_state.agent_name!r}, "
                    f"not {recipe.agent.name!r}"
                )
            state = existing_state
            state.active_phase = effective_phase
            if model_profile != "default":
                state.model_profile = model_profile
        else:
            state = create_run(
                recipe,
                recipe_path,
                target_root,
                run_id=validated_run_id,
                harness=harnesses,
                model_profile=model_profile,
                mode=mode,
                phase=effective_phase,
            )

        # Auto-provision nanolize CLI/runner assets once per run when env is installed.
        if (
            recipe.agent.name == "nanolize"
            and "provisioned_assets" not in state.metadata
            and (get_envs_dir() / "nanolize" / "env.json").is_file()
        ):
            env_meta = inspect_env("nanolize")
            state.metadata["provisioned_assets"] = provision_nanolize_cli_run(
                state,
                env_meta,
                model_profile=state.model_profile,
            )

        generated_files: list[str] = list(state.generated_files)
        mcp_configs: list[str] = list(state.mcp_configs)
        restore_manifests: list[dict[str, Any]] = list(
            state.metadata.get("mcp_restore_manifests", [])
        )
        agent_names: list[str] = []

        if mode == "bootloader":
            boot_path = render_boot_md(
                recipe,
                state,
                recipe_dir=recipe_path.parent,
                store_dir=store_dir,
                shims_dir=shims_dir,
                phase=phase if role_id is None else None,
                role_id=role_id,
            )
            state.boot_doc_path = str(boot_path)
            if role_id is not None:
                state.metadata["active_role"] = role_id
            agent_names.append("agenv-runner")
        else:
            mount_recipe = recipe
            if selected_role is not None:
                mount_recipe = recipe.model_copy(update={"roles": [selected_role]})
            for h in harnesses:
                adapter = get_adapter(h)
                artifacts = adapter.mount(
                    mount_recipe,
                    state,
                    target_root,
                    recipe_path.parent,
                    store_dir=store_dir,
                    shims_dir=shims_dir,
                    phase=phase if role_id is None else None,
                )
                for p in artifacts.generated_files:
                    if str(p) not in generated_files:
                        generated_files.append(str(p))
                for p in artifacts.mcp_configs:
                    if str(p) not in mcp_configs:
                        mcp_configs.append(str(p))
                seen_cfg_paths = {
                    m.get("config_path")
                    for m in restore_manifests
                    if isinstance(m, dict) and m.get("config_path")
                }
                for manifest_entry in artifacts.mcp_restore_manifests.values():
                    cfg_path = (
                        manifest_entry.get("config_path")
                        if isinstance(manifest_entry, dict)
                        else None
                    )
                    if cfg_path and cfg_path in seen_cfg_paths:
                        continue
                    restore_manifests.append(manifest_entry)
                    if cfg_path:
                        seen_cfg_paths.add(cfg_path)
                agent_names.extend(artifacts.agent_names)

        state.generated_files = generated_files
        state.mcp_configs = mcp_configs
        if restore_manifests:
            state.metadata["mcp_restore_manifests"] = restore_manifests
        save_run_state(state)
    except AgenvError as exc:
        _handle_error(exc, json_output=json_output)
        return

    payload = {
        "ok": True,
        "run_id": state.run_id,
        "status": state.status.value,
        "agent_name": state.agent_name,
        "coord": recipe.canonical_coord(),
        "role": role_id,
        "active_phase": state.active_phase,
        "mode": state.mode,
        "workspace_dir": state.workspace_dir,
        "worktree_branch": state.worktree_branch,
        "boot_doc_path": state.boot_doc_path,
        "agent_names": agent_names,
        "generated_files": state.generated_files,
        "mcp_configs": state.mcp_configs,
        "frozen_manifest_path": state.frozen_manifest_path,
        "provisioned_assets": state.metadata.get("provisioned_assets"),
    }
    if json_output:
        _emit_json(payload)
    else:
        label = f"{state.agent_name}::{role_id}" if role_id else state.agent_name
        typer.echo(f"Prepared {label} (run_id={state.run_id}) -> workspace={state.workspace_dir}")


@app.command("mount")
def mount_cmd(
    recipe: str = typer.Argument(
        ...,
        help="Recipe ref (<pkg>, <pkg>::<role>, 4-part coord[@<role>], or agenv.toml).",
    ),
    target: Annotated[
        Path, typer.Option("--target", help="Target business repository path.")
    ] = Path("."),
    harness: str = typer.Option(
        "claude",
        "--harness",
        help="Comma-separated harnesses: claude,agy,codex,dsh or 'all'.",
    ),
    model_profile: str = typer.Option(
        "default", "--model-profile", help="Model mapping profile (default | deepseek-test)."
    ),
    mode: Literal["static", "bootloader"] = typer.Option(
        "static", "--mode", help="Mount mode: static (native subagent files) or bootloader."
    ),
    run_id: str | None = typer.Option(
        None, "--run-id", help="Optional explicit or existing run_id."
    ),
    phase: int | None = typer.Option(None, "--phase", help="Optional role phase filter."),
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON output."),
) -> None:
    """Prepare isolated workspace, freeze protected paths, and mount native subagent configs."""
    _mount_impl(
        recipe,
        target=target,
        harness_raw=harness,
        model_profile=model_profile,
        mode=mode,
        run_id=run_id,
        phase=phase,
        json_output=json_output,
    )


@app.command("prepare")
def prepare_cmd(
    recipe: str = typer.Argument(
        ...,
        help="Recipe ref (<pkg>, <pkg>::<role>, 4-part coord[@<role>], or agenv.toml).",
    ),
    target: Annotated[
        Path, typer.Option("--target", help="Target business repository path.")
    ] = Path("."),
    harness: str = typer.Option(
        "claude",
        "--harness",
        help="Comma-separated harnesses: claude,agy,codex,dsh or 'all'.",
    ),
    model_profile: str = typer.Option(
        "default", "--model-profile", help="Model mapping profile (default | deepseek-test)."
    ),
    run_id: str | None = typer.Option(
        None, "--run-id", help="Optional explicit or existing run_id to attach a new phase/role."
    ),
    phase: int | None = typer.Option(None, "--phase", help="Optional role phase filter."),
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON output."),
) -> None:
    """Prepare isolated workspace and render BOOT*.md for zero-restart agenv-runner Bootloader."""
    _mount_impl(
        recipe,
        target=target,
        harness_raw=harness,
        model_profile=model_profile,
        mode="bootloader",
        run_id=run_id,
        phase=phase,
        json_output=json_output,
    )


@app.command(
    "exec",
    context_settings={"allow_extra_args": True, "ignore_unknown_options": True},
)
def exec_cmd(
    ctx: typer.Context,
    run_id: str = typer.Argument(..., help="Run ID to execute command inside."),
    role: str | None = typer.Option(None, "--role", help="Optional role ID for role-scoped rules."),
    timeout: float = typer.Option(180.0, "--timeout", help="Command timeout in seconds."),
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON output."),
) -> None:
    """Run a command inside the run's isolated workspace & sandbox with audit logging."""
    cmd = list(ctx.args)
    if cmd and cmd[0] == "--":
        cmd = cmd[1:]
    if not cmd:
        typer.echo("[ERROR] No command provided to agenv exec (pass after --).", err=True)
        raise typer.Exit(code=2)

    try:
        validated_id = validate_run_id(run_id)
        result = exec_in_run(validated_id, cmd, role_id=role, timeout_s=timeout)
    except AgenvError as exc:
        _handle_error(exc, json_output=json_output)
        return

    if json_output:
        _emit_json({"ok": result["returncode"] == 0, **result})
    else:
        if result["stdout"]:
            typer.echo(result["stdout"], nl=False)
        if result["stderr"]:
            typer.echo(result["stderr"], err=True, nl=False)

    if result["returncode"] != 0:
        raise typer.Exit(code=int(result["returncode"]))


@app.command("freeze")
def freeze_cmd(
    run_id: str = typer.Argument(..., help="Run ID to freeze."),
    protect: Annotated[
        list[str] | None,
        typer.Option(
            "--protect", help="Additional relative paths/dirs to mark readonly & SHA-256 locked."
        ),
    ] = None,
    hide: Annotated[
        list[str] | None,
        typer.Option("--hide", help="Additional relative paths to hide from subsequent phases."),
    ] = None,
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON output."),
) -> None:
    """Freeze protected files (SHA-256 manifest) and update readonly/hidden boundaries."""
    try:
        validated_id = validate_run_id(run_id)
        state = load_run_state(validated_id)
        ws = Path(state.workspace_dir)
        use_rba_freeze = (
            state.agent_name == "researchboost"
            and (ws / "bench").is_dir()
            and (ws / "numerics").is_dir()
            and (ws / "task").is_dir()
        )
        if use_rba_freeze:
            hide_dirs = dedupe_preserve_order(["formulation", "prep", *(hide or [])])
            rba_summary = freeze_rba_phase1(validated_id, hide_dirs=hide_dirs)
            if protect:
                freeze_run(validated_id, extra_protect=list(protect), extra_hide=hide_dirs)
                rba_summary["extra_protected"] = list(protect)
            if json_output:
                _emit_json({"ok": True, **rba_summary})
            else:
                typer.echo(
                    f"Froze ResearchBoost judge ({rba_summary['protected_file_count']} files) "
                    f"for run {validated_id}"
                )
            return

        manifest = freeze_run(validated_id, extra_protect=protect or [], extra_hide=hide or [])
    except AgenvError as exc:
        _handle_error(exc, json_output=json_output)
        return
    if json_output:
        _emit_json({"ok": True, "run_id": validated_id, **manifest.model_dump(mode="json")})
    else:
        typer.echo(f"Froze {len(manifest.files)} protected file(s) for run {validated_id}")


def _emit_verify_failure(
    *,
    state: Any,
    run_dir: Path,
    run_id: str,
    status: Literal["FAIL_VERIFY_CMD", "FAIL_ERROR"],
    detail: str,
    event: str,
    json_output: bool,
) -> None:
    payload: dict[str, Any] = {
        "run_id": run_id,
        "ok": False,
        "status": status,
        "detail": detail,
    }
    report_path = run_dir / "report.json"
    write_redacted_json(report_path, payload)
    state.status = RunStatus.FAILED
    state.report_path = str(report_path)
    save_run_state(state)
    append_audit_log(
        state,
        {
            "event": event,
            "run_id": run_id,
            "ok": False,
            "status": status,
            "detail": detail,
        },
    )
    if json_output:
        _emit_json(payload)
    else:
        typer.echo(f"Verify {run_id} ({state.agent_name}): {status} — {detail}", err=True)
    raise typer.Exit(code=1)


@app.command("verify")
def verify_cmd(
    run_id: str = typer.Argument(..., help="Run ID to verify."),
    min_speedup: float = typer.Option(
        1.10, "--min-speedup", help="Minimum speedup threshold for ResearchBoost accept gate."
    ),
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON output."),
) -> None:
    """Run independent SHA-256 anti-tamper checks and deterministic recipe verification."""
    try:
        validated_id = validate_run_id(run_id)
        state = load_run_state(validated_id)
        run_dir = run_dir_for(validated_id).resolve()

        # 1. ResearchBoost deterministic 4-gate Accept Gate dispatch (fail-closed if unfrozen)
        if state.agent_name == "researchboost":
            if state.status == RunStatus.CLEANED:
                raise RunStateError(f"Cannot verify cleaned run {validated_id!r}")
            if not state.metadata.get("rba_judge_manifest_path"):
                _emit_verify_failure(
                    state=state,
                    run_dir=run_dir,
                    run_id=validated_id,
                    status="FAIL_ERROR",
                    detail=(
                        "ResearchBoost run has not been frozen (missing rba_judge_manifest_path); "
                        "run 'agenv freeze <run_id>' before verify."
                    ),
                    event="rba_verify_unfrozen",
                    json_output=json_output,
                )
            rba_verdict = verify_rba_accept_gate(validated_id, min_speedup=min_speedup)
            if json_output:
                _emit_json(rba_verdict)
            else:
                typer.echo(
                    f"Verify {validated_id} (researchboost): {rba_verdict['status']} "
                    f"(ok={rba_verdict['ok']})"
                )
            if not rba_verdict["ok"]:
                raise typer.Exit(code=5 if rba_verdict["status"] == "FAIL_TAMPERED" else 1)
            return

        # 2. Nanolize deterministic job verification dispatch (fail-closed, run_dir-contained)
        if state.agent_name == "nanolize":
            if state.status == RunStatus.CLEANED:
                raise RunStateError(f"Cannot verify cleaned run {validated_id!r}")
            nanolize_receipt = run_dir / "nanolize_job.json"
            if not nanolize_receipt.is_file() or nanolize_receipt.is_symlink():
                _emit_verify_failure(
                    state=state,
                    run_dir=run_dir,
                    run_id=validated_id,
                    status="FAIL_VERIFY_CMD",
                    detail=(
                        f"Missing required nanolize job receipt at {nanolize_receipt}; "
                        "refusing to pass unverified nanolize run."
                    ),
                    event="nanolize_verify_missing_receipt",
                    json_output=json_output,
                )
            try:
                receipt_doc = json.loads(nanolize_receipt.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                _emit_verify_failure(
                    state=state,
                    run_dir=run_dir,
                    run_id=validated_id,
                    status="FAIL_VERIFY_CMD",
                    detail=f"Malformed nanolize_job.json: {exc}",
                    event="nanolize_verify_bad_receipt",
                    json_output=json_output,
                )
            if not isinstance(receipt_doc, dict):
                _emit_verify_failure(
                    state=state,
                    run_dir=run_dir,
                    run_id=validated_id,
                    status="FAIL_VERIFY_CMD",
                    detail="nanolize_job.json must be a JSON object.",
                    event="nanolize_verify_bad_receipt",
                    json_output=json_output,
                )

            raw_job_id = str(receipt_doc.get("job_id", "")).strip()
            try:
                job_id = validate_nanolize_job_id(raw_job_id)
            except AgenvError as exc:
                _emit_verify_failure(
                    state=state,
                    run_dir=run_dir,
                    run_id=validated_id,
                    status="FAIL_VERIFY_CMD",
                    detail=str(exc),
                    event="nanolize_verify_bad_job_id",
                    json_output=json_output,
                )

            # Never trust a subagent-written state_root outside run_dir.
            provisioned = state.metadata.get("provisioned_assets")
            trusted_state_root = (
                Path(provisioned["state_root"]).resolve()
                if isinstance(provisioned, dict) and provisioned.get("state_root")
                else (run_dir / "nanolize-state").resolve()
            )
            receipt_state_root_raw = str(receipt_doc.get("state_root", "")).strip()
            if receipt_state_root_raw:
                candidate_root = Path(receipt_state_root_raw).resolve()
                if not candidate_root.is_relative_to(run_dir):
                    _emit_verify_failure(
                        state=state,
                        run_dir=run_dir,
                        run_id=validated_id,
                        status="FAIL_VERIFY_CMD",
                        detail=(
                            f"Untrusted nanolize state_root {candidate_root} escapes "
                            f"run directory {run_dir}"
                        ),
                        event="nanolize_verify_untrusted_state_root",
                        json_output=json_output,
                    )
                effective_state_root = candidate_root
            else:
                if not trusted_state_root.is_relative_to(run_dir):
                    effective_state_root = (run_dir / "nanolize-state").resolve()
                else:
                    effective_state_root = trusted_state_root

            nano_verdict = verify_nanolize_job(
                effective_state_root,
                job_id,
                original_repo=Path(state.target_repo),
            )
            nano_payload = {
                "run_id": validated_id,
                "status": "PASS" if nano_verdict["ok"] else "FAIL_VERIFY_CMD",
                **nano_verdict,
            }
            report_path = run_dir / "report.json"
            write_redacted_json(report_path, nano_payload)
            state.status = RunStatus.COMPLETED if nano_verdict["ok"] else RunStatus.FAILED
            state.report_path = str(report_path)
            save_run_state(state)
            append_audit_log(
                state,
                {
                    "event": "nanolize_verify",
                    "run_id": validated_id,
                    "job_id": job_id,
                    "ok": nano_verdict["ok"],
                    "status": nano_payload["status"],
                    "reduction_pct": nano_verdict.get("reduction_pct"),
                },
            )
            if json_output:
                _emit_json(nano_payload)
            else:
                typer.echo(
                    f"Verify {validated_id} (nanolize): {nano_payload['status']} "
                    f"(ok={nano_verdict['ok']})"
                )
            if not nano_verdict["ok"]:
                raise typer.Exit(code=1)
            return

        result = verify_run(validated_id)
    except AgenvError as exc:
        _handle_error(exc, json_output=json_output)
        return

    if json_output:
        _emit_json(result.model_dump(mode="json"))
    else:
        typer.echo(f"Verify {validated_id}: {result.status} (ok={result.ok})")
        if result.tampered_files:
            typer.echo(f"  Tampered: {', '.join(result.tampered_files)}", err=True)
        if result.unexpected_files:
            typer.echo(f"  Unexpected: {', '.join(result.unexpected_files)}", err=True)
        if result.missing_files:
            typer.echo(f"  Missing: {', '.join(result.missing_files)}", err=True)

    if not result.ok:
        raise typer.Exit(code=5 if result.status == "FAIL_TAMPERED" else 1)


@app.command("finish")
def finish_cmd(
    run_id: str = typer.Argument(..., help="Run ID to finish."),
    cleanup: bool = typer.Option(
        True, "--cleanup/--no-cleanup", help="Remove temporary worktree and generated files."
    ),
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON output."),
) -> None:
    """Terminate background processes, run cleanup_command, and remove temporary artifacts."""
    try:
        validated_id = validate_run_id(run_id)
        if cleanup:
            state = load_run_state(validated_id)
            if (
                state.agent_name == "nanolize"
                and (get_envs_dir() / "nanolize" / "env.json").is_file()
            ):
                cleanup_nanolize_run(inspect_env("nanolize"), state)

            restore_manifests = list(state.metadata.get("mcp_restore_manifests", []))
            for entry in restore_manifests:
                if isinstance(entry, dict):
                    restore_mcp_config(entry)
                elif isinstance(entry, str) and Path(entry).is_file():
                    restore_mcp_config(Path(entry))

        summary = finish_run(validated_id, cleanup=cleanup)
    except AgenvError as exc:
        _handle_error(exc, json_output=json_output)
        return

    if json_output:
        _emit_json({"ok": True, **summary})
    else:
        typer.echo(f"Finished run {validated_id} (status={summary['status']})")


@app.command("wrap")
def wrap_cmd(
    repo: str = typer.Argument(..., help="GitHub repository URL or local git repository path."),
    out: Annotated[
        Path | None,
        typer.Option("--out", help="Output recipe directory (defaults to recipes/<name>)."),
    ] = None,
    name: str | None = typer.Option(None, "--name", help="Optional override for agent name."),
    smoke_validate: bool = typer.Option(
        True,
        "--smoke-validate/--no-smoke-validate",
        help="Validate generated agenv.toml and dry-render all 4 harness adapters.",
    ),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Inspect and validate without writing recipe files."
    ),
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON output."),
) -> None:
    """Inspect a GitHub/local agent repo and scaffold a validated Schema v1 agenv.toml draft."""
    try:
        summary = wrap_repository(
            repo,
            out_dir=out,
            name_override=name,
            smoke_validate=smoke_validate,
            dry_run=dry_run,
        )
    except AgenvError as exc:
        _handle_error(exc, json_output=json_output)
        return

    if json_output:
        _emit_json(summary)
    else:
        typer.echo(
            f"Wrapped {summary['agent_name']} ({summary['integration_mode']}, "
            f"sha={summary['upstream_ref'][:12]}, smoke_validated={summary['smoke_validated']})"
        )


# ---------------------------------------------------------------------------
# agenv registry / derive / lineage / sync-check / quickstart
# ---------------------------------------------------------------------------


@app.command("registry")
def registry_cmd(
    kind: str | None = typer.Option(None, "--kind", help="Filter by lineage kind segment."),
    source: str | None = typer.Option(None, "--source", help="Filter by lineage source segment."),
    tier: str | None = typer.Option(
        None,
        "--tier",
        help="Filter by recipe maturity tier (verified_live | install_tested | experimental).",
    ),
    recipes_dir: Annotated[
        Path | None,
        typer.Option("--recipes-dir", help="Optional override for recipes/ root directory."),
    ] = None,
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON output."),
) -> None:
    """List all base recipes and derivatives with canonical 4-level coordinates."""
    tier_clean: str | None = None
    if tier is not None:
        tier_clean = tier.strip()
        if tier_clean not in _VALID_RECIPE_TIERS:
            allowed = ", ".join(_VALID_RECIPE_TIERS)
            raise typer.BadParameter(
                f"Unsupported tier {tier!r}; expected one of: {allowed}.",
                param_hint="'--tier'",
            )

    try:
        entries = list_registry(recipes_dir=recipes_dir)
    except AgenvError as exc:
        _handle_error(exc, json_output=json_output)
        return

    if kind is not None:
        entries = [e for e in entries if e.kind == kind.strip()]
    if source is not None:
        entries = [e for e in entries if e.source == source.strip()]
    if tier_clean is not None:
        entries = [e for e in entries if e.tier == tier_clean]

    payload = {
        "ok": True,
        "count": len(entries),
        "recipes": [e.model_dump(mode="json") for e in entries],
    }
    if json_output:
        _emit_json(payload)
    else:
        if not entries:
            typer.echo("No recipes found.")
            return
        for entry in entries:
            tag = " [derivative]" if entry.is_derivative else ""
            roles = ",".join(entry.roles) or "worker"
            typer.echo(
                f"{entry.coord} [{entry.tier}]{tag}\t({entry.integration_mode}; roles={roles})"
            )


@app.command("derive")
def derive_cmd(
    base_ref: str = typer.Argument(
        ...,
        help="Base recipe name, 4-level coordinate, or path to agenv.toml.",
    ),
    branch: str = typer.Option(..., "--branch", help="Derivative branch slug (NAME_RE)."),
    kind: str | None = typer.Option(None, "--kind", help="Optional override for lineage kind."),
    source: str = typer.Option("local", "--source", help="Lineage source namespace."),
    description: str | None = typer.Option(
        None, "--description", help="Optional derivative recipe description."
    ),
    overlay_notes: str = typer.Option(
        "", "--overlay-notes", help="Concise description of the derivative domain delta."
    ),
    prompt_overlay: str = typer.Option(
        "",
        "--prompt-overlay",
        help="Inline overlay prompt text or path to a markdown file.",
    ),
    verify_command: str | None = typer.Option(
        None, "--verify-command", help="Optional override for fidelity.verify_command."
    ),
    out: Annotated[
        Path | None,
        typer.Option(
            "--out",
            help="Optional output directory (defaults to recipes/derivatives/<agent>--<branch>).",
        ),
    ] = None,
    recipes_dir: Annotated[
        Path | None,
        typer.Option("--recipes-dir", help="Optional override for recipes/ root directory."),
    ] = None,
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON output."),
) -> None:
    """Create a domain derivative recipe inheriting parent invariants without copying upstream."""
    overlay_text = prompt_overlay
    if prompt_overlay:
        maybe_file = Path(prompt_overlay)
        if maybe_file.is_file():
            overlay_text = maybe_file.read_text(encoding="utf-8")

    try:
        result = derive_recipe(
            base_ref,
            branch=branch,
            kind=kind,
            source=source,
            description=description,
            overlay_notes=overlay_notes,
            prompt_overlay=overlay_text,
            verify_command=verify_command,
            out_dir=out,
            recipes_dir=recipes_dir,
        )
    except AgenvError as exc:
        _handle_error(exc, json_output=json_output)
        return

    if json_output:
        _emit_json({"ok": True, **result.model_dump(mode="json")})
    else:
        typer.echo(
            f"Derived {result.coord} from {result.parent_coord} -> {result.recipe_path}"
        )


def _print_lineage_node(node: Any, indent: int = 0) -> None:
    prefix = "  " * indent + ("|- " if indent else "")
    flag = " [NEEDS REBASE]" if node.needs_rebase else ""
    typer.echo(f"{prefix}{node.coord} ({node.drift_status}){flag}")
    for child in node.children:
        _print_lineage_node(child, indent=indent + 1)


@app.command("lineage")
def lineage_cmd(
    ref: str | None = typer.Argument(
        None,
        help="Optional recipe name or 4-level coordinate to focus the ancestry graph.",
    ),
    recipes_dir: Annotated[
        Path | None,
        typer.Option("--recipes-dir", help="Optional override for recipes/ root directory."),
    ] = None,
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON output."),
) -> None:
    """Inspect parent -> child recipe lineage graph and sync/drift status."""
    try:
        tree = get_lineage_tree(ref=ref, recipes_dir=recipes_dir)
    except AgenvError as exc:
        _handle_error(exc, json_output=json_output)
        return

    if json_output:
        _emit_json({"ok": True, **tree.model_dump(mode="json")})
    else:
        for root_node in tree.roots:
            _print_lineage_node(root_node)


@app.command("sync-check")
def sync_check_cmd(
    ref: str | None = typer.Argument(
        None,
        help="Optional recipe name or 4-level coordinate to check derivative drift.",
    ),
    strict: bool = typer.Option(
        False,
        "--strict",
        help="Exit with code 1 if any derivative is drifted or orphaned.",
    ),
    recipes_dir: Annotated[
        Path | None,
        typer.Option("--recipes-dir", help="Optional override for recipes/ root directory."),
    ] = None,
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON output."),
) -> None:
    """Compare derivatives' parent_upstream_ref against their parent's current upstream_ref."""
    try:
        entries = check_derivative_drift(ref=ref, recipes_dir=recipes_dir)
    except AgenvError as exc:
        _handle_error(exc, json_output=json_output)
        return

    drifted_count = sum(1 for e in entries if e.status == "drifted")
    orphaned_count = sum(1 for e in entries if e.status == "orphaned")
    in_sync_count = sum(1 for e in entries if e.status == "in_sync")
    all_synced = drifted_count == 0 and orphaned_count == 0

    payload = {
        "ok": all_synced,
        "count": len(entries),
        "drifted_count": drifted_count,
        "orphaned_count": orphaned_count,
        "in_sync_count": in_sync_count,
        "entries": [e.model_dump(mode="json") for e in entries],
    }
    if json_output:
        _emit_json(payload)
    else:
        if not entries:
            typer.echo("No derivatives found.")
        for entry in entries:
            typer.echo(f"[{entry.status.upper()}] {entry.coord} -> {entry.reason}")

    if strict and not all_synced:
        raise typer.Exit(code=1)


@app.command("rebase")
def rebase_cmd(
    ref: str = typer.Argument(
        ...,
        help="Derivative recipe name, slug, 4-level coordinate, or path to agenv.toml.",
    ),
    recipes_dir: Annotated[
        Path | None,
        typer.Option("--recipes-dir", help="Optional override for recipes/ root directory."),
    ] = None,
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON output."),
) -> None:
    """Atomically rebase a derivative recipe onto its parent's current upstream_ref SHA."""
    try:
        result = rebase_derivative(ref, recipes_dir=recipes_dir)
    except AgenvError as exc:
        _handle_error(exc, json_output=json_output)
        return

    if json_output:
        _emit_json(result)
    else:
        before_ref = str(result.get("before_upstream_ref", ""))[:12] or "(none)"
        after_ref = str(result.get("after_upstream_ref", ""))[:12] or "(none)"
        if result.get("changed"):
            typer.echo(
                f"Rebased {result['coord']} onto {result['parent_coord']} "
                f"({before_ref} -> {after_ref})"
            )
        else:
            typer.echo(
                f"{result['coord']} is already in sync with {result['parent_coord']} ({after_ref})"
            )


@bridge_app.command("responses")
def bridge_responses_cmd(
    upstream_base_url: str = typer.Option(
        "https://api.deepseek.com",
        "--upstream-base-url",
        help="Upstream OpenAI Chat Completions base URL (e.g. https://api.deepseek.com).",
    ),
    host: str = typer.Option(
        "127.0.0.1",
        "--host",
        help="Loopback bind host (127.0.0.1, localhost, or ::1).",
    ),
    port: int = typer.Option(
        0,
        "--port",
        help="Loopback bind port (0 selects an ephemeral port).",
    ),
    model: str = typer.Option(
        "deepseek-flash",
        "--model",
        help="Default upstream Chat Completions model name.",
    ),
    api_key_env: str = typer.Option(
        "DEEPSEEK_API_KEY",
        "--api-key-env",
        help="Environment variable supplying fallback upstream API key if header is absent.",
    ),
) -> None:
    """Start local OpenAI Responses API -> Chat Completions loopback bridge (for Codex CLI)."""
    fallback_key = os.environ.get(api_key_env, "").strip() or None
    try:
        run_responses_bridge(
            upstream_base_url=upstream_base_url,
            api_key=fallback_key,
            host=host,
            port=port,
            default_model=model,
        )
    except ValueError as exc:
        typer.echo(f"[ERROR] {redact_secrets(str(exc))}", err=True)
        raise typer.Exit(code=2) from exc
    except AgenvError as exc:
        _handle_error(exc, json_output=False)


@app.command("quickstart")
def quickstart_cmd(
    target: Annotated[
        Path,
        typer.Option("--target", help="Target project root to initialize (refuses $HOME)."),
    ] = Path("."),
    harness: str = typer.Option(
        "auto",
        "--harness",
        help="Harness selection: auto | all | comma-separated (claude,agy,codex,dsh).",
    ),
    model_profile: str = typer.Option(
        "default", "--model-profile", help="Model mapping profile (default | deepseek-test)."
    ),
    bootloader: bool = typer.Option(
        True,
        "--bootloader/--no-bootloader",
        help="Generate reusable agenv-runner bootloader subagents.",
    ),
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON output."),
) -> None:
    """Zero-friction project-local setup + ready-to-paste 1-prompt onboarding snippets."""
    raw_harness = harness.strip().lower()
    explicit_harnesses: list[HarnessName] | None = None
    all_harnesses = False
    if raw_harness == "auto":
        explicit_harnesses = None
    elif raw_harness == "all":
        all_harnesses = True
    else:
        explicit_harnesses = _parse_harnesses(harness)

    try:
        result = run_quickstart(
            target,
            harnesses=explicit_harnesses,
            model_profile=model_profile,
            bootloader=bootloader,
            all_harnesses=all_harnesses,
        )
    except AgenvError as exc:
        _handle_error(exc, json_output=json_output)
        return

    if json_output:
        _emit_json(result)
    else:
        typer.echo(
            f"Quickstart initialized under {result['target_root']} "
            f"(harnesses={','.join(result['selected_harnesses'])}, "
            f"recipes={result['available_recipes_count']})"
        )
        typer.echo("\n--- Copy-Paste 1-Prompt Starter (universal) ---")
        typer.echo(result["one_prompt_templates"]["universal"])
