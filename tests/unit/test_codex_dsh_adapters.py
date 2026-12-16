"""Unit, schema, MCP merge/restore, and CLI tests for Codex and DeepSeek Harness (dsh) adapters."""

from __future__ import annotations

import os
import re
import stat
import subprocess
import tomllib
from pathlib import Path

import pytest

from agenv.adapters.codex import (
    CODEX_MAX_SKILL_NAME_LEN,
    CodexAdapter,
    merge_codex_mcp_config,
    render_codex_bootloader_files,
    render_codex_role_toml,
    resolve_codex_model,
    restore_codex_mcp_config,
)
from agenv.adapters.dsh import (
    DSH_PROVIDER_ID,
    DSH_SKILL_NAME_RE,
    DshAdapter,
    build_dsh_headless_command,
    map_dsh_tool_plugins,
    render_dsh_bootloader_files,
    resolve_dsh_model,
)
from agenv.errors import RecipeValidationError
from agenv.schema import (
    AgentMeta,
    FidelitySpec,
    HarnessSpec,
    IsolationSpec,
    McpServerSpec,
    Recipe,
    RoleSpec,
    RuntimeSpec,
)
from tests.helpers.adapters import make_run_state
from tests.helpers.env import CODEX_LOCAL_BIN as CODEX_LOCAL
from tests.helpers.env import DSH_LOCAL_BIN as DSH_LOCAL
from tests.helpers.env import parse_dsh_yaml_if_available


def _make_run_state(
    tmp_path: Path,
    *,
    run_id: str = "run-001",
    agent_name: str = "demo-agent",
    model_profile: str = "deepseek-test",
    readonly_paths: list[str] | None = None,
    hidden_paths: list[str] | None = None,
):
    return make_run_state(
        tmp_path,
        run_id=run_id,
        agent_name=agent_name,
        harness=["claude"],
        model_profile=model_profile,
        readonly_paths=readonly_paths,
        hidden_paths=hidden_paths,
    )


def _make_multi_role_recipe(recipe_dir: Path) -> Recipe:
    prompts_dir = recipe_dir / "prompts"
    prompts_dir.mkdir(parents=True, exist_ok=True)
    (prompts_dir / "worker.md").write_text(
        'Refactor cleanly. Avoid """triple quotes""" and raw \\path\\escapes and trailing "',
        encoding="utf-8",
    )
    (prompts_dir / "auditor.md").write_text(
        "Audit the workspace in strict read-only mode.",
        encoding="utf-8",
    )
    skills_dir = recipe_dir / "skills"
    skills_dir.mkdir(parents=True, exist_ok=True)
    (skills_dir / "perf_card.md").write_text(
        "---\nname: perf-card\ndescription: Performance checklist for inner loops.\n---\n\n"
        "# Performance Checklist\n\nProfile before optimizing.\n",
        encoding="utf-8",
    )

    return Recipe(
        agent=AgentMeta(
            name="demo-agent",
            version="0.2.0",
            description="Demo specialized agent with writer and readonly auditor roles.",
            upstream_repo="https://github.com/example/demo-agent",
            upstream_ref="0123456789abcdef0123456789abcdef01234567",
            integration_mode="hybrid",
        ),
        runtime=RuntimeSpec(
            shims=["demo-cli"],
            env_passthrough=["DEEPSEEK_API_KEY", "OPENAI_API_KEY"],
        ),
        isolation=IsolationSpec(
            readonly_paths=["bench/"],
            hidden_paths=[".secret/"],
        ),
        fidelity=FidelitySpec(
            hash_protected_globs=["bench/**"],
        ),
        harness=HarnessSpec(
            capabilities=["file_read", "file_write", "search", "shell_exec", "mcp"],
            isolate_parent_context=True,
            model_tier="balanced",
        ),
        mcp=[
            McpServerSpec(
                name="demo_mcp",
                command="demo-cli",
                args=["serve", "--workspace", "{workspace_dir}"],
                env={"PYTHONUNBUFFERED": "1"},
            )
        ],
        roles=[
            RoleSpec(
                id="worker",
                description="Editable implementation worker.",
                prompt_source="local://prompts/worker.md",
                skill_sources=["local://skills/perf_card.md"],
                readonly=False,
                allowed_tools=["file_read", "file_write", "search", "shell_exec", "mcp"],
                model_tier="strong",
                phase=1,
            ),
            RoleSpec(
                id="auditor",
                description="Strict read-only security auditor.",
                prompt_source="local://prompts/auditor.md",
                readonly=True,
                allowed_tools=["file_read", "file_write", "search", "shell_exec"],
                model_tier="fast",
                phase=1,
            ),
        ],
    )


