"""Milestone 0 bootstrap & isolation invariant tests (zero LLM API cost)."""

from __future__ import annotations

import json
import logging
import subprocess
from pathlib import Path

from typer.testing import CliRunner

from agenv import __version__
from agenv.cli import app
from agenv.redaction import SecretRedactingFilter, redact_secrets

runner = CliRunner()


def test_version_command() -> None:
    result = runner.invoke(app, ["version"])
    assert result.exit_code == 0
    assert __version__ in result.stdout


def test_secret_redaction(monkeypatch) -> None:
    fake_key = "sk-test1234567890abcdef"
    monkeypatch.setenv("DEEPSEEK_API_KEY", fake_key)

    masked = redact_secrets(f"Authorization: Bearer {fake_key} key={fake_key}")
    assert fake_key not in masked
    assert "[REDACTED]" in masked

    record = logging.LogRecord(
        name="agenv.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="token=%s",
        args=(fake_key,),
        exc_info=None,
    )
    SecretRedactingFilter().filter(record)
    assert fake_key not in record.getMessage()


def test_doctor_json_with_isolated_env(tmp_path: Path, monkeypatch) -> None:
    agenv_home = tmp_path / "agenv-home"
    claude_cfg = tmp_path / "claude-config"
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(claude_cfg))

    result = runner.invoke(app, ["doctor", "--json"])
    assert result.exit_code == 0, result.stdout
    payload = json.loads(result.stdout)
    assert payload["ok"] is True
    assert payload["agenv_home"] == str(agenv_home)
    assert payload["claude_config_dir"] == str(claude_cfg)
    assert payload["bwrap_sandbox"]["ok"] is True
    assert payload["global_pollution_guard"]["host_dot_claude_exists"] is False
    assert payload["global_pollution_guard"]["host_gemini_config_exists"] is False


def test_bwrap_readonly_and_hidden_isolation(tmp_path: Path) -> None:
    ro_dir = tmp_path / "judge"
    hidden_dir = tmp_path / "hidden"
    rw_dir = tmp_path / "work"
    ro_dir.mkdir()
    hidden_dir.mkdir()
    rw_dir.mkdir()

    (ro_dir / "bench.py").write_text("assert True\n", encoding="utf-8")
    (hidden_dir / "notes.md").write_text("SECRET_FORMULATOR_NOTES\n", encoding="utf-8")

    # Attempt to modify ro_dir inside bwrap -> must fail with Read-only file system
    ro_attempt = subprocess.run(
        [
            "bwrap",
            "--ro-bind",
            "/",
            "/",
            "--dev",
            "/dev",
            "--proc",
            "/proc",
            "--bind",
            str(rw_dir),
            str(rw_dir),
            "--ro-bind",
            str(ro_dir),
            str(ro_dir),
            "--tmpfs",
            str(hidden_dir),
            "--",
            "sh",
            "-c",
            f"touch '{ro_dir}/tamper.txt'",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert ro_attempt.returncode != 0
    assert not (ro_dir / "tamper.txt").exists()

    # Attempt to read hidden_dir inside bwrap -> must not see notes.md
    hide_attempt = subprocess.run(
        [
            "bwrap",
            "--ro-bind",
            "/",
            "/",
            "--dev",
            "/dev",
            "--proc",
            "/proc",
            "--tmpfs",
            str(hidden_dir),
            "--",
            "test",
            "-e",
            str(hidden_dir / "notes.md"),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert hide_attempt.returncode != 0
