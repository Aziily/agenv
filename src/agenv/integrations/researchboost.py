"""High-fidelity integration helpers for DAGroup-PKU/ResearchBoost-Agent under agenv.

Preserves upstream's three-stage isolated workflow and anti-tamper Frozen Judge invariants:
- Verbatim copy of upstream ``numerics/`` into the Phase 1 workspace.
- Exact ``judge.sha256`` / ``rba_judge_manifest.json`` hashing over ``bench/``, ``numerics/``,
  and ``task/`` (excluding ``__pycache__``, ``*.pyc``, and transient ``task/final-evaluation``).
- Phase 1 -> Phase 2 freeze transition (ro-binding ``bench/``, ``numerics/``, ``task/``,
  ``targets/`` and hiding ``formulation/``, ``prep/``).
- Deterministic Accept Gate matching upstream ``goal/clawo/judge.sh`` + ``accept.py``:
  pre-check SHA-256 -> create host-side transient ``task/final-evaluation`` marker ->
  execute ``bench/bench.py check --final`` inside ``bwrap`` -> guaranteed marker cleanup ->
  post-check SHA-256 -> enforce ``accept.py`` verdict rules.
- Optional ``@enderfga/claw-orchestrator`` (``clawo goal``) command builder for unattended runs.
"""

from __future__ import annotations

import json
import math
import os
import shutil
import sys
import tempfile
import time
import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from agenv.adapters.base import dedupe_preserve_order as _dedup_preserve
from agenv.errors import AgenvError, RunStateError, SandboxError
from agenv.fidelity import compute_sha256, verify_freeze_manifest
from agenv.paths import (
    has_symlink_ancestor,
    is_same_or_parent,
    run_dir_for,
    validate_run_id,
    write_redacted_json,
    write_redacted_text,
)
from agenv.redaction import redact_secrets
from agenv.runner import (
    _build_exec_env,
    append_audit_log,
    freeze_run,
    load_run_state,
    resolve_allowed_git_root,
    save_run_state,
)
from agenv.sandbox import run_in_sandbox
from agenv.schema import FreezeManifest, RunState, RunStatus, load_recipe
from agenv.workspace import capture_git_diff

RBA_UPSTREAM_SHA = "f55512babed53dbe80f81c76eebcbf94b439b44a"
RBA_PROTECTED_DIRS: tuple[str, ...] = ("bench", "numerics", "task")
RBA_RO_DIRS: tuple[str, ...] = ("bench", "numerics", "task", "targets")
RBA_FINAL_MARKER_REL = "task/final-evaluation"
CLAWO_SERVE_TTL_MINUTES = "100000"

_VALID_CLAWO_ENGINES: frozenset[str] = frozenset({"claude", "agy", "codex"})
_TMP_ROOTS: tuple[Path, ...] = tuple(
    dict.fromkeys(
        [
            Path("/tmp"),
            Path("/private/tmp"),
            Path(tempfile.gettempdir()).expanduser().resolve(),
        ]
    )
)


def _is_under_temp_root(cand: Path) -> bool:
    return any(is_same_or_parent(root, cand) and cand != root for root in _TMP_ROOTS)


def _find_protected_symlinks(
    workspace_dir: Path,
    *,
    allow_intra_protected: bool = False,
) -> list[str]:
    """Detect symlinks inside bench/, numerics/, and task/ (including top-level dirs)."""
    ws = workspace_dir.expanduser().resolve()
    flagged: list[str] = []

    for top in RBA_PROTECTED_DIRS:
        top_dir = ws / top
        if top_dir.is_symlink():
            flagged.append(top)
            continue
        if not top_dir.is_dir():
            continue

        top_real = top_dir.resolve()
        for root, dirs, filenames in os.walk(top_dir, topdown=True, followlinks=False):
            root_path = Path(root)
            kept_dirs: list[str] = []
            for d_name in sorted(dirs):
                d_path = root_path / d_name
                if d_path.is_symlink():
                    flagged.append(d_path.relative_to(ws).as_posix())
                elif d_name != "__pycache__":
                    kept_dirs.append(d_name)
            dirs[:] = kept_dirs

            for f_name in sorted(filenames):
                child = root_path / f_name
                if not child.is_symlink():
                    continue
                rel_posix = child.relative_to(ws).as_posix()
                if rel_posix == RBA_FINAL_MARKER_REL:
                    flagged.append(rel_posix)
                    continue
                if allow_intra_protected:
                    try:
                        resolved = child.resolve(strict=True)
                    except OSError:
                        flagged.append(rel_posix)
                        continue
                    if resolved.is_file() and is_same_or_parent(top_real, resolved):
                        continue
                flagged.append(rel_posix)

    return sorted(set(flagged))


