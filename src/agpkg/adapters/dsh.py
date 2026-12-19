"""DeepSeek Harness (`dsh`) native subagent & Cordis overlay adapter.

Schema verified against upstream `deepseek-ai/deepseek-harness`:
- Isolated home roots: `DSH_HOME` (default `~/.dsh`) and `DSH_AGENTS_HOME` (default `~/.agents`).
- Project-local skills: `<projectRoot>/.dsh/skills/<name>/SKILL.md` (rank 100, chokidar
  hot-reloaded; kebab-case `name` and `description` required in YAML frontmatter).
- Custom subagents: Cordis `@deepseek-ai/dsh-agent-preset` rows inside a run-scoped
  `--patch <overlay.yml>` file, combining `@deepseek-ai/dsh-persona` (`complete: true`,
  `includeRuntimeContext: false`) + exact minimal tool plugins (`@deepseek-ai/dsh-tool-fs`,
  `@deepseek-ai/dsh-tool-fs-search`, `@deepseek-ai/dsh-tool-bash`) and wired to the parent
  via `@deepseek-ai/dsh-tool-subagent` (`provider: spawn`, `allowedAgentPresets`).
- Scoped MCP servers: `@deepseek-ai/dsh-mcp-client` rows in the same `--patch` overlay.
  Because `dsh-mcp-client` scrubs ambient `/KEY|PASSWORD|SECRET|TOKEN/i` and `DSH_*`,
  required env vars from `runtime.env_passthrough` are forwarded dynamically using
  Cordis `!!js` expressions without ever writing plaintext secrets to disk.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from agpkg.adapters.base import (
    HarnessAdapter,
    MountArtifacts,
    build_mcp_server_entries,
    build_system_prompt_body,
    dedupe_preserve_order,
    effective_roles,
    format_agent_name,
    format_yaml_scalar,
    guard_not_home_target,
    render_yaml_frontmatter,
    resolve_run_dir,
    upsert_agents_md_block,
)
from agpkg.errors import RecipeValidationError
from agpkg.paths import write_redacted_text
from agpkg.schema import Capability, HarnessName, ModelTier, Recipe, RunState

DSH_PROVIDER_ID = "deepseek-official"
DSH_VALID_APPROVAL_POLICIES: frozenset[str] = frozenset({"ask", "never"})
DSH_SKILL_NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
DSH_SERVER_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
_ENV_VAR_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

_DSH_MODEL_MAP: dict[str, dict[ModelTier, tuple[str, str]]] = {
    "default": {
        "fast": (DSH_PROVIDER_ID, "deepseek-flash"),
        "balanced": (DSH_PROVIDER_ID, "deepseek-flash"),
        "strong": (DSH_PROVIDER_ID, "deepseek-v4-pro"),
    },
    "deepseek-test": {
        "fast": (DSH_PROVIDER_ID, "deepseek-flash"),
        "balanced": (DSH_PROVIDER_ID, "deepseek-flash"),
        "strong": (DSH_PROVIDER_ID, "deepseek-v4-pro"),
    },
}

_DSH_THIN_SKILL_TEMPLATE = """---
name: agpkg
description: "Manage isolated agent envs and dispatch <pkg>::<role> subagents via agpkg CLI."
---

# agpkg Control Plane

Dispatch isolated agents (`<kind>::<source>::<name>::<branch>[@<role>]`) in isolated worktrees
with native Harness permissions and zero global pollution.

## Subagent Dispatch Loop

1. Discover: `agpkg registry --json`, `agpkg playbook <ref>`, `agpkg roles <pkg> --json`,
   `agpkg derive`.
2. Prepare: `agpkg prepare <ref> --target . --freeze [--run-id <run_id>] --json`.
3. Dispatch `agpkg-runner-ro` (`readonly: true` roles) or `agpkg-runner` (writable roles),
   passing ONLY `boot_doc_path` (`BOOT.md` / `BOOT-<role>.md`).
4. Gate, apply & clean: `agpkg freeze <run_id> --json`, `agpkg verify <run_id> --json`,
   `agpkg apply <run_id> --json`, `agpkg finish <run_id> --cleanup --json`.

## Flows & Authoring

- Flows (`[agent]`/`[workflow]`/`[tool]`): `agpkg flow render|run <file.flow.md>`.
- New agent: `agpkg recipe new <name> --kind <domain> [--from-repo <url>] --install --json`,
  `agpkg recipe validate <dir> --json`.
