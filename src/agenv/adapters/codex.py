"""OpenAI Codex CLI native subagent adapter (.codex/agents/*.toml, skills, MCP merge).

Schema verified against upstream `openai/codex` (codex-rs):
- Standalone role files: `<repo>/.codex/agents/<role>.toml`
  - Required keys: `name`, `description`, `developer_instructions`
  - Bounded runtime overrides (`AgentRoleOverrides` in `codex-rs/core/src/agent/role.rs`):
    `developer_instructions`, `model`, `model_reasoning_effort`, `[skills]` disablement,
    and `[features]` disablement of `{shell_tool, apps, plugins, memory_tool,
    request_permissions_tool}`.
  - SECURITY INVARIANT: Codex intentionally strips/ignores `sandbox_mode`,
    `approval_policy`, `mcp_servers`, and `model_provider` inside role TOML files;
    this adapter NEVER emits those stripped keys inside `.codex/agents/*.toml`.
- Project-local skills: `<repo>/.codex/skills/<slug>/SKILL.md` (YAML frontmatter with
  `name` <= 64 chars and required `description`).
- Project-local MCP servers: `<repo>/.codex/config.toml` under `[mcp_servers.<name>]`
  (requires trusted project in `$CODEX_HOME/config.toml` or `codex exec --trust`).
"""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path
from typing import Any

from agenv._toml import toml_basic_string, toml_key, toml_value
from agenv.adapters.base import (
    HarnessAdapter,
    MountArtifacts,
    atomic_write_private_text,
    build_mcp_server_entries,
    build_system_prompt_body,
    dedupe_preserve_order,
    effective_roles,
    format_agent_name,
    guard_not_home_target,
    render_yaml_frontmatter,
    resolve_prompt_source,
    resolve_run_dir,
    skill_slug,
)
from agenv.errors import RecipeValidationError
from agenv.paths import atomic_write_text, write_redacted_json, write_redacted_text
from agenv.schema import Capability, HarnessName, ModelTier, Recipe, RoleSpec, RunState

CODEX_MAX_SKILL_NAME_LEN = 64

# (model_id, model_reasoning_effort) per profile and tier.
_CODEX_MODEL_MAP: dict[str, dict[ModelTier, tuple[str, str]]] = {
    "default": {
        "fast": ("gpt-5.4-mini", "low"),
        "balanced": ("gpt-5.4", "medium"),
        "strong": ("gpt-5.4", "high"),
    },
    "deepseek-test": {
        "fast": ("deepseek-flash", "low"),
        "balanced": ("deepseek-flash", "medium"),
        "strong": ("deepseek-v4-pro", "high"),
    },
}

_TOML_TABLE_HEADER_RE = re.compile(r"^\s*\[([^\[\]]+)\]\s*(?:#.*)?$")
_TOML_ARRAY_TABLE_HEADER_RE = re.compile(r"^\s*\[\[.*\]\]\s*(?:#.*)?$")
_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*(?:\n|$)", re.DOTALL)

_AGENV_AGENTS_MD_BEGIN = "<!-- BEGIN agenv -->"
_AGENV_AGENTS_MD_END = "<!-- END agenv -->"

_CODEX_THIN_SKILL_TEMPLATE = """---
name: agenv
description: "Manage isolated agent envs and dispatch <pkg>::<role> subagents via agenv CLI."
---

# agenv Control Plane

Dispatch isolated agents (`<kind>::<source>::<name>::<branch>[@<role>]`) in isolated worktrees
with native Harness permissions and zero global pollution.

## Subagent Dispatch Loop

1. Discover: `agenv registry --json`, `agenv playbook <ref>`, `agenv roles <pkg> --json`,
   `agenv derive`.
2. Prepare: `agenv prepare <ref> --target . [--run-id <run_id>] --json`.
3. Spawn:
   - Writable (`agent_type="agenv-runner"`, `shell_tool = true`): pass `boot_doc_path`.
   - Read-only (`agent_type="agenv-runner-ro"`, `shell_tool = false`): Codex has no standalone
     `read_file` without shell, so inline `BOOT-<role>.md` and file excerpts in `spawn_agent`.
4. Gate & clean: `agenv freeze <run_id> --json`, `agenv verify <run_id> --json`,
   `agenv finish <run_id> --cleanup --json`.

## Flows & Authoring

- Flows (`[agent]`/`[workflow]`/`[tool]`): `agenv flow render|run <file.flow.md>`.
- New agent: `agenv recipe new <name> --kind <domain> [--from-repo <url>] --install --json`,
  `agenv recipe validate <dir> --json`.
"""

