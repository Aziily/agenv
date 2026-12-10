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
from agenv.adapters.agy import restore_agy_mcp_config
from agenv.bootloader import init_harness, render_boot_md
from agenv.env_manager import create_env, inspect_env, list_envs, remove_env
from agenv.errors import AgenvError, RunStateError
from agenv.integrations.nanolize import (
    cleanup_nanolize_run,
    provision_nanolize_cli_run,
    verify_nanolize_job,
)
from agenv.integrations.researchboost import (
    freeze_rba_phase1,
    verify_rba_accept_gate,
)
from agenv.paths import get_envs_dir, get_runs_dir, write_redacted_json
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
from agenv.schema import HarnessName, RunStatus, load_recipe, parse_agent_ref
from agenv.wrap import wrap_repository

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
app.add_typer(env_app, name="env")


def _emit_json(payload: Any) -> None:
    typer.echo(redact_secrets(json.dumps(payload, indent=2, ensure_ascii=False)))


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
        if item not in ("claude", "agy"):
            raise typer.BadParameter(f"Unsupported harness {item!r}; expected 'claude' or 'agy'.")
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


def _probe_binary(name: str, fallback_paths: tuple[Path, ...] = ()) -> dict[str, object]:
    found = shutil.which(name)
    if not found:
        for candidate in fallback_paths:
            if candidate.is_file() and os.access(candidate, os.X_OK):
                found = str(candidate)
                break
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
    workspace_root = Path(__file__).resolve().parents[3]
    home = Path.home()

    checks = {
        "agenv_version": __version__,
        "python_version": sys.version.split()[0],
        "agenv_home": os.environ.get("AGENV_HOME", str(home / ".agenv")),
        "claude_config_dir": os.environ.get("CLAUDE_CONFIG_DIR"),
        "binaries": {
            "git": _probe_binary("git"),
            "uv": _probe_binary("uv"),
            "node": _probe_binary("node"),
            "bwrap": _probe_binary("bwrap"),
            "rg": _probe_binary("rg"),
            "claude": _probe_binary(
                "claude",
                (
                    workspace_root / "bin" / "claude-local",
                    workspace_root
                    / ".harness"
                    / "claude-code"
                    / "node_modules"
                    / ".bin"
                    / "claude",
                ),
            ),
            "agy": _probe_binary(
                "agy",
                (
                    workspace_root / "bin" / "agy-local",
                    workspace_root / ".harness" / "agy-bin" / "agy",
                ),
            ),
        },
        "bwrap_sandbox": _probe_bwrap_ro_isolation(),
        "global_pollution_guard": {
            "host_dot_claude_exists": (home / ".claude").exists(),
            "host_gemini_config_exists": (home / ".gemini" / "config").exists(),
            "host_agy_cli_settings_exists": (
                home / ".gemini" / "antigravity-cli" / "settings.json"
            ).exists(),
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
    recipe: str = typer.Argument(..., help="Recipe name or path to agenv.toml."),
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
        typer.echo(json.dumps(meta.model_dump(mode="json"), indent=2))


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
        "claude,agy", "--harness", help="Comma-separated harnesses: claude,agy."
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
    recipe: str = typer.Argument(..., help="Recipe name or path to agenv.toml."),
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON output."),
) -> None:
    """List hierarchical <pkg>::<role> sub-roles, phases, skills, and recommended dispatch order."""
    pkg_ref, _ = parse_agent_ref(recipe)
    try:
        loaded, recipe_path = load_recipe(pkg_ref)
    except AgenvError as exc:
        _handle_error(exc, json_output=json_output)
        return

    sorted_roles = sorted(loaded.roles, key=lambda r: (r.phase, r.id))
    entries = [
        {
            "ref": f"{loaded.agent.name}::{role.id}",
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
        "integration_mode": loaded.agent.integration_mode,
        "recipe_path": str(recipe_path),
        "roles": entries,
    }
    if json_output:
        _emit_json(payload)
    else:
        typer.echo(f"{loaded.agent.name} ({loaded.agent.integration_mode}):")
        for item in entries:
            typer.echo(f"  [phase {item['phase']}] {item['ref']}: {item['description']}")


def _existing_run_state(run_id: str | None) -> Any | None:
    if not run_id:
        return None
    state_file = get_runs_dir() / run_id / "state.json"
    if not state_file.is_file():
        return None
    return load_run_state(run_id)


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
        pkg_ref, role_id = parse_agent_ref(recipe_ref)
        recipe, recipe_path = load_recipe(pkg_ref)
        store_dir, shims_dir = _resolve_env_paths(recipe.agent.name)

        selected_role = recipe.get_role(role_id) if role_id is not None else None
        effective_phase = selected_role.phase if selected_role is not None else (phase or 1)

        existing_state = _existing_run_state(run_id)
        if existing_state is not None:
            if existing_state.agent_name != recipe.agent.name:
                raise RunStateError(
                    f"Run {run_id!r} belongs to agent {existing_state.agent_name!r}, "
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
                run_id=run_id,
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
                restore_manifests.extend(artifacts.mcp_restore_manifests.values())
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
    recipe: str = typer.Argument(..., help="Recipe name (<pkg> or <pkg>::<role>) or agenv.toml."),
    target: Annotated[
        Path, typer.Option("--target", help="Target business repository path.")
    ] = Path("."),
    harness: str = typer.Option("claude", "--harness", help="Comma-separated harnesses."),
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
    recipe: str = typer.Argument(..., help="Recipe name (<pkg> or <pkg>::<role>) or agenv.toml."),
    target: Annotated[
        Path, typer.Option("--target", help="Target business repository path.")
    ] = Path("."),
    harness: str = typer.Option("claude", "--harness", help="Comma-separated harnesses."),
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
        result = exec_in_run(run_id, cmd, role_id=role, timeout_s=timeout)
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
        state = load_run_state(run_id)
        ws = Path(state.workspace_dir)
        use_rba_freeze = (
            state.agent_name == "researchboost"
            and (ws / "bench").is_dir()
            and (ws / "numerics").is_dir()
            and (ws / "task").is_dir()
        )
        if use_rba_freeze:
            hide_dirs = list(hide) if hide else ["formulation", "prep"]
            rba_summary = freeze_rba_phase1(run_id, hide_dirs=hide_dirs)
            if json_output:
                _emit_json({"ok": True, **rba_summary})
            else:
                typer.echo(
                    f"Froze ResearchBoost judge ({rba_summary['protected_file_count']} files) "
                    f"for run {run_id}"
                )
            return

        manifest = freeze_run(run_id, extra_protect=protect or [], extra_hide=hide or [])
    except AgenvError as exc:
        _handle_error(exc, json_output=json_output)
        return
    if json_output:
        _emit_json({"ok": True, "run_id": run_id, **manifest.model_dump(mode="json")})
    else:
        typer.echo(f"Froze {len(manifest.files)} protected file(s) for run {run_id}")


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
        state = load_run_state(run_id)
        run_dir = get_runs_dir() / run_id

        # 1. ResearchBoost deterministic 4-gate Accept Gate dispatch
        if state.agent_name == "researchboost" and state.metadata.get("rba_judge_manifest_path"):
            rba_verdict = verify_rba_accept_gate(run_id, min_speedup=min_speedup)
            if json_output:
                _emit_json(rba_verdict)
            else:
                typer.echo(
                    f"Verify {run_id} (researchboost): {rba_verdict['status']} "
                    f"(ok={rba_verdict['ok']})"
                )
            if not rba_verdict["ok"]:
                raise typer.Exit(code=5 if rba_verdict["status"] == "FAIL_TAMPERED" else 1)
            return

        # 2. Nanolize deterministic job verification dispatch
        nanolize_receipt = run_dir / "nanolize_job.json"
        if state.agent_name == "nanolize" and nanolize_receipt.is_file():
            if state.status == RunStatus.CLEANED:
                raise RunStateError(f"Cannot verify cleaned run {run_id!r}")
            receipt_doc = json.loads(nanolize_receipt.read_text(encoding="utf-8"))
            job_id = str(receipt_doc.get("job_id", "")).strip()
            state_root_str = str(receipt_doc.get("state_root", "")).strip()
            if job_id and state_root_str:
                nano_verdict = verify_nanolize_job(
                    Path(state_root_str),
                    job_id,
                    original_repo=Path(state.target_repo),
                )
                nano_payload = {
                    "run_id": run_id,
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
                        "run_id": run_id,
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
                        f"Verify {run_id} (nanolize): {nano_payload['status']} "
                        f"(ok={nano_verdict['ok']})"
                    )
                if not nano_verdict["ok"]:
                    raise typer.Exit(code=1)
                return

        result = verify_run(run_id)
    except AgenvError as exc:
        _handle_error(exc, json_output=json_output)
        return

    if json_output:
        _emit_json(result.model_dump(mode="json"))
    else:
        typer.echo(f"Verify {run_id}: {result.status} (ok={result.ok})")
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
        if cleanup:
            state = load_run_state(run_id)
            if (
                state.agent_name == "nanolize"
                and (get_envs_dir() / "nanolize" / "env.json").is_file()
            ):
                cleanup_nanolize_run(inspect_env("nanolize"), state)

            restore_manifests = list(state.metadata.get("mcp_restore_manifests", []))
            for entry in restore_manifests:
                if isinstance(entry, dict):
                    restore_agy_mcp_config(entry)
                elif isinstance(entry, str) and Path(entry).is_file():
                    restore_agy_mcp_config(Path(entry))

        summary = finish_run(run_id, cleanup=cleanup)
    except AgenvError as exc:
        _handle_error(exc, json_output=json_output)
        return

    if json_output:
        _emit_json({"ok": True, **summary})
    else:
        typer.echo(f"Finished run {run_id} (status={summary['status']})")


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
        help="Validate generated agenv.toml and dry-render Claude/agy adapters.",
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
