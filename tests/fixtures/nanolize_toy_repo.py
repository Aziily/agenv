"""Tier 1 toy repository fixture (`ledgerkit`) for NVlabs/nanolize E2E tests.

Modeled after `NVlabs/nanolize/examples/capability_project/` with a standard
`src/` layout, `pyproject.toml`, clean `unittest`/`pytest` test suite, and an
upstream-compatible `capabilities.json` manifest.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

PYPROJECT_TOML = """\
[build-system]
requires = ["setuptools>=68"]
build-backend = "setuptools.build_meta"

[project]
name = "ledgerkit"
version = "0.1.0"
description = "Small pure-Python ledger aggregation and reporting library"
requires-python = ">=3.11"
dependencies = []

[tool.setuptools.packages.find]
include = ["ledgerkit*"]

[tool.pytest.ini_options]
pythonpath = ["."]
testpaths = ["tests"]
"""

INIT_PY = '''"""Public entrypoint for the ledgerkit core and normalization APIs."""

from __future__ import annotations

from ledgerkit.core import LedgerEntry, account_balances, category_totals, parse_entries
from ledgerkit.shared import format_money, normalize_account, normalize_currency

__all__ = [
    "LedgerEntry",
    "account_balances",
    "category_totals",
    "format_money",
    "normalize_account",
    "normalize_currency",
    "parse_entries",
]
'''

SHARED_PY = '''"""Shared normalization and formatting utilities for ledgerkit."""

from __future__ import annotations

import re


def normalize_account(name: str) -> str:
    """Normalize an account or category identifier into canonical lowercase text."""
    if not isinstance(name, str):
        raise TypeError("account name must be a string")
    raw_value = name.strip()
    replaced_underscores = raw_value.replace("_", " ")
    replaced_hyphens = replaced_underscores.replace("-", " ")
    parts = re.split(r"\\s+", replaced_hyphens)
    cleaned_parts: list[str] = []
    for part in parts:
        if part:
            cleaned_parts.append(part.casefold())
    canonical = " ".join(cleaned_parts)
    if not canonical:
        raise ValueError("account name must not be empty")
    return canonical


def normalize_currency(code: str | None) -> str:
    """Normalize a 3-letter ISO currency code, defaulting blank values to USD."""
    if code is None:
        return "USD"
    if not isinstance(code, str):
        raise TypeError("currency code must be a string or None")
    trimmed = code.strip()
    if not trimmed:
        return "USD"
    upper = trimmed.upper()
    if len(upper) != 3 or not upper.isascii() or not upper.isalpha():
        raise ValueError("currency must be a 3-letter ISO code")
    return upper


def format_money(amount: float, currency: str = "USD") -> str:
    """Render a numeric amount with its normalized currency code and two decimals."""
    normalized_currency = normalize_currency(currency)
    numeric_value = round(float(amount), 2)
    if numeric_value == 0.0:
        numeric_value = 0.0
    sign_prefix = "-" if numeric_value < 0.0 else ""
    absolute_value = -numeric_value if numeric_value < 0.0 else numeric_value
    formatted_number = f"{absolute_value:,.2f}"
    return f"{sign_prefix}{normalized_currency} {formatted_number}"
'''

CORE_PY = '''"""Core ledger parsing and aggregation workflows for ledgerkit."""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from ledgerkit.shared import normalize_account, normalize_currency


@dataclass(frozen=True)
class LedgerEntry:
    """Immutable normalized transaction row."""

    account: str
    category: str
    amount: float
    currency: str = "USD"


def parse_entries(rows: Iterable[Mapping[str, object]]) -> list[LedgerEntry]:
    """Validate and convert raw mapping records into normalized LedgerEntry items."""
    parsed_entries: list[LedgerEntry] = []
    for row in rows:
        if not isinstance(row, Mapping):
            raise TypeError("each ledger row must be a mapping")
        for required_key in ("account", "category", "amount"):
            if required_key not in row:
                raise ValueError(f"ledger row missing required key: {required_key}")
        account_value = normalize_account(str(row["account"]))
        category_value = normalize_account(str(row["category"]))
        raw_amount = row["amount"]
        if isinstance(raw_amount, bool) or not isinstance(raw_amount, (int, float)):
            raise ValueError("ledger row amount must be numeric")
        amount_value = float(raw_amount)
        if not math.isfinite(amount_value):
            raise ValueError("ledger row amount must be finite")
        raw_currency = row.get("currency")
        if raw_currency is not None and not isinstance(raw_currency, str):
            raise TypeError("currency code must be a string or None")
        currency_value = normalize_currency(raw_currency)
        entry = LedgerEntry(account_value, category_value, round(amount_value, 2), currency_value)
        parsed_entries.append(entry)
    return parsed_entries


def account_balances(
    entries: Iterable[LedgerEntry], *, currency: str = "USD", min_abs: float = 0.0
) -> dict[str, float]:
    """Aggregate per-account balances for a currency with an inclusive minimum magnitude."""
    if min_abs < 0.0:
        raise ValueError("min_abs must be nonnegative")
    target_currency = normalize_currency(currency)
    accumulator: dict[str, float] = {}
    for entry in entries:
        if normalize_currency(entry.currency) != target_currency:
            continue
        account_key = normalize_account(entry.account)
        previous_total = accumulator.get(account_key, 0.0)
        accumulator[account_key] = previous_total + float(entry.amount)
    filtered_balances: dict[str, float] = {}
    for account_name in sorted(accumulator.keys()):
        rounded_balance = round(accumulator[account_name], 2)
        if rounded_balance == 0.0:
            rounded_balance = 0.0
        if abs(rounded_balance) >= min_abs:
            filtered_balances[account_name] = rounded_balance
    return filtered_balances


def category_totals(entries: Iterable[LedgerEntry], *, currency: str = "USD") -> dict[str, float]:
    """Aggregate per-category net amounts for a single normalized currency."""
    target_currency = normalize_currency(currency)
    totals_by_category: dict[str, float] = {}
    for entry in entries:
        if normalize_currency(entry.currency) != target_currency:
            continue
        category_key = normalize_account(entry.category)
        previous_amount = totals_by_category.get(category_key, 0.0)
        totals_by_category[category_key] = previous_amount + float(entry.amount)
    result: dict[str, float] = {}
    for category_name in sorted(totals_by_category.keys()):
        rounded_total = round(totals_by_category[category_name], 2)
        result[category_name] = 0.0 if rounded_total == 0.0 else rounded_total
    return result
'''

REPORT_PY = '''"""Optional structured and Markdown reporting for ledgerkit."""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from ledgerkit.core import account_balances, category_totals, parse_entries
from ledgerkit.shared import format_money, normalize_currency


def summarize_ledger(
    rows: Iterable[Mapping[str, object]], *, currency: str = "USD"
) -> dict[str, object]:
    """Return a structured summary dictionary for ledger rows in one currency."""
    target_currency = normalize_currency(currency)
    matching_entries = [e for e in parse_entries(rows) if e.currency == target_currency]
    net_total = 0.0
    for entry in matching_entries:
        net_total = net_total + entry.amount
    net_total = round(net_total, 2)
    if net_total == 0.0:
        net_total = 0.0
    return {
        "currency": target_currency,
        "entry_count": len(matching_entries),
        "net_total": net_total,
        "balances": account_balances(matching_entries, currency=target_currency),
        "categories": category_totals(matching_entries, currency=target_currency),
    }


def render_markdown_report(
    rows: Iterable[Mapping[str, object]],
    *,
    title: str = "Ledger Summary",
    currency: str = "USD",
    limit: int = 10,
) -> str:
    """Render a deterministic Markdown ledger summary and ranked account table."""
    if limit < 0:
        raise ValueError("limit must be nonnegative")
    summary = summarize_ledger(rows, currency=currency)
    target_currency = str(summary["currency"])
    entry_count = int(summary["entry_count"])
    net_total = float(summary["net_total"])
    balances: dict[str, float] = dict(summary["balances"])  # type: ignore[arg-type]
    ranked_accounts = sorted(balances.items(), key=lambda item: (-abs(item[1]), item[0]))
    displayed_accounts = ranked_accounts[:limit]
    lines: list[str] = [
        f"# {title}",
        "",
        f"Currency: {target_currency}",
        f"Entries: {entry_count}",
        f"Net Total: {format_money(net_total, target_currency)}",
        "",
        "| Account | Balance |",
        "| --- | ---: |",
    ]
    for account_name, balance_value in displayed_accounts:
        lines.append(f"| {account_name} | {format_money(balance_value, target_currency)} |")
    if entry_count == 0:
        lines.extend(["", "No entries found."])
    elif len(displayed_accounts) < len(ranked_accounts):
        omitted_count = len(ranked_accounts) - len(displayed_accounts)
        lines.extend(["", f"{omitted_count} additional accounts omitted."])
    return "\\n".join(lines) + "\\n"
'''

TEST_CORE_PY = '''"""Unit tests for ledgerkit.shared and ledgerkit.core."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT_DIR = str(Path(__file__).resolve().parents[1])
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from ledgerkit import (  # noqa: E402
    LedgerEntry,
    account_balances,
    category_totals,
    format_money,
    normalize_account,
    normalize_currency,
    parse_entries,
)


