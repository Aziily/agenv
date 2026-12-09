"""Zero-restart bootloader and thin project-local harness entrypoints for agenv."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from agenv.adapters.agy import LEGAL_AGY_MODELS, LEGAL_AGY_TOOLS
from agenv.adapters.base import (
    build_mcp_server_entries,
    dedupe_preserve_order,
    effective_roles,
    render_yaml_frontmatter,
    resolve_model,
    resolve_prompt_source,
    resolve_run_dir,
)
from agenv.errors import RecipeValidationError
from agenv.paths import write_redacted_text
from agenv.schema import HarnessName, Recipe, RunState

_THIN_SKILL_TEMPLATE = """---
name: agenv
description: "Manage isolated agent environments and invoke native subagents via agenv CLI."
---

# agenv Control Plane

Use `agenv` to run specialized external agents in isolated worktrees and `bwrap`
sandboxes without polluting global config or the active git branch.

## Standard Workflow

1. Inspect/build env: `agenv env list --json` / `agenv env create <recipe> --json`
2. Prepare or mount run:
   - Bootloader (zero-restart): `agenv prepare <recipe> --target . --json`, then
     invoke `agenv-runner` with the returned `BOOT.md` path.
   - Static mount: `agenv mount <recipe> --target . --harness {harness} --json`,
     then invoke the generated `agenv-<recipe>-<role>` subagent.
3. Verify deterministically: `agenv verify <run_id> --json`
4. Clean up all temporary files/worktrees: `agenv finish <run_id> --cleanup --json`

Always inspect the diff before merging anything back.
"""

_RUNNER_BODY = """# agenv-runner (Zero-Restart Bootloader Subagent)

You are the reusable isolated execution subagent for `agenv`.

## Mandatory Boot Sequence

1. Read the `BOOT.md` file path given in your task prompt BEFORE taking any other action.
2. Treat `BOOT.md` as your complete execution contract. Ignore unrelated parent
   repository instructions or global skills.
3. Operate strictly inside `workspace_dir` declared in `BOOT.md`. NEVER modify
   `target_repo` directly or write to `~/.claude`, `~/.gemini`, or `~/.config`.
4. Execute ALL shell commands through `agenv exec <run_id> -- <cmd>` as specified
   in `BOOT.md` so `bwrap` isolation, read-only binds, hidden-path firewalls,
   shims, and audit logging are enforced.
5. NEVER modify read-only or SHA-256 protected files, and NEVER attempt to access
   hidden or firewalled paths.
6. When finished, report a concise summary of changes and command outcomes back to
   the caller so the main agent can run `agenv verify <run_id> --json` and
   `agenv finish <run_id> --cleanup --json`.
