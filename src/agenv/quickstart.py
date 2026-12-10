"""Zero-friction 1-prompt quickstart, harness auto-detection, and onboarding templates."""

from __future__ import annotations

import os
import shutil
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from agenv.bootloader import init_harness
from agenv.errors import RecipeValidationError
from agenv.lineage import list_registry
from agenv.paths import get_agenv_home
from agenv.schema import HarnessName

ALL_HARNESSES: tuple[HarnessName, ...] = ("claude", "agy", "codex", "dsh")

_HARNESS_PROBES: dict[HarnessName, dict[str, Any]] = {
    "claude": {
        "path_bins": ("claude", "claude-local"),
        "rel_bins": (
            "bin/claude-local",
            ".harness/claude-code/node_modules/.bin/claude",
        ),
        "bootloader_marker": ".claude/skills/agenv/SKILL.md",
    },
    "agy": {
        "path_bins": ("agy", "agy-local"),
        "rel_bins": (
            "bin/agy-local",
            ".harness/agy-bin/agy",
        ),
        "bootloader_marker": ".agents/skills/agenv/SKILL.md",
    },
    "codex": {
        "path_bins": ("codex", "codex-local"),
        "rel_bins": (
            "bin/codex-local",
            ".harness/codex/node_modules/.bin/codex",
        ),
        "bootloader_marker": ".codex/skills/agenv/SKILL.md",
    },
    "dsh": {
        "path_bins": ("dsh", "dsh-local"),
        "rel_bins": (
            "bin/dsh-local",
            ".harness/dsh/node_modules/.bin/dsh",
        ),
        "bootloader_marker": ".dsh/skills/agenv/SKILL.md",
    },
}


def _is_executable_file(path: Path) -> bool:
    try:
        return path.is_file() and os.access(path, os.X_OK)
    except OSError:
        return False


def _probe_single_harness(
    harness: HarnessName,
    *,
    workspace_root: Path | None,
    home_dir: Path,
) -> dict[str, Any]:
    spec = _HARNESS_PROBES[harness]
    checked: list[str] = []
    seen_checked: set[str] = set()
    found_binary: str | None = None

    def _check_path(candidate: Path) -> None:
        nonlocal found_binary
        cand_str = str(candidate)
        if cand_str in seen_checked:
            return
        seen_checked.add(cand_str)
        checked.append(cand_str)
        if found_binary is None and _is_executable_file(candidate):
            found_binary = str(candidate.resolve())

    # 1. Workspace-local wrappers (e.g., <workspace>/bin/<harness>-local or .harness/...)
    if workspace_root is not None:
        for rel in spec["rel_bins"]:
            _check_path(workspace_root / rel)

    # 2. PATH binaries (e.g., claude, agy, codex, dsh, codex-local, dsh-local)
    for bin_name in spec["path_bins"]:
        if bin_name not in seen_checked:
            seen_checked.add(bin_name)
            checked.append(bin_name)
        if found_binary is None:
            resolved = shutil.which(bin_name)
            if resolved:
                found_binary = str(Path(resolved).resolve())

    # 3. User-local ~/bin/<harness>-local and ~/.harness/... (read-only stat; never mutates host)
    for rel in spec["rel_bins"]:
        _check_path(home_dir / rel)

    bootloader_installed = False
    if workspace_root is not None:
        marker = workspace_root / spec["bootloader_marker"]
        bootloader_installed = marker.is_file()

    return {
        "harness": harness,
        "available": found_binary is not None,
        "binary": found_binary,
        "candidates_checked": checked,
        "bootloader_installed": bootloader_installed,
    }


def detect_installed_harnesses(
    workspace_root: Path | None = None,
) -> dict[str, dict[str, Any]]:
    """Probe claude, agy, codex, and dsh binaries read-only without touching host global dirs."""
    ws = workspace_root.resolve() if workspace_root is not None else None
    home_dir = Path.home()
    return {
        harness: _probe_single_harness(harness, workspace_root=ws, home_dir=home_dir)
        for harness in ALL_HARNESSES
    }