def _validate_ws_relative_arg(ws: Path, value: str, field_name: str) -> str | None:
    """Validate FINAL.json `tree` / `config` values against flag injection and path traversal."""
    if not value or value.startswith("-") or "\x00" in value:
        return (
            f"Invalid FINAL.json '{field_name}': "
            "must not be empty, start with '-', or contain NUL"
        )
    rel_path = Path(value)
    if rel_path.is_absolute() or ".." in rel_path.parts:
        return (
            f"Invalid FINAL.json '{field_name}': must be a relative workspace path without '..'"
        )
    candidate = ws / rel_path
    norm = Path(os.path.normpath(str(candidate)))
    if not is_same_or_parent(ws, norm):
        return f"Invalid FINAL.json '{field_name}': escapes workspace directory"
    if candidate.exists() or candidate.is_symlink():
        try:
            resolved = candidate.resolve()
        except OSError:
            return f"Invalid FINAL.json '{field_name}': unreadable or broken symlink"
        if not is_same_or_parent(ws, resolved):
            return f"Invalid FINAL.json '{field_name}': symlink target escapes workspace directory"
    return None


def copy_upstream_numerics(store_dir: Path, workspace_dir: Path) -> Path:
    """Copy upstream ``numerics/`` verbatim into ``workspace_dir / 'numerics'``.

    Excludes ``__pycache__`` directories and compiled bytecode files so the
    workspace starts with a clean, deterministic copy of the Frozen Judge library.
    """
    src = store_dir.expanduser().resolve() / "numerics"
    if not src.is_dir():
        raise AgenvError(f"Upstream numerics directory not found: {src}")

    ws = workspace_dir.expanduser().resolve()
    ws.mkdir(parents=True, exist_ok=True)
    dst = ws / "numerics"

    if dst.is_symlink() or dst.is_file():
        dst.unlink()
    elif dst.is_dir():
        shutil.rmtree(dst)

    shutil.copytree(
        src,
        dst,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
    )
    return dst


def compute_rba_judge_manifest(workspace_dir: Path) -> dict[str, str]:
    """Compute sorted ``{rel_posix_path: sha256_hex}`` over ``bench/``, ``numerics/``, ``task/``.

    Matches upstream ``judge.sha256`` rules by skipping ``*/__pycache__/*``, ``*.pyc``,
    and the transient harness-only ``task/final-evaluation`` marker.
    """
    ws = workspace_dir.expanduser().resolve()
    manifest: dict[str, str] = {}

    for top in RBA_PROTECTED_DIRS:
        top_dir = ws / top
        if top_dir.is_symlink() or not top_dir.is_dir():
            continue
        for root, dirs, filenames in os.walk(top_dir, topdown=True, followlinks=False):
            root_path = Path(root)
            dirs[:] = sorted(
                d for d in dirs if d != "__pycache__" and not (root_path / d).is_symlink()
            )
            for f_name in sorted(filenames):
                child = root_path / f_name
                if child.is_symlink() or not child.is_file():
                    continue
                rel = child.relative_to(ws)
                if "__pycache__" in rel.parts or child.suffix == ".pyc":
                    continue
                rel_posix = rel.as_posix()
                if rel_posix == RBA_FINAL_MARKER_REL:
                    continue
                manifest[rel_posix] = compute_sha256(child)

    return dict(sorted(manifest.items()))


def verify_rba_judge_manifest(
    workspace_dir: Path,
    expected: Mapping[str, str],
) -> tuple[bool, list[str], list[str], list[str]]:
    """Verify workspace Frozen Judge files against an expected SHA-256 mapping.

    Returns ``(ok, tampered, missing, unexpected)`` — detecting modified,
    deleted, symlink-injected, and newly added files under ``bench/``, ``numerics/``, and ``task/``.
    """
    ws = workspace_dir.expanduser().resolve()
    current = compute_rba_judge_manifest(ws)
    flagged_symlinks = _find_protected_symlinks(ws, allow_intra_protected=True)

    tampered: list[str] = []
    missing: list[str] = []
    unexpected: list[str] = []

    for rel_path in sorted(expected):
        expected_hash = expected[rel_path]
        abs_path = ws / rel_path
        if abs_path.is_symlink() or has_symlink_ancestor(ws, abs_path):
            tampered.append(rel_path)
            continue
        actual_hash = current.get(rel_path)
        if actual_hash is None:
            missing.append(rel_path)
        elif actual_hash != expected_hash:
            tampered.append(rel_path)

    for rel_path in sorted(current):
        if rel_path not in expected:
            unexpected.append(rel_path)

    for sym_rel in flagged_symlinks:
        if sym_rel in expected:
            if sym_rel not in tampered:
                tampered.append(sym_rel)
        elif sym_rel not in unexpected:
            unexpected.append(sym_rel)

    tampered.sort()
    unexpected.sort()
    ok = not (tampered or missing or unexpected)
    return ok, tampered, missing, unexpected