def _extract_frontmatter_dict(markdown: str) -> dict[str, str]:
    match = re.match(r"^---\n(.*?)\n---\n", markdown, re.DOTALL)
    assert match is not None, f"Missing YAML frontmatter:\n{markdown}"
    parsed: dict[str, str] = {}
    for line in match.group(1).splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            val = v.strip()
            if (val.startswith('"') and val.endswith('"')) or (
                val.startswith("'") and val.endswith("'")
            ):
                val = val[1:-1]
            parsed[k.strip()] = val
    return parsed


# ---------------------------------------------------------------------------
# CodexAdapter tests
# ---------------------------------------------------------------------------


def test_codex_model_profiles() -> None:
    assert resolve_codex_model("fast", "default") == ("gpt-5.4-mini", "low")
    assert resolve_codex_model("balanced", "default") == ("gpt-5.4", "medium")
    assert resolve_codex_model("strong", "default") == ("gpt-5.4", "high")

    assert resolve_codex_model("fast", "deepseek-test") == ("deepseek-flash", "low")
    assert resolve_codex_model("balanced", "deepseek-test") == ("deepseek-flash", "medium")
    assert resolve_codex_model("strong", "deepseek-test") == ("deepseek-v4-pro", "high")

    with pytest.raises(RecipeValidationError, match="Unknown model_profile"):
        resolve_codex_model("balanced", "unknown-profile")


def test_codex_role_toml_escaping_and_forbidden_keys() -> None:
    raw_instructions = (
        'Line 1 with """triple quotes"""\n'
        'Line 2 with \\backslashes\\ and "quotes"\n'
        'Line 3 ending with quote"'
    )
    rendered = render_codex_role_toml(
        name="agenv-escape-test",
        description="Tests TOML escaping & security invariants.",
        developer_instructions=raw_instructions,
        model="gpt-5.4",
        model_reasoning_effort="high",
        allowed_tools=["file_read", "search"],
        readonly=True,
        isolate_parent_context=True,
    )
    parsed = tomllib.loads(rendered)
    assert parsed["name"] == "agenv-escape-test"
    assert parsed["description"] == "Tests TOML escaping & security invariants."
    assert parsed["model"] == "gpt-5.4"
    assert parsed["model_reasoning_effort"] == "high"
    assert parsed["developer_instructions"].strip() == raw_instructions
    assert parsed["skills"]["include_instructions"] is False
    assert parsed["features"]["shell_tool"] is False
    assert parsed["features"]["apps"] is False
    assert parsed["features"]["plugins"] is False
    assert parsed["features"]["memory_tool"] is False

    # Codex strips/ignores these in role TOMLs; adapter must never emit them.
    for forbidden in ("sandbox_mode", "approval_policy", "mcp_servers", "model_provider"):
        assert forbidden not in parsed


