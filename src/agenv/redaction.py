"""Secret redaction helpers enforced across all logs, state files, and CLI output."""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Iterable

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

_SECRET_ENV_SUFFIXES: tuple[str, ...] = (
    "_API_KEY",
    "_AUTH_TOKEN",
    "_ACCESS_TOKEN",
    "_SECRET_KEY",
    "_PRIVATE_KEY",
)

_KEY_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"sk-[A-Za-z0-9_-]{12,}"),
    re.compile(r"AIza[0-9A-Za-z_-]{35}"),
    re.compile(r"(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{22,})"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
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
    for var in SECRET_ENV_VARS:
        raw = os.environ.get(var, "")
        for candidate in (raw, raw.strip()):
            if candidate and len(candidate) >= 6 and candidate not in seen:
                seen.add(candidate)
                values.append(candidate)

    for var, raw in os.environ.items():
        if var in SECRET_ENV_VARS:
            continue
        upper = var.upper()
        if any(upper.endswith(suffix) for suffix in _SECRET_ENV_SUFFIXES):
            for candidate in (raw, raw.strip()):
                if candidate and len(candidate) >= 8 and candidate not in seen:
                    seen.add(candidate)
                    values.append(candidate)
    return values


def redact_secrets(text: str, extra_secrets: Iterable[str] = ()) -> str:
    """Mask known secret values and API token patterns in arbitrary text."""
    redacted = text
    candidates = _collect_env_secrets()
    for raw_extra in extra_secrets:
        for candidate in (raw_extra, raw_extra.strip()):
            if candidate and len(candidate) >= 6 and candidate not in candidates:
                candidates.append(candidate)

    # Replace longest secrets first so shorter substrings do not leave fragments behind.
    for secret in sorted(candidates, key=len, reverse=True):
        redacted = redacted.replace(secret, "[REDACTED]")

    for pattern in _KEY_PATTERNS:
        redacted = pattern.sub("[REDACTED_KEY]", redacted)
    for pattern in _PREFIXED_SECRET_PATTERNS:
        redacted = pattern.sub(r"\1[REDACTED]", redacted)
    return redacted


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
                    redact_secrets(str(k)): self._redact_arg(v) for k, v in record.args.items()
                }
            elif isinstance(record.args, tuple):
                record.args = tuple(self._redact_arg(a) for a in record.args)
            else:
                record.args = self._redact_arg(record.args)
        if isinstance(record.exc_text, str):
            record.exc_text = redact_secrets(record.exc_text)
        return True