def _check_rba_manifest_strict(
    workspace_dir: Path,
    expected: Mapping[str, str],
) -> tuple[bool, list[str], list[str], list[str]]:
    """Run verify_rba_judge_manifest plus zero-symlink enforcement across protected dirs."""
    ok, tampered, missing, unexpected = verify_rba_judge_manifest(workspace_dir, expected)
    strict_symlinks = _find_protected_symlinks(workspace_dir, allow_intra_protected=False)
    for sym_rel in strict_symlinks:
        if sym_rel in expected:
            if sym_rel not in tampered:
                tampered.append(sym_rel)
        elif sym_rel not in unexpected:
            unexpected.append(sym_rel)
    tampered.sort()
    unexpected.sort()
    return (ok and not strict_symlinks), tampered, missing, unexpected


def _load_expected_rba_manifest(manifest_path: Path) -> dict[str, str]:
    raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    if isinstance(raw, dict) and isinstance(raw.get("files"), dict):
        return {str(k): str(v) for k, v in raw["files"].items()}
    if isinstance(raw, dict):
        return {str(k): str(v) for k, v in raw.items()}
    raise AgenvError(f"Malformed RBA judge manifest JSON: {manifest_path}")


def freeze_rba_phase1(
    run_id: str,
    *,
    agenv_home: Path | None = None,
    hide_dirs: Sequence[str] = ("formulation", "prep"),
) -> dict[str, Any]:
    """Freeze Phase 1 outputs and lock down the workspace for Phase 2 Optimizer.

    Writes both ``judge.sha256`` (upstream ``sha256sum`` format) and
    ``rba_judge_manifest.json`` under the run directory, invokes ``freeze_run``
    to ro-bind ``bench/``, ``numerics/``, ``task/``, ``targets/`` and hide
    ``hide_dirs``, and transitions ``state.active_phase`` to ``2``.
    """
    validated_id = validate_run_id(run_id)
    state = load_run_state(validated_id, agenv_home=agenv_home)
    if state.status == RunStatus.CLEANED:
        raise RunStateError(f"Cannot freeze cleaned run {validated_id!r}")

    ws = Path(state.workspace_dir).expanduser().resolve()
    run_dir = run_dir_for(validated_id, agenv_home)
    run_dir.mkdir(parents=True, exist_ok=True)

    judge_files = compute_rba_judge_manifest(ws)

    judge_sha256_path = run_dir / "judge.sha256"
    sha256_lines = "".join(f"{digest}  {rel}\n" for rel, digest in sorted(judge_files.items()))
    write_redacted_text(judge_sha256_path, sha256_lines)

    manifest_json_path = run_dir / "rba_judge_manifest.json"
    manifest_payload = {
        "created_at": datetime.now(UTC).isoformat(),
        "protected_dirs": list(RBA_PROTECTED_DIRS),
        "files": judge_files,
    }
    write_redacted_json(manifest_json_path, manifest_payload)

    freeze_run(
        validated_id,
        agenv_home=agenv_home,
        extra_protect=list(RBA_RO_DIRS),
        extra_hide=list(hide_dirs),
    )

    state = load_run_state(validated_id, agenv_home=agenv_home)
    state.active_phase = 2
    state.metadata["rba_judge_manifest_path"] = str(manifest_json_path)
    state.metadata["rba_judge_sha256_path"] = str(judge_sha256_path)
    state.metadata["rba_frozen_file_count"] = len(judge_files)
    save_run_state(state, agenv_home=agenv_home)

    summary: dict[str, Any] = {
        "run_id": state.run_id,
        "active_phase": state.active_phase,
        "judge_sha256_path": str(judge_sha256_path),
        "rba_judge_manifest_path": str(manifest_json_path),
        "frozen_manifest_path": state.frozen_manifest_path,
        "protected_file_count": len(judge_files),
        "readonly_paths": list(state.readonly_paths),
        "hidden_paths": list(state.hidden_paths),
        "files": judge_files,
    }
    append_audit_log(
        state,
        {
            "event": "rba_freeze_phase1",
            "run_id": state.run_id,
            "active_phase": state.active_phase,
            "judge_sha256_path": str(judge_sha256_path),
            "rba_judge_manifest_path": str(manifest_json_path),
            "protected_file_count": len(judge_files),
            "readonly_paths": list(state.readonly_paths),
            "hidden_paths": list(state.hidden_paths),
        },
    )
    return summary