def test_codex_adapter_mount_roles_skills_and_mcp(tmp_path: Path) -> None:
    state, target_repo, recipe_dir, run_dir = _make_run_state(
        tmp_path,
        model_profile="default",
    )
    shims_dir = tmp_path / "shims"
    shims_dir.mkdir()
    demo_shim = shims_dir / "demo-cli"
    demo_shim.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")

    recipe = _make_multi_role_recipe(recipe_dir)
    adapter = CodexAdapter()
    artifacts = adapter.mount(
        recipe,
        state,
        target_repo,
        recipe_dir,
        shims_dir=shims_dir,
    )

    assert artifacts.agent_names == ["agenv-demo-agent-worker", "agenv-demo-agent-auditor"]

    worker_toml_path = target_repo / ".codex" / "agents" / "agenv-demo-agent-worker.toml"
    auditor_toml_path = target_repo / ".codex" / "agents" / "agenv-demo-agent-auditor.toml"
    assert worker_toml_path.is_file()
    assert auditor_toml_path.is_file()

    worker_cfg = tomllib.loads(worker_toml_path.read_text(encoding="utf-8"))
    assert worker_cfg["name"] == "agenv-demo-agent-worker"
    assert worker_cfg["model"] == "gpt-5.4"
    assert worker_cfg["model_reasoning_effort"] == "high"
    assert worker_cfg["skills"]["include_instructions"] is False
    assert "shell_tool" not in worker_cfg.get("features", {})
    assert '"""triple quotes"""' in worker_cfg["developer_instructions"]
    assert state.workspace_dir in worker_cfg["developer_instructions"]

    auditor_cfg = tomllib.loads(auditor_toml_path.read_text(encoding="utf-8"))
    assert auditor_cfg["name"] == "agenv-demo-agent-auditor"
    assert auditor_cfg["model"] == "gpt-5.4-mini"
    assert auditor_cfg["model_reasoning_effort"] == "low"
    assert auditor_cfg["features"]["shell_tool"] is False
    for forbidden in ("sandbox_mode", "approval_policy", "mcp_servers"):
        assert forbidden not in auditor_cfg

    # Verify materialized Codex skill under .codex/skills/<slug>/SKILL.md
    skill_files = [p for p in artifacts.generated_files if p.name == "SKILL.md"]
    assert len(skill_files) == 1
    skill_text = skill_files[0].read_text(encoding="utf-8")
    fm = _extract_frontmatter_dict(skill_text)
    assert len(fm["name"]) <= CODEX_MAX_SKILL_NAME_LEN
    assert fm["description"] == "Performance checklist for inner loops."
    assert "# Performance Checklist" in skill_text
    assert skill_text.count("---") == 2  # No duplicate frontmatter!

    # Verify project .codex/config.toml MCP server block
    config_toml = target_repo / ".codex" / "config.toml"
    assert config_toml.is_file()
    parsed_cfg = tomllib.loads(config_toml.read_text(encoding="utf-8"))
    srv = parsed_cfg["mcp_servers"]["demo_mcp"]
    assert srv["command"] == str(demo_shim)
    assert srv["args"] == ["serve", "--workspace", state.workspace_dir]
    assert srv["cwd"] == state.workspace_dir
    assert srv["env_vars"] == ["DEEPSEEK_API_KEY", "OPENAI_API_KEY"]
    assert srv["env"] == {"PYTHONUNBUFFERED": "1"}
    assert srv["enabled"] is True

    # Cleanup restore should delete freshly created .codex/config.toml
    assert restore_codex_mcp_config(run_dir / "codex_mcp_restore.json") is True
    assert not config_toml.exists()


def test_codex_mcp_merge_and_restore_preserves_user_config_and_secrets(tmp_path: Path) -> None:
    target_repo = tmp_path / "repo"
    run_dir = tmp_path / "run-002"
    run_dir.mkdir(parents=True)
    codex_dir = target_repo / ".codex"
    codex_dir.mkdir(parents=True)

    user_secret = "sk-user-existing-secret-token-99999"
    original_toml = (
        "# User top-level comment\n"
        'model = "gpt-5.4"\n\n'
        "[mcp_servers.user_keep]\n"
        'command = "user-mcp"\n'
        'args = ["--port", "9000"]\n\n'
        "[mcp_servers.user_keep.env]\n"
        f'USER_API_KEY = "{user_secret}"\n\n'
        "[mcp_servers.shared_srv]\n"
        'command = "old-shared"\n'
        'args = ["--old"]\n'
    )
    config_path = codex_dir / "config.toml"
    config_path.write_text(original_toml, encoding="utf-8")

    merged_path, manifest, created_new = merge_codex_mcp_config(
        target_repo,
        run_dir,
        {
            "agenv_new": {
                "command": "/opt/shims/new-mcp",
                "args": ["serve"],
                "env": {"MODE": "isolated"},
            },
            "shared_srv": {
                "command": "/opt/shims/shared-new",
                "args": ["--agenv"],
            },
        },
        run_id="run-002",
        workspace_dir="/tmp/ws",
        env_passthrough=["DEEPSEEK_API_KEY"],
    )

    assert created_new is False
    assert merged_path == config_path
    merged_text = config_path.read_text(encoding="utf-8")
    assert "# User top-level comment" in merged_text
    assert user_secret in merged_text  # Never clobbers user's pre-existing secrets!

    parsed_merged = tomllib.loads(merged_text)
    assert parsed_merged["mcp_servers"]["user_keep"]["env"]["USER_API_KEY"] == user_secret
    assert parsed_merged["mcp_servers"]["agenv_new"]["command"] == "/opt/shims/new-mcp"
    assert parsed_merged["mcp_servers"]["shared_srv"]["command"] == "/opt/shims/shared-new"

    # Simulate user adding another table during the run; restore must keep it!
    with config_path.open("a", encoding="utf-8") as fh:
        fh.write('\n[mcp_servers.added_during_run]\ncommand = "later-mcp"\n')

    assert restore_codex_mcp_config(manifest) is True
    restored_text = config_path.read_text(encoding="utf-8")
    parsed_restored = tomllib.loads(restored_text)
    assert "agenv_new" not in parsed_restored["mcp_servers"]
    assert parsed_restored["mcp_servers"]["user_keep"]["env"]["USER_API_KEY"] == user_secret
    assert parsed_restored["mcp_servers"]["shared_srv"]["command"] == "old-shared"
    assert parsed_restored["mcp_servers"]["added_during_run"]["command"] == "later-mcp"
    assert "# User top-level comment" in restored_text

    # Secret-bearing backup file must be created with strict 0600 permissions
    backup_path = Path(manifest["previous_sections_backup"])
    assert backup_path.is_file()
    assert stat.S_IMODE(backup_path.stat().st_mode) == 0o600


