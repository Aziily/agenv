"""Secret redaction helpers enforced across all logs, state files, and CLI output."""

from __future__ import annotations

import os
import re
import threading
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import logging

SECRET_ENV_VARS: tuple[str, ...] = (
    "DEEPSEEK_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "ANTHROPIC_API_KEY",
    "OPENAI_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "GH_TOKEN",
    "GITHUB_TOKEN",
    "HF_TOKEN",
    "HUGGINGFACE_HUB_TOKEN",
    "AWS_SECRET_ACCESS_KEY",
    "OPENROUTER_API_KEY",
)

_SECRET_ENV_VAR_SET: frozenset[str] = frozenset(SECRET_ENV_VARS)

_SECRET_ENV_SUFFIXES: tuple[str, ...] = (
    "_API_KEY",
    "_AUTH_TOKEN",
    "_ACCESS_TOKEN",
    "_SECRET_KEY",
    "_PRIVATE_KEY",
    "_TOKEN",
    "_SECRET",
    "_PASSWORD",
)

_KEY_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?<![A-Za-z0-9])sk-[A-Za-z0-9_-]{12,}"),
    re.compile(r"(?<![A-Za-z0-9])AIza[0-9A-Za-z_-]{35}"),
    re.compile(r"(?<![A-Za-z0-9])(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{22,})"),
    re.compile(r"(?<![A-Za-z0-9])AKIA[0-9A-Z]{16}"),
)

_COMBINED_KEY_RE: re.Pattern[str] = re.compile(
    "|".join(f"(?:{p.pattern})" for p in _KEY_PATTERNS)
)

_PREFIXED_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    # Match plain, JSON-quoted, and JSON-escaped-quoted Authorization / x-api-key /
    # x-goog-api-key headers, stopping before quotes/backslashes/delimiters so
    # serialized JSON is never corrupted.
    re.compile(
        r"""(?i)((?:\\?["'])?authorization(?:\\?["'])?\s*[:=]\s*(?:\\?["'])?bearer\s+)"""
        r"""([^\s"'\\,}\]]+)"""
    ),
    re.compile(
        r"""(?i)((?:\\?["'])?(?:x-api-key|x-goog-api-key)(?:\\?["'])?\s*[:=]\s*(?:\\?["'])?)"""
        r"""([^\s"'\\,}\]]+)"""
    ),
    # URL-embedded credentials:
    # 1. user:secret@, empty-username :secret@, and git:// schemes
    re.compile(r"""((?:https?|ssh|ftp|git)://[^/\s:@"'<>]*:)([^/\s@"'<>\\]+)(?=@)"""),
    # 2. Single-token HTTP(S) PAT URLs: https://token@host/... (preserves ssh://git@host/...)
    re.compile(r"""(https?://)([^/\s:@"'<>\\]+)(?=@)"""),
    # URL query parameters carrying API keys or tokens
    re.compile(
        r"""(?i)([?&](?:api_key|apikey|key|token|access_token|auth_token|secret)=)"""
        r"""([^&\s"'\\,}\]]+)"""
    ),
)


def _collect_env_secrets() -> list[str]:
    values: list[str] = []
    seen: set[str] = set()
    environ = os.environ
    for var in SECRET_ENV_VARS:
        raw = environ.get(var, "")
        if not raw:
            continue
        stripped = raw.strip()
        for candidate in (raw, stripped):
            if len(candidate) >= 6 and candidate not in seen:
                seen.add(candidate)
                values.append(candidate)

    for var, raw in environ.items():
        if not raw or var in _SECRET_ENV_VAR_SET:
            continue
        if var.upper().endswith(_SECRET_ENV_SUFFIXES):
            stripped = raw.strip()
            for candidate in (raw, stripped):
                if len(candidate) >= 8 and candidate not in seen:
                    seen.add(candidate)
                    values.append(candidate)
    return values


def collect_sorted_env_secrets() -> tuple[str, ...]:
    """Collect active env secrets sorted longest-first for bulk redaction."""
    values = _collect_env_secrets()
    if len(values) > 1:
        values.sort(key=len, reverse=True)
    return tuple(values)


def redact_text_with_secrets(text: str, sorted_secrets: tuple[str, ...]) -> str:
    """Redact pre-collected secrets and token patterns from text (fast path for short strings)."""
    if len(text) < 6:
        return text

    redacted = text
    for secret in sorted_secrets:
        if secret in redacted:
            redacted = redacted.replace(secret, "[REDACTED]")

    if len(redacted) >= 15:
        redacted = _COMBINED_KEY_RE.sub("[REDACTED_KEY]", redacted)

    if ":" in redacted or "=" in redacted or "@" in redacted:
        for pattern in _PREFIXED_SECRET_PATTERNS:
            redacted = pattern.sub(r"\1[REDACTED]", redacted)
    return redacted


def redact_secrets(text: str, extra_secrets: Iterable[str] = ()) -> str:
    """Mask known secret values and API token patterns in arbitrary text."""
    if len(text) < 6:
        return text

    candidates = _collect_env_secrets()
    if extra_secrets:
        seen = set(candidates)
        for raw_extra in extra_secrets:
            if not raw_extra:
                continue
            for candidate in (raw_extra, raw_extra.strip()):
                if len(candidate) >= 6 and candidate not in seen:
                    seen.add(candidate)
                    candidates.append(candidate)

    # Replace longest secrets first so shorter substrings do not leave fragments behind.
    if len(candidates) > 1:
        candidates.sort(key=len, reverse=True)
    return redact_text_with_secrets(text, tuple(candidates))


_FILTER_LOCK = threading.Lock()


def _build_secret_redacting_filter() -> type[Any]:
    import logging

    class SecretRedactingFilter(logging.Filter):
        """Logging filter that strips secrets from log records before emission."""

        @staticmethod
        def _redact_arg(arg: object) -> object:
            if isinstance(arg, str):
                return redact_secrets(arg)
            if isinstance(arg, (int, float, bool)) or arg is None:
                return arg
            rendered = str(arg)
            redacted = redact_secrets(rendered)
            return redacted if redacted != rendered else arg

        def filter(self, record: logging.LogRecord) -> bool:
            if isinstance(record.msg, str):
                record.msg = redact_secrets(record.msg)
            if record.args:
                if isinstance(record.args, dict):
                    record.args = {
                        redact_secrets(str(k)): self._redact_arg(v)
                        for k, v in record.args.items()
                    }
                elif isinstance(record.args, tuple):
                    record.args = tuple(self._redact_arg(a) for a in record.args)
                else:
                    record.args = self._redact_arg(record.args)
            if (
                isinstance(record.exc_info, tuple)
                and len(record.exc_info) == 3
                and record.exc_info[0] is not None
                and record.exc_text is None
            ):
                record.exc_text = logging.Formatter().formatException(record.exc_info)
            if isinstance(record.exc_text, str):
                record.exc_text = redact_secrets(record.exc_text)
            return True

    SecretRedactingFilter.__qualname__ = "SecretRedactingFilter"
    return SecretRedactingFilter


def __getattr__(name: str) -> Any:
    """Lazy-load logging and SecretRedactingFilter so CLI startup avoids eager logging import."""
    if name == "SecretRedactingFilter":
        with _FILTER_LOCK:
            cached = globals().get("SecretRedactingFilter")
            if cached is None:
                cached = _build_secret_redacting_filter()
                globals()["SecretRedactingFilter"] = cached
            return cached
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted({*globals().keys(), "SecretRedactingFilter"})