def _resolve_rba_python(
    state: RunState,
    agenv_home: Path | None,
    python_bin: Path | None,
) -> Path:
    if python_bin is not None:
        return python_bin.expanduser()

    from agenv.env_manager import resolve_env_dir_for_run_state

    env_dir = resolve_env_dir_for_run_state(state, agenv_home)
    venv_python = env_dir / ".venv" / "bin" / "python"
    if venv_python.is_file():
        return venv_python
    shim_python = env_dir / "shims" / "python"
    if shim_python.is_file():
        return shim_python
    return Path(sys.executable)


def _collect_safe_expose_paths(
    *,
    ws: Path,
    env_dir: Path,
    python_bin: Path,
    hidden_paths: Sequence[str],
    existing_expose: Sequence[str],
) -> list[str]:
    """Collect extra ro-bind paths under /tmp needed by venv/python without exposing ws/hidden."""
    resolved_hidden: list[Path] = []
    for raw_hp in hidden_paths:
        if not str(raw_hp).strip():
            continue
        hp = Path(raw_hp).expanduser()
        combined = hp if hp.is_absolute() else ws / hp
        resolved_hidden.append(Path(os.path.normpath(str(combined))))

    candidates: list[Path] = []
    if env_dir.is_dir():
        candidates.append(env_dir.resolve())

    for py_path in (python_bin, python_bin.resolve()):
        parent = py_path.parent
        venv_root = parent.parent
        if parent.name == "bin" and (venv_root / "pyvenv.cfg").is_file():
            candidates.append(venv_root)
        candidates.append(parent)

    result = list(existing_expose)
    for cand in candidates:
        if not cand.exists():
            continue
        # Paths outside system temp roots are already visible via `--ro-bind / /` in bwrap.
        if not _is_under_temp_root(cand):
            continue
        # Never ro-bind ws or any ancestor of ws (that would overwrite ws as read-only).
        if is_same_or_parent(cand, ws) or is_same_or_parent(ws, cand):
            continue
        if any(is_same_or_parent(cand, hp) for hp in resolved_hidden):
            continue
        cand_str = str(cand)
        if cand_str not in result:
            result.append(cand_str)

    return _dedup_preserve(result)


def _build_rba_gate_env(
    state: RunState,
    agenv_home: Path | None,
    ws: Path,
) -> dict[str, str]:
    # Use minimal allowlisted baseline env (no ambient host secrets or LLM API keys)
    # when executing bench.py over untrusted candidate code.
    env, _ = _build_exec_env(state, agenv_home, env_passthrough=())
    env["AGENV_RUN_ID"] = state.run_id
    env["AGENV_WORKSPACE"] = str(ws)
    env["PYTHONDONTWRITEBYTECODE"] = "1"

    existing_pypath = env.get("PYTHONPATH", "").strip()
    env["PYTHONPATH"] = f"{ws}{os.pathsep}{existing_pypath}" if existing_pypath else str(ws)
    return env


def _check_all_rba_manifests(
    ws: Path,
    expected_rba: Mapping[str, str],
    freeze_manifest: FreezeManifest | None,
) -> tuple[bool, list[str], list[str], list[str]]:
    """Verify both rba_judge_manifest.json and optional freeze_manifest.json."""
    ok, tampered, missing, unexpected = _check_rba_manifest_strict(ws, expected_rba)
    if freeze_manifest is not None:
        fm_ok, fm_tampered, fm_missing, fm_unexpected = verify_freeze_manifest(
            ws, freeze_manifest
        )
        ok = ok and fm_ok
        tampered = sorted({*tampered, *fm_tampered})
        missing = sorted({*missing, *fm_missing})
        unexpected = sorted({*unexpected, *fm_unexpected})
    return ok, tampered, missing, unexpected


