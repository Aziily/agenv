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


def test_detect_installed_harnesses_probes_workspace_and_bootloader(tmp_path: Path) -> None:
    ws = tmp_path / "proj"
    ws.mkdir()
    _make_fake_exe(ws / "bin" / "claude-local")
    _make_fake_exe(ws / "bin" / "dsh-local")

    detected = detect_installed_harnesses(workspace_root=ws)
    assert set(detected.keys()) == set(ALL_HARNESSES)

    assert detected["claude"]["available"] is True
    assert detected["claude"]["binary"] == str((ws / "bin" / "claude-local").resolve())
    assert detected["claude"]["bootloader_installed"] is False

    assert detected["dsh"]["available"] is True
    assert detected["dsh"]["binary"] == str((ws / "bin" / "dsh-local").resolve())
    assert detected["dsh"]["bootloader_installed"] is False


def test_build_one_prompt_templates_covers_all_harnesses_and_4_level_coords(
    tmp_path: Path,
) -> None:
    templates = build_one_prompt_templates(
        tmp_path / "my-app",
        harnesses=["claude", "agy", "codex", "dsh"],
        recipes=["trailofbits-skills::auditor", "optimize::local::researchboost::asm-opt"],
    )
    assert set(templates.keys()) == {"universal", "claude", "agy", "codex", "dsh"}
    for key, prompt in templates.items():
        assert str(tmp_path / "my-app") in prompt, f"missing target path in {key}"
        assert "agenv playbook" in prompt, f"missing agenv playbook in {key}"
        assert "agenv-runner-ro" in prompt, f"missing agenv-runner-ro in {key}"
        assert "optimize::local::researchboost::asm-opt@optimizer" in prompt
        assert "trailofbits-skills::auditor" in prompt
        assert "agenv verify" in prompt
        assert "agenv finish" in prompt

    codex_prompt = templates["codex"]
    assert "shell_tool = true" in codex_prompt
    assert "shell_tool = false" in codex_prompt
    assert "boot_doc_path" in codex_prompt
    assert "BOOT-<role>.md" in codex_prompt
    assert "spawn_agent" in codex_prompt
    assert "inlining" in codex_prompt.lower()

    with pytest.raises(RecipeValidationError, match="Unsupported harness"):
        build_one_prompt_templates(tmp_path, harnesses=["unknown"])


def test_run_quickstart_refuses_home_directory(tmp_path: Path) -> None:
    with pytest.raises(RecipeValidationError, match=r"\$HOME"):
        run_quickstart(Path.home(), harnesses=["claude"], agenv_home=tmp_path / "home")


def test_run_quickstart_all_four_harnesses_isolated(tmp_path: Path) -> None:
    target = tmp_path / "demo-project"
    agenv_home = tmp_path / "agenv-home"

    result = run_quickstart(
        target,
        harnesses=["claude", "agy", "codex", "dsh"],
        model_profile="default",
        bootloader=True,
        agenv_home=agenv_home,
    )

    # Strictly JSON-serializable payload
    encoded = json.dumps(result)
    assert encoded

    assert result["ok"] is True
    assert Path(result["target_root"]) == target.resolve()
    assert Path(result["agenv_home"]) == agenv_home.resolve()
    assert result["selected_harnesses"] == ["claude", "agy", "codex", "dsh"]
    assert result["available_recipes_count"] >= 11
    assert "optimize::local::researchboost::asm-opt" in result["available_recipes"]
    assert "verify::local::deep-code-review::main" in result["available_recipes"]

    # Project-local bootloader files (writable + read-only) created strictly inside target
    assert (target / ".claude" / "skills" / "agenv" / "SKILL.md").is_file()
    assert (target / ".claude" / "agents" / "agenv-runner.md").is_file()
    assert (target / ".claude" / "agents" / "agenv-runner-ro.md").is_file()
    assert (target / ".agents" / "skills" / "agenv" / "SKILL.md").is_file()
    assert (target / ".agents" / "agents" / "agenv-runner" / "agent.md").is_file()
    assert (target / ".agents" / "agents" / "agenv-runner-ro" / "agent.md").is_file()
    assert (target / ".codex" / "skills" / "agenv" / "SKILL.md").is_file()
    assert (target / ".codex" / "agents" / "agenv-runner.toml").is_file()
    assert (target / ".codex" / "agents" / "agenv-runner-ro.toml").is_file()
    assert (target / ".dsh" / "skills" / "agenv" / "SKILL.md").is_file()
    dsh_overlay = target / ".dsh" / "agenv-runner.yml"
    assert dsh_overlay.is_file()
    assert "preset-agenv-runner-ro" in dsh_overlay.read_text(encoding="utf-8")

    # Subsequent detection sees bootloader_installed=True for all 4 harnesses
    recheck = detect_installed_harnesses(workspace_root=target)
    for h in ALL_HARNESSES:
        assert recheck[h]["bootloader_installed"] is True

    # Prompts generated for universal + all 4 selected harnesses
    assert set(result["one_prompt_templates"].keys()) == {
        "universal",
        "claude",
        "agy",
        "codex",
        "dsh",
    }