def test_codex_mcp_merge_and_restore_preserves_array_of_tables_headers(tmp_path: Path) -> None:
    target_repo = tmp_path / "repo-aot"
    run_dir = tmp_path / "run-aot"
    run_dir.mkdir(parents=True)
    codex_dir = target_repo / ".codex"
    codex_dir.mkdir(parents=True)

    original_toml = (
        'model = "gpt-5.4"\n\n'
        "[mcp_servers.shared_srv]\n"
        'command = "orig-shared"\n'
        'args = ["--orig"]\n\n'
        "[[rules]]\n"
        'pattern = "pytest*"\n'
        'decision = "allow"\n\n'
        "[[rules]] # second array-of-tables entry\n"
        'pattern = "rm -rf *"\n'
        'decision = "forbid"\n'
    )
    config_path = codex_dir / "config.toml"
    config_path.write_text(original_toml, encoding="utf-8")

    _, manifest, created_new = merge_codex_mcp_config(
        target_repo,
        run_dir,
        {
            "shared_srv": {"command": "/opt/shims/new-shared", "args": ["--new"]},
            "agenv_added": {"command": "/opt/shims/added", "args": ["serve"]},
        },
        run_id="run-aot",
        workspace_dir="/tmp/ws",
    )
    assert created_new is False

    # User [[rules]] array-of-tables immediately following overwritten [mcp_servers.shared_srv]
    # MUST survive merge intact (never swallowed into shared_srv extraction).
    merged_parsed = tomllib.loads(config_path.read_text(encoding="utf-8"))
    assert merged_parsed["rules"] == [
        {"pattern": "pytest*", "decision": "allow"},
        {"pattern": "rm -rf *", "decision": "forbid"},
    ]
    assert merged_parsed["mcp_servers"]["shared_srv"]["command"] == "/opt/shims/new-shared"
    assert merged_parsed["mcp_servers"]["agenv_added"]["command"] == "/opt/shims/added"

    # Also verify [[...]] placed after an agenv-added server survives marker-less restore extraction
    with config_path.open("a", encoding="utf-8") as fh:
        fh.write('\n[[custom_hooks]]\nevent = "post_tool"\n')
    altered_manifest = dict(manifest)
    altered_manifest["begin_marker"] = ""
    altered_manifest["end_marker"] = ""
    assert restore_codex_mcp_config(altered_manifest) is True

    restored_parsed = tomllib.loads(config_path.read_text(encoding="utf-8"))
    assert "agenv_added" not in restored_parsed["mcp_servers"]
    assert restored_parsed["mcp_servers"]["shared_srv"]["command"] == "orig-shared"
    assert restored_parsed["rules"] == [
        {"pattern": "pytest*", "decision": "allow"},
        {"pattern": "rm -rf *", "decision": "forbid"},
    ]
    assert restored_parsed["custom_hooks"] == [{"event": "post_tool"}]