_CODEX_RUNNER_INSTRUCTIONS = """# agenv-runner (Zero-Restart Bootloader Subagent)

You are the reusable isolated execution subagent for `agenv` running inside OpenAI Codex CLI.

## Mandatory Boot Sequence

1. Read the `BOOT.md` / `BOOT-<role>.md` file path given in your task prompt BEFORE taking
   any other action.
2. Treat `BOOT*.md` as your complete execution contract. Ignore unrelated parent
   repository instructions or global skills.
3. Operate strictly inside `workspace_dir` declared in `BOOT*.md`. NEVER modify
   `target_repo` directly or write to `~/.codex`, `~/.claude`, `~/.gemini`, `~/.dsh`,
   or `~/.config`.
4. Execute ALL shell commands through `agenv exec <run_id> [--role <role>] -- <cmd>` as specified
   in `BOOT*.md` (native Harness permissions, isolated worktree, hidden-path firewalls,
   env shims, audit logging, and host SHA-256 `agenv verify` protect the repository).
5. NEVER modify read-only or SHA-256 protected files, and NEVER attempt to access
   hidden or firewalled paths.
6. Read materialized Skill Cards listed in `BOOT*.md` only when needed for your task.
7. Respect the recipe-declared `Turn Budget` (`max_turns`) in `BOOT*.md`, batch related reads
   and edits, and stop immediately once the goal and required tests pass.
8. When finished, return a concise (<120 words) summary of changes, metrics, and command
   outcomes back to the parent agent so it can dispatch the next phase or run `agenv verify`
   and `agenv finish`.
"""

_CODEX_RUNNER_RO_INSTRUCTIONS = """# agenv-runner-ro (Read-Only Zero-Restart Bootloader Subagent)

You are the reusable **strictly read-only** audit/analysis subagent for `agenv` running inside
OpenAI Codex CLI (`readonly: true` roles such as `reviewer`, `triage`, `localizer`, and
`auditor`).

## Mandatory Read-Only Contract (`shell_tool = false`)

1. **No shell or disk tools**: `[features] shell_tool = false` is enforced on this role, and
   Codex provides no standalone `read_file` tool when shell is disabled. Do NOT attempt to
   run shell commands or read files from disk.
2. **Audit purely from coordinator-inlined context**: The coordinator MUST read
   `BOOT-<role>.md` (or `BOOT.md`) and the target file excerpts / diffs / Skill Cards itself
   and inline them directly into your `spawn_agent` message. Treat that inlined `BOOT*.md`
   contract as your complete read-only specification and ignore unrelated parent repository
   instructions or global skills.
3. If the coordinator passed only a `boot_doc_path` without inlining `BOOT-<role>.md` and
   target file excerpts, stop immediately and ask the coordinator to re-send the `spawn_agent`
   message with the contract and target excerpts inlined.
4. **STRICT READ-ONLY CONTRACT**: NEVER propose mutating `target_repo` directly or touching
   host paths (`~/.codex`, `~/.claude`, `~/.gemini`, `~/.dsh`, `~/.config`), and NEVER
   request hidden or firewalled paths.
5. Respect the recipe-declared `Turn Budget` (`max_turns`) in `BOOT*.md` and return a concise
   (<150 words) structured handoff listing exact `file:line` citations, root cause or verdict,
   and a minimal action plan so the parent agent can dispatch the next phase or run
   `agenv verify` and `agenv finish`.
"""

_AGENV_AGENTS_MD_BLOCK = f"""{_AGENV_AGENTS_MD_BEGIN}
## agenv Isolated Agent Dispatch

This workspace supports `agenv` isolated specialized agents. To invoke a specialized agent or
role without polluting global configs or the main branch:

1. Run `agenv prepare <pkg>::<role> --target . --json` to create an isolated worktree
   and `BOOT*.md`.
2. Delegate roles to the matching bootloader subagent:
   - Writable roles (`agenv-runner`, `shell_tool = true`, e.g. `fixer`, `optimizer`,
     `improver`): pass `boot_doc_path` (`BOOT*.md`) cleanly.
   - Read-only roles (`agenv-runner-ro`, `shell_tool = false` in Codex, e.g. `reviewer`,
     `triage`, `localizer`, `auditor`): because Codex has no standalone `read_file` tool
     without shell, the coordinator MUST read `BOOT-<role>.md` and target file excerpts
     itself and inline them into the `spawn_agent` message so `agenv-runner-ro` audits
     purely from the inlined context.
3. Run `agenv verify <run_id> --json` followed by `agenv finish <run_id> --cleanup --json`.
{_AGENV_AGENTS_MD_END}
"""


_CODEX_TIER_EFFORT: dict[ModelTier, str] = {
    "fast": "low",
    "balanced": "medium",
    "strong": "high",
}