"""


def _render_claude_runner(model_profile: str) -> str:
    model = resolve_model("balanced", "claude", model_profile)
    frontmatter = render_yaml_frontmatter(
        {
            "name": "agenv-runner",
            "description": (
                "Reusable agenv bootloader subagent that reads a run-scoped BOOT.md "
                "and executes strictly inside its isolated workspace contract."
            ),
            "tools": "Read, Edit, Write, Glob, Grep, Bash",
            "model": model,
            "maxTurns": 40,
        }
    )
    return f"{frontmatter}\n\n{_RUNNER_BODY}"


def _render_agy_runner(model_profile: str) -> str:
    model = resolve_model("balanced", "agy", model_profile)
    if model not in LEGAL_AGY_MODELS:
        raise RecipeValidationError(f"Illegal Antigravity model: {model!r}")
    tools = ["read_file", "edit_file", "write_file", "run_command", "send_message"]
    if any(tool not in LEGAL_AGY_TOOLS for tool in tools):  # pragma: no cover - invariant
        raise RecipeValidationError(f"Illegal Antigravity tools: {tools!r}")
    frontmatter = render_yaml_frontmatter(
        {
            "name": "agenv-runner",
            "description": (
                "Reusable agenv bootloader subagent that reads a run-scoped BOOT.md "
                "and executes strictly inside its isolated workspace contract."
            ),
            "tools": tools,
            "subagent": True,
            "mainAgent": False,
            "model": model,
            "commandExecutionPolicy": "sandbox",
            "skills": [],
        }
    )
    return f"{frontmatter}\n\n{_RUNNER_BODY}"


def init_harness(
    target_root: Path,
    harnesses: list[HarnessName],
    *,
    bootloader: bool = True,
    model_profile: str = "default",
) -> dict[str, list[str]]:
    """Generate thin project-local agenv entrypoints and optional agenv-runner bootloader.

    Strictly writes inside ``target_root`` and never modifies ``~/.claude`` or ``~/.gemini``.
    """
    root = target_root.resolve()
    generated: dict[str, list[str]] = {}

    for harness in harnesses:
        if harness not in ("claude", "agy"):
            raise RecipeValidationError(f"Unsupported harness: {harness!r}")

        harness_files: list[Path] = []
        if harness == "claude":
            skill_path = root / ".claude" / "skills" / "agenv" / "SKILL.md"
            write_redacted_text(skill_path, _THIN_SKILL_TEMPLATE.format(harness="claude"))
            harness_files.append(skill_path)

            if bootloader:
                runner_path = root / ".claude" / "agents" / "agenv-runner.md"
                write_redacted_text(runner_path, _render_claude_runner(model_profile))
                harness_files.append(runner_path)
        else:
            skill_path = root / ".agents" / "skills" / "agenv" / "SKILL.md"
            write_redacted_text(skill_path, _THIN_SKILL_TEMPLATE.format(harness="agy"))
            harness_files.append(skill_path)

            if bootloader:
                runner_path = root / ".agents" / "agents" / "agenv-runner" / "agent.md"
                write_redacted_text(runner_path, _render_agy_runner(model_profile))
                harness_files.append(runner_path)

        generated[harness] = [str(p) for p in harness_files]

    return generated


def render_boot_md(
    recipe: Recipe,
    run_state: RunState,
    *,
    recipe_dir: Path,
    store_dir: Path | None = None,
    shims_dir: Path | None = None,
    phase: int | None = None,
) -> Path:
    """Render a strictly redacted run-scoped BOOT.md contract under $AGENV_HOME/runs/<run_id>/."""
    run_dir = resolve_run_dir(run_state)
    boot_path = run_dir / "BOOT.md"
    roles = effective_roles(recipe, phase=phase)

    all_readonly = dedupe_preserve_order(
        [
            *run_state.readonly_paths,
            *recipe.isolation.readonly_paths,
            *(p for role, _ in roles for p in role.readonly_paths),
        ]
    )
    all_hidden = dedupe_preserve_order(
        [
            *run_state.hidden_paths,
            *recipe.isolation.hidden_paths,
            *(p for role, _ in roles for p in role.hidden_paths),
        ]
    )

    lines: list[str] = [
        f"# agenv BOOT Contract — `{recipe.agent.name}` (`{run_state.run_id}`)",
        "",
        "## Run & Workspace Context",
        "",
        f"- **Run ID**: `{run_state.run_id}`",
        (
            f"- **Agent**: `{recipe.agent.name}` v`{recipe.agent.version}` "
            f"({recipe.agent.integration_mode})"
        ),
        f"- **Active Phase**: `{phase if phase is not None else run_state.active_phase}`",
        f"- **Workspace Path (ONLY writable directory)**: `{run_state.workspace_dir}`",
        f"- **Target Repo (DO NOT mutate directly)**: `{run_state.target_repo}`",
        f"- **Workspace Mode**: `{run_state.workspace_mode}`",
        f"- **Sandbox Mode**: `{run_state.sandbox}`",
    ]

    if shims_dir is not None:
        lines.append(f"- **Shims Path**: `{shims_dir}`")
        if recipe.runtime.shims:
            shims_fmt = ", ".join(f"`{s}`" for s in recipe.runtime.shims)
            lines.append(f"- **Available Shims**: {shims_fmt}")
    else:
        lines.append("- **Shims Path**: none")

    lines.extend(
        [
            "",
            "## Isolation & Firewall Rules",
            "",
            (
                "- **Workspace Boundary**: Read and edit files ONLY within "
                f"`{run_state.workspace_dir}`. Never mutate the host target repo directly "
                "or touch `~/.claude`, `~/.gemini`, or `~/.config`."
            ),
            "- **Read-Only Paths (FORBIDDEN to modify)**: "
            + (", ".join(f"`{p}`" for p in all_readonly) if all_readonly else "none"),
            "- **Hidden Paths (STRICTLY OFF-LIMITS / FIREWALLED)**: "
            + (", ".join(f"`{p}`" for p in all_hidden) if all_hidden else "none"),
            "",
            "## Command Execution Contract",
            "",
            "Run ALL shell commands via `agenv exec` so sandbox mounts and audit logging apply:",
            "",
            "```bash",
            f"agenv exec {run_state.run_id} -- <command> [args...]",
            "```",
        ]
    )

    if recipe.mcp:
        mcp_entries: dict[str, dict[str, Any]] = build_mcp_server_entries(
            recipe,
            run_state,
            shims_dir=shims_dir,
            store_dir=store_dir,
        )
        lines.extend(["", "## Scoped MCP Servers", ""])
        for name, cfg in mcp_entries.items():
            cmd = cfg.get("command", "")
            args = " ".join(str(a) for a in cfg.get("args", []))
            cmd_line = f"{cmd} {args}".strip()
            lines.append(f"- `{name}`: `{cmd_line}`")

    lines.extend(["", "## Role Prompts"])
    for role, _ in roles:
        role_ro = dedupe_preserve_order(
            [*run_state.readonly_paths, *recipe.isolation.readonly_paths, *role.readonly_paths]
        )
        role_hidden = dedupe_preserve_order(
            [*run_state.hidden_paths, *recipe.isolation.hidden_paths, *role.hidden_paths]
        )
        prompt_text = resolve_prompt_source(
            role.prompt_source,
            recipe_dir=recipe_dir,
            store_dir=store_dir,
        ).strip()

        ro_flag = str(role.readonly).lower()
        lines.extend(
            [
                "",
                f"### Role: `{role.id}` (phase {role.phase}, readonly={ro_flag})",
                "",
                f"- **Exec Command**: `agenv exec {run_state.run_id} --role {role.id} -- <cmd>`",
                "- **Role Read-Only Paths**: "
                + (", ".join(f"`{p}`" for p in role_ro) if role_ro else "none"),
                "- **Role Hidden Paths**: "
                + (", ".join(f"`{p}`" for p in role_hidden) if role_hidden else "none"),
                "",
                prompt_text,
            ]
        )

        for skill_src in role.skill_sources:
            skill_text = resolve_prompt_source(
                skill_src,
                recipe_dir=recipe_dir,
                store_dir=store_dir,
            ).strip()
            lines.extend(["", f"#### Skill Card (`{skill_src}`)", "", skill_text])

    lines.extend(
        [
            "",
            "## Deterministic Verification & Cleanup Contract",
            "",
            "- **Hash-Protected Globs (SHA-256 verified before acceptance)**: "
            + (
                ", ".join(f"`{g}`" for g in recipe.fidelity.hash_protected_globs)
                if recipe.fidelity.hash_protected_globs
                else "none"
            ),
            "- **Verify Command**: "
            + (
                f"`{recipe.fidelity.verify_command}`"
                if recipe.fidelity.verify_command
                else "none"
            ),
            f"- **Independent Gate**: `agenv verify {run_state.run_id} --json`",
            f"- **Cleanup Command**: `agenv finish {run_state.run_id} --cleanup --json`",
        ]
    )

    write_redacted_text(boot_path, "\n".join(lines).rstrip() + "\n")
    return boot_path