def _normalize_harnesses(harnesses: Sequence[str]) -> list[HarnessName]:
    normalized: list[HarnessName] = []
    seen: set[str] = set()
    for raw in harnesses:
        item = raw.strip().lower()
        if item not in ALL_HARNESSES:
            valid = ", ".join(ALL_HARNESSES)
            raise RecipeValidationError(
                f"Unsupported harness {raw!r}: expected one of {valid}"
            )
        if item not in seen:
            seen.add(item)
            normalized.append(item)  # type: ignore[arg-type]
    if not normalized:
        raise RecipeValidationError("At least one harness must be specified")
    return normalized


def build_one_prompt_templates(
    target_dir: str | Path,
    harnesses: Sequence[str] | None = None,
    recipes: Sequence[str] | None = None,
) -> dict[str, str]:
    """Generate copy-pasteable 1-Prompt Setup & Dispatch templates for supported harnesses."""
    target_str = str(Path(target_dir))
    selected = _normalize_harnesses(harnesses) if harnesses is not None else list(ALL_HARNESSES)
    sample_recipes = list(recipes) if recipes else [
        "trailofbits-skills::auditor",
        "nanolize::discover",
        "optimize::local::researchboost::asm-opt@optimizer",
    ]
    sample_inline = ", ".join(f"`{r}`" for r in sample_recipes[:4])
    derivative_example = "optimize::local::researchboost::asm-opt@optimizer"
    role_example = "trailofbits-skills::auditor"

    templates: dict[str, str] = {
        "universal": (
            f"Configure and use `agenv` inside `{target_str}` with zero global pollution:\n"
            f"1. Verify `agenv` is installed (`agenv --help`) and initialize project-local "
            f"bootloader files in `{target_str}` (`agenv init --target {target_str} "
            f"--harness {','.join(selected)} --bootloader --json`). Never edit `~/.claude`, "
            f"`~/.gemini`, `~/.codex`, `~/.dsh`, or `~/.bashrc`.\n"
            f"2. List live-verified agents (`agenv registry --tier verified_live --json` or "
            f"`agenv registry --json` — e.g. {sample_inline}) and inspect roles "
            f"(`agenv roles <pkg> --json`).\n"
            f"3. Prepare an isolated run using `<pkg>::<role>` (e.g. `{role_example}`) or a "
            f"4-level derivative coordinate (e.g. `{derivative_example}`): "
            f"`agenv prepare <ref> --target {target_str} --json`.\n"
            f"4. Dispatch a fresh `agenv-runner` subagent passing ONLY the returned "
            f"`boot_doc_path` (in Claude Code, if `.claude/agents/agenv-runner.md` was just "
            f"created mid-session, fall back to `general-purpose` on turn 1; Codex users on "
            f"Chat Completions providers can front the endpoint with `agenv bridge responses`), "
            f"run `agenv freeze <run_id> --json` between multi-phase roles, then finish with "
            f"`agenv verify <run_id> --json` and `agenv finish <run_id> --cleanup --json`."
        ),
    }

    per_harness: dict[HarnessName, str] = {
        "claude": (
            f"Set up `agenv` for Claude Code in `{target_str}` (project-local only; never touch "
            f"`~/.claude`): run `agenv init --target {target_str} --harness claude --bootloader "
            f"--json`, inspect `agenv registry --tier verified_live --json`, then run "
            f"`agenv prepare {role_example} --target {target_str} --json` (or 4-level derivative "
            f"`{derivative_example}`). Spawn the native `Agent` subagent `agenv-runner` with ONLY "
            f"the returned `boot_doc_path` (if `.claude/agents/agenv-runner.md` was freshly "
            f"created mid-session and Claude Code hasn't indexed it yet, fall back to "
            f"`general-purpose` for turn 1), then run `agenv verify <run_id> --json` and "
            f"`agenv finish <run_id> --cleanup --json`."
        ),
        "agy": (
            f"Set up `agenv` for Antigravity (`agy`) in `{target_str}` (project-local only; "
            f"never touch `~/.gemini`): run `agenv init --target {target_str} --harness agy "
            f"--bootloader --json`, check `agenv registry --tier verified_live --json`, and "
            f"prepare `agenv prepare {role_example} --target {target_str} --json` (or 4-level "
            f"derivative `{derivative_example}`). Invoke `agenv-runner` via `invoke_subagent` "
            f"with ONLY `boot_doc_path`, then run `agenv verify <run_id> --json` and "
            f"`agenv finish <run_id> --cleanup --json`."
        ),
        "codex": (
            f"Set up `agenv` for OpenAI Codex CLI in `{target_str}` (project-local `.codex/` "
            f"and `AGENTS.md` only; never touch `~/.codex`): run "
            f"`agenv init --target {target_str} --harness codex --bootloader --json`, inspect "
            f"`agenv registry --tier verified_live --json`, then run "
            f"`agenv prepare {role_example} --target {target_str} --json` (or "
            f"`{derivative_example}`). For Chat Completions providers (e.g. DeepSeek), start "
            f"`agenv bridge responses` locally and point Codex `base_url` to it. Delegate to "
            f"`.codex/agents/agenv-runner.toml` with ONLY `boot_doc_path`, verify via "
            f"`agenv verify <run_id> --json`, and clean up via "
            f"`agenv finish <run_id> --cleanup --json`."
        ),
        "dsh": (
            f"Set up `agenv` for DeepSeek Harness (`dsh`) in `{target_str}` (project-local "
            f"`.dsh/` and `--patch` overlay only; never touch `~/.dsh`): run "
            f"`agenv init --target {target_str} --harness dsh --bootloader --json`, list "
            f"`agenv registry --tier verified_live --json`, prepare `agenv prepare {role_example} "
            f"--target {target_str} --json` (or `{derivative_example}`), execute `agenv-runner` "
            f"using `dsh headless --patch {target_str}/.dsh/agenv-runner.yml ...` with ONLY "
            f"`boot_doc_path`, then run `agenv verify <run_id> --json` and "
            f"`agenv finish <run_id> --cleanup --json`."
        ),
    }

    for harness in selected:
        templates[harness] = per_harness[harness]
    return templates