class SharedHelpersTests(unittest.TestCase):
    def test_normalize_account_variants(self) -> None:
        self.assertEqual(normalize_account("  Operating_Cash-Main  "), "operating cash main")
        self.assertEqual(normalize_account("Café__Payroll"), "café payroll")
        with self.assertRaises(ValueError):
            normalize_account("   ---___  ")

    def test_normalize_currency_and_money_formatting(self) -> None:
        self.assertEqual(normalize_currency(None), "USD")
        self.assertEqual(normalize_currency("  eur "), "EUR")
        with self.assertRaises(ValueError):
            normalize_currency("US1")
        self.assertEqual(format_money(1234.5, "usd"), "USD 1,234.50")
        self.assertEqual(format_money(-42.1, "EUR"), "-EUR 42.10")
        self.assertEqual(format_money(-0.001, "USD"), "USD 0.00")


class CoreAggregationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.rows = [
            {"account": "Ops_Cash", "category": "Revenue", "amount": 250.5, "currency": "usd"},
            {"account": "ops-cash", "category": "Cloud-Hosting", "amount": -50.25},
            {"account": "Reserve", "category": "Revenue", "amount": 100.0, "currency": "USD"},
            {"account": "EU_Bank", "category": "Revenue", "amount": 75.0, "currency": "EUR"},
        ]

    def test_parse_entries_and_validation(self) -> None:
        entries = parse_entries(self.rows)
        self.assertEqual(len(entries), 4)
        self.assertEqual(entries[0], LedgerEntry("ops cash", "revenue", 250.5, "USD"))
        self.assertEqual(entries[3].currency, "EUR")
        with self.assertRaises(ValueError):
            parse_entries([{"account": "cash", "category": "misc"}])
        with self.assertRaises(ValueError):
            parse_entries([{"account": "cash", "category": "misc", "amount": True}])

    def test_account_balances_and_category_totals(self) -> None:
        entries = parse_entries(self.rows)
        self.assertEqual(
            account_balances(entries, currency="USD"),
            {"ops cash": 200.25, "reserve": 100.0},
        )
        self.assertEqual(
            account_balances(entries, currency="USD", min_abs=150.0),
            {"ops cash": 200.25},
        )
        self.assertEqual(
            account_balances(entries, currency="EUR"),
            {"eu bank": 75.0},
        )
        self.assertEqual(
            category_totals(entries, currency="USD"),
            {"cloud hosting": -50.25, "revenue": 350.5},
        )
        with self.assertRaises(ValueError):
            account_balances(entries, min_abs=-1.0)