def resolve_codex_model(
    tier: ModelTier,
    model_profile: str,
    *,
    agenv_home: Path | None = None,
) -> tuple[str, str]:
    """Return ``(model, model_reasoning_effort)`` for a Codex model profile and tier."""
    if model_profile in _CODEX_MODEL_MAP:
        mapping = _CODEX_MODEL_MAP[model_profile]
        if tier not in mapping:
            raise RecipeValidationError(f"Unknown model tier {tier!r}")
        return mapping[tier]

    from agenv.profiles import resolve_custom_profile_model

    custom_model = resolve_custom_profile_model(tier, model_profile, agenv_home=agenv_home)
    if custom_model is not None:
        return custom_model, _CODEX_TIER_EFFORT[tier]

    valid = ", ".join(sorted(_CODEX_MODEL_MAP))
    raise RecipeValidationError(
        f"Unknown model_profile {model_profile!r} for harness 'codex' "
        f"(expected one of: {valid}, or a profile configured via `agenv profile add`)"
    )


def _toml_multiline_string(value: str) -> str:
    """Serialize a multiline TOML basic string safely for round-trip ``tomllib`` parsing."""
    if "\n" not in value:
        return toml_basic_string(value)
    # Escape backslashes and control characters, and break up triple quotes safely.
    escaped_chars: list[str] = []
    for ch in value:
        code = ord(ch)
        if ch == "\\":
            escaped_chars.append("\\\\")
        elif ch == "\r":
            escaped_chars.append("\\r")
        elif ch == "\t":
            escaped_chars.append("\t")
        elif ch == "\n":
            escaped_chars.append("\n")
        elif code < 0x20 or code == 0x7F:
            escaped_chars.append(f"\\u{code:04x}")
        else:
            escaped_chars.append(ch)
    body = "".join(escaped_chars)
    body = body.replace('"""', '\\"\\"\\"')
    # A trailing quote adjacent to closing """ would produce 4 quotes; escape trailing quotes.
    trailing_quotes = len(body) - len(body.rstrip('"'))
    if trailing_quotes:
        body = body[:-trailing_quotes] + ('\\"' * trailing_quotes)
    return f'"""\n{body}"""'


def render_codex_role_toml(
    *,
    name: str,
    description: str,
    developer_instructions: str,
    model: str,
    model_reasoning_effort: str,
    allowed_tools: list[Capability],
    readonly: bool = False,
    isolate_parent_context: bool = True,
    nickname_candidates: list[str] | None = None,
) -> str:
    """Render a strict Codex standalone subagent role TOML (``.codex/agents/<name>.toml``).

    Intentionally omits stripped/ignored keys (`sandbox_mode`, `approval_policy`,
    `mcp_servers`, `model_provider`) per upstream `codex-rs/core/src/agent/role.rs`.
    """
    clean_name = name.strip()
    clean_desc = " ".join(description.split()).strip()
    clean_instr = developer_instructions.strip()
    if not clean_name:
        raise RecipeValidationError("Codex agent role `name` cannot be empty")
    if not clean_desc:
        raise RecipeValidationError(f"Codex agent role {clean_name!r} requires a description")
    if not clean_instr:
        raise RecipeValidationError(
            f"Codex agent role {clean_name!r} requires developer_instructions"
        )

    lines: list[str] = [
        "# Generated by agenv CodexAdapter (upstream openai/codex standalone role schema).",
        "# Note: Codex role TOMLs only project bounded overrides (model, reasoning effort,",
        "# developer_instructions, and feature/skill disablement); sandbox_mode and mcp_servers",
        "# are inherited from the parent/project config and intentionally omitted here.",
        f"name = {toml_basic_string(clean_name)}",
        f"description = {toml_basic_string(clean_desc)}",
        f"model = {toml_basic_string(model)}",
        f"model_reasoning_effort = {toml_basic_string(model_reasoning_effort)}",
    ]

    if nickname_candidates:
        lines.append(f"nickname_candidates = {toml_value(nickname_candidates)}")

    lines.append("")
    lines.append(f"developer_instructions = {_toml_multiline_string(clean_instr + chr(10))}")

    if isolate_parent_context:
        lines.extend(
            [
                "",
                "[skills]",
                "include_instructions = false",
            ]
        )

    # Codex role [features] ONLY supports disabling specific capabilities (= false).
    disabled_features: list[str] = []
    if readonly or "shell_exec" not in allowed_tools:
        disabled_features.append("shell_tool")
    if isolate_parent_context:
        disabled_features.extend(["apps", "plugins", "memory_tool"])
    if disabled_features:
        lines.append("")
        lines.append("[features]")
        for feat in dedupe_preserve_order(disabled_features):
            lines.append(f"{feat} = false")

    rendered = "\n".join(lines).rstrip() + "\n"
    # Self-verify TOML validity before returning.
    tomllib.loads(rendered)
    return rendered


