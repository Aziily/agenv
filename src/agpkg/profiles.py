"""Safe model & provider profile manager under $AGPKG_HOME/profiles.json.

Strictly stores ONLY non-secret profile metadata (provider, base_url, model tier names,
and environment variable *names* such as DEEPSEEK_API_KEY). Refuses to persist raw API keys,
tokens, or URL-embedded credentials on disk.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from agpkg.errors import AgpkgError, RecipeValidationError
from agpkg.paths import ensure_agpkg_layout, write_redacted_json
from agpkg.schema import NAME_RE, ModelTier

ProviderKind = Literal[
    "anthropic",
    "openai",
    "deepseek",
    "gemini",
    "openai-compatible",
    "ollama",
]

BUILTIN_PROFILES: frozenset[str] = frozenset({"default", "deepseek-test"})
_ENV_VAR_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")
_LIKELY_RAW_SECRET_RE = re.compile(
    r"(?i)^(sk-|gh[opusr]_|github_pat_|AIza[0-9A-Za-z_-]{10}|AKIA[0-9A-Z]{16}|hf_|xox[baprs]-|bearer\s+)"
)


class ModelProfileSpec(BaseModel):
    """Declarative model-tier and provider routing profile (zero plaintext secrets)."""

    model_config = ConfigDict(extra="forbid")

    name: str
    provider: ProviderKind = "openai-compatible"
    base_url: str = ""
    api_key_env: str = ""
    fast_model: str
    balanced_model: str
    strong_model: str
    description: str = ""

    @field_validator("name")
    @classmethod
    def _validate_name(cls, v: str) -> str:
        cleaned = v.strip()
        if not NAME_RE.match(cleaned):
            raise ValueError(f"Invalid profile name {v!r}: must match {NAME_RE.pattern}")
        if cleaned in BUILTIN_PROFILES:
            raise ValueError(f"Profile name {cleaned!r} is reserved for built-in profiles")
        return cleaned

    @field_validator("base_url")
    @classmethod
    def _validate_base_url(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            return ""
        parsed = urlparse(cleaned)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError(
                f"Invalid base_url {v!r}: expected http:// or https:// URL with host"
            )
        if parsed.username or parsed.password or "@" in parsed.netloc:
            raise ValueError("Refusing to store embedded credentials in base_url")
        if parsed.query or parsed.fragment:
            raise ValueError(
                "Refusing to store query parameters or fragments in base_url "
                "(use base endpoint URL without ?query or #fragment)"
            )
        return cleaned

    @field_validator("api_key_env")
    @classmethod
    def _validate_api_key_env(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            return ""
        if _LIKELY_RAW_SECRET_RE.match(cleaned):
            raise ValueError(
                "Refusing to persist a raw secret/API key in profiles.json; "
                "pass the environment variable NAME (e.g. DEEPSEEK_API_KEY), never the value."
            )
        if not _ENV_VAR_NAME_RE.match(cleaned):
            raise ValueError(
                f"Invalid api_key_env {v!r}: must be a valid environment variable name "
                "(e.g. DEEPSEEK_API_KEY, ANTHROPIC_API_KEY, OPENAI_API_KEY)"
            )
        return cleaned

    @field_validator("fast_model", "balanced_model", "strong_model")
    @classmethod
    def _validate_model_name(cls, v: str) -> str:
        cleaned = v.strip()
        if (
            not cleaned
            or cleaned.startswith("-")
            or any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in cleaned)
        ):
            raise ValueError(
                f"Invalid model identifier {v!r}: must be non-empty without spaces, "
                "leading '-', or control characters"
            )
        if _LIKELY_RAW_SECRET_RE.match(cleaned):
            raise ValueError("Refusing to store a raw secret token as a model name")
        return cleaned

    def model_for_tier(self, tier: ModelTier) -> str:
        if tier == "fast":
            return self.fast_model
        if tier == "balanced":
            return self.balanced_model
        if tier == "strong":
            return self.strong_model
        raise RecipeValidationError(f"Unknown model tier: {tier!r}")


class ProfilesStore(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: str = "1.0"
    active_profile: str = "default"
    profiles: dict[str, ModelProfileSpec] = Field(default_factory=dict)


def get_profiles_path(agpkg_home: Path | None = None) -> Path:
    root = ensure_agpkg_layout(agpkg_home)
    return root / "profiles.json"


def load_profiles_store(agpkg_home: Path | None = None) -> ProfilesStore:
    """Load $AGPKG_HOME/profiles.json safely (returns default store if absent)."""
    from agpkg.paths import get_agpkg_home

    path = get_agpkg_home(agpkg_home) / "profiles.json"
    if not path.is_file():
        return ProfilesStore()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return ProfilesStore.model_validate(raw)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValidationError) as exc:
        raise AgpkgError(f"Failed to load model profiles from {path}: {exc}") from exc


def _save_profiles_store(store: ProfilesStore, agpkg_home: Path | None = None) -> Path:
    path = get_profiles_path(agpkg_home)
    write_redacted_json(path, store.model_dump(mode="json"))
    return path


def _active_from_store(store: ProfilesStore) -> str:
    active = store.active_profile.strip() or "default"
    if active in BUILTIN_PROFILES or active in store.profiles:
        return active
    return "default"


def get_active_profile_name(agpkg_home: Path | None = None) -> str:
    return _active_from_store(load_profiles_store(agpkg_home))


def validate_profile_exists(name: str, *, agpkg_home: Path | None = None) -> str:
    """Validate that `name` is a built-in or configured profile under $AGPKG_HOME."""
    cleaned = name.strip()
    if cleaned in BUILTIN_PROFILES:
        return cleaned
    store = load_profiles_store(agpkg_home)
    if cleaned in store.profiles:
        return cleaned
    known = ", ".join(sorted([*BUILTIN_PROFILES, *store.profiles.keys()]))
    raise AgpkgError(f"Unknown model_profile {cleaned!r} (available: {known})")


def add_profile(
    name: str,
    *,
    provider: ProviderKind = "openai-compatible",
    fast_model: str,
    balanced_model: str,
    strong_model: str,
    base_url: str = "",
    api_key_env: str = "",
    description: str = "",
    force: bool = False,
    agpkg_home: Path | None = None,
) -> ModelProfileSpec:
    """Create or update a non-secret model profile under $AGPKG_HOME/profiles.json."""
    try:
        spec = ModelProfileSpec(
            name=name,
            provider=provider,
            base_url=base_url,
            api_key_env=api_key_env,
            fast_model=fast_model,
            balanced_model=balanced_model,
            strong_model=strong_model,
            description=description,
        )
    except ValidationError as exc:
        raise AgpkgError(f"Invalid profile specification: {exc}") from exc

    store = load_profiles_store(agpkg_home)
    if spec.name in store.profiles and not force:
        raise AgpkgError(
            f"Profile {spec.name!r} already exists. Pass --force to overwrite it."
        )
    store.profiles[spec.name] = spec
    _save_profiles_store(store, agpkg_home)
    return spec


def use_profile(name: str, *, agpkg_home: Path | None = None) -> str:
    """Set the active default model profile under $AGPKG_HOME/profiles.json."""
    cleaned = name.strip()
    store = load_profiles_store(agpkg_home)
    if cleaned not in BUILTIN_PROFILES and cleaned not in store.profiles:
        known = ", ".join(sorted([*BUILTIN_PROFILES, *store.profiles.keys()]))
        raise AgpkgError(f"Unknown profile {cleaned!r} (available: {known})")
    store.active_profile = cleaned
    _save_profiles_store(store, agpkg_home)
    return cleaned


def remove_profile(name: str, *, agpkg_home: Path | None = None) -> bool:
    """Remove a user-defined profile (resets active_profile to 'default' if removed)."""
    cleaned = name.strip()
    if cleaned in BUILTIN_PROFILES:
        raise AgpkgError(f"Cannot remove built-in profile {cleaned!r}")
    store = load_profiles_store(agpkg_home)
    if cleaned not in store.profiles:
        raise AgpkgError(f"Profile {cleaned!r} is not configured")
    del store.profiles[cleaned]
    if store.active_profile == cleaned:
        store.active_profile = "default"
    _save_profiles_store(store, agpkg_home)
    return True


def list_profiles(agpkg_home: Path | None = None) -> dict[str, Any]:
    """List built-in and custom profiles along with active selection."""
    store = load_profiles_store(agpkg_home)
    active = _active_from_store(store)
    entries: list[dict[str, Any]] = [
        {
            "name": "default",
            "builtin": True,
            "active": active == "default",
            "provider": "harness-native",
            "base_url": "",
            "api_key_env": "",
            "description": "Built-in harness-native default model tier mapping.",
        },
        {
            "name": "deepseek-test",
            "builtin": True,
            "active": active == "deepseek-test",
            "provider": "deepseek",
            "base_url": "https://api.deepseek.com",
            "api_key_env": "DEEPSEEK_API_KEY",
            "fast_model": "deepseek-flash",
            "balanced_model": "deepseek-flash",
            "strong_model": "deepseek-v4-pro",
            "description": "Built-in DeepSeek flash/v4-pro profile for multi-harness runs.",
        },
    ]
    for pname in sorted(store.profiles):
        spec = store.profiles[pname]
        entries.append(
            {
                **spec.model_dump(mode="json"),
                "builtin": False,
                "active": active == pname,
            }
        )
    return {
        "ok": True,
        "active_profile": active,
        "count": len(entries),
        "profiles": entries,
    }


def check_profile(name: str | None = None, *, agpkg_home: Path | None = None) -> dict[str, Any]:
    """Check whether a profile's referenced API key env var is present (never prints secrets)."""
    store = load_profiles_store(agpkg_home)
    target = (name.strip() if name else "") or _active_from_store(store)

    if target == "default":
        return {
            "ok": True,
            "profile": "default",
            "builtin": True,
            "provider": "harness-native",
            "api_key_env": "",
            "api_key_present": True,
            "detail": "Uses host harness native provider configuration.",
        }
    if target == "deepseek-test":
        present = bool(os.environ.get("DEEPSEEK_API_KEY", "").strip())
        return {
            "ok": present,
            "profile": "deepseek-test",
            "builtin": True,
            "provider": "deepseek",
            "base_url": "https://api.deepseek.com",
            "api_key_env": "DEEPSEEK_API_KEY",
            "api_key_present": present,
            "detail": "DEEPSEEK_API_KEY is set." if present else "DEEPSEEK_API_KEY is not set.",
        }
    if target not in store.profiles:
        known = ", ".join(sorted([*BUILTIN_PROFILES, *store.profiles.keys()]))
        raise AgpkgError(f"Unknown profile {target!r} (available: {known})")

    spec = store.profiles[target]
    requires_key = bool(spec.api_key_env)
    present = True if not requires_key else bool(os.environ.get(spec.api_key_env, "").strip())
    detail = (
        "No API key env var required."
        if not requires_key
        else (
            f"Env var {spec.api_key_env} is set."
            if present
            else f"Env var {spec.api_key_env} is not set in current shell."
        )
    )
    return {
        "ok": present,
        "profile": spec.name,
        "builtin": False,
        "provider": spec.provider,
        "base_url": spec.base_url,
        "api_key_env": spec.api_key_env,
        "api_key_present": present,
        "fast_model": spec.fast_model,
        "balanced_model": spec.balanced_model,
        "strong_model": spec.strong_model,
        "detail": detail,
    }


def resolve_custom_profile_spec(
    profile_name: str,
    *,
    agpkg_home: Path | None = None,
) -> ModelProfileSpec | None:
    """Look up a user-defined ModelProfileSpec by name (fail-closed on corrupt profiles.json)."""
    cleaned = profile_name.strip()
    if not cleaned or cleaned in BUILTIN_PROFILES:
        return None
    store = load_profiles_store(agpkg_home)
    return store.profiles.get(cleaned)


def resolve_custom_profile_model(
    tier: ModelTier,
    profile_name: str,
    *,
    agpkg_home: Path | None = None,
) -> str | None:
    """Resolve a ModelTier from a user-defined profile under $AGPKG_HOME/profiles.json."""
    spec = resolve_custom_profile_spec(profile_name, agpkg_home=agpkg_home)
    if spec is None:
        return None
    return spec.model_for_tier(tier)
