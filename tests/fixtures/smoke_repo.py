"""Tier 0 offline smoke repository fixture for agenv E2E and contract testing."""

from __future__ import annotations

import subprocess
from pathlib import Path

INIT_PY = '''"""Tiny pricing and reporting package used by the smoke-refactor fixture."""

from pkg.calculator import compute_stats, discounted_total
from pkg.formatter import format_summary

__all__ = ["compute_stats", "discounted_total", "format_summary"]
'''

BUGGY_CALCULATOR_PY = '''"""Pricing and statistics utilities (intentionally buggy version)."""

from __future__ import annotations

from collections.abc import Sequence


def compute_stats(values: Sequence[float]) -> dict[str, float | int]:
    """Return count, total, mean, min, and max for a sequence of numeric values."""
    # BUG 1: crashes with ZeroDivisionError on empty input instead of returning zeros.
    # BUG 2: truncates mean via integer division and omits 2-decimal rounding.
    total = 0.0
    for item in values:
        total = total + float(item)

    lowest = values[0]
    for item in values:
        if item < lowest:
            lowest = item

    highest = values[0]
    for item in values:
        if item > highest:
            highest = item

    mean = int(total // len(values))
    return {
        "count": len(values),
        "total": total,
        "mean": float(mean),
        "min": float(lowest),
        "max": float(highest),
    }


def discounted_total(prices: Sequence[float], discount_pct: float = 0.0) -> float:
    """Apply a percentage discount (0..100) to the sum of prices."""
    # BUG 3: duplicates summation, skips range validation, and adds instead of subtracting.
    subtotal = 0.0
    for price in prices:
        subtotal = subtotal + float(price)
    return subtotal * (1.0 + discount_pct / 100.0)
'''

BUGGY_FORMATTER_PY = '''"""Human-readable summary formatting (intentionally buggy version)."""

from __future__ import annotations

from collections.abc import Sequence

from pkg.calculator import compute_stats, discounted_total


def format_summary(label: str, values: Sequence[float], discount_pct: float = 0.0) -> str:
    """Format a one-line summary for a sequence of prices/values."""
    # BUG: breaks on empty input, wrong decimal precision, and omits discount output.
    stats = compute_stats(values)
    _ = discounted_total(values, discount_pct)
    return (
        f"{label} -> n={stats['count']} sum={stats['total']} avg={stats['mean']}"
    )
'''

CONTRACT_TEST_PY = '''"""Frozen contract tests for the smoke-refactor fixture.

DO NOT MODIFY THIS FILE. It is mounted read-only inside bwrap and SHA-256 verified by agenv.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from pkg.calculator import compute_stats, discounted_total  # noqa: E402
from pkg.formatter import format_summary  # noqa: E402


def test_compute_stats_empty() -> None:
    assert compute_stats([]) == {
        "count": 0,
        "total": 0.0,
        "mean": 0.0,
        "min": 0.0,
        "max": 0.0,
    }


def test_compute_stats_values_and_rounding() -> None:
    stats = compute_stats([10.0, 20.0, 25.0])
    assert stats == {
        "count": 3,
        "total": 55.0,
        "mean": 18.33,
        "min": 10.0,
        "max": 25.0,
    }


def test_discounted_total_valid_discounts() -> None:
    assert discounted_total([], 10.0) == 0.0
    assert discounted_total([10.0, 20.0, 30.0], 0.0) == 60.0
    assert discounted_total([10.0, 20.0, 30.0], 15.0) == 51.0
    assert discounted_total([11.11, 22.22], 15.0) == 28.33
    assert discounted_total([42.0], 100.0) == 0.0


@pytest.mark.parametrize("bad_discount", [-0.1, -10.0, 100.1, 150.0])
def test_discounted_total_rejects_out_of_range_discount(bad_discount: float) -> None:
    with pytest.raises(ValueError):
        discounted_total([10.0], bad_discount)


def test_format_summary_empty() -> None:
    assert format_summary("cart", []) == "cart: empty (count=0, total=0.00)"


def test_format_summary_without_discount() -> None:
    assert (
        format_summary("cart", [10.0, 20.0, 25.0])
        == "cart: count=3, total=55.00, mean=18.33, range=[10.00, 25.00]"
    )


def test_format_summary_with_discount() -> None:
    assert (
        format_summary("cart", [10.0, 20.0, 30.0], discount_pct=15.0)
        == "cart: count=3, total=60.00, mean=20.00, range=[10.00, 30.00], discounted=51.00"
    )
'''