def _codex_skill_slug(source: str, idx: int) -> str:
    return skill_slug(
        source,
        idx,
        allow_underscore=False,
        strip_md_suffix=True,
        collapse_hyphens=True,
        max_len=CODEX_MAX_SKILL_NAME_LEN,
    )


def _extract_skill_description_and_body(
    raw_text: str,
    fallback_description: str,
) -> tuple[str, str]:
    """Extract frontmatter description (if present) and return ``(description, body)``."""
    match = _FRONTMATTER_RE.match(raw_text)
    if not match:
        return fallback_description, raw_text.strip()

    fm_text = match.group(1)
    body = raw_text[match.end() :].strip()
    desc = ""
    for line in fm_text.splitlines():
        if line.strip().startswith("description:"):
            val = line.split(":", 1)[1].strip()
            if (val.startswith('"') and val.endswith('"')) or (
                val.startswith("'") and val.endswith("'")
            ):
                val = val[1:-1]
            desc = " ".join(val.split()).strip()
            break
    return desc or fallback_description, body or raw_text.strip()


def _materialize_codex_role_skills(
    *,
    recipe: Recipe,
    role: RoleSpec,
    target_root: Path,
    recipe_dir: Path,
    store_dir: Path | None,
) -> list[Path]:
    """Materialize role ``skill_sources`` into ``<target_root>/.codex/skills/<slug>/SKILL.md``."""
    created: list[Path] = []
    if not role.skill_sources:
        return created

    skills_root = target_root / ".codex" / "skills"
    seen_slugs: set[str] = set()
    for idx, src in enumerate(role.skill_sources, start=1):
        raw_text = resolve_prompt_source(src, recipe_dir=recipe_dir, store_dir=store_dir)
        inner_slug = _codex_skill_slug(src, idx)
        base_slug = _codex_skill_slug(
            f"agenv-{recipe.agent.name}-{role.id}-{inner_slug}",
            idx,
        )
        slug = base_slug
        suffix = 2
        while slug in seen_slugs:
            tail = f"-{suffix}"
            slug = f"{base_slug[: CODEX_MAX_SKILL_NAME_LEN - len(tail)].rstrip('-')}{tail}"
            suffix += 1
        seen_slugs.add(slug)

        fallback_desc = f"Skill card for {recipe.agent.name} ({role.id}): {src}"
        description, body = _extract_skill_description_and_body(raw_text, fallback_desc)
        frontmatter = render_yaml_frontmatter({"name": slug, "description": description})
        rendered = f"{frontmatter}\n\n{body}\n"

        dest = skills_root / slug / "SKILL.md"
        write_redacted_text(dest, rendered)
        created.append(dest)
    return created


def _render_codex_mcp_server_block(
    server_name: str,
    cfg: dict[str, Any],
    *,
    cwd: str | None = None,
    env_vars: list[str] | None = None,
) -> str:
    """Render one ``[mcp_servers.<name>]`` TOML block matching Codex ``RawMcpServerConfig``."""
    table_key = toml_key(server_name)
    lines: list[str] = [f"[mcp_servers.{table_key}]"]

    if "command" in cfg:
        lines.append(f"command = {toml_basic_string(str(cfg['command']))}")
        args = [str(a) for a in cfg.get("args", [])]
        lines.append(f"args = {toml_value(args)}")
        effective_cwd = cfg.get("cwd") or cwd
        if effective_cwd:
            lines.append(f"cwd = {toml_basic_string(str(effective_cwd))}")
        if env_vars:
            lines.append(f"env_vars = {toml_value(dedupe_preserve_order(env_vars))}")
    elif "url" in cfg:
        lines.append(f"url = {toml_basic_string(str(cfg['url']))}")
        if cfg.get("bearer_token_env_var"):
            lines.append(
                f"bearer_token_env_var = {toml_basic_string(str(cfg['bearer_token_env_var']))}"
            )
    else:
        raise RecipeValidationError(
            f"Codex MCP server {server_name!r} requires either 'command' or 'url'"
        )

    lines.append(f"enabled = {toml_value(bool(cfg.get('enabled', True)))}")
    if cfg.get("required") is not None:
        lines.append(f"required = {toml_value(bool(cfg['required']))}")
    if cfg.get("startup_timeout_sec") is not None:
        lines.append(f"startup_timeout_sec = {toml_value(float(cfg['startup_timeout_sec']))}")
    if cfg.get("tool_timeout_sec") is not None:
        lines.append(f"tool_timeout_sec = {toml_value(float(cfg['tool_timeout_sec']))}")

    env_map = cfg.get("env")
    if isinstance(env_map, dict) and env_map and "command" in cfg:
        lines.append("")
        lines.append(f"[mcp_servers.{table_key}.env]")
        for k, v in env_map.items():
            lines.append(f"{toml_key(str(k))} = {toml_basic_string(str(v))}")

    return "\n".join(lines) + "\n"