def _evaluate_rba_check_json(
    check_data: Any,
    returncode: int,
    min_speedup: float,
) -> tuple[list[str], float | None]:
    """Enforce upstream accept.py verdict rules on parsed check.json."""
    problems: list[str] = []
    if returncode != 0:
        problems.append(f"bench.py check --final exited with returncode {returncode}")

    check_status = check_data.get("status") if isinstance(check_data, dict) else None
    if check_status != "PASS":
        problems.append(f"check status is {check_status!r}, expected 'PASS'")

    if not isinstance(check_data, dict):
        problems.append("check.json root must be a JSON object")
        return problems, None

    if (
        check_data.get("final") is not True
        or bool(check_data.get("quick"))
        or bool(check_data.get("n1"))
        or bool(check_data.get("skip_timing"))
    ):
        flags = ", ".join(
            f"{k}={check_data.get(k)!r}" for k in ("final", "quick", "n1", "skip_timing")
        )
        problems.append(f"not a full check --final ({flags})")

    perf = check_data.get("performance")
    perf_dict = perf if isinstance(perf, dict) else {}
    raw_speedup = perf_dict.get("speedup", perf_dict.get("measured_speedup"))
    if isinstance(raw_speedup, bool) or not isinstance(raw_speedup, (int, float)):
        speedup: float | None = None
        problems.append(
            f"speedup {raw_speedup!r} is missing or non-numeric (minimum {min_speedup})"
        )
    else:
        cand_speedup = float(raw_speedup)
        if not math.isfinite(cand_speedup):
            speedup = None
            problems.append(
                f"speedup {raw_speedup!r} must be a finite number (minimum {min_speedup})"
            )
        else:
            speedup = cand_speedup
            if speedup < min_speedup:
                problems.append(f"speedup {speedup} is below minimum {min_speedup}")

    corr = check_data.get("correctness")
    corr_dict = corr if isinstance(corr, dict) else {}
    if corr_dict.get("passed") is not True:
        problems.append(f"correctness.passed is {corr_dict.get('passed')!r}, expected True")

    return problems, speedup


