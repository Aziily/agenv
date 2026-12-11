"""Unit, snapshot, and contract tests for harness adapters and bootloader."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agenv.adapters import (
    LEGAL_AGY_MODELS,
    LEGAL_AGY_TOOLS,
    AntigravityAdapter,
    ClaudeCodeAdapter,
    CodexAdapter,
    DshAdapter,
    get_adapter,
    map_agy_tools,
    map_claude_tools,
    resolve_model,
    resolve_prompt_source,
    restore_agy_mcp_config,
    restore_mcp_config,
)
from agenv.adapters.base import merge_mcp_json_config
from agenv.bootloader import init_harness, render_boot_md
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
from tests.helpers.adapters import make_run_state as _make_run_state


def _extract_frontmatter(markdown: str) -> str:
    assert markdown.startswith("---\n"), f"Missing opening frontmatter delimiter:\n{markdown}"
    end_idx = markdown.index("\n---\n", 4)
    return markdown[4:end_idx]


def test_resolve_prompt_source_all_schemes(tmp_path: Path) -> None:
    recipe_dir = tmp_path / "recipe"
    (recipe_dir / "prompts").mkdir(parents=True)
    (recipe_dir / "prompts" / "worker.md").write_text("LOCAL_WORKER_PROMPT\n", encoding="utf-8")

    store_dir = tmp_path / "store"
    (store_dir / "goal" / "templates").mkdir(parents=True)
    (store_dir / "goal" / "templates" / "BRIEF.md").write_text(
        "UPSTREAM_BRIEF_CONTENT\n",
        encoding="utf-8",
    )

    assert (
        resolve_prompt_source("local://prompts/worker.md", recipe_dir=recipe_dir, store_dir=None)
        == "LOCAL_WORKER_PROMPT\n"
    )
    assert (
        resolve_prompt_source(
            "upstream://goal/templates/BRIEF.md",
            recipe_dir=recipe_dir,
            store_dir=store_dir,
        )
        == "UPSTREAM_BRIEF_CONTENT\n"
    )
    assert (
        resolve_prompt_source(
            "inline://Refactor calculator cleanly.",
            recipe_dir=recipe_dir,
            store_dir=None,
        )
        == "Refactor calculator cleanly."
    )

    with pytest.raises(RecipeValidationError, match="Local prompt file not found"):
        resolve_prompt_source("local://prompts/missing.md", recipe_dir=recipe_dir, store_dir=None)

    with pytest.raises(RecipeValidationError, match="requires an installed upstream store_dir"):
        resolve_prompt_source(
            "upstream://goal/templates/BRIEF.md",
            recipe_dir=recipe_dir,
            store_dir=None,
        )

    with pytest.raises(RecipeValidationError, match="Upstream prompt file not found"):
        resolve_prompt_source("upstream://missing.md", recipe_dir=recipe_dir, store_dir=store_dir)

    with pytest.raises(RecipeValidationError, match="escapes recipe_dir"):
        resolve_prompt_source("local://../outside.md", recipe_dir=recipe_dir, store_dir=None)

    with pytest.raises(RecipeValidationError, match="Unsupported prompt_source scheme"):
        resolve_prompt_source("prompts/worker.md", recipe_dir=recipe_dir, store_dir=None)


def test_resolve_model_profiles() -> None:
    assert resolve_model("fast", "claude", "deepseek-test") == "deepseek-flash"
    assert resolve_model("balanced", "claude", "deepseek-test") == "deepseek-flash"
    assert resolve_model("strong", "claude", "deepseek-test") == "deepseek-v4-pro"

    assert resolve_model("fast", "claude", "default") == "haiku"
    assert resolve_model("balanced", "claude", "default") == "sonnet"
    assert resolve_model("strong", "claude", "default") == "opus"

    for profile in ("default", "deepseek-test"):
        for tier in ("fast", "balanced", "strong"):
            resolved = resolve_model(tier, "agy", profile)
            assert resolved in LEGAL_AGY_MODELS

    assert resolve_model("fast", "agy", "deepseek-test") == "flash"
    assert resolve_model("balanced", "agy", "deepseek-test") == "flash"
    assert resolve_model("strong", "agy", "deepseek-test") == "pro"
    assert resolve_model("balanced", "agy", "default") == "inherit"

    assert resolve_model("fast", "codex", "default") == "gpt-5.4-mini"
    assert resolve_model("balanced", "codex", "default") == "gpt-5.4"
    assert resolve_model("strong", "codex", "deepseek-test") == "deepseek-v4-pro"

    assert resolve_model("fast", "dsh", "default") == "deepseek-flash"
    assert resolve_model("balanced", "dsh", "deepseek-test") == "deepseek-flash"
    assert resolve_model("strong", "dsh", "deepseek-test") == "deepseek-v4-pro"

    with pytest.raises(RecipeValidationError, match="Unknown model_profile"):
        resolve_model("fast", "claude", "nonexistent-profile")


def test_get_adapter_factory() -> None:
    assert isinstance(get_adapter("claude"), ClaudeCodeAdapter)
    assert isinstance(get_adapter("agy"), AntigravityAdapter)
    assert isinstance(get_adapter("codex"), CodexAdapter)
    assert isinstance(get_adapter("dsh"), DshAdapter)
    with pytest.raises(RecipeValidationError, match="Unsupported harness"):
        get_adapter("nonexistent")  # type: ignore[arg-type]


def test_claude_adapter_multi_phase_deepseek_and_mcp(tmp_path: Path, monkeypatch) -> None:
    fake_secret = "sk-deepseeksecret1234567890"
    monkeypatch.setenv("DEEPSEEK_API_KEY", fake_secret)

    state, target_repo, recipe_dir, run_dir = _make_run_state(
        tmp_path,
        run_id="run-rba",
        agent_name="researchboost",
        model_profile="deepseek-test",
        readonly_paths=["bench/"],
        hidden_paths=["formulator_notes/"],
    )
    (recipe_dir / "prompts").mkdir()
    (recipe_dir / "prompts" / "formulator.md").write_text(
        f"Build bench and numerics. Never print {fake_secret}.\n",
        encoding="utf-8",
    )
    (recipe_dir / "prompts" / "optimizer.md").write_text(
        "Optimize training step while respecting frozen judge.\n",
        encoding="utf-8",
    )

    shims_dir = tmp_path / "shims"
    shims_dir.mkdir()
    shim_bin = shims_dir / "nanolize"
    shim_bin.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")

    recipe = Recipe(
        agent=AgentMeta(
            name="researchboost",
            description="Training acceleration agent",
            integration_mode="multi_phase_subagent",
        ),
        isolation=IsolationSpec(
            readonly_paths=["numerics/"],
            hidden_paths=[".secret_cache"],
        ),
        fidelity=FidelitySpec(
            hash_protected_globs=["bench/**/*.py", "numerics/**/*.py"],
            verify_command="python3 bench/bench.py check --final",
        ),
        harness=HarnessSpec(
            capabilities=["file_read", "file_write", "search", "shell_exec", "mcp"],
            model_tier="balanced",
            max_turns=25,
        ),
        mcp=[
            McpServerSpec(
                name="nanolize",
                command="nanolize",
                args=["serve", "--workspace", "{workspace_dir}"],
                env={"TOKEN": fake_secret, "RUN_ID": "{run_id}"},
            )
        ],
        roles=[
            RoleSpec(
                id="formulator",
                description="Phase 1 benchmark formulator",
                prompt_source="local://prompts/formulator.md",
                readonly=False,
                allowed_tools=["file_read", "file_write", "search", "shell_exec", "mcp"],
                phase=1,
                model_tier="strong",
                max_turns=18,
            ),
            RoleSpec(
                id="optimizer",
                description="Phase 2 code optimizer",
                prompt_source="local://prompts/optimizer.md",
                readonly=True,
                allowed_tools=["file_read", "file_write", "search", "shell_exec"],
                phase=2,
                model_tier="fast",
                max_turns=30,
            ),
        ],
    )

    adapter = ClaudeCodeAdapter()

    # Phase 1 only
    art_p1 = adapter.mount(
        recipe,
        state,
        target_repo,
        recipe_dir,
        store_dir=None,
        shims_dir=shims_dir,
        phase=1,
    )
    assert art_p1.agent_names == ["agenv-researchboost-formulator"]
    assert len(art_p1.generated_files) == 1
    p1_file = target_repo / ".claude" / "agents" / "agenv-researchboost-formulator.md"
    assert art_p1.generated_files == [p1_file]
    assert p1_file.is_file()

    p1_text = p1_file.read_text(encoding="utf-8")
    p1_fm = _extract_frontmatter(p1_text)
    assert "name: agenv-researchboost-formulator" in p1_fm
    assert "model: deepseek-v4-pro" in p1_fm
    assert "maxTurns: 18" in p1_fm
    assert "tools: Read, Edit, Write, Glob, Grep, Bash, mcp__nanolize__*" in p1_fm
    assert state.workspace_dir in p1_text
    assert f"agenv exec {state.run_id}" in p1_text
    assert "`bench/`" in p1_text and "`numerics/`" in p1_text
    assert "`formulator_notes/`" in p1_text and "`.secret_cache`" in p1_text
    assert fake_secret not in p1_text
    assert "[REDACTED]" in p1_text

    # Run-scoped MCP config generated & redacted
    mcp_path = run_dir / "mcp.json"
    assert art_p1.mcp_configs == [mcp_path]
    mcp_doc = json.loads(mcp_path.read_text(encoding="utf-8"))
    assert mcp_doc["mcpServers"]["nanolize"]["command"] == str(shim_bin)
    assert mcp_doc["mcpServers"]["nanolize"]["args"] == [
        "serve",
        "--workspace",
        state.workspace_dir,
    ]
    assert mcp_doc["mcpServers"]["nanolize"]["env"]["RUN_ID"] == state.run_id
    assert fake_secret not in mcp_path.read_text(encoding="utf-8")

    # Phase 2 only (strong vs fast + readonly role strips Edit/Write!)
    art_p2 = adapter.mount(
        recipe,
        state,
        target_repo,
        recipe_dir,
        store_dir=None,
        shims_dir=shims_dir,
        phase=2,
    )
    assert art_p2.agent_names == ["agenv-researchboost-optimizer"]
    p2_file = target_repo / ".claude" / "agents" / "agenv-researchboost-optimizer.md"
    p2_fm = _extract_frontmatter(p2_file.read_text(encoding="utf-8"))
    assert "model: deepseek-flash" in p2_fm
    assert "maxTurns: 30" in p2_fm
    assert "tools: Read, Glob, Grep, Bash" in p2_fm
    assert "Edit" not in p2_fm
    assert "Write" not in p2_fm

    with pytest.raises(RecipeValidationError, match="No roles defined for phase 9"):
        adapter.mount(recipe, state, target_repo, recipe_dir, phase=9)


def test_claude_adapter_synthesizes_default_role_when_roles_empty(tmp_path: Path) -> None:
    state, target_repo, recipe_dir, _ = _make_run_state(
        tmp_path,
        agent_name="simple-tool",
        model_profile="default",
    )
    recipe = Recipe(
        agent=AgentMeta(name="simple-tool", description="Simple single-agent recipe"),
        harness=HarnessSpec(
            capabilities=["file_read", "search"],
            model_tier="balanced",
            max_turns=10,
        ),
    )

    art = ClaudeCodeAdapter().mount(recipe, state, target_repo, recipe_dir)
    assert art.agent_names == ["agenv-simple-tool"]
    expected = target_repo / ".claude" / "agents" / "agenv-simple-tool.md"
    assert art.generated_files == [expected]
    fm = _extract_frontmatter(expected.read_text(encoding="utf-8"))
    assert "name: agenv-simple-tool" in fm
    assert "model: sonnet" in fm
    assert "tools: Read, Glob, Grep" in fm
    assert "maxTurns: 10" in fm


def test_agy_adapter_calibration_and_legal_tools(tmp_path: Path) -> None:
    state, target_repo, recipe_dir, _ = _make_run_state(
        tmp_path,
        run_id="run-smoke",
        agent_name="smoke-refactor",
        model_profile="deepseek-test",
    )
    recipe = Recipe(
        agent=AgentMeta(name="smoke-refactor", description="Fast smoke refactor agent"),
        isolation=IsolationSpec(
            readonly_paths=["tests/test_contract.py"],
            hidden_paths=[".agenv_secret_notes"],
        ),
        harness=HarnessSpec(model_tier="fast", max_turns=12),
        roles=[
            RoleSpec(
                id="worker",
                prompt_source="inline://Refactor pkg/calculator.py cleanly.",
                readonly=False,
                allowed_tools=["file_read", "file_write", "search", "shell_exec"],
            )
        ],
    )

    art = AntigravityAdapter().mount(recipe, state, target_repo, recipe_dir)
    assert art.agent_names == ["agenv-smoke-refactor-worker"]
    agent_file = target_repo / ".agents" / "agents" / "agenv-smoke-refactor-worker" / "agent.md"
    assert art.generated_files == [agent_file]
    assert agent_file.is_file()

    content = agent_file.read_text(encoding="utf-8")
    fm = _extract_frontmatter(content)

    # Critical calibration invariants for agy
    assert "view_file" not in content
    assert "name: agenv-smoke-refactor-worker" in fm
    assert "subagent: true" in fm
    assert "mainAgent: false" in fm
    assert "model: flash" in fm
    assert "commandExecutionPolicy: sandbox" in fm
    assert "skills: []" in fm

    emitted_tools = map_agy_tools(["file_read", "file_write", "search", "shell_exec"])
    assert emitted_tools == ["read_file", "edit_file", "write_file", "run_command", "send_message"]
    assert set(emitted_tools).issubset(LEGAL_AGY_TOOLS)
    assert "view_file" not in emitted_tools
    for tool in emitted_tools:
        assert f"  - {tool}" in fm

    # Readonly role omits edit_file and write_file, still includes send_message
    ro_tools = map_agy_tools(["file_read", "file_write"], readonly=True)
    assert ro_tools == ["read_file", "send_message"]
    assert map_claude_tools(["file_read", "file_write"], readonly=True) == ["Read"]

    # Readonly role with ["file_read", "search"] (no shell_exec) MUST NOT leak run_command
    ro_search_tools = map_agy_tools(["file_read", "search"], readonly=True)
    assert ro_search_tools == ["read_file", "send_message"]
    assert "run_command" not in ro_search_tools
    assert "edit_file" not in ro_search_tools
    assert "write_file" not in ro_search_tools

    # Readonly role with ["file_read", "file_write", "search"] also strips write & run_command
    ro_fw_search = map_agy_tools(["file_read", "file_write", "search"], readonly=True)
    assert ro_fw_search == ["read_file", "send_message"]

    # Readonly role explicitly granting shell_exec gets read_file + run_command, no edit/write
    ro_shell_tools = map_agy_tools(["file_read", "shell_exec", "search"], readonly=True)
    assert ro_shell_tools == ["read_file", "run_command", "send_message"]
    assert "edit_file" not in ro_shell_tools
    assert "write_file" not in ro_shell_tools

    # Verify full AntigravityAdapter.mount strips run_command for readonly role without shell_exec
    ro_recipe = Recipe(
        agent=AgentMeta(name="audit-ro", description="Read-only search auditor"),
        harness=HarnessSpec(model_tier="fast", max_turns=10),
        roles=[
            RoleSpec(
                id="auditor",
                prompt_source="inline://Audit files read-only.",
                readonly=True,
                allowed_tools=["file_read", "search"],
            )
        ],
    )
    ro_art = AntigravityAdapter().mount(ro_recipe, state, target_repo, recipe_dir)
    ro_agent_file = target_repo / ".agents" / "agents" / "agenv-audit-ro-auditor" / "agent.md"
    assert ro_art.generated_files == [ro_agent_file]
    ro_fm = _extract_frontmatter(ro_agent_file.read_text(encoding="utf-8"))
    assert "  - read_file" in ro_fm
    assert "  - send_message" in ro_fm
    assert "run_command" not in ro_fm
    assert "edit_file" not in ro_fm
    assert "write_file" not in ro_fm


def test_agy_adapter_mcp_merge_preserves_existing_user_config(tmp_path: Path) -> None:
    state, target_repo, recipe_dir, run_dir = _make_run_state(
        tmp_path,
        run_id="run-mcp-agy",
        agent_name="nanolize",
        model_profile="default",
    )
    # Pre-existing user .agents/mcp_config.json
    mcp_path = target_repo / ".agents" / "mcp_config.json"
    mcp_path.parent.mkdir(parents=True, exist_ok=True)
    user_config = {
        "mcpServers": {
            "user-custom-server": {
                "command": "/usr/local/bin/user-mcp",
                "args": ["--serve"],
            }
        }
    }
    mcp_path.write_text(json.dumps(user_config, indent=2), encoding="utf-8")

    recipe = Recipe(
        agent=AgentMeta(
            name="nanolize",
            description="MCP orchestrated codebase compaction",
            integration_mode="mcp_orchestrated",
        ),
        mcp=[
            McpServerSpec(
                name="nanolize",
                command="nanolize",
                args=["plugin-serve", "--expected-version", "1.0"],
            )
        ],
    )

    art = AntigravityAdapter().mount(recipe, state, target_repo, recipe_dir)
    # Must NOT list pre-existing user config in mcp_configs (prevents destructive unlink!)
    assert mcp_path not in art.mcp_configs
    assert str(mcp_path) in art.mcp_restore_manifests

    merged = json.loads(mcp_path.read_text(encoding="utf-8"))
    assert "user-custom-server" in merged["mcpServers"]
    assert "nanolize" in merged["mcpServers"]

    # Also embedded in agent.md frontmatter
    agent_file = target_repo / ".agents" / "agents" / "agenv-nanolize" / "agent.md"
    fm = _extract_frontmatter(agent_file.read_text(encoding="utf-8"))
    assert "mcpServers:" in fm
    assert "  nanolize:" in fm
    assert "view_file" not in fm

    # Restoring via manifest removes only nanolize and preserves user-custom-server
    restore_file = run_dir / "agy_mcp_restore.json"
    assert restore_file.is_file()
    assert restore_agy_mcp_config(restore_file) is True
    restored = json.loads(mcp_path.read_text(encoding="utf-8"))
    assert restored == user_config


def test_agy_adapter_mcp_new_config_cleanup(tmp_path: Path) -> None:
    state, target_repo, recipe_dir, _ = _make_run_state(
        tmp_path,
        run_id="run-mcp-new",
        agent_name="nanolize",
        model_profile="default",
    )
    recipe = Recipe(
        agent=AgentMeta(name="nanolize", description="MCP server recipe"),
        mcp=[McpServerSpec(name="nanolize", command="nanolize", args=["serve"])],
    )

    art = AntigravityAdapter().mount(recipe, state, target_repo, recipe_dir)
    mcp_path = target_repo / ".agents" / "mcp_config.json"
    assert mcp_path.is_file()
    assert art.mcp_configs == [mcp_path]

    manifest = art.mcp_restore_manifests[str(mcp_path)]
    assert manifest["existed"] is False
    assert restore_agy_mcp_config(manifest) is True
    assert not mcp_path.exists()


def test_bootloader_init_harness_and_render_boot_md(tmp_path: Path, monkeypatch) -> None:
    fake_home = tmp_path / "isolated-home"
    fake_home.mkdir()
    monkeypatch.setenv("HOME", str(fake_home))

    fake_secret = "sk-antigravitysecret987654321"
    monkeypatch.setenv("DEEPSEEK_API_KEY", fake_secret)

    target_root = tmp_path / "project"
    target_root.mkdir()

    created = init_harness(
        target_root,
        ["claude", "agy"],
        bootloader=True,
        model_profile="deepseek-test",
    )

    # Zero global pollution invariant
    assert not (fake_home / ".claude").exists()
    assert not (fake_home / ".gemini").exists()

    claude_skill = target_root / ".claude" / "skills" / "agenv" / "SKILL.md"
    claude_runner = target_root / ".claude" / "agents" / "agenv-runner.md"
    claude_runner_ro = target_root / ".claude" / "agents" / "agenv-runner-ro.md"
    agy_skill = target_root / ".agents" / "skills" / "agenv" / "SKILL.md"
    agy_runner = target_root / ".agents" / "agents" / "agenv-runner" / "agent.md"
    agy_runner_ro = target_root / ".agents" / "agents" / "agenv-runner-ro" / "agent.md"

    assert created["claude"] == [
        str(claude_skill.resolve()),
        str(claude_runner.resolve()),
        str(claude_runner_ro.resolve()),
    ]
    assert created["agy"] == [
        str(agy_skill.resolve()),
        str(agy_runner.resolve()),
        str(agy_runner_ro.resolve()),
    ]

    for skill_file in (claude_skill, agy_skill):
        skill_text = skill_file.read_text(encoding="utf-8")
        word_count = len(skill_text.split())
        assert word_count < 200, f"Skill too verbose ({word_count} words): {skill_file}"
        assert "agenv-runner" in skill_text
        assert "agenv-runner-ro" in skill_text
        assert "BOOT.md" in skill_text

    claude_runner_text = claude_runner.read_text(encoding="utf-8")
    claude_fm = _extract_frontmatter(claude_runner_text)
    assert "name: agenv-runner" in claude_fm
    assert "tools: Read, Edit, Write, Glob, Grep, Bash" in claude_fm
    assert "model: deepseek-flash" in claude_fm
    assert "BOOT.md" in claude_runner_text

    claude_ro_text = claude_runner_ro.read_text(encoding="utf-8")
    claude_ro_fm = _extract_frontmatter(claude_ro_text)
    assert "name: agenv-runner-ro" in claude_ro_fm
    assert "tools: Read, Glob, Grep, Bash" in claude_ro_fm
    assert "Edit" not in claude_ro_fm
    assert "Write" not in claude_ro_fm
    assert "model: deepseek-flash" in claude_ro_fm
    assert "STRICT READ-ONLY CONTRACT" in claude_ro_text

    agy_runner_text = agy_runner.read_text(encoding="utf-8")
    agy_fm = _extract_frontmatter(agy_runner_text)
    assert "name: agenv-runner" in agy_fm
    assert "subagent: true" in agy_fm
    assert "mainAgent: false" in agy_fm
    assert "commandExecutionPolicy: sandbox" in agy_fm
    assert "skills: []" in agy_fm
    assert "model: flash" in agy_fm
    assert "view_file" not in agy_runner_text
    assert "  - send_message" in agy_fm
    assert "BOOT.md" in agy_runner_text

    agy_ro_text = agy_runner_ro.read_text(encoding="utf-8")
    agy_ro_fm = _extract_frontmatter(agy_ro_text)
    assert "name: agenv-runner-ro" in agy_ro_fm
    assert "  - read_file" in agy_ro_fm
    assert "  - run_command" in agy_ro_fm
    assert "  - send_message" in agy_ro_fm
    assert "edit_file" not in agy_ro_fm
    assert "write_file" not in agy_ro_fm
    assert "view_file" not in agy_ro_text
    assert "model: flash" in agy_ro_fm
    assert "STRICT READ-ONLY CONTRACT" in agy_ro_text

    # Also test bootloader=False skips both agenv-runner and agenv-runner-ro
    target_no_boot = tmp_path / "project-no-boot"
    target_no_boot.mkdir()
    created_no_boot = init_harness(target_no_boot, ["claude", "agy"], bootloader=False)
    assert len(created_no_boot["claude"]) == 1
    assert len(created_no_boot["agy"]) == 1
    assert not (target_no_boot / ".claude" / "agents" / "agenv-runner.md").exists()
    assert not (target_no_boot / ".claude" / "agents" / "agenv-runner-ro.md").exists()
    assert not (target_no_boot / ".agents" / "agents" / "agenv-runner" / "agent.md").exists()
    assert not (target_no_boot / ".agents" / "agents" / "agenv-runner-ro" / "agent.md").exists()

    # Test render_boot_md with secret redaction, phase filtering, and runner recommendation
    state, _, recipe_dir, run_dir = _make_run_state(
        tmp_path,
        run_id="run-boot-1",
        agent_name="smoke-refactor",
        readonly_paths=["tests/test_contract.py"],
        hidden_paths=[".agenv_secret_notes"],
    )
    (recipe_dir / "prompts").mkdir()
    (recipe_dir / "prompts" / "worker.md").write_text(
        f"Refactor cleanly. Secret leak test: {fake_secret}\n",
        encoding="utf-8",
    )
    shims_dir = tmp_path / "env-shims"
    shims_dir.mkdir()

    recipe = Recipe(
        agent=AgentMeta(name="smoke-refactor", description="Smoke test recipe"),
        runtime=RuntimeSpec(shims=["smoke-cli"]),
        isolation=IsolationSpec(
            readonly_paths=["tests/test_contract.py"],
            hidden_paths=[".agenv_secret_notes"],
        ),
        fidelity=FidelitySpec(
            hash_protected_globs=["tests/test_contract.py"],
            verify_command="python3 -m pytest -q tests/test_contract.py",
        ),
        roles=[
            RoleSpec(
                id="worker",
                prompt_source="local://prompts/worker.md",
                readonly=False,
                phase=1,
            ),
            RoleSpec(
                id="auditor",
                prompt_source="inline://PHASE2_ONLY_SENTINEL",
                readonly=True,
                phase=2,
            ),
        ],
    )

    boot_path = render_boot_md(
        recipe,
        state,
        recipe_dir=recipe_dir,
        store_dir=None,
        shims_dir=shims_dir,
        phase=1,
    )
    assert boot_path == run_dir / "BOOT.md"
    assert boot_path.is_file()

    boot_text = boot_path.read_text(encoding="utf-8")
    assert state.workspace_dir in boot_text
    assert str(shims_dir) in boot_text
    assert "`smoke-cli`" in boot_text
    assert "`tests/test_contract.py`" in boot_text
    assert "`.agenv_secret_notes`" in boot_text
    assert f"agenv exec {state.run_id}" in boot_text
    assert f"agenv verify {state.run_id} --json" in boot_text
    assert "python3 -m pytest -q tests/test_contract.py" in boot_text
    assert "PHASE2_ONLY_SENTINEL" not in boot_text
    assert "**Recommended Bootloader Subagent**: `agenv-runner`" in boot_text
    assert f"Read and edit files ONLY within `{state.workspace_dir}`" in boot_text
    assert fake_secret not in boot_text
    assert "[REDACTED]" in boot_text

    # Readonly role BOOT recommends agenv-runner-ro and uses strictly read-only inspection wording
    ro_boot_path = render_boot_md(
        recipe,
        state,
        recipe_dir=recipe_dir,
        store_dir=None,
        shims_dir=shims_dir,
        role_id="auditor",
    )
    ro_boot_text = ro_boot_path.read_text(encoding="utf-8")
    assert "**Recommended Bootloader Subagent**: `agenv-runner-ro`" in ro_boot_text
    assert "**Recommended Runner**: `agenv-runner-ro`" in ro_boot_text
    assert (
        f"Inspect files ONLY within `{state.workspace_dir}` (READ-ONLY — do NOT modify any files)"
        in ro_boot_text
    )
    assert "Read and edit files ONLY within" not in ro_boot_text
    assert "Bash-less runners (`dsh`/`codex` `agenv-runner-ro`)" in ro_boot_text
    assert "coordinator-inlined context" in ro_boot_text


def test_init_harness_all_four_harnesses_zero_pollution(tmp_path: Path, monkeypatch) -> None:
    fake_home = tmp_path / "isolated-home"
    fake_home.mkdir()
    monkeypatch.setenv("HOME", str(fake_home))

    target_root = tmp_path / "project-4h"
    target_root.mkdir()

    created = init_harness(
        target_root,
        ["claude", "agy", "codex", "dsh"],
        bootloader=True,
        model_profile="deepseek-test",
    )

    # Zero global pollution invariant across all 4 harnesses
    for hidden in (".claude", ".gemini", ".codex", ".dsh", ".agents"):
        assert not (fake_home / hidden).exists()

    assert set(created) == {"claude", "agy", "codex", "dsh"}
    skill_paths = [
        target_root / ".claude" / "skills" / "agenv" / "SKILL.md",
        target_root / ".agents" / "skills" / "agenv" / "SKILL.md",
        target_root / ".codex" / "skills" / "agenv" / "SKILL.md",
        target_root / ".dsh" / "skills" / "agenv" / "SKILL.md",
    ]
    for skill_path in skill_paths:
        assert skill_path.is_file()
        text = skill_path.read_text(encoding="utf-8")
        assert len(text.split()) < 200
        assert "agenv registry" in text
        assert "agenv derive" in text
        assert "agenv-runner" in text
        assert "agenv-runner-ro" in text

    assert (target_root / ".claude" / "agents" / "agenv-runner.md").is_file()
    assert (target_root / ".claude" / "agents" / "agenv-runner-ro.md").is_file()
    assert (target_root / ".agents" / "agents" / "agenv-runner" / "agent.md").is_file()
    assert (target_root / ".agents" / "agents" / "agenv-runner-ro" / "agent.md").is_file()
    assert (target_root / ".codex" / "agents" / "agenv-runner.toml").is_file()
    assert (target_root / ".codex" / "agents" / "agenv-runner-ro.toml").is_file()
    dsh_overlay = target_root / ".dsh" / "agenv-runner.yml"
    assert dsh_overlay.is_file()
    dsh_overlay_text = dsh_overlay.read_text(encoding="utf-8")
    assert "preset-agenv-runner-ro" in dsh_overlay_text
    agents_md_text = (target_root / "AGENTS.md").read_text(encoding="utf-8")
    assert agents_md_text.count("<!-- BEGIN agenv -->") == 1
    assert "agenv-runner-ro" in agents_md_text

    # bootloader=False omits both agenv-runner and agenv-runner-ro across all 4 harnesses
    no_boot = tmp_path / "project-no-boot-4h"
    no_boot.mkdir()
    init_harness(no_boot, ["claude", "agy", "codex", "dsh"], bootloader=False)
    assert not (no_boot / ".claude" / "agents" / "agenv-runner.md").exists()
    assert not (no_boot / ".claude" / "agents" / "agenv-runner-ro.md").exists()
    assert not (no_boot / ".agents" / "agents" / "agenv-runner" / "agent.md").exists()
    assert not (no_boot / ".agents" / "agents" / "agenv-runner-ro" / "agent.md").exists()
    assert not (no_boot / ".codex" / "agents" / "agenv-runner.toml").exists()
    assert not (no_boot / ".codex" / "agents" / "agenv-runner-ro.toml").exists()
    assert not (no_boot / ".dsh" / "agenv-runner.yml").exists()


def test_home_target_rejected_across_init_and_all_adapters(tmp_path: Path, monkeypatch) -> None:
    fake_home = tmp_path / "fake-home"
    fake_home.mkdir()
    monkeypatch.setenv("HOME", str(fake_home))

    with pytest.raises(RecipeValidationError, match="host home directory"):
        init_harness(fake_home, ["claude", "agy", "codex", "dsh"])

    state, _, recipe_dir, _ = _make_run_state(tmp_path, run_id="run-home-guard")
    recipe = Recipe(
        agent=AgentMeta(name="guard-test", description="Home guard check"),
    )
    for harness in ("claude", "agy", "codex", "dsh"):
        adapter = get_adapter(harness)  # type: ignore[arg-type]
        with pytest.raises(RecipeValidationError, match="host home directory"):
            adapter.mount(recipe, state, fake_home, recipe_dir)


def test_mcp_json_null_user_secret_preservation_and_multi_mount_idempotency(
    tmp_path: Path,
) -> None:
    # 1. Handles "mcpServers": null safely
    null_cfg = tmp_path / "null-mcp.json"
    null_manifest = tmp_path / "null-restore.json"
    null_cfg.write_text(json.dumps({"mcpServers": None}), encoding="utf-8")
    _, manifest_null, created_null = merge_mcp_json_config(
        null_cfg,
        null_manifest,
        {"agenv_srv": {"command": "srv", "args": []}},
    )
    assert created_null is False
    assert json.loads(null_cfg.read_text(encoding="utf-8"))["mcpServers"]["agenv_srv"] == {
        "command": "srv",
        "args": [],
    }
    assert restore_mcp_config(manifest_null) is True
    assert json.loads(null_cfg.read_text(encoding="utf-8"))["mcpServers"] == {}

    # 2. Preserves pre-existing user secrets verbatim & stays idempotent across repeated mounts
    user_secret = "sk-user-private-token-keep-intact-123456"
    agenv_leak = "sk-agenv-should-be-redacted-987654"
    cfg_path = tmp_path / ".agents" / "mcp_config.json"
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    original_doc = {
        "mcpServers": {
            "user_srv": {
                "command": "/usr/bin/user-mcp",
                "env": {"API_KEY": user_secret},
            },
            "shared_srv": {
                "command": "/usr/bin/old-shared",
                "env": {"TOKEN": user_secret},
            },
        }
    }
    cfg_path.write_text(json.dumps(original_doc, indent=2), encoding="utf-8")
    restore_path = tmp_path / "agy_restore.json"

    # First mount
    merge_mcp_json_config(
        cfg_path,
        restore_path,
        {
            "agenv_one": {"command": "one", "env": {"SECRET": agenv_leak}},
            "shared_srv": {"command": "agenv-shared-v1"},
        },
    )
    # Second mount (must NOT clobber original pre-mount snapshot in restore manifest!)
    _, manifest_final, created_new = merge_mcp_json_config(
        cfg_path,
        restore_path,
        {
            "agenv_two": {"command": "two"},
            "shared_srv": {"command": "agenv-shared-v2"},
        },
    )
    assert created_new is False
    merged_text = cfg_path.read_text(encoding="utf-8")
    assert user_secret in merged_text
    assert agenv_leak not in merged_text
    assert "[REDACTED" in merged_text

    # Unified restore_mcp_config reverts ALL agenv additions & restores original shared_srv
    assert restore_mcp_config(restore_path) is True
    restored_doc = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert restored_doc == original_doc
    assert manifest_final["format"] == "json"

    # 3. Unified restore_mcp_config also dispatches Codex TOML manifests
    state, target_repo, recipe_dir, run_dir = _make_run_state(
        tmp_path / "codex-restore",
        run_id="run-codex-restore",
    )
    recipe = Recipe(
        agent=AgentMeta(name="codex-mcp-test", description="Codex MCP restore test"),
        mcp=[McpServerSpec(name="test_mcp", command="echo", args=["ok"])],
    )
    art = CodexAdapter().mount(recipe, state, target_repo, recipe_dir)
    codex_cfg = target_repo / ".codex" / "config.toml"
    assert codex_cfg.is_file()
    codex_manifest = art.mcp_restore_manifests[str(codex_cfg)]
    assert codex_manifest["format"] == "toml"
    assert restore_mcp_config(codex_manifest) is True
    assert not codex_cfg.exists()


def test_merge_mcp_json_config_fails_closed_on_invalid_or_non_dict_json_and_writes_0600(
    tmp_path: Path,
) -> None:
    import stat

    # 1. Malformed non-empty JSON fails closed without clobbering user file
    bad_json_cfg = tmp_path / "bad.mcp.json"
    bad_manifest = tmp_path / "bad-restore.json"
    bad_json_cfg.write_text('{"mcpServers": {broken json', encoding="utf-8")
    with pytest.raises(RecipeValidationError, match="not valid JSON"):
        merge_mcp_json_config(bad_json_cfg, bad_manifest, {"srv": {"command": "echo", "args": []}})
    assert bad_json_cfg.read_text(encoding="utf-8") == '{"mcpServers": {broken json'
    assert not bad_manifest.exists()

    # 2. Valid non-dict JSON (e.g. list) fails closed without clobbering user file
    list_json_cfg = tmp_path / "list.mcp.json"
    list_manifest = tmp_path / "list-restore.json"
    list_json_cfg.write_text('["not", "an", "object"]\n', encoding="utf-8")
    with pytest.raises(RecipeValidationError, match="must be a JSON object"):
        merge_mcp_json_config(
            list_json_cfg, list_manifest, {"srv": {"command": "echo", "args": []}}
        )
    assert list_json_cfg.read_text(encoding="utf-8") == '["not", "an", "object"]\n'
    assert not list_manifest.exists()

    # 3. Empty/whitespace existing file succeeds and creates 0600 restore manifest
    empty_cfg = tmp_path / "empty.mcp.json"
    empty_manifest = tmp_path / "empty-restore.json"
    empty_cfg.write_text("   \n", encoding="utf-8")
    _, manifest, created_new = merge_mcp_json_config(
        empty_cfg, empty_manifest, {"srv": {"command": "echo", "args": []}}
    )
    assert created_new is False
    assert manifest["added_servers"] == ["srv"]
    assert stat.S_IMODE(empty_manifest.stat().st_mode) == 0o600

    # 4. Overwriting existing secret-bearing entry writes restore manifest with 0600 permissions
    secret_cfg = tmp_path / "secret.mcp.json"
    secret_manifest = tmp_path / "secret-restore.json"
    secret_cfg.write_text(
        json.dumps(
            {"mcpServers": {"shared": {"command": "orig", "env": {"TOKEN": "sk-user-keep-999999"}}}}
        ),
        encoding="utf-8",
    )
    merge_mcp_json_config(secret_cfg, secret_manifest, {"shared": {"command": "new", "args": []}})
    assert stat.S_IMODE(secret_manifest.stat().st_mode) == 0o600


def test_bootloader_materialize_role_skills_deduplicates_colliding_slugs(tmp_path: Path) -> None:
    state, _, recipe_dir, run_dir = _make_run_state(
        tmp_path,
        run_id="run-skill-dedupe",
        agent_name="skill-collision",
    )
    (recipe_dir / "group_a" / "audit").mkdir(parents=True)
    (recipe_dir / "group_b" / "audit").mkdir(parents=True)
    (recipe_dir / "group_c" / "audit").mkdir(parents=True)
    (recipe_dir / "group_a" / "audit" / "SKILL.md").write_text(
        "SKILL_ALPHA_BODY\n", encoding="utf-8"
    )
    (recipe_dir / "group_b" / "audit" / "SKILL.md").write_text(
        "SKILL_BETA_BODY\n", encoding="utf-8"
    )
    (recipe_dir / "group_c" / "audit" / "SKILL.md").write_text(
        "SKILL_GAMMA_BODY\n", encoding="utf-8"
    )

    recipe = Recipe(
        agent=AgentMeta(name="skill-collision", description="Skill slug collision test"),
        roles=[
            RoleSpec(
                id="auditor",
                prompt_source="inline://Audit everything.",
                skill_sources=[
                    "local://group_a/audit/SKILL.md",
                    "local://group_b/audit/SKILL.md",
                    "local://group_c/audit/SKILL.md",
                ],
                readonly=True,
            )
        ],
    )

    boot_path = render_boot_md(
        recipe,
        state,
        recipe_dir=recipe_dir,
        role_id="auditor",
    )
    skills_role_dir = run_dir / "skills" / "auditor"
    s1 = skills_role_dir / "audit" / "SKILL.md"
    s2 = skills_role_dir / "audit-2" / "SKILL.md"
    s3 = skills_role_dir / "audit-3" / "SKILL.md"
    assert s1.is_file() and s1.read_text(encoding="utf-8").strip() == "SKILL_ALPHA_BODY"
    assert s2.is_file() and s2.read_text(encoding="utf-8").strip() == "SKILL_BETA_BODY"
    assert s3.is_file() and s3.read_text(encoding="utf-8").strip() == "SKILL_GAMMA_BODY"

    boot_text = boot_path.read_text(encoding="utf-8")
    assert str(s1) in boot_text
    assert str(s2) in boot_text
    assert str(s3) in boot_text