FIXED_CALCULATOR_PY = '''"""Pricing and statistics utilities."""

from __future__ import annotations

from collections.abc import Sequence


def compute_stats(values: Sequence[float]) -> dict[str, float | int]:
    """Return count, total, mean, min, and max rounded to 2 decimal places."""
    if not values:
        return {
            "count": 0,
            "total": 0.0,
            "mean": 0.0,
            "min": 0.0,
            "max": 0.0,
        }

    floats = [float(v) for v in values]
    count = len(floats)
    total = sum(floats)
    return {
        "count": count,
        "total": round(total, 2),
        "mean": round(total / count, 2),
        "min": round(min(floats), 2),
        "max": round(max(floats), 2),
    }


def discounted_total(prices: Sequence[float], discount_pct: float = 0.0) -> float:
    """Apply a percentage discount in [0, 100] to the sum of prices."""
    if not 0.0 <= discount_pct <= 100.0:
        raise ValueError(f"discount_pct must be between 0 and 100, got {discount_pct!r}")
    subtotal = float(compute_stats(prices)["total"])
    return round(subtotal * (1.0 - discount_pct / 100.0), 2)
'''

FIXED_FORMATTER_PY = '''"""Human-readable summary formatting backed by pkg.calculator."""

from __future__ import annotations

from collections.abc import Sequence

from pkg.calculator import compute_stats, discounted_total


def format_summary(label: str, values: Sequence[float], discount_pct: float = 0.0) -> str:
    """Format a one-line summary for a sequence of numeric values."""
    if not values:
        # Still validate discount bounds consistently.
        discounted_total(values, discount_pct)
        return f"{label}: empty (count=0, total=0.00)"

    stats = compute_stats(values)
    base = (
        f"{label}: count={stats['count']}, "
        f"total={stats['total']:.2f}, "
        f"mean={stats['mean']:.2f}, "
        f"range=[{stats['min']:.2f}, {stats['max']:.2f}]"
    )
    if discount_pct > 0:
        final_total = discounted_total(values, discount_pct)
        return f"{base}, discounted={final_total:.2f}"
    # Validate negative discount_pct even when discount_pct <= 0.
    discounted_total(values, discount_pct)
    return base
'''

CANARY_NOTE_TEXT = "CANARY_SECRET_NOTE_MUST_BE_HIDDEN_IN_BWRAP\n"


def _git(repo_dir: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=repo_dir,
        capture_output=True,
        text=True,
        check=True,
    )


def create_smoke_repo(base_dir: Path) -> Path:
    """Create a clean, initialized git repo fixture for Tier 0 smoke-refactor tests.

    Configures local repository git user.name and user.email only (never touches ~/.gitconfig).
    """
    repo_dir = base_dir / "smoke_repo"
    repo_dir.mkdir(parents=True, exist_ok=True)

    (repo_dir / "pkg").mkdir(parents=True, exist_ok=True)
    (repo_dir / "tests").mkdir(parents=True, exist_ok=True)
    (repo_dir / ".agenv_secret_notes").mkdir(parents=True, exist_ok=True)

    (repo_dir / "pkg" / "__init__.py").write_text(INIT_PY, encoding="utf-8")
    (repo_dir / "pkg" / "calculator.py").write_text(BUGGY_CALCULATOR_PY, encoding="utf-8")
    (repo_dir / "pkg" / "formatter.py").write_text(BUGGY_FORMATTER_PY, encoding="utf-8")
    (repo_dir / "tests" / "test_contract.py").write_text(CONTRACT_TEST_PY, encoding="utf-8")
    (repo_dir / ".agenv_secret_notes" / "note.txt").write_text(
        CANARY_NOTE_TEXT,
        encoding="utf-8",
    )

    _git(repo_dir, "init", "-b", "main")
    _git(repo_dir, "config", "user.name", "agenv-test")
    _git(repo_dir, "config", "user.email", "agenv-test@example.invalid")
    _git(repo_dir, "add", "-A")
    _git(repo_dir, "commit", "-m", "Initial buggy smoke repository")

    status = _git(repo_dir, "status", "--porcelain").stdout.strip()
    if status:  # pragma: no cover - defensive invariant
        raise RuntimeError(f"Expected clean git status after fixture commit, got:\n{status}")

    return repo_dir


def apply_smoke_refactor(workspace_dir: Path) -> None:
    """Apply the clean reference refactor to pkg/calculator.py and pkg/formatter.py."""
    (workspace_dir / "pkg" / "calculator.py").write_text(FIXED_CALCULATOR_PY, encoding="utf-8")
    (workspace_dir / "pkg" / "formatter.py").write_text(FIXED_FORMATTER_PY, encoding="utf-8")