def test_codex_bootloader_files_and_idempotent_agents_md(tmp_path: Path) -> None:
    agents_md = tmp_path / "AGENTS.md"
    agents_md.write_text("# Existing Repo Instructions\n\nKeep this intact.\n", encoding="utf-8")

    files = render_codex_bootloader_files(tmp_path, model_profile="default")
    assert len(files) == 4

    skill_path = tmp_path / ".codex" / "skills" / "agenv" / "SKILL.md"
    runner_path = tmp_path / ".codex" / "agents" / "agenv-runner.toml"
    runner_ro_path = tmp_path / ".codex" / "agents" / "agenv-runner-ro.toml"
    assert skill_path.is_file()
    assert runner_path.is_file()
    assert runner_ro_path.is_file()

    runner_cfg = tomllib.loads(runner_path.read_text(encoding="utf-8"))
    assert runner_cfg["name"] == "agenv-runner"
    assert runner_cfg["model"] == "gpt-5.4"
    assert runner_cfg["model_reasoning_effort"] == "medium"
    assert runner_cfg["skills"]["include_instructions"] is False
    assert "shell_tool" not in runner_cfg.get("features", {})
    assert "BOOT*.md" in runner_cfg["developer_instructions"]

    runner_ro_cfg = tomllib.loads(runner_ro_path.read_text(encoding="utf-8"))
    assert runner_ro_cfg["name"] == "agenv-runner-ro"
    assert runner_ro_cfg["model"] == "gpt-5.4"
    assert runner_ro_cfg["model_reasoning_effort"] == "medium"
    assert runner_ro_cfg["skills"]["include_instructions"] is False
    assert runner_ro_cfg["features"]["shell_tool"] is False
    ro_instr = runner_ro_cfg["developer_instructions"]
    assert "STRICT READ-ONLY CONTRACT" in ro_instr
    assert "shell_tool = false" in ro_instr
    assert "read_file" in ro_instr
    assert "spawn_agent" in ro_instr
    assert "inline" in ro_instr.lower()
    assert "Read the `BOOT.md` / `BOOT-<role>.md` file path" not in ro_instr

    skill_text = skill_path.read_text(encoding="utf-8")
    assert "shell_tool = true" in skill_text
    assert "shell_tool = false" in skill_text
    assert "boot_doc_path" in skill_text
    assert "BOOT-<role>.md" in skill_text
    assert "spawn_agent" in skill_text
    assert "inline" in skill_text.lower()

    md_after_first = agents_md.read_text(encoding="utf-8")
    assert "Keep this intact." in md_after_first
    assert md_after_first.count("<!-- BEGIN agenv -->") == 1
    assert "agenv-runner-ro" in md_after_first
    assert "shell_tool = true" in md_after_first
    assert "shell_tool = false" in md_after_first
    assert "spawn_agent" in md_after_first
    assert "inline" in md_after_first.lower()
    assert "improver" not in md_after_first
    assert "<!-- BEGIN agenv:codex -->" in md_after_first
    assert "DeepSeek Harness" not in md_after_first

    # Idempotent second run and multi-harness coexistence (codex -> dsh preserves BOTH).
    render_codex_bootloader_files(tmp_path, model_profile="default")
    render_dsh_bootloader_files(tmp_path, model_profile="default")
    md_after_repeat = agents_md.read_text(encoding="utf-8")
    assert "Keep this intact." in md_after_repeat
    assert md_after_repeat.count("<!-- BEGIN agenv -->") == 1
    assert md_after_repeat.count("<!-- BEGIN agenv:codex -->") == 1
    assert md_after_repeat.count("<!-- BEGIN agenv:dsh -->") == 1
    assert "spawn_agent" in md_after_repeat
    assert "shell_tool = false" in md_after_repeat
    assert "DeepSeek Harness" in md_after_repeat
    assert ".dsh/agenv-runner.yml" in md_after_repeat
    assert "improver" not in md_after_repeat

    # Reverse order (dsh -> codex) in a fresh directory also preserves BOTH sections cleanly.
    rev_dir = tmp_path / "reverse-order"
    rev_dir.mkdir()
    render_dsh_bootloader_files(rev_dir, model_profile="default")
    dsh_only = (rev_dir / "AGENTS.md").read_text(encoding="utf-8")
    assert dsh_only.count("<!-- BEGIN agenv -->") == 1
    assert dsh_only.count("<!-- BEGIN agenv:dsh -->") == 1
    assert "<!-- BEGIN agenv:codex -->" not in dsh_only
    assert "spawn_agent" not in dsh_only
    assert "shell_tool = false" not in dsh_only

    render_codex_bootloader_files(rev_dir, model_profile="default")
    render_dsh_bootloader_files(rev_dir, model_profile="default")
    rev_both = (rev_dir / "AGENTS.md").read_text(encoding="utf-8")
    assert rev_both.count("<!-- BEGIN agenv -->") == 1
    assert rev_both.count("<!-- BEGIN agenv:dsh -->") == 1
    assert rev_both.count("<!-- BEGIN agenv:codex -->") == 1
    assert "DeepSeek Harness" in rev_both
    assert ".dsh/agenv-runner.yml" in rev_both
    assert "spawn_agent" in rev_both
    assert "shell_tool = false" in rev_both
    assert "improver" not in rev_both