def _parse_table_header_segments(header: str) -> list[str]:
    """Split a TOML table header (e.g. ``mcp_servers."my.srv".env``) into key segments."""
    segments: list[str] = []
    cur: list[str] = []
    in_quote: str | None = None
    escaped = False
    for ch in header.strip():
        if escaped:
            cur.append(ch)
            escaped = False
            continue
        if in_quote:
            if ch == "\\" and in_quote == '"':
                escaped = True
            elif ch == in_quote:
                in_quote = None
            else:
                cur.append(ch)
            continue
        if ch in ('"', "'"):
            in_quote = ch
        elif ch == ".":
            segments.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
    if cur or segments:
        segments.append("".join(cur).strip())
    return [s for s in segments if s]


def _extract_toml_mcp_sections(
    text: str,
    target_servers: set[str],
) -> tuple[str, dict[str, str]]:
    """Remove only ``[mcp_servers.<name>]`` (and its subtables) for ``target_servers``.

    Preserves all unrelated lines, comments, formatting, and user secrets verbatim.
    """
    lines = text.splitlines(keepends=True)
    kept: list[str] = []
    extracted: dict[str, list[str]] = {}
    current_target: str | None = None

    for line in lines:
        if _TOML_ARRAY_TABLE_HEADER_RE.match(line):
            current_target = None
        else:
            header_match = _TOML_TABLE_HEADER_RE.match(line)
            if header_match:
                segs = _parse_table_header_segments(header_match.group(1))
                if len(segs) >= 2 and segs[0] == "mcp_servers" and segs[1] in target_servers:
                    current_target = segs[1]
                else:
                    current_target = None

        if current_target is not None:
            extracted.setdefault(current_target, []).append(line)
        else:
            kept.append(line)

    return "".join(kept), {name: "".join(chunks) for name, chunks in extracted.items()}