def _guard_not_home_target(target_root: Path) -> Path:
    resolved = target_root.resolve()
    if resolved == Path.home().resolve():
        raise RecipeValidationError(
            "Refusing to run agenv quickstart directly in $HOME; specify a project directory."
        )
    return resolved


def run_quickstart(
    target_root: Path,
    *,
    harnesses: Sequence[HarnessName] | None = None,
    model_profile: str = "default",
    bootloader: bool = True,
    agenv_home: Path | None = None,
    recipes_dir: Path | None = None,
    all_harnesses: bool = False,
) -> dict[str, Any]:
    """Initialize project-local agenv harness entrypoints and return 1-prompt onboarding info."""
    root = _guard_not_home_target(Path(target_root))
    root.mkdir(parents=True, exist_ok=True)

    resolved_home = Path(agenv_home).resolve() if agenv_home is not None else get_agenv_home()
    detected = detect_installed_harnesses(workspace_root=root)

    if harnesses is not None:
        selected = _normalize_harnesses(harnesses)
    elif all_harnesses:
        selected = list(ALL_HARNESSES)
    else:
        auto = [h for h in ALL_HARNESSES if detected[h]["available"]]
        selected = auto if auto else ["claude"]

    generated_files = init_harness(
        root,
        selected,
        bootloader=bootloader,
        model_profile=model_profile,
    )

    registry = list_registry(recipes_dir=recipes_dir, agenv_home=resolved_home)
    recipe_coords = [entry.coord for entry in registry]
    prompts = build_one_prompt_templates(
        root,
        harnesses=selected,
        recipes=recipe_coords[:4] if recipe_coords else None,
    )

    return {
        "ok": True,
        "target_root": str(root),
        "agenv_home": str(resolved_home),
        "model_profile": model_profile,
        "bootloader": bootloader,
        "detected_harnesses": detected,
        "selected_harnesses": list(selected),
        "generated_files": generated_files,
        "available_recipes_count": len(registry),
        "available_recipes": recipe_coords,
        "one_prompt_templates": prompts,
    }
