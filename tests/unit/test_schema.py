"""Unit tests for agenv.toml Schema Pydantic models and recipe path resolution."""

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


def test_load_recipe_by_name_path_and_errors(tmp_path: Path) -> None:
    fixtures_dir = SMOKE_RECIPE_TOML.parents[1]
    by_name, p_name = load_recipe("smoke-refactor", recipes_dir=fixtures_dir)
    by_path, p_path = load_recipe(SMOKE_RECIPE_TOML)
    assert p_name == p_path == SMOKE_RECIPE_TOML.resolve() and by_name == by_path
    assert by_name.agent.name == "smoke-refactor" and by_name.isolation.sandbox == "native"
    assert resolve_recipe_path("coder") == CODER_RECIPE_TOML.resolve()

    custom_dir = tmp_path / "custom" / "demo-agent"
    custom_dir.mkdir(parents=True)
    custom_toml = custom_dir / "agenv.toml"
    custom_toml.write_text(
        'schema_version = "1.0"\n[agent]\nname = "demo-agent"\ndescription = "Demo"\n',
        encoding="utf-8",
    )
    assert (
        resolve_recipe_path("demo-agent", recipes_dir=tmp_path / "custom") == custom_toml.resolve()
    )
    assert resolve_recipe_path(custom_dir) == custom_toml.resolve()

    with pytest.raises(RecipeValidationError) as exc:
        resolve_recipe_path("does-not-exist", recipes_dir=tmp_path)
    assert exc.value.exit_code == 2


def test_broken_toml_rejected(tmp_path: Path) -> None:
    broken = tmp_path / "broken.toml"
    broken.write_text("schema_version = [unterminated\n", encoding="utf-8")
    with pytest.raises(RecipeValidationError, match="Failed to parse TOML"):
        load_recipe(broken)


def test_upstream_sha_pinning_validation() -> None:
    for url in (
        "https://github.com/NVlabs/nanolize",
        "git@github.com:DAGroup-PKU/ResearchBoost-Agent.git",
    ):
        assert (
            AgentMeta(
                name="a", description="d", upstream_repo=url, upstream_ref=VALID_SHA40
            ).upstream_ref
            == VALID_SHA40
        )
        assert (
            AgentMeta(
                name="a", description="d", upstream_repo=url, upstream_ref=VALID_SHA40.upper()
            ).upstream_ref
            == VALID_SHA40.upper()
        )
    for bad_ref in ("", "main", "v1.0.0", VALID_SHA40[:-1], VALID_SHA40 + "a", "z" * 40):
        with pytest.raises(ValidationError, match="40-char commit SHA"):
            AgentMeta(
                name="a",
                description="d",
                upstream_repo="https://github.com/o/r",
                upstream_ref=bad_ref,
            )
    assert (
        AgentMeta(
            name="local", description="d", upstream_repo="/tmp/r", upstream_ref="main"
        ).upstream_ref
        == "main"
    )


def test_agent_and_role_name_validation() -> None:
    for good in ("a", "0agent", "smoke-refactor", "rba_v2", "a" * 64):
        assert AgentMeta(name=good, description="d").name == good
    for bad in ("", "Uppercase", "-lead", "_lead", "has space", "a/b", "a.b", "a" * 65):
        with pytest.raises(ValidationError, match="Invalid agent name"):
            AgentMeta(name=bad, description="d")

    with pytest.raises(ValidationError, match="Duplicate role id"):
        Recipe(
            agent=AgentMeta(name="dup", description="d"),
            roles=[
                RoleSpec(id="w", prompt_source="inline://1"),
                RoleSpec(id="w", prompt_source="inline://2"),
            ],
        )
    with pytest.raises(ValidationError, match="Invalid role id"):
        RoleSpec(id="BadRole!", prompt_source="inline://x")


def test_extra_fields_rejected() -> None:
    for model, payload in (
        (Recipe, {"schema_version": "1.0", "agent": {"name": "a", "description": "d"}, "extra": 1}),
        (AgentMeta, {"name": "a", "description": "d", "extra": 1}),
        (RuntimeSpec, {"extra": 1}),
        (IsolationSpec, {"extra": 1}),
        (FidelitySpec, {"extra": 1}),
        (HarnessSpec, {"extra": 1}),
        (McpServerSpec, {"name": "s", "command": "c", "extra": 1}),
        (RoleSpec, {"id": "w", "prompt_source": "inline://x", "extra": 1}),
    ):
        with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
            model.model_validate(payload)


def test_schema_version_and_max_turns_bounds() -> None:
    for bad_ver in ("0.9", "1.2", "2.0", ""):
        with pytest.raises(ValidationError):
            Recipe.model_validate(
                {"schema_version": bad_ver, "agent": {"name": "a", "description": "d"}}
            )
    for bad_turns in (0, -5, 501):
        with pytest.raises(ValidationError):
            HarnessSpec(max_turns=bad_turns)
        with pytest.raises(ValidationError):
            RoleSpec(id="w", prompt_source="inline://x", max_turns=bad_turns)


def test_invalid_sandbox_and_capability_enums_rejected() -> None:
    with pytest.raises(ValidationError):
        IsolationSpec(sandbox="chroot")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        HarnessSpec(capabilities=["sudo_root"])  # type: ignore[list-item]