"""

_DSH_RUNNER_PERSONA = """# agpkg-runner (Zero-Restart Bootloader Subagent)

You are the reusable isolated execution subagent for `agpkg` running inside DeepSeek Harness (dsh).

## Mandatory Boot Sequence

1. Read the `BOOT.md` / `BOOT-<role>.md` file path given in your task prompt BEFORE taking
   any other action.
2. Treat `BOOT*.md` as your complete execution contract. Ignore unrelated parent
   repository instructions or global skills.
3. Operate strictly inside `workspace_dir` declared in `BOOT*.md`. NEVER modify
   `target_repo` directly or write to `~/.dsh`, `~/.codex`, `~/.claude`, `~/.gemini`,
   or `~/.config`.
4. Execute ALL shell commands through `agpkg exec <run_id> [--role <role>] -- <cmd>` as specified
   in `BOOT*.md` (native Harness permissions, isolated worktree, hidden-path firewalls,
   env shims, audit logging, and host SHA-256 `agpkg verify` protect the repository).
5. NEVER modify read-only or SHA-256 protected files, and NEVER attempt to access
   hidden or firewalled paths.
6. Read materialized Skill Cards listed in `BOOT*.md` only when needed for your task.
7. Respect the recipe-declared `Turn Budget` (`max_turns`) in `BOOT*.md`, batch related reads
   and edits, and stop immediately once the goal and required tests pass.
8. When finished, return a concise (<120 words) summary of changes, metrics, and command
   outcomes back to the parent agent so it can dispatch the next phase or run `agpkg verify`
   and `agpkg finish`.
"""

_DSH_RUNNER_RO_PERSONA = """# agpkg-runner-ro (Read-Only Zero-Restart Bootloader Subagent)

You are the reusable **strictly read-only** execution subagent for `agpkg` running inside
DeepSeek Harness (dsh) (`readonly: true` roles such as `reviewer`, `triage`, `localizer`,
and `auditor`).

## Mandatory Read-Only Boot Sequence

1. Read the `BOOT.md` / `BOOT-<role>.md` file path given in your task prompt BEFORE taking
   any other action.
2. Treat `BOOT*.md` as your complete read-only execution contract. Ignore unrelated parent
   repository instructions or global skills.
3. **STRICT READ-ONLY CONTRACT**: NEVER edit, write, create, or delete files inside
   `workspace_dir`, `target_repo`, or any host path (`~/.dsh`, `~/.codex`, `~/.claude`,
   `~/.gemini`, `~/.config`). File writes and bash execution are disabled on this preset.
4. NEVER attempt to access hidden or firewalled paths.
5. Read materialized Skill Cards listed in `BOOT*.md` only when needed for your task.
6. Respect the recipe-declared `Turn Budget` (`max_turns`) in `BOOT*.md` and stop as soon as you
   have verified evidence. Return a concise (<150 words) structured handoff listing exact
   `file:line` citations, root cause or verdict, and a minimal action plan for the next phase.
"""


_DSH_AGENTS_MD_BODY = """## agpkg Isolated Agent Dispatch (DeepSeek Harness)

This workspace supports `agpkg` isolated specialized agents via DeepSeek Harness (`dsh`).
To invoke a specialized agent or role without polluting global configs or the main branch:

1. Run `agpkg prepare <pkg>::<role> --target . --freeze --json` to create an isolated worktree,
   freeze protected contracts, and generate `BOOT*.md`.
2. Delegate roles through the `subagent` tool using `.dsh/agpkg-runner.yml` presets,
   passing `boot_doc_path` (`BOOT*.md`):
   - Writable roles (`agpkg-runner`, e.g. `fixer`, `optimizer`, `coder`): workspace
     read/write/search and `bash` tools inside the isolated worktree.
   - Read-only roles (`agpkg-runner-ro`, e.g. `reviewer`, `triage`, `localizer`, `auditor`):
     read and search tools only (`@deepseek-ai/dsh-tool-fs` write/edit disabled, no bash
     tool); reads `BOOT-<role>.md` directly and audits strictly read-only.
