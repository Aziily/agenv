"""Typed exception hierarchy for agenv."""

from __future__ import annotations


class AgenvError(Exception):
    """Base exception for all agenv operational errors."""

    exit_code: int = 1


class RecipeValidationError(AgenvError):
    """Raised when an agenv.toml recipe fails schema or invariant validation."""

    exit_code: int = 2


class MissingDependencyError(AgenvError):
    """Raised when a required system binary or runtime dependency is missing."""

    exit_code: int = 3


class SandboxError(AgenvError):
    """Raised when sandbox setup or execution fails (never silently downgraded)."""

    exit_code: int = 4


class TamperDetectedError(AgenvError):
    """Raised when SHA-256 protected files were modified, deleted, or added."""

    exit_code: int = 5


class RunStateError(AgenvError):
    """Raised on invalid run_id lookup or disallowed state machine transition."""

    exit_code: int = 6