# ---------------------------------------------------------------------------
# DshAdapter tests
# ---------------------------------------------------------------------------


def test_dsh_model_profiles() -> None:
    for profile in ("default", "deepseek-test"):
        assert resolve_dsh_model("fast", profile) == (DSH_PROVIDER_ID, "deepseek-flash")
        assert resolve_dsh_model("balanced", profile) == (DSH_PROVIDER_ID, "deepseek-flash")
        assert resolve_dsh_model("strong", profile) == (DSH_PROVIDER_ID, "deepseek-v4-pro")

    with pytest.raises(RecipeValidationError, match="Unknown model_profile"):
        resolve_dsh_model("balanced", "bad-profile")


def test_dsh_tool_plugins_readonly_stripping() -> None:
    writable = map_dsh_tool_plugins(
        ["file_read", "file_write", "search", "shell_exec"],
        readonly=False,
    )
    writable_by_name = {p["name"]: p for p in writable}
    assert set(writable_by_name) == {
        "@deepseek-ai/dsh-tool-fs",
        "@deepseek-ai/dsh-tool-fs-search",
        "@deepseek-ai/dsh-tool-bash",
    }
    assert writable_by_name["@deepseek-ai/dsh-tool-fs"]["config"]["write"] is True
    assert writable_by_name["@deepseek-ai/dsh-tool-fs"]["config"]["edit"] is True

    readonly = map_dsh_tool_plugins(
        ["file_read", "file_write", "search", "shell_exec"],
        readonly=True,
    )
    readonly_by_name = {p["name"]: p for p in readonly}
    assert "@deepseek-ai/dsh-tool-bash" not in readonly_by_name
    assert readonly_by_name["@deepseek-ai/dsh-tool-fs"]["config"]["read"] is True
    assert readonly_by_name["@deepseek-ai/dsh-tool-fs"]["config"]["write"] is False
    assert readonly_by_name["@deepseek-ai/dsh-tool-fs"]["config"]["edit"] is False
    assert "@deepseek-ai/dsh-tool-fs-search" in readonly_by_name


def _parse_yaml_with_node24(yaml_text: str) -> object:
    """Validate Cordis YAML (including !!js tags) using dsh's bundled js-yaml via Node 24."""
    parsed = parse_dsh_yaml_if_available(yaml_text)
    if parsed is None:
        pytest.skip("Isolated Node 24 / js-yaml not installed")
    return parsed