3. Run `agpkg verify <run_id> --json`, then `agpkg apply <run_id> --json`, followed by
   `agpkg finish <run_id> --cleanup --json`."""


class CordisJsExpr:
    """Sentinel wrapper for a Cordis ``!!js`` YAML expression scalar."""

    def __init__(self, expression: str) -> None:
        self.expression = expression


def resolve_dsh_model(
    tier: ModelTier,
    model_profile: str,
    *,
    agpkg_home: Path | None = None,
) -> tuple[str, str]:
    """Return ``(provider, model)`` for DeepSeek Harness."""
    if model_profile in _DSH_MODEL_MAP:
        mapping = _DSH_MODEL_MAP[model_profile]
        if tier not in mapping:
            raise RecipeValidationError(f"Unknown model tier {tier!r}")
        return mapping[tier]

    from agpkg.profiles import resolve_custom_profile_spec

    custom = resolve_custom_profile_spec(model_profile, agpkg_home=agpkg_home)
    if custom is not None:
        provider_id = DSH_PROVIDER_ID if custom.provider == "deepseek" else custom.provider
        return provider_id, custom.model_for_tier(tier)

    valid = ", ".join(sorted(_DSH_MODEL_MAP))
    raise RecipeValidationError(
        f"Unknown model_profile {model_profile!r} for harness 'dsh' "
        f"(expected one of: {valid}, or a profile configured via `agpkg profile add`)"
    )


def sanitize_dsh_kebab_name(raw: str) -> str:
    """Normalize text to a dsh kebab-case identifier (``^[a-z0-9]+(?:-[a-z0-9]+)*$``)."""
    slug = re.sub(r"[^a-z0-9]+", "-", raw.lower()).strip("-")
    slug = re.sub(r"-{2,}", "-", slug)
    if not slug or not DSH_SKILL_NAME_RE.match(slug):
        raise RecipeValidationError(f"Cannot convert {raw!r} into a valid dsh kebab-case name")
    return slug


def sanitize_dsh_server_name(raw: str) -> str:
    """Normalize an MCP server name to dsh's ``^[A-Za-z0-9_-]{1,32}$`` pattern."""
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "_", raw).strip("_")[:32]
    if not cleaned or not DSH_SERVER_NAME_RE.match(cleaned):
        raise RecipeValidationError(f"Invalid dsh MCP serverName: {raw!r}")
    return cleaned


def map_dsh_tool_plugins(
    capabilities: list[Capability],
    *,
    readonly: bool = False,
) -> list[dict[str, Any]]:
    """Map abstract agpkg capabilities and ``readonly`` flag to exact Cordis tool plugin rows.

    For ``readonly=True``, omits ``@deepseek-ai/dsh-tool-bash`` and explicitly disables
    ``write`` and ``edit`` on ``@deepseek-ai/dsh-tool-fs``.
    """
    caps = set(capabilities)
    plugins: list[dict[str, Any]] = []

    allow_read = "file_read" in caps or "file_write" in caps
    allow_write = (not readonly) and ("file_write" in caps)
    if allow_read or allow_write:
        plugins.append(
            {
                "id": "tool-fs",
                "name": "@deepseek-ai/dsh-tool-fs",
                "config": {
                    "read": allow_read,
                    "readImage": False,
                    "write": allow_write,
                    "edit": allow_write,
                },
            }
        )

    if "search" in caps:
        plugins.append(
            {
                "id": "tool-fs-search",
                "name": "@deepseek-ai/dsh-tool-fs-search",
                "config": {
                    "sampleOverCapGlobResults": False,
                },
            }
        )

    if (not readonly) and ("shell_exec" in caps):
        plugins.append(
            {
                "id": "tool-bash",
                "name": "@deepseek-ai/dsh-tool-bash",
            }
        )

    return plugins