def _create_final_marker_safely(marker_path: Path, ws: Path) -> bool:
    """Create host-side transient task/final-evaluation strictly without following symlinks."""
    if has_symlink_ancestor(ws, marker_path):
        raise AgenvError(f"Refusing to write symlinked final-evaluation path: {marker_path}")
    if marker_path.exists() or marker_path.is_symlink():
        raise AgenvError(f"Unexpected pre-existing final-evaluation marker: {marker_path}")

    created_task_dir = not marker_path.parent.exists()
    marker_path.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(marker_path, flags, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(f"{int(time.time())}\n")
    return created_task_dir


def verify_rba_accept_gate(
    run_id: str,
    *,
    agenv_home: Path | None = None,
    min_speedup: float = 1.10,
    python_bin: Path | None = None,
    timeout_s: float = 180.0,
    sandbox_override: str | None = None,
) -> dict[str, Any]:
    """Run the deterministic ResearchBoost Accept Gate (upstream ``judge.sh`` + ``accept.py``).

    Sequence:
    1. Pre-check ``rba_judge_manifest.json`` (and ``freeze_manifest.json`` if present)
       against ``workspace_dir`` (``FAIL_TAMPERED``).
    2. Parse & validate ``ws/FINAL.json`` (``tree``, optional ``config``).
    3. Create host-side transient ``ws/task/final-evaluation`` marker outside ``bwrap``.
    4. Run ``bench/bench.py check --final`` inside ``bwrap`` with ``RBA_RO_DIRS`` ro-bound.
    5. Always remove ``ws/task/final-evaluation`` in ``finally``.
    6. Post-check ``rba_judge_manifest.json`` (and ``freeze_manifest.json`` if present)
       against ``workspace_dir``.
    7. Parse ``<out_dir>/check.json`` and enforce ``accept.py`` verdict rules.
    8. Persist redacted ``report.json``, transition run status, and append to ``audit.jsonl``.
    """
    validated_id = validate_run_id(run_id)
    state = load_run_state(validated_id, agenv_home=agenv_home)
    if state.status == RunStatus.CLEANED:
        raise RunStateError(f"Cannot verify cleaned run {validated_id!r}")

    recipe, _ = load_recipe(state.recipe_path)
    state.status = RunStatus.VERIFYING
    save_run_state(state, agenv_home=agenv_home)

    run_dir = run_dir_for(validated_id, agenv_home)
    ws = Path(state.workspace_dir).expanduser().resolve()
    report_path = run_dir / "report.json"

    def _finalize(verdict: dict[str, Any]) -> dict[str, Any]:
        verdict.setdefault("run_id", validated_id)
        verdict.setdefault("verified_at", datetime.now(UTC).isoformat())
        verdict.setdefault("tampered_files", [])
        verdict.setdefault("missing_files", [])
        verdict.setdefault("unexpected_files", [])
        verdict.setdefault("min_speedup", min_speedup)
        diff_path = capture_git_diff(ws, run_dir / "diff.patch")
        verdict["diff_path"] = str(diff_path) if diff_path else None
        write_redacted_json(report_path, verdict)

        state.status = RunStatus.COMPLETED if verdict.get("ok") else RunStatus.FAILED
        state.report_path = str(report_path)
        save_run_state(state, agenv_home=agenv_home)
        append_audit_log(
            state,
            {
                "event": "rba_verify_accept_gate",
                "run_id": validated_id,
                "ok": bool(verdict.get("ok")),
                "status": verdict.get("status"),
                "stage": verdict.get("stage"),
                "speedup": verdict.get("speedup"),
                "min_speedup": min_speedup,
                "tampered_files": verdict["tampered_files"],
                "missing_files": verdict["missing_files"],
                "unexpected_files": verdict["unexpected_files"],
                "problems": verdict.get("problems", []),
                "diff_path": verdict["diff_path"],
            },
        )
        return verdict

    def _fail(status: str, stage: str, problems: list[str], **extra: Any) -> dict[str, Any]:
        return _finalize(
            {"ok": False, "status": status, "stage": stage, "problems": problems, **extra}
        )

    # 1. Load & pre-check Frozen Judge SHA-256 manifest + optional freeze_manifest.json
    #    + zero symlinks BEFORE executing bench.py.
    raw_manifest_path = state.metadata.get("rba_judge_manifest_path")
    manifest_path = (
        Path(raw_manifest_path) if raw_manifest_path else (run_dir / "rba_judge_manifest.json")
    )
    if not manifest_path.is_file():
        return _fail("FAIL_ERROR", "pre_check", [f"RBA judge manifest missing: {manifest_path}"])
    try:
        expected_manifest = _load_expected_rba_manifest(manifest_path)
    except (OSError, json.JSONDecodeError, AgenvError) as exc:
        return _fail("FAIL_ERROR", "pre_check", [f"Failed to load RBA judge manifest: {exc}"])

    freeze_manifest: FreezeManifest | None = None
    freeze_manifest_path = (
        Path(state.frozen_manifest_path)
        if state.frozen_manifest_path
        else (run_dir / "freeze_manifest.json")
    )
    if state.frozen_manifest_path and not freeze_manifest_path.is_file():
        return _fail(
            "FAIL_ERROR",
            "pre_check",
            [f"Freeze manifest missing: {freeze_manifest_path}"],
        )
    if freeze_manifest_path.is_file():
        try:
            freeze_manifest = FreezeManifest.model_validate(
                json.loads(freeze_manifest_path.read_text(encoding="utf-8"))
            )
        except (OSError, json.JSONDecodeError, ValidationError) as exc:
            return _fail(
                "FAIL_ERROR",
                "pre_check",
                [f"Failed to load freeze manifest: {redact_secrets(str(exc))}"],
            )

    pre_ok, tampered, missing, unexpected = _check_all_rba_manifests(
        ws, expected_manifest, freeze_manifest
    )
    if not pre_ok:
        changed = sorted({*tampered, *missing, *unexpected})
        return _fail(
            "FAIL_TAMPERED",
            "pre_check",
            [f"Frozen Judge tampered before final check: {', '.join(changed[:10])}"],
            tampered_files=tampered,
            missing_files=missing,
            unexpected_files=unexpected,
        )

    # 2. Read & validate ws/FINAL.json (`tree`, optional `config`).
    final_json_path = ws / "FINAL.json"
    if final_json_path.is_symlink():
        return _fail(
            "FAIL_TAMPERED", "final_json", [f"Refusing symlinked FINAL.json: {final_json_path}"]
        )
    if not final_json_path.is_file():
        return _fail(
            "FAIL_VERIFY_CMD", "final_json", [f"Missing FINAL.json in workspace: {final_json_path}"]
        )
    try:
        final_doc = json.loads(final_json_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return _fail("FAIL_VERIFY_CMD", "final_json", [f"Invalid FINAL.json: {exc}"])

    if not isinstance(final_doc, dict) or not str(final_doc.get("tree") or "").strip():
        return _fail(
            "FAIL_VERIFY_CMD",
            "final_json",
            ["FINAL.json must be a JSON object with a non-empty 'tree' field"],
        )

    tree = str(final_doc["tree"]).strip()
    raw_cfg = final_doc.get("config")
    config = str(raw_cfg).strip() if raw_cfg is not None and str(raw_cfg).strip() else None

    tree_err = _validate_ws_relative_arg(ws, tree, "tree")
    if tree_err:
        return _fail("FAIL_VERIFY_CMD", "final_json", [tree_err], tree=tree, config=config)
    if config is not None:
        cfg_err = _validate_ws_relative_arg(ws, config, "config")
        if cfg_err:
            return _fail("FAIL_VERIFY_CMD", "final_json", [cfg_err], tree=tree, config=config)

    bench_script = ws / "bench" / "bench.py"
    if bench_script.is_symlink() or not bench_script.is_file():
        return _fail(
            "FAIL_ERROR",
            "bench_missing",
            [f"Frozen bench entrypoint missing: {bench_script}"],
            tree=tree,
            config=config,
        )

    # 3-5. Prepare output dir safely (refusing symlinks), create host marker, run sandboxed --final.
    runs_dir = ws / "runs"
    clawo_final_dir = runs_dir / "clawo-final"
    latest_link = clawo_final_dir / "latest"
    if (
        runs_dir.is_symlink()
        or clawo_final_dir.is_symlink()
        or has_symlink_ancestor(ws, clawo_final_dir)
    ):
        return _fail(
            "FAIL_TAMPERED",
            "pre_check",
            [f"Refusing symlinked output path under workspace: {clawo_final_dir}"],
            tree=tree,
            config=config,
        )
    if latest_link.is_symlink():
        try:
            latest_link.unlink()
        except OSError as exc:
            return _fail(
                "FAIL_ERROR",
                "pre_check",
                [f"Failed to replace latest symlink: {exc}"],
                tree=tree,
                config=config,
            )
    elif latest_link.exists():
        return _fail(
            "FAIL_TAMPERED",
            "pre_check",
            [f"Unexpected non-symlink entry at {latest_link}"],
            tree=tree,
            config=config,
        )

    stamp = datetime.now(UTC).strftime("%m%d_%H%M%S")
    out_rel = Path("runs") / "clawo-final" / f"{stamp}-{uuid.uuid4().hex[:6]}"
    out_abs = ws / out_rel
    out_abs.mkdir(parents=True, exist_ok=True)
    latest_link.symlink_to(out_rel.name)

    resolved_python = _resolve_rba_python(state, agenv_home, python_bin)
    cmd = [
        str(resolved_python),
        "bench/bench.py",
        "check",
        "--final",
        "--tree",
        tree,
        "--out",
        out_rel.as_posix(),
    ]
    if config:
        cmd.extend(["--config", config])

    from agenv.env_manager import resolve_env_dir_for_run_state

    readonly_paths = _dedup_preserve([*RBA_RO_DIRS, *state.readonly_paths])
    hidden_paths = list(state.hidden_paths)
    env_dir = resolve_env_dir_for_run_state(state, agenv_home)
    extra_expose_paths = _collect_safe_expose_paths(
        ws=ws,
        env_dir=env_dir,
        python_bin=resolved_python,
        hidden_paths=hidden_paths,
        existing_expose=state.extra_expose_paths,
    )
    exec_env = _build_rba_gate_env(state, agenv_home, ws)
    allowed_git_root: Path | None = None
    if state.workspace_mode == "git-worktree" and state.target_repo:
        allowed_git_root = resolve_allowed_git_root(Path(state.target_repo)) or (
            Path(state.target_repo).expanduser().resolve() / ".git"
        )

    marker_path = ws / RBA_FINAL_MARKER_REL
    try:
        created_task_dir = _create_final_marker_safely(marker_path, ws)
    except (AgenvError, OSError) as exc:
        return _fail(
            "FAIL_TAMPERED",
            "pre_check",
            [redact_secrets(str(exc))],
            tree=tree,
            config=config,
            out_dir=str(out_abs),
        )

    try:
        effective_sandbox = (
            sandbox_override.strip() if sandbox_override is not None else state.sandbox
        )
        try:
            proc = run_in_sandbox(
                cmd,
                workspace_dir=ws,
                sandbox=effective_sandbox,  # type: ignore[arg-type]
                readonly_paths=readonly_paths,
                hidden_paths=hidden_paths,
                extra_expose_paths=extra_expose_paths,
                gpu_passthrough=recipe.isolation.gpu_passthrough,
                env=exec_env,
                timeout_s=timeout_s,
                allowed_git_root=allowed_git_root,
            )
        finally:
            if marker_path.exists() or marker_path.is_symlink():
                marker_path.unlink()
            if (
                created_task_dir
                and marker_path.parent.is_dir()
                and not marker_path.parent.is_symlink()
                and not any(marker_path.parent.iterdir())
            ):
                marker_path.parent.rmdir()
    except SandboxError as exc:
        return _fail(
            "FAIL_ERROR",
            "sandbox_exec",
            [redact_secrets(str(exc))],
            tree=tree,
            config=config,
            out_dir=str(out_abs),
        )

    exec_ctx: dict[str, Any] = {
        "tree": tree,
        "config": config,
        "out_dir": str(out_abs),
        "returncode": proc.returncode,
        "stdout": redact_secrets(proc.stdout),
        "stderr": redact_secrets(proc.stderr),
    }

    # 6. Post-check Frozen Judge SHA-256 manifest + optional freeze_manifest.json
    #    + zero symlinks AFTER removing transient marker.
    post_ok, post_tampered, post_missing, post_unexpected = _check_all_rba_manifests(
        ws, expected_manifest, freeze_manifest
    )
    if not post_ok:
        changed = sorted({*post_tampered, *post_missing, *post_unexpected})
        return _fail(
            "FAIL_TAMPERED",
            "post_check",
            [f"Frozen Judge tampered during final check: {', '.join(changed[:10])}"],
            tampered_files=post_tampered,
            missing_files=post_missing,
            unexpected_files=post_unexpected,
            **exec_ctx,
        )

    # 7. Parse <out_dir>/check.json and enforce accept.py rules.
    check_json_path = out_abs / "check.json"
    exec_ctx["check_json_path"] = str(check_json_path)
    if check_json_path.is_symlink() or has_symlink_ancestor(ws, check_json_path):
        return _fail(
            "FAIL_TAMPERED",
            "accept",
            [f"Refusing symlinked check.json or ancestor: {check_json_path}"],
            **exec_ctx,
        )
    if not check_json_path.is_file():
        return _fail(
            "FAIL_VERIFY_CMD",
            "accept",
            [f"Final check did not produce {check_json_path} (returncode={proc.returncode})"],
            **exec_ctx,
        )
    try:
        check_data = json.loads(check_json_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return _fail(
            "FAIL_VERIFY_CMD", "accept", [f"Failed to parse check.json: {exc}"], **exec_ctx
        )

    problems, speedup = _evaluate_rba_check_json(check_data, proc.returncode, min_speedup)
    ok = not problems
    return _finalize(
        {
            "ok": ok,
            "status": "PASS" if ok else "FAIL_VERIFY_CMD",
            "stage": "accept",
            "problems": problems,
            "speedup": speedup,
            "check": check_data,
            **exec_ctx,
        }
    )


def build_clawo_goal_command(
    run_state: RunState,
    *,
    objective_file: Path,
    contract_file: Path,
    engine: str = "claude",
    model: str | None = None,
    max_repairs: int = 1,
    native_goal: bool = False,
) -> tuple[list[str], dict[str, str]]:
    """Build ``clawo goal`` argv and environment overrides for unattended long-running mode."""
    if engine not in _VALID_CLAWO_ENGINES:
        valid = ", ".join(sorted(_VALID_CLAWO_ENGINES))
        raise ValueError(f"Unsupported clawo engine {engine!r}; expected one of: {valid}")
    if max_repairs < 0:
        raise ValueError(f"max_repairs must be >= 0 (got {max_repairs})")

    ws = Path(run_state.workspace_dir).expanduser().resolve()
    argv: list[str] = [
        "clawo",
        "goal",
        "--objective-file",
        str(objective_file.expanduser().resolve()),
        "--cwd",
        str(ws),
        "--sandbox",
        "danger-full-access",
        "--contract",
        str(contract_file.expanduser().resolve()),
        "--max-repairs",
        str(max_repairs),
        "--engine",
        engine,
        "--json",
    ]
    if native_goal:
        argv.append("--native-goal")
    if model:
        argv.extend(["--model", model])

    env_overrides: dict[str, str] = {
        "OPENCLAW_SERVE_TTL_MINUTES": CLAWO_SERVE_TTL_MINUTES,
        "AGENV_RUN_ID": run_state.run_id,
        "AGENV_WORKSPACE": str(ws),
    }
    return argv, env_overrides
