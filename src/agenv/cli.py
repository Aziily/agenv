"""Control-plane CLI entrypoint for agenv."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import typer

from agenv import __version__

app = typer.Typer(
    name="agenv",
    help="Declarative agent environment manager & native subagent runtime adapter.",
    no_args_is_help=True,
)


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
        typer.echo(json.dumps(checks, indent=2))
    else:
        typer.echo(f"agenv {__version__} (Python {checks['python_version']})")
        for name, info in checks["binaries"].items():
            status = "OK" if info["available"] else "MISSING"
            typer.echo(f"  [{status}] {name}: {info['path'] or '-'}")
        bwrap_state = "OK" if checks["bwrap_sandbox"]["ok"] else "FAIL"
        typer.echo(f"  [{bwrap_state}] bwrap sandbox: {checks['bwrap_sandbox']['detail']}")

    if not all_ok:
        raise typer.Exit(code=1)