def test_run_quickstart_auto_detection_fallback_when_no_harness_on_path(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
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

    result = run_quickstart(target, agenv_home=tmp_path / "agenv-home")
    assert result["selected_harnesses"] == ["claude"]
    assert (target / ".claude" / "skills" / "agenv" / "SKILL.md").is_file()


def test_install_sh_syntax_check_dry_run_and_guards(tmp_path: Path) -> None:
    assert INSTALL_SH.is_file()
    assert os.access(INSTALL_SH, os.X_OK), "scripts/install.sh must be executable"

    # Syntax check
    syntax = subprocess.run(
        ["bash", "-n", str(INSTALL_SH)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert syntax.returncode == 0, syntax.stderr

    # --check mode (no writes, no network)
    chk = subprocess.run(
        ["bash", str(INSTALL_SH), "--check"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert chk.returncode == 0, chk.stderr
    assert "agenv prerequisite check:" in chk.stdout

    # --dry-run mode must NOT create directories
    dry_home = tmp_path / "dry-agenv-home"
    dry_proj = tmp_path / "dry-project"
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
        check=False,
    )
    assert dry.returncode == 0, dry.stderr
    assert "[dry-run] uv venv" in dry.stdout
    assert "zero host dotfiles modified" in dry.stdout
    assert not dry_home.exists()
    assert not dry_proj.exists()

    # Refuses --init-target $HOME
    home_refused = subprocess.run(
        ["bash", str(INSTALL_SH), "--dry-run", "--init-target", str(Path.home())],
        capture_output=True,
        text=True,
        check=False,
    )
    assert home_refused.returncode != 0
    assert "Refusing to initialize agenv directly inside $HOME" in home_refused.stderr

    # Rejects unknown harness
    bad_harness = subprocess.run(
        ["bash", str(INSTALL_SH), "--dry-run", "--harness", "not-a-harness"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad_harness.returncode != 0
    assert "Unsupported harness" in bad_harness.stderr


def test_readme_and_quickstart_docs_complete_and_secret_free() -> None:
    assert README_MD.is_file()
    assert QUICKSTART_MD.is_file()

    readme_text = README_MD.read_text(encoding="utf-8")
    qs_text = QUICKSTART_MD.read_text(encoding="utf-8")

    for text, label in ((readme_text, "README.md"), (qs_text, "QUICKSTART.md")):
        assert "Start in 1 Prompt" in text, f"{label} missing 'Start in 1 Prompt'"
        for harness in ("claude", "agy", "codex", "dsh"):
            assert harness in text, f"{label} missing harness {harness}"
        for cmd in ("agenv registry", "agenv derive", "agenv lineage", "agenv sync-check"):
            assert cmd in text, f"{label} missing {cmd}"
        assert "optimize::local::researchboost::asm-opt" in text
        # Never embed real or sample sk-* secrets
        assert "sk-" not in text, f"{label} must not contain 'sk-' secret strings"

    # README catalog covers all 15 bundled recipes + 2 bundled MCP tools
    for recipe_name in (
        "brainstorm",
        "coder",
        "debugger",
        "verifier",
        "smoke-refactor",
        "deep-code-review",
        "agentless",
        "researchboost",
        "researchboost::asm-opt",
        "nanolize",
        "openevolve",
        "pr-agent",
        "trailofbits-skills",
        "storm",
        "ai-scientist-v2",
        "serena",
        "browser-use",
    ):
        assert recipe_name in readme_text, f"README.md missing catalog recipe {recipe_name}"