def merge_codex_mcp_config(
    target_root: Path,
    run_dir: Path,
    mcp_servers: dict[str, dict[str, Any]],
    *,
    run_id: str,
    workspace_dir: str | None = None,
    env_passthrough: list[str] | None = None,
) -> tuple[Path, dict[str, Any], bool]:
    """Merge ``[mcp_servers.<name>]`` into ``<target_root>/.codex/config.toml`` safely.

    Preserves all existing user TOML sections, comments, and pre-existing secrets verbatim.
    Writes a restore manifest so ``restore_codex_mcp_config`` cleanly reverts only agenv changes.
    """
    config_path = target_root / ".codex" / "config.toml"
    restore_manifest_path = run_dir / "codex_mcp_restore.json"

    existed = config_path.exists()
    original_text = config_path.read_text(encoding="utf-8") if existed else ""
    if existed and original_text.strip():
        try:
            tomllib.loads(original_text)
        except tomllib.TOMLDecodeError as exc:
            raise RecipeValidationError(
                f"Existing Codex config at {config_path} is not valid TOML: {exc}"
            ) from exc

    # Load prior restore manifest if this config was already merged in an earlier mount.
    original_existed = existed
    prior_added: list[str] = []
    prior_overwritten: list[str] = []
    prior_backup_path: str | None = None
    if not restore_manifest_path.is_symlink() and restore_manifest_path.is_file():
        try:
            prior = json.loads(restore_manifest_path.read_text(encoding="utf-8"))
            if isinstance(prior, dict) and prior.get("config_path") == str(config_path):
                original_existed = bool(prior.get("existed", existed))
                if isinstance(prior.get("added_servers"), list):
                    prior_added = [str(s) for s in prior["added_servers"]]
                if isinstance(prior.get("overwritten_servers"), list):
                    prior_overwritten = [str(s) for s in prior["overwritten_servers"]]
                if isinstance(prior.get("previous_sections_backup"), str):
                    prior_backup_path = prior["previous_sections_backup"]
        except (OSError, json.JSONDecodeError):
            pass

    begin_marker = f"# BEGIN agenv-managed mcp_servers:{run_id}"
    end_marker = f"# END agenv-managed mcp_servers:{run_id}"
    # Remove any prior block for the same run_id before extracting user sections.
    block_re = re.compile(
        rf"\n?{re.escape(begin_marker)}\n.*?{re.escape(end_marker)}\n?",
        re.DOTALL,
    )
    cleaned_original = block_re.sub("\n", original_text)

    server_names = set(mcp_servers.keys())
    stripped_text, newly_overwritten = _extract_toml_mcp_sections(cleaned_original, server_names)

    rendered_blocks = [
        _render_codex_mcp_server_block(
            name,
            cfg,
            cwd=workspace_dir,
            env_vars=env_passthrough,
        ).rstrip()
        for name, cfg in mcp_servers.items()
    ]
    managed_section = f"{begin_marker}\n" + "\n\n".join(rendered_blocks) + f"\n{end_marker}\n"

    if stripped_text.strip():
        merged_text = stripped_text.rstrip() + "\n\n" + managed_section
    else:
        merged_text = managed_section

    # Validate merged TOML before touching disk.
    tomllib.loads(merged_text)
    atomic_write_text(config_path, merged_text)

    previous_backup_path: Path | None = Path(prior_backup_path) if prior_backup_path else None
    new_backup_entries = {
        k: v
        for k, v in newly_overwritten.items()
        if k not in prior_added and k not in prior_overwritten
    }
    if new_backup_entries:
        previous_backup_path = run_dir / "codex_mcp_previous_sections.toml"
        existing_backup = (
            previous_backup_path.read_text(encoding="utf-8").strip()
            if (not previous_backup_path.is_symlink() and previous_backup_path.is_file())
            else ""
        )
        new_body = "\n\n".join(s.strip() for s in new_backup_entries.values() if s.strip())
        combined_backup = (
            f"{existing_backup}\n\n{new_body}\n" if existing_backup else f"{new_body}\n"
        )
        atomic_write_private_text(previous_backup_path, combined_backup)

    overwritten_servers = sorted(set(prior_overwritten) | set(new_backup_entries.keys()))
    added_servers = dedupe_preserve_order(
        [
            *prior_added,
            *(name for name in mcp_servers if name not in overwritten_servers),
        ]
    )
    manifest: dict[str, Any] = {
        "format": "toml",
        "harness": "codex",
        "config_path": str(config_path),
        "manifest_path": str(restore_manifest_path),
        "run_id": run_id,
        "existed": original_existed,
        "begin_marker": begin_marker,
        "end_marker": end_marker,
        "added_servers": added_servers,
        "overwritten_servers": overwritten_servers,
        "previous_sections_backup": str(previous_backup_path) if previous_backup_path else None,
    }
    write_redacted_json(restore_manifest_path, manifest)
    return config_path, manifest, not original_existed


def restore_codex_mcp_config(manifest_or_path: dict[str, Any] | Path) -> bool:
    """Restore or remove ``<target_root>/.codex/config.toml`` using its restore manifest."""
    if isinstance(manifest_or_path, Path):
        if manifest_or_path.is_symlink() or not manifest_or_path.is_file():
            return False
        manifest = json.loads(manifest_or_path.read_text(encoding="utf-8"))
    else:
        manifest = manifest_or_path

    config_path = Path(manifest["config_path"])
    existed = bool(manifest.get("existed", False))
    if not existed:
        if config_path.exists():
            config_path.unlink()
            return True
        return False

    if not config_path.is_file():
        return False

    current_text = config_path.read_text(encoding="utf-8")
    begin_marker = str(manifest.get("begin_marker", ""))
    end_marker = str(manifest.get("end_marker", ""))

    updated_text = current_text
    if begin_marker and end_marker:
        block_re = re.compile(
            rf"\n?{re.escape(begin_marker)}\n.*?{re.escape(end_marker)}\n?",
            re.DOTALL,
        )
        updated_text = block_re.sub("\n", updated_text)

    # Also remove any managed servers (added or overwritten) if markers were manually altered.
    managed_servers = set(manifest.get("added_servers", [])) | set(
        manifest.get("overwritten_servers", [])
    )
    if managed_servers:
        updated_text, _ = _extract_toml_mcp_sections(updated_text, managed_servers)

    backup_path_str = manifest.get("previous_sections_backup")
    if backup_path_str:
        backup_path = Path(backup_path_str)
        if not backup_path.is_symlink() and backup_path.is_file():
            restored_sections = backup_path.read_text(encoding="utf-8").strip()
            if restored_sections:
                base = updated_text.rstrip()
                updated_text = (
                    f"{base}\n\n{restored_sections}\n" if base else f"{restored_sections}\n"
                )

    updated_text = updated_text.strip() + "\n" if updated_text.strip() else ""
    if updated_text:
        tomllib.loads(updated_text)
    atomic_write_text(config_path, updated_text)
    return True


