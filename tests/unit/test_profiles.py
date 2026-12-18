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
    assert spec.name == "local-sglang" and (agenv_home / "profiles.json").is_file()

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
    names = {p["name"] for p in listed["profiles"]}
    assert {"default", "deepseek-test", "local-sglang"} <= names
    assert listed["active_profile"] == "local-sglang"

    assert remove_profile("local-sglang", agenv_home=agenv_home) is True
    assert get_active_profile_name(agenv_home) == "default"
    with pytest.raises(AgenvError, match="built-in"):
        remove_profile("default", agenv_home=agenv_home)


def test_profile_rejects_raw_secrets_bad_urls_models_and_reserved(tmp_path: Path) -> None:
    agenv_home = tmp_path / "agenv-home"
    for bad_env in (
        "sk-1234567890abcdef",
        "gho_supersecrettoken123",
        "ghu_usertoken123456",
        "AKIA1234567890ABCDEF",
        "hf_huggingface12345",
        "AIzaSyD1234567890abcdef",
        "Bearer my-token",
        "NOT A VALID VAR",
    ):
        with pytest.raises(AgenvError):
            add_profile(
                "bad-prof",
                api_key_env=bad_env,
                fast_model="m1",
                balanced_model="m2",
                strong_model="m3",
                agenv_home=agenv_home,
            )


@pytest.mark.parametrize(
    ("name", "extra", "match"),
    [
        (
            "cred-url",
            {"base_url": "https://user:secretpass@api.example.com/v1"},
            "embedded credentials",
        ),
        (
            "query-url",
            {"base_url": "https://api.example.com/v1?api_key=secret"},
            "query parameters",
        ),
        ("dash-model", {"fast_model": "--dangerously-skip-permissions"}, "leading '-'"),
        ("default", {}, "reserved"),
    ],
)
def test_profile_rejects_bad_urls_models_and_reserved_names(
    tmp_path: Path, name: str, extra: dict[str, str], match: str
) -> None:
    kw = {"fast_model": "m1", "balanced_model": "m2", "strong_model": "m3", **extra}
    with pytest.raises(AgenvError, match=match):
        add_profile(name, agenv_home=tmp_path / "agenv-home", **kw)


def test_profile_explicit_agenv_home_and_corrupt_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENV_HOME", str(tmp_path / "ambient-home"))
    isolated_home = tmp_path / "isolated-home"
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
    ds = next(p for p in list_profiles(isolated_home)["profiles"] if p["name"] == "deepseek-test")
    assert ds["strong_model"] == "deepseek-v4-pro"

    (isolated_home / "profiles.json").write_text("{corrupt-json", encoding="utf-8")
    with pytest.raises(AgenvError, match="Failed to load model profiles"):
        resolve_model("fast", "claude", "iso-prof", agenv_home=isolated_home)


def test_init_honors_active_profile_from_profile_use(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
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
    res = runner.invoke(app, ["init", "--target", str(proj_dir), "--harness", "claude", "--json"])
    assert res.exit_code == 0, res.output
    assert "model: custom-sonnet" in (
        proj_dir / ".claude" / "agents" / "agenv-runner.md"
    ).read_text(encoding="utf-8")


def test_custom_profile_resolves_across_all_four_harnesses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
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
    assert resolve_codex_model("fast", "team-router") == ("router-fast", "low")
    assert resolve_codex_model("balanced", "team-router") == ("router-balanced", "medium")
    assert resolve_codex_model("strong", "team-router") == ("router-strong", "high")
    assert resolve_model("balanced", "codex", "team-router") == "router-balanced"
    assert resolve_dsh_model("strong", "team-router") == ("openai-compatible", "router-strong")
    assert resolve_model("fast", "dsh", "team-router") == "router-fast"
    # agy clamps custom model names safely to LEGAL_AGY_MODELS ("flash"/"inherit"/"pro")
    assert resolve_model("fast", "agy", "team-router") == "flash"
    assert resolve_model("balanced", "agy", "team-router") == "inherit"
    assert resolve_model("strong", "agy", "team-router") == "pro"
    with pytest.raises(RecipeValidationError, match="Unknown model_profile"):
        resolve_model("balanced", "claude", "nonexistent-profile")


def test_profile_cli_check_never_leaks_secret_value(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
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
    assert res_add.exit_code == 0 and json.loads(res_add.output)["ok"] is True
    res_use = runner.invoke(app, ["profile", "use", "demo-prof", "--json"])
    assert res_use.exit_code == 0 and json.loads(res_use.output)["active_profile"] == "demo-prof"

    missing = runner.invoke(app, ["profile", "check", "--json"])
    assert missing.exit_code == 1
    p_miss = json.loads(missing.output)
    assert p_miss["ok"] is False and p_miss["api_key_present"] is False

    secret_val = "sk-super-secret-value-never-leak-999999"
    monkeypatch.setenv("DEMO_PROVIDER_KEY", secret_val)
    ok = runner.invoke(app, ["profile", "check", "--json"])
    assert ok.exit_code == 0 and secret_val not in ok.output
    assert secret_val not in (agenv_home / "profiles.json").read_text(encoding="utf-8")
    assert check_profile("demo-prof", agenv_home=agenv_home)["ok"] is True