def test_dsh_adapter_mount_overlay_presets_mcp_and_skills(tmp_path: Path) -> None:
    state, target_repo, recipe_dir, run_dir = _make_run_state(
        tmp_path,
        model_profile="deepseek-test",
    )
    shims_dir = tmp_path / "shims"
    shims_dir.mkdir()
    demo_shim = shims_dir / "demo-cli"
    demo_shim.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")

    recipe = _make_multi_role_recipe(recipe_dir)
    adapter = DshAdapter()
    artifacts = adapter.mount(
        recipe,
        state,
        target_repo,
        recipe_dir,
        shims_dir=shims_dir,
    )

    assert artifacts.agent_names == ["agenv-demo-agent-worker", "agenv-demo-agent-auditor"]

    # Check project-local skills under .dsh/skills/<agent_name>/SKILL.md
    for agent_name in artifacts.agent_names:
        assert DSH_SKILL_NAME_RE.match(agent_name)
        skill_path = target_repo / ".dsh" / "skills" / agent_name / "SKILL.md"
        assert skill_path.is_file()
        fm = _extract_frontmatter_dict(skill_path.read_text(encoding="utf-8"))
        assert fm["name"] == agent_name
        assert fm["description"]

    # Check run-scoped Cordis overlay YAML
    overlay_path = run_dir / "dsh-overlay.yml"
    assert overlay_path.is_file()
    assert overlay_path in artifacts.mcp_configs
    overlay_text = overlay_path.read_text(encoding="utf-8")
    assert "sk-" not in overlay_text  # Zero plaintext secrets on disk

    parsed = _parse_yaml_with_node24(overlay_text)
    assert isinstance(parsed, list)
    assert len(parsed) == 3

    insert_rows = parsed[0]["insert"]
    rows_by_id = {row["id"]: row for row in insert_rows}

    # Verify MCP client row with dynamic !!js env passthrough
    mcp_row = rows_by_id["mcp-agenv-demo-mcp"]
    assert mcp_row["name"] == "@deepseek-ai/dsh-mcp-client"
    assert mcp_row["config"]["serverName"] == "demo_mcp"
    assert mcp_row["config"]["transport"] == "stdio"
    assert mcp_row["config"]["command"] == str(demo_shim)
    assert mcp_row["config"]["args"] == ["serve", "--workspace", state.workspace_dir]
    assert mcp_row["config"]["env"]["PYTHONUNBUFFERED"] == "1"
    assert mcp_row["config"]["env"]["DEEPSEEK_API_KEY"] == {
        "__js": "process.env.DEEPSEEK_API_KEY ?? ''"
    }

    # Verify worker preset (writable + bash)
    worker_preset = rows_by_id["preset-agenv-demo-agent-worker"]
    assert worker_preset["name"] == "@deepseek-ai/dsh-agent-preset"
    assert worker_preset["config"]["id"] == "agenv-demo-agent-worker"
    worker_plugins = {p["name"]: p for p in worker_preset["config"]["plugins"]}
    assert worker_plugins["@deepseek-ai/dsh-persona"]["config"]["complete"] is True
    assert worker_plugins["@deepseek-ai/dsh-persona"]["config"]["includeRuntimeContext"] is False
    assert "@deepseek-ai/dsh-tool-bash" in worker_plugins
    assert worker_plugins["@deepseek-ai/dsh-tool-fs"]["config"]["write"] is True

    # Verify auditor preset (readonly -> no bash, write/edit disabled)
    auditor_preset = rows_by_id["preset-agenv-demo-agent-auditor"]
    auditor_plugins = {p["name"]: p for p in auditor_preset["config"]["plugins"]}
    assert "@deepseek-ai/dsh-tool-bash" not in auditor_plugins
    assert auditor_plugins["@deepseek-ai/dsh-tool-fs"]["config"]["write"] is False
    assert auditor_plugins["@deepseek-ai/dsh-tool-fs"]["config"]["edit"] is False

    # Verify tool-subagent wiring & agent-default-model
    subagent_patch = parsed[1]
    assert subagent_patch["id"] == "tool-subagent"
    assert subagent_patch["config"]["provider"] == "spawn"
    assert subagent_patch["config"]["allowedAgentPresets"] == [
        "agenv-demo-agent-worker",
        "agenv-demo-agent-auditor",
    ]
    assert parsed[2]["id"] == "agent-default-model"
    assert parsed[2]["config"] == {
        "provider": "deepseek-official",
        "model": "deepseek-flash",
    }

    # Verify the real dsh CLI accepts the generated multi-role + MCP Cordis overlay!
    if DSH_LOCAL.is_file():
        env = os.environ.copy()
        env["DSH_HOME"] = str(tmp_path / "isolated-dsh-home")
        env["DSH_AGENTS_HOME"] = str(tmp_path / "isolated-dsh-agents")
        proc = subprocess.run(
            [str(DSH_LOCAL), "headless", "--patch", str(overlay_path), "--dump-config"],
            env=env,
            text=True,
            capture_output=True,
            check=True,
            timeout=30,
        )
        assert "preset-agenv-demo-agent-worker" in proc.stdout
        assert "preset-agenv-demo-agent-auditor" in proc.stdout
        assert "mcp-agenv-demo-mcp" in proc.stdout


def test_dsh_headless_command_ordering_and_validation(tmp_path: Path) -> None:
    overlay = tmp_path / "dsh-overlay.yml"
    extra = tmp_path / "extra.yml"
    ws = tmp_path / "workspace"

    cmd = build_dsh_headless_command(
        overlay_path=overlay,
        prompt="Run tests",
        dsh_bin=str(DSH_LOCAL),
        permission_mode="workspace-write",
        approval_policy="never",
        add_dirs=[ws],
        extra_patches=[extra],
        json_output=True,
        session_id="session-abc",
    )
    assert cmd[:6] == [
        str(DSH_LOCAL),
        "headless",
        "--patch",
        str(overlay),
        "--patch",
        str(extra),
    ]
    # Launcher --patch flags MUST precede all headless app flags.
    last_patch_idx = max(i for i, tok in enumerate(cmd) if tok == "--patch")
    first_app_flag_idx = cmd.index("--permission-mode")
    assert last_patch_idx < first_app_flag_idx
    assert "--approval-policy" in cmd
    assert "--add-dir" in cmd
    assert "--json" in cmd
    assert "--session-id" in cmd
    assert cmd[-1] == "Run tests"

    with pytest.raises(RecipeValidationError, match="absolute directory path"):
        build_dsh_headless_command(overlay_path=overlay, add_dirs=["relative/dir"])

    with pytest.raises(RecipeValidationError, match="Invalid dsh approval_policy"):
        build_dsh_headless_command(overlay_path=overlay, approval_policy="invalid")