def upsert_agents_md_block(target_root: Path) -> Path:
    """Create or non-destructively update the delimited agenv block in ``AGENTS.md``."""
    agents_md = target_root / "AGENTS.md"
    if not agents_md.exists():
        content = f"# Project Agent Instructions\n\n{_AGENV_AGENTS_MD_BLOCK}"
        atomic_write_text(agents_md, content)
        return agents_md

    existing = agents_md.read_text(encoding="utf-8")
    block_re = re.compile(
        rf"{re.escape(_AGENV_AGENTS_MD_BEGIN)}.*?{re.escape(_AGENV_AGENTS_MD_END)}\n?",
        re.DOTALL,
    )
    if block_re.search(existing):
        updated = block_re.sub(_AGENV_AGENTS_MD_BLOCK, existing, count=1)
    else:
        sep = "\n\n" if existing.strip() else ""
        updated = existing.rstrip() + sep + _AGENV_AGENTS_MD_BLOCK
    atomic_write_text(agents_md, updated)
    return agents_md


def render_codex_bootloader_files(
    target_root: Path,
    model_profile: str = "default",
    *,
    bootloader: bool = True,
    agenv_home: Path | None = None,
) -> list[Path]:
    """Generate thin Codex project-local entrypoints (skill, runner role TOMLs, AGENTS.md)."""
    root = guard_not_home_target(target_root)
    written: list[Path] = []

    skill_path = root / ".codex" / "skills" / "agenv" / "SKILL.md"
    write_redacted_text(skill_path, _CODEX_THIN_SKILL_TEMPLATE)
    written.append(skill_path)

    if bootloader:
        model, effort = resolve_codex_model("balanced", model_profile, agenv_home=agenv_home)
        runner_toml = render_codex_role_toml(
            name="agenv-runner",
            description=(
                "Reusable agenv bootloader subagent that reads a run-scoped BOOT*.md "
                "and executes strictly inside its isolated workspace and <pkg>::<role> contract."
            ),
            developer_instructions=_CODEX_RUNNER_INSTRUCTIONS,
            model=model,
            model_reasoning_effort=effort,
            allowed_tools=["file_read", "file_write", "search", "shell_exec"],
            readonly=False,
            isolate_parent_context=True,
        )
        runner_path = root / ".codex" / "agents" / "agenv-runner.toml"
        write_redacted_text(runner_path, runner_toml)
        written.append(runner_path)

        runner_ro_toml = render_codex_role_toml(
            name="agenv-runner-ro",
            description=(
                "Reusable read-only agenv bootloader subagent for readonly: true roles "
                "(reviewer, triage, localizer, auditor); shell_tool = false — coordinator "
                "must inline BOOT-<role>.md and target file excerpts into spawn_agent."
            ),
            developer_instructions=_CODEX_RUNNER_RO_INSTRUCTIONS,
            model=model,
            model_reasoning_effort=effort,
            allowed_tools=["file_read", "search"],
            readonly=True,
            isolate_parent_context=True,
        )
        runner_ro_path = root / ".codex" / "agents" / "agenv-runner-ro.toml"
        write_redacted_text(runner_ro_path, runner_ro_toml)
        written.append(runner_ro_path)

    written.append(upsert_agents_md_block(root))
    return written


CODEX_VALID_SANDBOX_MODES: frozenset[str] = frozenset(
    {"read-only", "workspace-write", "danger-full-access"}
)
CODEX_VALID_APPROVAL_POLICIES: frozenset[str] = frozenset(
    {"untrusted", "on-failure", "on-request", "never"}
)


def render_codex_multi_agent_config(
    *,
    trusted_paths: list[Path | str] | None = None,
    multi_agent_v2: bool = False,
    max_threads: int = 4,
    max_depth: int = 1,
) -> str:
    """Render Codex ``$CODEX_HOME/config.toml`` snippet enabling native multi-agent delegation.

    - Sets ``[agents]`` bounds (``max_threads``, ``max_depth``).
    - Optionally enables ``[features] multi_agent_v2 = true`` (in Codex >= 0.175.0,
      ``multi_agent`` v1 / ``multi_agent_v1`` is already enabled by default).
    - Marks each path in ``trusted_paths`` as ``trust_level = "trusted"`` so
      ``codex exec`` discovers project-local ``.codex/agents/*.toml`` and
      ``.codex/config.toml`` without interactive prompts.
    """
    if max_threads < 1:
        raise RecipeValidationError(f"Codex max_threads must be >= 1, got {max_threads}")
    if max_depth < 1:
        raise RecipeValidationError(f"Codex max_depth must be >= 1, got {max_depth}")

    lines: list[str] = [
        "[agents]",
        f"max_threads = {int(max_threads)}",
        f"max_depth = {int(max_depth)}",
    ]

    if multi_agent_v2:
        lines.extend(["", "[features]", "multi_agent_v2 = true"])

    seen_trusted: set[str] = set()
    for raw_path in trusted_paths or []:
        if isinstance(raw_path, str) and not raw_path.strip():
            continue
        abs_str = str(Path(raw_path).expanduser().resolve())
        if abs_str in seen_trusted:
            continue
        seen_trusted.add(abs_str)
        lines.extend(
            [
                "",
                f"[projects.{toml_basic_string(abs_str)}]",
                'trust_level = "trusted"',
            ]
        )

    rendered = "\n".join(lines).rstrip() + "\n"
    tomllib.loads(rendered)
    return rendered


