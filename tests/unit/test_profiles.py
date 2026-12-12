"""Unit and CLI tests for non-secret model/provider profile management."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from agenv.adapters.base import resolve_model
from agenv.adapters.codex import resolve_codex_model
from agenv.adapters.dsh import resolve_dsh_model
from agenv.cli import app
from agenv.errors import AgenvError, RecipeValidationError
from agenv.profiles import (
    add_profile,
    check_profile,
    get_active_profile_name,
    list_profiles,
    remove_profile,
    use_profile,
)

runner = CliRunner()


def test_profile_crud_and_active_reset(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    agenv_home = tmp_path / "agenv-home"
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))

    assert get_active_profile_name(agenv_home) == "default"

    spec = add_profile(
        "local-sglang",
        provider="openai-compatible",
        base_url="http://127.0.0.1:30000/v1",
        api_key_env="SGLANG_API_KEY",
        fast_model="qwen3-8b",
        balanced_model="qwen3-32b",
        strong_model="qwen3-235b",
        description="Local SGLang cluster",
        agenv_home=agenv_home,
    )
    assert spec.name == "local-sglang"
    assert (agenv_home / "profiles.json").is_file()

    # Duplicate without force fails closed
    with pytest.raises(AgenvError, match="already exists"):
        add_profile(
            "local-sglang",
            fast_model="a",
            balanced_model="b",
            strong_model="c",
            agenv_home=agenv_home,
        )

    assert use_profile("local-sglang", agenv_home=agenv_home) == "local-sglang"
    assert get_active_profile_name(agenv_home) == "local-sglang"

    listed = list_profiles(agenv_home)
    names = [p["name"] for p in listed["profiles"]]
    assert "default" in names
    assert "deepseek-test" in names
    assert "local-sglang" in names
    assert listed["active_profile"] == "local-sglang"

    # Removing active profile resets active to default
    assert remove_profile("local-sglang", agenv_home=agenv_home) is True
    assert get_active_profile_name(agenv_home) == "default"

    # Built-in profiles cannot be removed
    with pytest.raises(AgenvError, match="built-in"):
        remove_profile("default", agenv_home=agenv_home)


@pytest.mark.parametrize(
    "bad_env",
    [
        "sk-1234567890abcdef",
        "gho_supersecrettoken123",
        "ghu_usertoken123456",
        "AKIA1234567890ABCDEF",
        "hf_huggingface12345",
        "AIzaSyD1234567890abcdef",
        "Bearer my-token",
        "NOT A VALID VAR",
    ],
)
def test_profile_rejects_raw_secrets_and_invalid_env_names(
    tmp_path: Path,
    bad_env: str,
) -> None:
    agenv_home = tmp_path / "agenv-home"
    with pytest.raises(AgenvError):
        add_profile(
            "bad-prof",
            api_key_env=bad_env,
            fast_model="m1",
            balanced_model="m2",
            strong_model="m3",
            agenv_home=agenv_home,
        )


def test_profile_rejects_embedded_url_credentials_query_and_bad_models(tmp_path: Path) -> None:
    agenv_home = tmp_path / "agenv-home"

    with pytest.raises(AgenvError, match="embedded credentials"):
        add_profile(
            "cred-url",
            base_url="https://user:secretpass@api.example.com/v1",
            fast_model="m1",
            balanced_model="m2",
            strong_model="m3",
            agenv_home=agenv_home,
        )

    with pytest.raises(AgenvError, match="query parameters"):
        add_profile(
            "query-url",
            base_url="https://api.example.com/v1?api_key=secret",
            fast_model="m1",
            balanced_model="m2",
            strong_model="m3",
            agenv_home=agenv_home,
        )

    with pytest.raises(AgenvError, match="leading '-'"):
        add_profile(
            "dash-model",
            fast_model="--dangerously-skip-permissions",
            balanced_model="m2",
            strong_model="m3",
            agenv_home=agenv_home,
        )

    with pytest.raises(AgenvError, match="reserved"):
        add_profile(
            "default",
            fast_model="m1",
            balanced_model="m2",
            strong_model="m3",
            agenv_home=agenv_home,
        )


def test_profile_explicit_agenv_home_without_env_var_and_corrupt_fail_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Intentionally point ambient AGENV_HOME elsewhere so explicit agenv_home propagation is tested
    other_home = tmp_path / "ambient-home"
    isolated_home = tmp_path / "isolated-home"
    monkeypatch.setenv("AGENV_HOME", str(other_home))

    add_profile(
        "iso-prof",
        provider="openai-compatible",
        fast_model="iso-fast",
        balanced_model="iso-mid",
        strong_model="iso-strong",
        agenv_home=isolated_home,
    )
    assert resolve_model("fast", "claude", "iso-prof", agenv_home=isolated_home) == "iso-fast"
    assert resolve_codex_model("strong", "iso-prof", agenv_home=isolated_home) == (
        "iso-strong",
        "high",
    )
    assert resolve_dsh_model("balanced", "iso-prof", agenv_home=isolated_home) == (
        "openai-compatible",
        "iso-mid",
    )

    # deepseek-test metadata aligns with adapters (strong_model == deepseek-v4-pro)
    listed = list_profiles(isolated_home)
    ds = next(p for p in listed["profiles"] if p["name"] == "deepseek-test")
    assert ds["strong_model"] == "deepseek-v4-pro"

    # Corrupt profiles.json must fail closed (not silently return None)
    (isolated_home / "profiles.json").write_text("{corrupt-json", encoding="utf-8")
    with pytest.raises(AgenvError, match="Failed to load model profiles"):
        resolve_model("fast", "claude", "iso-prof", agenv_home=isolated_home)


def test_init_honors_active_profile_from_profile_use(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agenv_home = tmp_path / "agenv-home"
    proj_dir = tmp_path / "proj"
    proj_dir.mkdir()
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))

    add_profile(
        "active-custom",
        provider="anthropic",
        fast_model="custom-haiku",
        balanced_model="custom-sonnet",
        strong_model="custom-opus",
        agenv_home=agenv_home,
    )
    use_profile("active-custom", agenv_home=agenv_home)

    res = runner.invoke(
        app,
        ["init", "--target", str(proj_dir), "--harness", "claude", "--json"],
    )
    assert res.exit_code == 0, res.output
    runner_md = (proj_dir / ".claude" / "agents" / "agenv-runner.md").read_text(encoding="utf-8")
    assert "model: custom-sonnet" in runner_md


def test_custom_profile_resolves_across_all_four_harnesses(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agenv_home = tmp_path / "agenv-home"
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))

    add_profile(
        "team-router",
        provider="openai-compatible",
        base_url="https://router.internal/v1",
        api_key_env="TEAM_ROUTER_KEY",
        fast_model="router-fast",
        balanced_model="router-balanced",
        strong_model="router-strong",
        agenv_home=agenv_home,
    )

    assert resolve_model("fast", "claude", "team-router") == "router-fast"
    assert resolve_model("strong", "claude", "team-router") == "router-strong"

    # Codex returns (model, reasoning_effort)
    assert resolve_codex_model("fast", "team-router") == ("router-fast", "low")
    assert resolve_codex_model("balanced", "team-router") == ("router-balanced", "medium")
    assert resolve_codex_model("strong", "team-router") == ("router-strong", "high")
    assert resolve_model("balanced", "codex", "team-router") == "router-balanced"

    # dsh returns (provider, model)
    assert resolve_dsh_model("strong", "team-router") == ("openai-compatible", "router-strong")
    assert resolve_model("fast", "dsh", "team-router") == "router-fast"

    # agy clamps custom model names safely to LEGAL_AGY_MODELS ("flash"/"inherit"/"pro")
    assert resolve_model("fast", "agy", "team-router") == "flash"
    assert resolve_model("balanced", "agy", "team-router") == "inherit"
    assert resolve_model("strong", "agy", "team-router") == "pro"

    # Unknown profile still fails closed
    with pytest.raises(RecipeValidationError, match="Unknown model_profile"):
        resolve_model("balanced", "claude", "nonexistent-profile")


def test_profile_cli_check_never_leaks_secret_value(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agenv_home = tmp_path / "agenv-home"
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))
    monkeypatch.delenv("DEMO_PROVIDER_KEY", raising=False)

    res_add = runner.invoke(
        app,
        [
            "profile",
            "add",
            "demo-prof",
            "--provider",
            "openai-compatible",
            "--base-url",
            "http://127.0.0.1:8000/v1",
            "--api-key-env",
            "DEMO_PROVIDER_KEY",
            "--fast",
            "demo-fast",
            "--balanced",
            "demo-mid",
            "--strong",
            "demo-strong",
            "--json",
        ],
    )
    assert res_add.exit_code == 0, res_add.output
    assert json.loads(res_add.output)["ok"] is True

    res_use = runner.invoke(app, ["profile", "use", "demo-prof", "--json"])
    assert res_use.exit_code == 0, res_use.output
    assert json.loads(res_use.output)["active_profile"] == "demo-prof"

    # Missing env var -> exit 1
    res_check_missing = runner.invoke(app, ["profile", "check", "--json"])
    assert res_check_missing.exit_code == 1
    payload_missing = json.loads(res_check_missing.output)
    assert payload_missing["ok"] is False
    assert payload_missing["api_key_present"] is False

    # Present env var -> exit 0 and secret value NEVER echoed or stored
    secret_val = "sk-super-secret-value-never-leak-999999"
    monkeypatch.setenv("DEMO_PROVIDER_KEY", secret_val)
    res_check_ok = runner.invoke(app, ["profile", "check", "--json"])
    assert res_check_ok.exit_code == 0, res_check_ok.output
    assert secret_val not in res_check_ok.output
    assert secret_val not in (agenv_home / "profiles.json").read_text(encoding="utf-8")
    assert check_profile("demo-prof", agenv_home=agenv_home)["ok"] is True