def build_dsh_mcp_plugin_rows(
    mcp_servers: dict[str, dict[str, Any]],
    *,
    workspace_dir: str | None = None,
    env_passthrough: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Convert resolved MCP server entries into ``@deepseek-ai/dsh-mcp-client`` Cordis rows.

    Uses dynamic ``!!js`` environment forwarding for ``env_passthrough`` variables so
    plaintext secrets are never written to disk while surviving ``scrubbedParentEnv()``.
    """
    rows: list[dict[str, Any]] = []
    passthrough_vars = [
        v for v in dedupe_preserve_order(env_passthrough or []) if _ENV_VAR_RE.match(v)
    ]

    for raw_name, cfg in mcp_servers.items():
        server_name = sanitize_dsh_server_name(raw_name)
        row_id = f"mcp-agpkg-{sanitize_dsh_kebab_name(server_name)}"

        if "command" in cfg:
            env_dict: dict[str, Any] = {}
            raw_env = cfg.get("env")
            if isinstance(raw_env, dict):
                for k, v in raw_env.items():
                    env_dict[str(k)] = str(v)
            for var_name in passthrough_vars:
                if var_name not in env_dict:
                    env_dict[var_name] = CordisJsExpr(f"process.env.{var_name} ?? ''")

            client_cfg: dict[str, Any] = {
                "serverName": server_name,
                "transport": "stdio",
                "command": str(cfg["command"]),
                "args": [str(a) for a in cfg.get("args", [])],
                "cwd": str(cfg.get("cwd") or workspace_dir or ""),
                "env": env_dict,
                "toolCallTimeoutMs": int(cfg.get("toolCallTimeoutMs", 60000)),
                "failOnStartupError": bool(cfg.get("failOnStartupError", False)),
            }
        elif "url" in cfg:
            headers_dict: dict[str, Any] = {}
            raw_headers = cfg.get("headers")
            if isinstance(raw_headers, dict):
                for k, v in raw_headers.items():
                    headers_dict[str(k)] = str(v)
            client_cfg = {
                "serverName": server_name,
                "transport": "streamable-http",
                "url": str(cfg["url"]),
                "headers": headers_dict,
                "toolCallTimeoutMs": int(cfg.get("toolCallTimeoutMs", 60000)),
                "failOnStartupError": bool(cfg.get("failOnStartupError", False)),
            }
        else:
            raise RecipeValidationError(
                f"dsh MCP server {raw_name!r} requires either 'command' or 'url'"
            )

        rows.append(
            {
                "id": row_id,
                "name": "@deepseek-ai/dsh-mcp-client",
                "config": client_cfg,
            }
        )

    return rows


def _format_yaml_scalar(value: Any) -> str:
    if isinstance(value, CordisJsExpr):
        return f"!!js {json.dumps(value.expression, ensure_ascii=False)}"
    return format_yaml_scalar(value)


def _dump_yaml_value(value: Any, indent: int) -> list[str]:
    prefix = " " * indent
    if isinstance(value, dict):
        if not value:
            return [f"{prefix}{{}}"]
        lines: list[str] = []
        for k, v in value.items():
            key_str = _format_yaml_scalar(str(k))
            if isinstance(v, str) and "\n" in v:
                block_lines = v.rstrip("\n").split("\n")
                lines.append(f"{prefix}{key_str}: |-")
                for b_line in block_lines:
                    lines.append(f"{prefix}  {b_line}" if b_line else "")
            elif isinstance(v, list):
                if not v:
                    lines.append(f"{prefix}{key_str}: []")
                else:
                    lines.append(f"{prefix}{key_str}:")
                    lines.extend(_dump_yaml_list(v, indent + 2))
            elif isinstance(v, dict):
                if not v:
                    lines.append(f"{prefix}{key_str}: {{}}")
                else:
                    lines.append(f"{prefix}{key_str}:")
                    lines.extend(_dump_yaml_value(v, indent + 2))
            else:
                lines.append(f"{prefix}{key_str}: {_format_yaml_scalar(v)}")
        return lines
    if isinstance(value, list):
        if not value:
            return [f"{prefix}[]"]
        return _dump_yaml_list(value, indent)
    return [f"{prefix}{_format_yaml_scalar(value)}"]


def _dump_yaml_list(items: list[Any], indent: int) -> list[str]:
    prefix = " " * indent
    lines: list[str] = []
    for item in items:
        if isinstance(item, dict) and item:
            sub_lines = _dump_yaml_value(item, indent + 2)
            first = sub_lines[0][indent + 2 :]
            lines.append(f"{prefix}- {first}")
            lines.extend(sub_lines[1:])
        elif isinstance(item, list) and item:
            lines.append(f"{prefix}-")
            lines.extend(_dump_yaml_list(item, indent + 2))
        else:
            lines.append(f"{prefix}- {_format_yaml_scalar(item)}")
    return lines


def render_cordis_overlay_yaml(
    patch_items: list[dict[str, Any]],
    *,
    header_comment: str = "",
) -> str:
    """Serialize a list of Cordis patch items into a clean YAML patch overlay document."""
    lines: list[str] = []
    if header_comment:
        for comment_line in header_comment.strip().splitlines():
            lines.append(f"# {comment_line}" if comment_line else "#")
    lines.extend(_dump_yaml_list(patch_items, indent=0))
    return "\n".join(lines).rstrip() + "\n"


def build_dsh_headless_command(
    *,
    overlay_path: Path | str,
    prompt: str | None = None,
    dsh_bin: str = "dsh",
    permission_mode: str = "workspace-write",
    approval_policy: str = "never",
    add_dirs: list[Path | str] | None = None,
    extra_patches: list[Path | str] | None = None,
    json_output: bool = True,
    session_id: str | None = None,
) -> list[str]:
    """Construct ``dsh headless`` argv with launcher ``--patch`` strictly before app flags."""
    if approval_policy not in DSH_VALID_APPROVAL_POLICIES:
        valid = ", ".join(sorted(DSH_VALID_APPROVAL_POLICIES))
        raise RecipeValidationError(
            f"Invalid dsh approval_policy {approval_policy!r} (expected one of: {valid})"
        )
    if not permission_mode.strip():
        raise RecipeValidationError("dsh permission_mode cannot be empty")

    # Launcher flags (--patch) MUST precede all headless app flags!
    argv: list[str] = [dsh_bin, "headless", "--patch", str(overlay_path)]
    for patch in extra_patches or []:
        argv.extend(["--patch", str(patch)])

    argv.extend(["--permission-mode", permission_mode.strip()])
    argv.extend(["--approval-policy", approval_policy])

    for raw_dir in add_dirs or []:
        dir_path = Path(raw_dir)
        if not dir_path.is_absolute():
            raise RecipeValidationError(
                f"dsh --add-dir requires an absolute directory path, got: {raw_dir!r}"
            )
        argv.extend(["--add-dir", str(dir_path.resolve())])

    if json_output:
        argv.append("--json")
    if session_id is not None:
        if not session_id.strip():
            raise RecipeValidationError("dsh --session-id cannot be blank")
        argv.extend(["--session-id", session_id])
    if prompt is not None:
        argv.append(prompt)

    return argv


def render_dsh_runner_overlay_yaml(
    model_profile: str = "default",
    *,
    tier: ModelTier = "balanced",
    default_preset: str = "agpkg-runner",
    agpkg_home: Path | None = None,
    mcp_servers: dict[str, dict[str, Any]] | None = None,
    workspace_dir: str | None = None,
    env_passthrough: list[str] | None = None,
) -> str:
    """Render the reusable dsh Cordis runner overlay YAML for the given model profile & preset."""
    provider, model = resolve_dsh_model(tier, model_profile, agpkg_home=agpkg_home)
    runner_plugins: list[dict[str, Any]] = [
        {
            "id": "persona",
            "name": "@deepseek-ai/dsh-persona",
            "config": {
                "prefix": _DSH_RUNNER_PERSONA.strip(),
                "complete": True,
                "includeRuntimeContext": False,
            },
        },
        *map_dsh_tool_plugins(
            ["file_read", "file_write", "search", "shell_exec"],
            readonly=False,
        ),
    ]
    runner_ro_plugins: list[dict[str, Any]] = [
        {
            "id": "persona",
            "name": "@deepseek-ai/dsh-persona",
            "config": {
                "prefix": _DSH_RUNNER_RO_PERSONA.strip(),
                "complete": True,
                "includeRuntimeContext": False,
            },
        },
        *map_dsh_tool_plugins(
            ["file_read", "search"],
            readonly=True,
        ),
    ]
    patch_items: list[dict[str, Any]] = [
        {
            "insert": [
                {
                    "id": "preset-agpkg-runner",
                    "name": "@deepseek-ai/dsh-agent-preset",
                    "config": {
                        "id": "agpkg-runner",
                        "name": "agpkg-runner",
                        "description": (
                            "Reusable agpkg bootloader subagent executing run-scoped BOOT*.md."
                        ),
                        "order": 90,
                        "plugins": runner_plugins,
                    },
                },
                {
                    "id": "preset-agpkg-runner-ro",
                    "name": "@deepseek-ai/dsh-agent-preset",
                    "config": {
                        "id": "agpkg-runner-ro",
                        "name": "agpkg-runner-ro",
                        "description": (
                            "Reusable read-only agpkg bootloader subagent for readonly: true "
                            "roles (write/edit disabled, no bash tool)."
                        ),
                        "order": 95,
                        "plugins": runner_ro_plugins,
                    },
                },
                {
                    "id": "agent-preset-registry",
                    "name": "@deepseek-ai/dsh-agent-preset-registry",
                    "config": {
                        "default": default_preset,
                    },
                },
            ]
        },
        {
            "id": "tool-subagent",
            "name": "@deepseek-ai/dsh-tool-subagent",
            "inject": ["agentPresets"],
            "config": {
                "provider": "spawn",
                "toolName": "subagent",
                "allowedAgentPresets": ["agpkg-runner", "agpkg-runner-ro"],
                "agentOptions": {
                    "provider": provider,
                    "model": model,
                },
                "maxDepth": 1,
            },
        },
        {
            "id": "agent-default-model",
            "name": "@deepseek-ai/dsh-agent-default-model",
            "config": {
                "provider": provider,
                "model": model,
            },
        },
    ]
    if mcp_servers:
        mcp_rows = build_dsh_mcp_plugin_rows(
            mcp_servers,
            workspace_dir=workspace_dir,
            env_passthrough=env_passthrough,
        )
        if mcp_rows:
            patch_items[0]["insert"].extend(mcp_rows)
    return render_cordis_overlay_yaml(
        patch_items,
        header_comment=(
            "agpkg reusable bootloader preset overlay for DeepSeek Harness (dsh).\n"
            "Launch with: dsh headless --patch .dsh/agpkg-runner.yml ..."
        ),
    )


def render_dsh_bootloader_files(
    target_root: Path,
    model_profile: str = "default",
    *,
    bootloader: bool = True,
    agpkg_home: Path | None = None,
) -> list[Path]:
    """Generate thin dsh project-local entrypoints (skill, preset overlay, AGENTS.md block)."""
    root = guard_not_home_target(target_root)
    written: list[Path] = []

    skill_path = root / ".dsh" / "skills" / "agpkg" / "SKILL.md"
    write_redacted_text(skill_path, _DSH_THIN_SKILL_TEMPLATE)
    written.append(skill_path)

    if bootloader:
        overlay_yaml = render_dsh_runner_overlay_yaml(
            model_profile=model_profile,
            default_preset="agpkg-runner",
            agpkg_home=agpkg_home,
        )
        overlay_path = root / ".dsh" / "agpkg-runner.yml"
        write_redacted_text(overlay_path, overlay_yaml)
        written.append(overlay_path)

    written.append(upsert_agents_md_block(root, _DSH_AGENTS_MD_BODY, section="dsh"))
    return written


class DshAdapter(HarnessAdapter):
    """Compile agpkg recipes into DeepSeek Harness (dsh) Cordis overlays and project skills."""

    harness: HarnessName = "dsh"

    def mount(
        self,
        recipe: Recipe,
        run_state: RunState,
        target_root: Path,
        recipe_dir: Path,
        store_dir: Path | None = None,
        shims_dir: Path | None = None,
        phase: int | None = None,
    ) -> MountArtifacts:
        target_root = guard_not_home_target(target_root)
        artifacts = MountArtifacts()
        roles = effective_roles(recipe, phase=phase)
        run_dir = resolve_run_dir(run_state)
        overlay_path = run_dir / "dsh-overlay.yml"

        insert_rows: list[dict[str, Any]] = []
        preset_ids: list[str] = []

        mcp_rows: list[dict[str, Any]] = []
        if recipe.mcp:
            mcp_servers = build_mcp_server_entries(
                recipe,
                run_state,
                shims_dir=shims_dir,
                store_dir=store_dir,
            )
            mcp_rows = build_dsh_mcp_plugin_rows(
                mcp_servers,
                workspace_dir=run_state.workspace_dir,
                env_passthrough=list(recipe.runtime.env_passthrough),
            )
            insert_rows.extend(mcp_rows)

        dsh_skills_dir = target_root / ".dsh" / "skills"
        for order_idx, (role, explicit_role) in enumerate(roles, start=1):
            agent_name = sanitize_dsh_kebab_name(
                format_agent_name(recipe, role, explicit_role=explicit_role)
            )
            description = role.description.strip() or recipe.agent.description.strip()

            body = build_system_prompt_body(
                recipe=recipe,
                role=role,
                run_state=run_state,
                recipe_dir=recipe_dir,
                store_dir=store_dir,
                shims_dir=shims_dir,
                mcp_config_path=overlay_path if recipe.mcp else None,
            )

            role_plugins: list[dict[str, Any]] = [
                {
                    "id": "persona",
                    "name": "@deepseek-ai/dsh-persona",
                    "config": {
                        "prefix": body.strip(),
                        "complete": recipe.harness.isolate_parent_context,
                        "includeRuntimeContext": not recipe.harness.isolate_parent_context,
                    },
                },
                *map_dsh_tool_plugins(
                    list(role.allowed_tools),
                    readonly=role.readonly,
                ),
            ]

            # Upstream `@deepseek-ai/dsh-agent-preset` (`PresetDefinition`) only supports
            # `{id, name, description, order, plugins}` and does NOT accept a per-preset
            # `model` field (and mounting `dsh-agent-default-model` inside a preset fails
            # `leakedServices` isolation). Model routing is therefore configured globally
            # via `agent-default-model` and `tool-subagent.config.agentOptions` below.
            insert_rows.append(
                {
                    "id": f"preset-{agent_name}",
                    "name": "@deepseek-ai/dsh-agent-preset",
                    "config": {
                        "id": agent_name,
                        "name": agent_name,
                        "description": description,
                        "order": order_idx * 10,
                        "plugins": role_plugins,
                    },
                }
            )
            preset_ids.append(agent_name)
            artifacts.agent_names.append(agent_name)

            # Project-local skill under <target_root>/.dsh/skills/<agent_name>/SKILL.md
            skill_fm = render_yaml_frontmatter(
                {
                    "name": agent_name,
                    "description": description,
                }
            )
            skill_body = (
                f"{skill_fm}\n\n"
                f"# {agent_name}\n\n"
                f"- **Run ID**: `{run_state.run_id}`\n"
                f"- **Cordis Overlay**: `{overlay_path}`\n"
                f"- **Preset ID**: `{agent_name}`\n\n"
                f"{body}"
            )
            skill_path = dsh_skills_dir / agent_name / "SKILL.md"
            write_redacted_text(skill_path, skill_body)
            artifacts.generated_files.append(skill_path)

        default_tier = (
            roles[0][0].model_tier or recipe.harness.model_tier
            if len(roles) == 1
            else recipe.harness.model_tier
        )
        default_provider, default_model = resolve_dsh_model(
            default_tier,
            run_state.model_profile,
            agpkg_home=run_dir.parent.parent,
        )

        if preset_ids:
            insert_rows.append(
                {
                    "id": "agent-preset-registry",
                    "name": "@deepseek-ai/dsh-agent-preset-registry",
                    "config": {
                        "default": preset_ids[0],
                    },
                }
            )

        patch_items: list[dict[str, Any]] = [
            {"insert": insert_rows},
            {
                "id": "tool-subagent",
                "name": "@deepseek-ai/dsh-tool-subagent",
                "inject": ["agentPresets"],
                "config": {
                    "provider": "spawn",
                    "toolName": "subagent",
                    "allowedAgentPresets": preset_ids,
                    "agentOptions": {
                        "provider": default_provider,
                        "model": default_model,
                    },
                    "maxDepth": 1,
                },
            },
            {
                "id": "agent-default-model",
                "name": "@deepseek-ai/dsh-agent-default-model",
                "config": {
                    "provider": default_provider,
                    "model": default_model,
                },
            },
        ]

        overlay_yaml = render_cordis_overlay_yaml(
            patch_items,
            header_comment=(
                f"Generated by agpkg DshAdapter for recipe {recipe.agent.name} "
                f"(run_id: {run_state.run_id}).\n"
                f"Launch with: dsh headless --patch {overlay_path} "
                "--permission-mode workspace-write --approval-policy never --json '<prompt>'"
            ),
        )
        write_redacted_text(overlay_path, overlay_yaml)
        artifacts.generated_files.append(overlay_path)
        if recipe.mcp:
            artifacts.mcp_configs.append(overlay_path)

        return artifacts
