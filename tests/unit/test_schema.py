"""Unit tests for agenv.toml Schema v1 Pydantic models and recipe path resolution."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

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
    load_recipe,
    resolve_recipe_path,
)
from tests.helpers.env import REPO_ROOT

SMOKE_RECIPE_TOML = REPO_ROOT / "tests" / "fixtures" / "recipes" / "smoke-refactor" / "agenv.toml"
CODER_RECIPE_TOML = REPO_ROOT / "recipes" / "coder" / "agenv.toml"
VALID_SHA40 = "7924214e0b423096f5aa33aa61e98450fb0cdc4a"


def test_load_smoke_refactor_recipe_by_name_and_path() -> None:
    fixtures_recipes_dir = SMOKE_RECIPE_TOML.parents[1]
    recipe_by_name, resolved_by_name = load_recipe(
        "smoke-refactor", recipes_dir=fixtures_recipes_dir
    )
    recipe_by_path, resolved_by_path = load_recipe(SMOKE_RECIPE_TOML)

    assert resolved_by_name == SMOKE_RECIPE_TOML.resolve()
    assert resolved_by_path == SMOKE_RECIPE_TOML.resolve()
    assert recipe_by_name == recipe_by_path

    assert recipe_by_name.schema_version == "1.0"
    assert recipe_by_name.agent.name == "smoke-refactor"
    assert recipe_by_name.agent.integration_mode == "native_subagent"

    assert recipe_by_name.runtime.python == ">=3.11"
    assert recipe_by_name.runtime.system_bins == ["git"]
    assert recipe_by_name.runtime.install_steps == []
    assert recipe_by_name.runtime.env_passthrough == []

    assert recipe_by_name.isolation.workspace_mode == "git-worktree"
    assert recipe_by_name.isolation.sandbox == "native"
    assert recipe_by_name.isolation.readonly_paths == ["tests/test_contract.py"]
    assert recipe_by_name.isolation.hidden_paths == [".agenv_secret_notes"]

    assert recipe_by_name.fidelity.hash_protected_globs == ["tests/test_contract.py"]
    assert recipe_by_name.fidelity.verify_command == "python3 -m pytest -q tests/test_contract.py"
    assert recipe_by_name.fidelity.preserve_roles is True

    assert recipe_by_name.harness.capabilities == [
        "file_read",
        "file_write",
        "shell_exec",
        "search",
    ]
    assert recipe_by_name.harness.isolate_parent_context is True
    assert recipe_by_name.harness.model_tier == "fast"
    assert recipe_by_name.harness.max_turns == 12

    assert len(recipe_by_name.roles) == 1
    role = recipe_by_name.roles[0]
    assert role.id == "worker"
    assert role.prompt_source == "local://prompts/worker.md"
    assert role.readonly is False
    assert role.allowed_tools == ["file_read", "file_write", "shell_exec", "search"]

    worker_prompt = resolved_by_name.parent / "prompts" / "worker.md"
    assert worker_prompt.is_file()
    prompt_text = worker_prompt.read_text(encoding="utf-8")
    assert "pkg/calculator.py" in prompt_text
    assert "pkg/formatter.py" in prompt_text
    assert "tests/test_contract.py" in prompt_text


@pytest.mark.parametrize(
    "remote_url",
    [
        "https://github.com/NVlabs/nanolize",
        "http://example.invalid/org/repo.git",
        "git@github.com:DAGroup-PKU/ResearchBoost-Agent.git",
    ],
)
def test_remote_upstream_repo_requires_40_char_sha(remote_url: str) -> None:
    valid = AgentMeta(
        name="pinned-agent",
        description="Remote repo pinned to exact commit SHA",
        upstream_repo=remote_url,
        upstream_ref=VALID_SHA40,
    )
    assert valid.upstream_ref == VALID_SHA40

    # Uppercase hex is also valid 40-char SHA.
    valid_upper = AgentMeta(
        name="pinned-agent-upper",
        description="Uppercase SHA",
        upstream_repo=remote_url,
        upstream_ref=VALID_SHA40.upper(),
    )
    assert valid_upper.upstream_ref == VALID_SHA40.upper()


@pytest.mark.parametrize(
    "bad_ref",
    [
        "",
        "main",
        "v1.0.0",
        VALID_SHA40[:-1],  # 39 chars
        VALID_SHA40 + "a",  # 41 chars
        "z" * 40,  # non-hex 40 chars
    ],
)
def test_remote_upstream_repo_rejects_unpinned_ref(bad_ref: str) -> None:
    with pytest.raises(ValidationError, match="40-char commit SHA"):
        AgentMeta(
            name="unpinned-agent",
            description="Must fail without 40-char SHA",
            upstream_repo="https://github.com/org/repo",
            upstream_ref=bad_ref,
        )


def test_local_or_empty_upstream_repo_does_not_require_sha() -> None:
    meta_empty = AgentMeta(name="local-only", description="No upstream")
    assert meta_empty.upstream_repo == ""
    assert meta_empty.upstream_ref == ""

    meta_local = AgentMeta(
        name="local-git",
        description="Local path upstream",
        upstream_repo="/tmp/local-upstream-repo",
        upstream_ref="main",
    )
    assert meta_local.upstream_ref == "main"


@pytest.mark.parametrize(
    "bad_name",
    [
        "",
        "Uppercase",
        "-leading-hyphen",
        "_leading_underscore",
        "has space",
        "has/slash",
        "has.dot",
        "a" * 65,
    ],
)
def test_rejects_invalid_agent_name(bad_name: str) -> None:
    with pytest.raises(ValidationError, match="Invalid agent name"):
        AgentMeta(name=bad_name, description="Invalid name")


@pytest.mark.parametrize("good_name", ["a", "0agent", "smoke-refactor", "rba_v2", "a" * 64])
def test_accepts_valid_agent_name(good_name: str) -> None:
    meta = AgentMeta(name=good_name, description="Valid name")
    assert meta.name == good_name


def test_rejects_duplicate_and_invalid_role_ids() -> None:
    with pytest.raises(ValidationError, match="Duplicate role id"):
        Recipe(
            agent=AgentMeta(name="dup-roles", description="Duplicate role IDs"),
            roles=[
                RoleSpec(id="worker", prompt_source="inline://one"),
                RoleSpec(id="worker", prompt_source="inline://two"),
            ],
        )

    with pytest.raises(ValidationError, match="Invalid role id"):
        RoleSpec(id="BadRole!", prompt_source="inline://bad")


def test_rejects_unknown_extra_fields_on_all_models() -> None:
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        Recipe.model_validate(
            {
                "schema_version": "1.0",
                "agent": {"name": "extra-top", "description": "desc"},
                "unexpected_top_field": True,
            }
        )

    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        AgentMeta.model_validate({"name": "a", "description": "d", "extra_key": 1})

    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        RuntimeSpec.model_validate({"unknown_runtime": 1})

    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        IsolationSpec.model_validate({"unknown_iso": 1})

    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        FidelitySpec.model_validate({"unknown_fidelity": 1})

    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        HarnessSpec.model_validate({"unknown_harness": 1})

    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        McpServerSpec.model_validate({"name": "s", "command": "cmd", "extra": 1})

    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        RoleSpec.model_validate({"id": "worker", "prompt_source": "inline://hi", "extra": 1})


@pytest.mark.parametrize("bad_version", ["0.9", "1.2", "2.0", ""])
def test_rejects_invalid_schema_version(bad_version: str) -> None:
    with pytest.raises(ValidationError):
        Recipe.model_validate(
            {
                "schema_version": bad_version,
                "agent": {"name": "bad-ver", "description": "desc"},
            }
        )


@pytest.mark.parametrize("bad_turns", [0, -5, 501])
def test_rejects_invalid_max_turns(bad_turns: int) -> None:
    with pytest.raises(ValidationError):
        HarnessSpec(max_turns=bad_turns)

    with pytest.raises(ValidationError):
        RoleSpec(id="worker", prompt_source="inline://hi", max_turns=bad_turns)


def test_rejects_invalid_enum_literals() -> None:
    with pytest.raises(ValidationError):
        AgentMeta(name="x", description="d", integration_mode="invalid_mode")  # type: ignore[arg-type]

    with pytest.raises(ValidationError):
        IsolationSpec(sandbox="chroot")  # type: ignore[arg-type]

    with pytest.raises(ValidationError):
        IsolationSpec(workspace_mode="symlink")  # type: ignore[arg-type]

    with pytest.raises(ValidationError):
        HarnessSpec(model_tier="ultra")  # type: ignore[arg-type]

    with pytest.raises(ValidationError):
        HarnessSpec(capabilities=["sudo_root"])  # type: ignore[list-item]


def test_resolve_recipe_path_variants(tmp_path: Path) -> None:
    # 1. Resolve built-in recipe by name
    assert resolve_recipe_path("coder") == CODER_RECIPE_TOML.resolve()

    # 2. Resolve custom recipe via recipes_dir, directory path, and direct file path
    custom_dir = tmp_path / "custom_recipes" / "demo-agent"
    custom_dir.mkdir(parents=True)
    custom_toml = custom_dir / "agenv.toml"
    custom_toml.write_text(
        'schema_version = "1.0"\n\n[agent]\nname = "demo-agent"\ndescription = "Demo"\n',
        encoding="utf-8",
    )

    assert (
        resolve_recipe_path("demo-agent", recipes_dir=tmp_path / "custom_recipes")
        == custom_toml.resolve()
    )
    assert resolve_recipe_path(custom_dir) == custom_toml.resolve()
    assert resolve_recipe_path(custom_toml) == custom_toml.resolve()

    loaded, loaded_path = load_recipe("demo-agent", recipes_dir=tmp_path / "custom_recipes")
    assert loaded.agent.name == "demo-agent"
    assert loaded_path == custom_toml.resolve()

    # 3. Missing recipe raises RecipeValidationError (exit_code == 2)
    with pytest.raises(RecipeValidationError) as exc_info:
        resolve_recipe_path("does-not-exist-recipe", recipes_dir=tmp_path)
    assert exc_info.value.exit_code == 2


def test_load_recipe_errors_on_bad_toml_and_schema(tmp_path: Path) -> None:
    broken_toml = tmp_path / "broken.toml"
    broken_toml.write_text("schema_version = [unterminated\n", encoding="utf-8")
    with pytest.raises(RecipeValidationError, match="Failed to parse TOML"):
        load_recipe(broken_toml)

    invalid_schema = tmp_path / "invalid.toml"
    invalid_schema.write_text(
        'schema_version = "2.0"\n\n[agent]\nname = "BadName"\ndescription = "x"\n',
        encoding="utf-8",
    )
    with pytest.raises(RecipeValidationError, match="Schema validation failed"):
        load_recipe(invalid_schema)
