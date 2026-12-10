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
)

_TOKEN_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"sk-[A-Za-z0-9_-]{12,}"),
    re.compile(r"(?i)(authorization\s*[:=]\s*bearer\s+)(\S+)"),
    re.compile(r"(?i)(x-api-key\s*[:=]\s*)(\S+)"),
)


def redact_secrets(text: str, extra_secrets: Iterable[str] = ()) -> str:
    """Mask known secret values and API token patterns in arbitrary text."""
    redacted = text
    candidates = [os.environ.get(var, "") for var in SECRET_ENV_VARS]
    candidates.extend(extra_secrets)
    for secret in candidates:
        if secret and len(secret) >= 6:
            redacted = redacted.replace(secret, "[REDACTED]")

    redacted = _TOKEN_PATTERNS[0].sub("[REDACTED_KEY]", redacted)
    redacted = _TOKEN_PATTERNS[1].sub(r"\1[REDACTED]", redacted)
    redacted = _TOKEN_PATTERNS[2].sub(r"\1[REDACTED]", redacted)
    return redacted


class SecretRedactingFilter(logging.Filter):
    """Logging filter that strips secrets from log records before emission."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_secrets(record.msg)
        if record.args:
            if isinstance(record.args, dict):
                record.args = {
                    k: redact_secrets(v) if isinstance(v, str) else v
                    for k, v in record.args.items()
                }
            elif isinstance(record.args, tuple):
                record.args = tuple(
                    redact_secrets(a) if isinstance(a, str) else a for a in record.args
                )
        return True
