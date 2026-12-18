"""Tests for zero-friction 1-prompt quickstart, harness detection, install.sh, and docs."""

from __future__ import annotations

import json
import os
import stat
import subprocess
from pathlib import Path

import pytest

from agenv.errors import RecipeValidationError
from agenv.quickstart import (
    ALL_HARNESSES,
    build_one_prompt_templates,
    detect_installed_harnesses,
    run_quickstart,
)
from tests.helpers.env import REPO_ROOT

INSTALL_SH = REPO_ROOT / "scripts" / "install.sh"
README_MD = REPO_ROOT / "README.md"
QUICKSTART_MD = REPO_ROOT / "QUICKSTART.md"


def _make_fake_exe(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/usr/bin/env bash\necho fake\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def test_detect_harnesses_and_one_prompt_templates(tmp_path: Path) -> None:
    ws = tmp_path / "proj"
    ws.mkdir()
    _make_fake_exe(ws / "bin" / "claude-local")
    _make_fake_exe(ws / "bin" / "dsh-local")

    detected = detect_installed_harnesses(workspace_root=ws)
    assert set(detected.keys()) == set(ALL_HARNESSES)
    for h, exe in (("claude", "claude-local"), ("dsh", "dsh-local")):
        assert detected[h]["available"] is True and detected[h]["bootloader_installed"] is False
        assert detected[h]["binary"] == str((ws / "bin" / exe).resolve())

    templates = build_one_prompt_templates(
        tmp_path / "my-app",
        harnesses=["claude", "agy", "codex", "dsh"],
        recipes=["trailofbits-skills::auditor", "optimize::local::researchboost::asm-opt"],
    )
    assert set(templates.keys()) == {"universal", "claude", "agy", "codex", "dsh"}
    for prompt in templates.values():
        for needle in (
            str(tmp_path / "my-app"),
            "agenv playbook",
            "agenv-runner-ro",
            "optimize::local::researchboost::asm-opt@optimizer",
            "trailofbits-skills::auditor",
            "agenv verify",
            "agenv finish",
        ):
            assert needle in prompt

    for needle in (
        "shell_tool = true",
        "shell_tool = false",
        "boot_doc_path",
        "BOOT-<role>.md",
        "spawn_agent",
    ):
        assert needle in templates["codex"]
    assert "inlining" in templates["codex"].lower()

    with pytest.raises(RecipeValidationError, match="Unsupported harness"):
        build_one_prompt_templates(tmp_path, harnesses=["unknown"])


def test_run_quickstart_all_four_harnesses_and_home_guard(tmp_path: Path) -> None:
    with pytest.raises(RecipeValidationError, match=r"\$HOME"):
        run_quickstart(Path.home(), harnesses=["claude"], agenv_home=tmp_path / "home")

    target = tmp_path / "demo-project"
    agenv_home = tmp_path / "agenv-home"
    res = run_quickstart(
        target,
        harnesses=["claude", "agy", "codex", "dsh"],
        model_profile="default",
        bootloader=True,
        agenv_home=agenv_home,
    )
    assert json.dumps(res) and res["ok"] is True
    assert Path(res["target_root"]) == target.resolve()
    assert Path(res["agenv_home"]) == agenv_home.resolve()
    assert res["selected_harnesses"] == ["claude", "agy", "codex", "dsh"]
    assert res["available_recipes_count"] >= 11
    assert "optimize::local::researchboost::asm-opt" in res["available_recipes"]
    assert "verify::local::deep-code-review::main" in res["available_recipes"]

    for rel in (
        ".claude/skills/agenv/SKILL.md",
        ".claude/agents/agenv-runner.md",
        ".claude/agents/agenv-runner-ro.md",
        ".agents/skills/agenv/SKILL.md",
        ".agents/agents/agenv-runner/agent.md",
        ".agents/agents/agenv-runner-ro/agent.md",
        ".codex/skills/agenv/SKILL.md",
        ".codex/agents/agenv-runner.toml",
        ".codex/agents/agenv-runner-ro.toml",
        ".dsh/skills/agenv/SKILL.md",
    ):
        assert (target / rel).is_file(), f"missing {rel}"
    assert "preset-agenv-runner-ro" in (target / ".dsh" / "agenv-runner.yml").read_text("utf-8")

    recheck = detect_installed_harnesses(workspace_root=target)
    assert all(recheck[h]["bootloader_installed"] is True for h in ALL_HARNESSES)
    assert set(res["one_prompt_templates"].keys()) == {"universal", "claude", "agy", "codex", "dsh"}


def test_run_quickstart_auto_detection_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "auto-proj"
    monkeypatch.setattr(
        "agenv.quickstart.detect_installed_harnesses",
        lambda workspace_root=None: {
            h: {
                "harness": h,
                "available": False,
                "binary": None,
                "candidates_checked": [],
                "bootloader_installed": False,
            }
            for h in ALL_HARNESSES
        },
    )
    res = run_quickstart(target, agenv_home=tmp_path / "agenv-home")
    assert res["selected_harnesses"] == ["claude"]
    assert (target / ".claude" / "skills" / "agenv" / "SKILL.md").is_file()


def test_install_sh_syntax_check_dry_run_and_guards(tmp_path: Path) -> None:
    assert INSTALL_SH.is_file() and os.access(INSTALL_SH, os.X_OK)
    assert subprocess.run(["bash", "-n", str(INSTALL_SH)], capture_output=True).returncode == 0

    chk = subprocess.run(["bash", str(INSTALL_SH), "--check"], capture_output=True, text=True)
    assert chk.returncode == 0 and "agenv prerequisite check:" in chk.stdout

    dry_home, dry_proj = tmp_path / "dry-home", tmp_path / "dry-proj"
    dry = subprocess.run(
        [
            "bash",
            str(INSTALL_SH),
            "--dry-run",
            "--agenv-home",
            str(dry_home),
            "--init-target",
            str(dry_proj),
            "--harness",
            "all",
        ],
        capture_output=True,
        text=True,
    )
    assert dry.returncode == 0 and "[dry-run] uv venv" in dry.stdout
    assert "zero host dotfiles modified" in dry.stdout
    assert not dry_home.exists() and not dry_proj.exists()

    home_ref = subprocess.run(
        ["bash", str(INSTALL_SH), "--dry-run", "--init-target", str(Path.home())],
        capture_output=True,
        text=True,
    )
    assert (
        home_ref.returncode != 0
        and "Refusing to initialize agenv directly inside $HOME" in home_ref.stderr
    )

    bad_h = subprocess.run(
        ["bash", str(INSTALL_SH), "--dry-run", "--harness", "not-a-harness"],
        capture_output=True,
        text=True,
    )
    assert bad_h.returncode != 0 and "Unsupported harness" in bad_h.stderr


def test_readme_and_quickstart_docs_complete_and_secret_free() -> None:
    readme = README_MD.read_text(encoding="utf-8")
    qs = QUICKSTART_MD.read_text(encoding="utf-8")
    for text, label in ((readme, "README.md"), (qs, "QUICKSTART.md")):
        assert "Start in 1 Prompt" in text, label
        for needle in (
            "claude",
            "agy",
            "codex",
            "dsh",
            "agenv registry",
            "agenv derive",
            "agenv lineage",
            "agenv sync-check",
            "optimize::local::researchboost::asm-opt",
        ):
            assert needle in text, f"{label} missing {needle}"
        assert "sk-" not in text, f"{label} must not contain 'sk-'"

    for recipe_name in (
        "brainstorm",
        "coder",
        "debugger",
        "verifier",
        "deep-code-review",
        "agentless",
        "researchboost",
        "researchboost::asm-opt",
        "nanolize",
        "openevolve",
        "trailofbits-skills",
        "serena",
    ):
        assert recipe_name in readme, f"README.md missing {recipe_name}"
