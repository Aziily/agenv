"""Unit and CLI tests for non-secret model/provider profile management."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from agpkg.adapters.base import resolve_model
from agpkg.adapters.codex import resolve_codex_model
from agpkg.adapters.dsh import resolve_dsh_model
from agpkg.cli import app
from agpkg.errors import AgpkgError, RecipeValidationError
from agpkg.profiles import (
    add_profile,
    check_profile,
    get_active_profile_name,
    list_profiles,
    remove_profile,
    use_profile,
)

runner = CliRunner()


def test_profile_crud_and_active_reset(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    agpkg_home = tmp_path / "agpkg-home"
    monkeypatch.setenv("AGPKG_HOME", str(agpkg_home))
    assert get_active_profile_name(agpkg_home) == "default"

    spec = add_profile(
        "local-sglang",
        provider="openai-compatible",
        base_url="http://127.0.0.1:30000/v1",
        api_key_env="SGLANG_API_KEY",
        fast_model="qwen3-8b",
        balanced_model="qwen3-32b",
        strong_model="qwen3-235b",
        description="Local SGLang cluster",
        agpkg_home=agpkg_home,
    )
    assert spec.name == "local-sglang" and (agpkg_home / "profiles.json").is_file()

    with pytest.raises(AgpkgError, match="already exists"):
        add_profile(
            "local-sglang",
            fast_model="a",
            balanced_model="b",
            strong_model="c",
            agpkg_home=agpkg_home,
        )

    assert use_profile("local-sglang", agpkg_home=agpkg_home) == "local-sglang"
    assert get_active_profile_name(agpkg_home) == "local-sglang"
    listed = list_profiles(agpkg_home)
    names = {p["name"] for p in listed["profiles"]}
    assert {"default", "deepseek-test", "local-sglang"} <= names
    assert listed["active_profile"] == "local-sglang"

    assert remove_profile("local-sglang", agpkg_home=agpkg_home) is True
    assert get_active_profile_name(agpkg_home) == "default"
    with pytest.raises(AgpkgError, match="built-in"):
        remove_profile("default", agpkg_home=agpkg_home)


def test_profile_rejects_raw_secrets_bad_urls_models_and_reserved(tmp_path: Path) -> None:
    agpkg_home = tmp_path / "agpkg-home"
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
        with pytest.raises(AgpkgError):
            add_profile(
                "bad-prof",
                api_key_env=bad_env,
                fast_model="m1",
                balanced_model="m2",
                strong_model="m3",
                agpkg_home=agpkg_home,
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
    with pytest.raises(AgpkgError, match=match):
        add_profile(name, agpkg_home=tmp_path / "agpkg-home", **kw)


def test_profile_explicit_agpkg_home_and_corrupt_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGPKG_HOME", str(tmp_path / "ambient-home"))
    isolated_home = tmp_path / "isolated-home"
    add_profile(
        "iso-prof",
        provider="openai-compatible",
        fast_model="iso-fast",
        balanced_model="iso-mid",
        strong_model="iso-strong",
        agpkg_home=isolated_home,
    )
    assert resolve_model("fast", "claude", "iso-prof", agpkg_home=isolated_home) == "iso-fast"
    assert resolve_codex_model("strong", "iso-prof", agpkg_home=isolated_home) == (
        "iso-strong",
        "high",
    )
    assert resolve_dsh_model("balanced", "iso-prof", agpkg_home=isolated_home) == (
        "openai-compatible",
        "iso-mid",
    )
    ds = next(p for p in list_profiles(isolated_home)["profiles"] if p["name"] == "deepseek-test")
    assert ds["strong_model"] == "deepseek-v4-pro"

    (isolated_home / "profiles.json").write_text("{corrupt-json", encoding="utf-8")
    with pytest.raises(AgpkgError, match="Failed to load model profiles"):
        resolve_model("fast", "claude", "iso-prof", agpkg_home=isolated_home)


def test_init_honors_active_profile_from_profile_use(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    agpkg_home = tmp_path / "agpkg-home"
    proj_dir = tmp_path / "proj"
    proj_dir.mkdir()
    monkeypatch.setenv("AGPKG_HOME", str(agpkg_home))
    add_profile(
        "active-custom",
        provider="anthropic",
        fast_model="custom-haiku",
        balanced_model="custom-sonnet",
        strong_model="custom-opus",
        agpkg_home=agpkg_home,
    )
    use_profile("active-custom", agpkg_home=agpkg_home)
    res = runner.invoke(app, ["init", "--target", str(proj_dir), "--harness", "claude", "--json"])
    assert res.exit_code == 0, res.output
    assert "model: custom-sonnet" in (
        proj_dir / ".claude" / "agents" / "agpkg-runner.md"
    ).read_text(encoding="utf-8")


def test_custom_profile_resolves_across_all_four_harnesses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    agpkg_home = tmp_path / "agpkg-home"
    monkeypatch.setenv("AGPKG_HOME", str(agpkg_home))
    add_profile(
        "team-router",
        provider="openai-compatible",
        base_url="https://router.internal/v1",
        api_key_env="TEAM_ROUTER_KEY",
        fast_model="router-fast",
        balanced_model="router-balanced",
        strong_model="router-strong",
        agpkg_home=agpkg_home,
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
    agpkg_home = tmp_path / "agpkg-home"
    monkeypatch.setenv("AGPKG_HOME", str(agpkg_home))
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
    assert secret_val not in (agpkg_home / "profiles.json").read_text(encoding="utf-8")
    assert check_profile("demo-prof", agpkg_home=agpkg_home)["ok"] is True