def test_dsh_bootloader_files_and_dump_config_validation(tmp_path: Path) -> None:
    files = render_dsh_bootloader_files(tmp_path, model_profile="deepseek-test")
    assert len(files) == 3

    skill_path = tmp_path / ".dsh" / "skills" / "agenv" / "SKILL.md"
    overlay_path = tmp_path / ".dsh" / "agenv-runner.yml"
    agents_md = tmp_path / "AGENTS.md"
    assert skill_path.is_file()
    assert overlay_path.is_file()
    assert agents_md.is_file()

    dsh_agents_text = agents_md.read_text(encoding="utf-8")
    assert dsh_agents_text.count("<!-- BEGIN agenv -->") == 1
    assert "DeepSeek Harness" in dsh_agents_text
    assert ".dsh/agenv-runner.yml" in dsh_agents_text
    assert "agenv-runner-ro" in dsh_agents_text
    assert "@deepseek-ai/dsh-tool-fs" in dsh_agents_text
    assert "spawn_agent" not in dsh_agents_text
    assert "shell_tool = false" not in dsh_agents_text
    assert "shell_tool = true" not in dsh_agents_text
    assert "improver" not in dsh_agents_text

    parsed = _parse_yaml_with_node24(overlay_path.read_text(encoding="utf-8"))
    assert isinstance(parsed, list)
    insert_rows = {row["id"]: row for row in parsed[0]["insert"]}
    assert "preset-agenv-runner" in insert_rows
    assert "preset-agenv-runner-ro" in insert_rows
    assert parsed[1]["config"]["allowedAgentPresets"] == ["agenv-runner", "agenv-runner-ro"]

    ro_preset = insert_rows["preset-agenv-runner-ro"]
    assert ro_preset["config"]["id"] == "agenv-runner-ro"
    ro_plugins = {p["name"]: p for p in ro_preset["config"]["plugins"]}
    assert "@deepseek-ai/dsh-tool-bash" not in ro_plugins
    assert ro_plugins["@deepseek-ai/dsh-tool-fs"]["config"]["read"] is True
    assert ro_plugins["@deepseek-ai/dsh-tool-fs"]["config"]["write"] is False
    assert ro_plugins["@deepseek-ai/dsh-tool-fs"]["config"]["edit"] is False
    assert "@deepseek-ai/dsh-tool-fs-search" in ro_plugins

    # Real dsh CLI composition verification (--dump-config) in isolated DSH_HOME!
    if DSH_LOCAL.is_file():
        env = os.environ.copy()
        env["DSH_HOME"] = str(tmp_path / "isolated-dsh-home")
        env["DSH_AGENTS_HOME"] = str(tmp_path / "isolated-dsh-agents")
        proc = subprocess.run(
            [str(DSH_LOCAL), "headless", "--patch", str(overlay_path), "--dump-config"],
            env=env,
            text=True,
            capture_output=True,
            check=True,
            timeout=30,
        )
        assert "preset-agenv-runner" in proc.stdout
        assert "preset-agenv-runner-ro" in proc.stdout
        assert "agenv-runner-ro" in proc.stdout


# ---------------------------------------------------------------------------
# Isolated local CLI smoke checks
# ---------------------------------------------------------------------------


def test_isolated_codex_and_dsh_local_clis_version(tmp_path: Path) -> None:
    if not (CODEX_LOCAL.is_file() and DSH_LOCAL.is_file()):
        pytest.skip("Isolated codex-local or dsh-local launchers not installed")

    env = os.environ.copy()
    env["CODEX_HOME"] = str(tmp_path / "codex-home")
    env["DSH_HOME"] = str(tmp_path / "dsh-home")
    env["DSH_AGENTS_HOME"] = str(tmp_path / "dsh-agents")

    codex_proc = subprocess.run(
        [str(CODEX_LOCAL), "--version"],
        env=env,
        text=True,
        capture_output=True,
        check=True,
        timeout=30,
    )
    assert re.search(r"\b\d+\.\d+\.\d+", codex_proc.stdout), codex_proc.stdout

    dsh_proc = subprocess.run(
        [str(DSH_LOCAL), "--version"],
        env=env,
        text=True,
        capture_output=True,
        check=True,
        timeout=30,
    )
    assert re.search(r"\b\d+\.\d+\.\d+", dsh_proc.stdout), dsh_proc.stdout
