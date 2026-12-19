"""Shared CLI execution and JSON/stream-JSON output parsers for tests."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from tests.helpers.env import REPO_ROOT


def agpkg_cmd() -> list[str]:
    """Return the `agpkg` CLI invocation from the active venv (or fallback to `uv run`)."""
    venv_agpkg = Path(sys.executable).parent / "agpkg"
    if venv_agpkg.is_file():
        return [str(venv_agpkg)]
    found = shutil.which("agpkg")
    if found:
        return [found]
    return ["uv", "run", "agpkg"]


def run_agpkg(
    args: list[str],
    *,
    env: dict[str, str],
    cwd: Path | None = None,
    timeout: float = 120.0,
) -> subprocess.CompletedProcess[str]:
    """Invoke `agpkg <args>` non-interactively with captured stdout/stderr."""
    return subprocess.run(
        [*agpkg_cmd(), *args],
        cwd=cwd or REPO_ROOT,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def parse_json_output(proc: subprocess.CompletedProcess[str]) -> dict[str, Any]:
    """Assert exit code 0 and decode stdout as JSON."""
    assert proc.returncode == 0, (
        f"Command failed (rc={proc.returncode}):\n"
        f"STDOUT:\n{proc.stdout[:4000]}\nSTDERR:\n{proc.stderr[:4000]}"
    )
    return json.loads(proc.stdout)


def parse_claude_json(stdout: str) -> dict[str, Any]:
    """Parse final JSON object from `claude-local --output-format json` output."""
    text = stdout.strip()
    if text.startswith("{"):
        return json.loads(text)
    for line in reversed(text.splitlines()):
        stripped = line.strip()
        if stripped.startswith("{") and stripped.endswith("}"):
            return json.loads(stripped)
    raise AssertionError(f"Could not parse Claude JSON output:\n{stdout[:2000]}")


def parse_claude_stream_json(
    stdout: str,
) -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, Any]]:
    """Parse NDJSON output from `claude-local --output-format stream-json --verbose`.

    Returns `(events, result_doc, subagent_stats)`.
    """
    events: list[dict[str, Any]] = []
    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if not line.startswith("{"):
            continue
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            continue

    assert events, f"No JSON events parsed from stream-json stdout:\n{stdout[:2000]}"

    result_doc: dict[str, Any] | None = None
    for ev in reversed(events):
        if ev.get("type") == "result":
            result_doc = ev
            break
    if result_doc is None:
        result_doc = events[-1]

    spawned_ids: dict[str, str] = {}
    completed_ids: set[str] = set()
    by_type: dict[str, int] = {}
    for ev in events:
        msg = ev.get("message")
        if not isinstance(msg, dict):
            continue
        content = msg.get("content")
        if not isinstance(content, list):
            continue
        for block in content:
            if not isinstance(block, dict):
                continue
            btype = block.get("type")
            if btype == "tool_use" and block.get("name") in ("Agent", "Task"):
                tool_id = str(block.get("id") or "")
                inp = block.get("input") or {}
                sub_type = str(inp.get("subagent_type") or "unknown")
                if tool_id:
                    spawned_ids[tool_id] = sub_type
                by_type[sub_type] = by_type.get(sub_type, 0) + 1
            elif btype == "tool_result":
                tool_use_id = str(block.get("tool_use_id") or "")
                if tool_use_id in spawned_ids:
                    completed_ids.add(tool_use_id)

    stream_stats: dict[str, Any] = {
        "spawned": len(spawned_ids),
        "completed": len(completed_ids),
        "by_type": by_type,
    }
    host_stats = result_doc.get("subagent_stats")
    if isinstance(host_stats, dict) and host_stats.get("spawned", 0) > 0:
        merged_stats = dict(host_stats)
        if not merged_stats.get("by_type") and stream_stats["by_type"]:
            merged_stats["by_type"] = dict(stream_stats["by_type"])
        merged_stats.setdefault("stream_spawned", stream_stats["spawned"])
        merged_stats.setdefault("stream_completed", stream_stats["completed"])
        return events, result_doc, merged_stats

    return events, result_doc, stream_stats