def build_codex_exec_command(
    *,
    prompt: str | None = None,
    codex_bin: str = "codex",
    sandbox_mode: str = "workspace-write",
    approval_policy: str = "never",
    ephemeral: bool = True,
    json_output: bool = True,
    trust: bool = False,
    enable_features: list[str] | None = None,
    model: str | None = None,
) -> list[str]:
    """Construct ``codex exec`` argv with explicit sandbox, approval, and feature flags."""
    if sandbox_mode not in CODEX_VALID_SANDBOX_MODES:
        valid = ", ".join(sorted(CODEX_VALID_SANDBOX_MODES))
        raise RecipeValidationError(
            f"Invalid codex sandbox_mode {sandbox_mode!r} (expected one of: {valid})"
        )
    if approval_policy not in CODEX_VALID_APPROVAL_POLICIES:
        valid = ", ".join(sorted(CODEX_VALID_APPROVAL_POLICIES))
        raise RecipeValidationError(
            f"Invalid codex approval_policy {approval_policy!r} (expected one of: {valid})"
        )

    argv: list[str] = [
        codex_bin,
        "exec",
        "--sandbox",
        sandbox_mode,
        "-c",
        f"approval_policy={toml_basic_string(approval_policy)}",
    ]
    if model is not None:
        if not model.strip():
            raise RecipeValidationError("codex model override cannot be blank")
        argv.extend(["--model", model.strip()])
    for feat in enable_features or []:
        clean_feat = feat.strip()
        if clean_feat:
            argv.extend(["--enable", clean_feat])
    if trust:
        argv.append("--trust")
    if ephemeral:
        argv.append("--ephemeral")
    if json_output:
        argv.append("--json")
    if prompt is not None:
        argv.append(prompt)
    return argv


class CodexAdapter(HarnessAdapter):
    """Compile agenv recipes into OpenAI Codex CLI native subagent TOML definitions."""

    harness: HarnessName = "codex"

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

        mcp_config_path: Path | None = None
        if recipe.mcp:
            mcp_servers = build_mcp_server_entries(
                recipe,
                run_state,
                shims_dir=shims_dir,
                store_dir=store_dir,
            )
            mcp_config_path, manifest, created_new = merge_codex_mcp_config(
                target_root,
                run_dir,
                mcp_servers,
                run_id=run_state.run_id,
                workspace_dir=run_state.workspace_dir,
                env_passthrough=list(recipe.runtime.env_passthrough),
            )
            artifacts.mcp_restore_manifests[str(mcp_config_path)] = manifest
            if created_new:
                artifacts.mcp_configs.append(mcp_config_path)

        agents_dir = target_root / ".codex" / "agents"
        for role, explicit_role in roles:
            agent_name = format_agent_name(recipe, role, explicit_role=explicit_role)
            description = role.description.strip() or recipe.agent.description.strip()
            tier = role.model_tier or recipe.harness.model_tier
            model, effort = resolve_codex_model(
                tier,
                run_state.model_profile,
                agenv_home=run_dir.parent.parent,
            )

            body = build_system_prompt_body(
                recipe=recipe,
                role=role,
                run_state=run_state,
                recipe_dir=recipe_dir,
                store_dir=store_dir,
                shims_dir=shims_dir,
                mcp_config_path=mcp_config_path,
            )

            role_toml = render_codex_role_toml(
                name=agent_name,
                description=description,
                developer_instructions=body,
                model=model,
                model_reasoning_effort=effort,
                allowed_tools=list(role.allowed_tools),
                readonly=role.readonly,
                isolate_parent_context=recipe.harness.isolate_parent_context,
            )
            role_path = agents_dir / f"{agent_name}.toml"
            write_redacted_text(role_path, role_toml)
            artifacts.generated_files.append(role_path)
            artifacts.agent_names.append(agent_name)

            skill_files = _materialize_codex_role_skills(
                recipe=recipe,
                role=role,
                target_root=target_root,
                recipe_dir=recipe_dir,
                store_dir=store_dir,
            )
            artifacts.generated_files.extend(skill_files)

        return artifacts