if __name__ == "__main__":
    unittest.main()
'''

TEST_REPORT_PY = '''"""Unit tests for ledgerkit.report."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT_DIR = str(Path(__file__).resolve().parents[1])
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from ledgerkit.report import render_markdown_report, summarize_ledger  # noqa: E402


class LedgerReportTests(unittest.TestCase):
    def setUp(self) -> None:
        self.rows = [
            {"account": "Ops_Cash", "category": "Sales", "amount": 300.0, "currency": "USD"},
            {"account": "Ops Cash", "category": "Infra", "amount": -75.5, "currency": "USD"},
            {"account": "Tax-Escrow", "category": "Tax", "amount": -50.0, "currency": "USD"},
            {"account": "EU_Bank", "category": "Sales", "amount": 40.0, "currency": "EUR"},
        ]

    def test_summarize_ledger(self) -> None:
        summary = summarize_ledger(self.rows, currency="usd")
        self.assertEqual(summary["currency"], "USD")
        self.assertEqual(summary["entry_count"], 3)
        self.assertEqual(summary["net_total"], 174.5)
        self.assertEqual(
            summary["balances"],
            {"ops cash": 224.5, "tax escrow": -50.0},
        )
        self.assertEqual(
            summary["categories"],
            {"infra": -75.5, "sales": 300.0, "tax": -50.0},
        )

    def test_render_markdown_report_truncation_and_empty(self) -> None:
        rendered = render_markdown_report(self.rows, title="Q1 Ledger", limit=1)
        self.assertTrue(
            rendered.startswith(
                "# Q1 Ledger\\n\\nCurrency: USD\\nEntries: 3\\nNet Total: USD 174.50\\n"
            )
        )
        self.assertIn("| ops cash | USD 224.50 |", rendered)
        self.assertIn("1 additional accounts omitted.", rendered)

        empty = render_markdown_report([], title="Empty")
        self.assertTrue(empty.endswith("No entries found.\\n"))

        with self.assertRaises(ValueError):
            render_markdown_report(self.rows, limit=-1)


if __name__ == "__main__":
    unittest.main()
'''


def _capabilities_manifest() -> dict[str, object]:
    """Build an upstream-schema capabilities.json manifest for ledgerkit."""
    return {
        "schema_version": 1,
        "name": "LedgerKit capability example",
        "goal": (
            "Preserve ledger normalization, parsing, balance aggregation, and "
            "Markdown reporting while simplifying redundant implementation code."
        ),
        "capabilities": [
            {
                "id": "app",
                "label": "LedgerKit workflows",
                "parent": None,
                "required": True,
                "description": "Container for the supported ledgerkit workflows.",
                "paths": [],
                "depends_on": [],
            },
            {
                "id": "shared",
                "label": "Shared normalization and money formatting",
                "parent": "app",
                "required": True,
                "description": (
                    "Canonical account/category normalization, ISO currency normalization, "
                    "and signed two-decimal money formatting."
                ),
                "paths": ["ledgerkit/shared.py"],
                "depends_on": [],
                "evidence": ["ledgerkit/shared.py", "tests/test_core.py"],
            },
            {
                "id": "core",
                "label": "Ledger parsing and balance aggregation",
                "parent": "app",
                "required": True,
                "description": (
                    "Public ledgerkit entry parsing, per-account balance aggregation, "
                    "and per-category totals."
                ),
                "paths": ["ledgerkit/__init__.py", "ledgerkit/core.py"],
                "depends_on": ["shared"],
                "evidence": [
                    "ledgerkit/__init__.py",
                    "ledgerkit/core.py",
                    "tests/test_core.py",
                ],
            },
            {
                "id": "report",
                "label": "Ledger summary and Markdown reporting",
                "parent": "app",
                "description": (
                    "Optional structured ledger summary and ranked Markdown report output."
                ),
                "paths": ["ledgerkit/report.py"],
                "depends_on": ["core", "shared"],
                "evidence": ["ledgerkit/report.py", "tests/test_report.py"],
            },
        ],
        "checks": [
            {
                "name": "original-core",
                "argv": ["python", "-B", "-m", "unittest", "tests/test_core.py"],
                "capabilities": ["core", "shared"],
                "role": "original",
                "compare": "exit",
                "inputs": ["tests/test_core.py"],
                "timeout": 20,
            },
            {
                "name": "original-report",
                "argv": ["python", "-B", "-m", "unittest", "tests/test_report.py"],
                "capabilities": ["report"],
                "role": "original",
                "compare": "exit",
                "inputs": ["tests/test_report.py"],
                "timeout": 20,
            },
        ],
    }


def _git(repo_dir: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=repo_dir,
        capture_output=True,
        text=True,
        check=True,
    )


def create_nanolize_toy_repo(base_dir: Path) -> Path:
    """Create a clean, git-initialized `ledgerkit` Python package repository.

    Configures local repository git `user.name`/`user.email` only and leaves
    `git status --porcelain` completely empty.
    """
    repo_dir = Path(base_dir) / "ledgerkit"
    repo_dir.mkdir(parents=True, exist_ok=True)

    pkg_dir = repo_dir / "ledgerkit"
    tests_dir = repo_dir / "tests"
    pkg_dir.mkdir(parents=True, exist_ok=True)
    tests_dir.mkdir(parents=True, exist_ok=True)

    (repo_dir / "pyproject.toml").write_text(PYPROJECT_TOML, encoding="utf-8")
    (pkg_dir / "__init__.py").write_text(INIT_PY, encoding="utf-8")
    (pkg_dir / "shared.py").write_text(SHARED_PY, encoding="utf-8")
    (pkg_dir / "core.py").write_text(CORE_PY, encoding="utf-8")
    (pkg_dir / "report.py").write_text(REPORT_PY, encoding="utf-8")
    (tests_dir / "test_core.py").write_text(TEST_CORE_PY, encoding="utf-8")
    (tests_dir / "test_report.py").write_text(TEST_REPORT_PY, encoding="utf-8")
    (repo_dir / "capabilities.json").write_text(
        json.dumps(_capabilities_manifest(), indent=2) + "\n",
        encoding="utf-8",
    )

    _git(repo_dir, "init", "-b", "main")
    _git(repo_dir, "config", "user.name", "agenv-test")
    _git(repo_dir, "config", "user.email", "agenv-test@example.invalid")
    _git(repo_dir, "add", "-A")
    _git(repo_dir, "commit", "-m", "Initial ledgerkit toy repository")

    status = _git(repo_dir, "status", "--porcelain").stdout.strip()
    if status:  # pragma: no cover - defensive invariant
        raise RuntimeError(f"Expected clean git status after fixture commit, got:\n{status}")

    return repo_dir
