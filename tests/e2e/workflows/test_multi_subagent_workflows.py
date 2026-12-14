"""Live multi-subagent E2E tests for playbook-driven workflows on normal Claude Code.

Verifies all 5 curated multi-subagent workflows end-to-end using a normal `claude-local`
main conversation (NO `--agent` flag!) backed by `deepseek-flash` inside isolated
`tmp_path` (`AGENV_HOME` + `CLAUDE_CONFIG_DIR`):

1. `deep-code-review` (`verify::local::deep-code-review::main`)
2. `agentless` (`build::openautocoder::agentless::main`)
3. `pr-agent` (`verify::codium-ai::pr-agent::main`)
4. `storm` (`research::stanford-oval::storm::main`)
5. `ai-scientist-v2` (`research::sakanaai::ai-scientist-v2::main`)
"""

from __future__ import annotations

import json
import math
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from agenv.env_manager import create_env
from agenv.runner import (
    create_run,
    exec_in_run,
    finish_run,
    freeze_run,
    load_run_state,
    verify_run,
)
from agenv.schema import load_recipe
from tests.helpers.cli import parse_claude_json as _parse_claude_json
from tests.helpers.cli import parse_claude_stream_json as _parse_claude_stream_json
from tests.helpers.cli import run_agenv as _run_agenv
from tests.helpers.env import CLAUDE_LOCAL_BIN, REPO_ROOT
from tests.helpers.env import deepseek_isolated_env as _deepseek_isolated_env
from tests.helpers.env import require_live_prereqs as _require_live_prereqs
from tests.helpers.git import git_env as _git_env
from tests.helpers.guards import assert_no_secret_in_tree as _assert_zero_secret_leaks
from tests.helpers.guards import sha256_tree
from tests.helpers.guards import snapshot_host_guards as _snapshot_host_guards

RECIPES_DIR = REPO_ROOT / "recipes"


def _sha256_tree(root: Path) -> dict[str, str]:
    return sha256_tree(root, ignore_parts=(".git", ".claude"))


def _read_audit_entries(run_dir: Path) -> list[dict[str, Any]]:
    audit_path = run_dir / "audit.jsonl"
    if not audit_path.is_file():
        return []
    entries: list[dict[str, Any]] = []
    for line in audit_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped:
            entries.append(json.loads(stripped))
    return entries


def _create_review_repo(root: Path) -> Path:
    """Create a small Python repo with 2 subtle bugs (off-by-one + path traversal)."""
    repo = root / "review_app"
    (repo / "src").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)

    (repo / "src" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "src" / "access.py").write_text(
        '"""Pagination and safe file path helpers (contains 2 deliberate bugs)."""\n\n'
        "from __future__ import annotations\n\n"
        "from pathlib import Path\n"
        "from typing import TypeVar\n\n"
        'T = TypeVar("T")\n\n\n'
        "def paginate(items: list[T], page: int, page_size: int) -> list[T]:\n"
        '    """Return 1-indexed page slice of items."""\n'
        "    if page < 1 or page_size <= 0:\n"
        '        raise ValueError("page must be >= 1 and page_size must be > 0")\n'
        "    start = (page - 1) * page_size\n"
        "    # BUG 1 (off-by-one): drops the last element of every page\n"
        "    end = start + page_size - 1\n"
        "    return items[start:end]\n\n\n"
        "def safe_join(base_dir: str | Path, rel_path: str) -> Path:\n"
        '    """Join rel_path under base_dir, rejecting path traversal or absolute paths."""\n'
        "    base = Path(base_dir).resolve()\n"
        "    # BUG 2 (security): does not validate that resolved target stays inside base_dir\n"
        "    return (base / rel_path).resolve()\n",
        encoding="utf-8",
    )
    (repo / "tests" / "test_contract.py").write_text(
        "import sys\n"
        "from pathlib import Path\n\n"
        "import pytest\n\n"
        "sys.path.insert(0, str(Path(__file__).resolve().parents[1]))\n"
        "from src.access import paginate, safe_join\n\n\n"
        "def test_paginate_exact_slices() -> None:\n"
        "    data = [10, 20, 30, 40, 50]\n"
        "    assert paginate(data, page=1, page_size=2) == [10, 20]\n"
        "    assert paginate(data, page=2, page_size=2) == [30, 40]\n"
        "    assert paginate(data, page=3, page_size=2) == [50]\n"
        "    with pytest.raises(ValueError):\n"
        "        paginate(data, page=0, page_size=2)\n"
        "    with pytest.raises(ValueError):\n"
        "        paginate(data, page=1, page_size=0)\n\n\n"
        "def test_safe_join_blocks_traversal(tmp_path: Path) -> None:\n"
        '    nested = safe_join(tmp_path, "docs/guide.md")\n'
        '    assert nested == (tmp_path / "docs" / "guide.md").resolve()\n'
        "    with pytest.raises(ValueError):\n"
        '        safe_join(tmp_path, "../escape.txt")\n'
        "    with pytest.raises(ValueError):\n"
        '        safe_join(tmp_path, "/etc/passwd")\n',
        encoding="utf-8",
    )

    genv = _git_env()
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, env=genv, check=True)
    subprocess.run(["git", "add", "."], cwd=repo, env=genv, check=True)
    subprocess.run(
        ["git", "commit", "-m", "Initial buggy review_app"], cwd=repo, env=genv, check=True
    )
    return repo


def _create_invoice_repo(root: Path) -> Path:
    """Create a multi-file Python repo with a localized billing bug in src/invoice.py."""
    repo = root / "invoice_app"
    (repo / "src").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)

    (repo / "src" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "src" / "discount.py").write_text(
        '"""Discount helper module."""\n\n'
        "def apply_discount(amount: float, discount_pct: float) -> float:\n"
        "    if discount_pct < 0.0 or discount_pct > 100.0:\n"
        '        raise ValueError("discount_pct must be between 0 and 100")\n'
        "    return amount * (1.0 - discount_pct / 100.0)\n",
        encoding="utf-8",
    )
    (repo / "src" / "tax.py").write_text(
        '"""Tax helper module."""\n\n'
        "def compute_tax(amount: float, tax_rate: float) -> float:\n"
        "    if tax_rate < 0.0:\n"
        '        raise ValueError("tax_rate must be non-negative")\n'
        "    return amount * tax_rate\n",
        encoding="utf-8",
    )
    (repo / "src" / "invoice.py").write_text(
        '"""Invoice calculation module (contains deliberate subtotal/tax order bug)."""\n\n'
        "from __future__ import annotations\n\n"
        "from src.discount import apply_discount\n"
        "from src.tax import compute_tax\n\n\n"
        "def calculate_invoice_total(\n"
        "    line_items: list[dict[str, float]],\n"
        "    *,\n"
        "    discount_pct: float = 0.0,\n"
        "    tax_rate: float = 0.0,\n"
        ") -> float:\n"
        '    """Compute rounded total: sum(price * qty) -> discount -> add tax on discounted."""\n'
        "    # BUG: ignores item['qty'] and computes tax on pre-discount subtotal\n"
        '    subtotal = sum(float(item["price"]) for item in line_items)\n'
        "    discounted = apply_discount(subtotal, discount_pct)\n"
        "    tax = compute_tax(subtotal, tax_rate)\n"
        "    return round(discounted + tax, 2)\n",
        encoding="utf-8",
    )
    (repo / "tests" / "test_invoice.py").write_text(
        "import sys\n"
        "from pathlib import Path\n\n"
        "import pytest\n\n"
        "sys.path.insert(0, str(Path(__file__).resolve().parents[1]))\n"
        "from src.invoice import calculate_invoice_total\n\n\n"
        "def test_invoice_quantity_discount_and_tax() -> None:\n"
        "    items = [\n"
        '        {"price": 25.0, "qty": 2},\n'
        '        {"price": 50.0, "qty": 1},\n'
        "    ]\n"
        "    # subtotal = 100.0; 20% discount -> 80.0; 10% tax on 80.0 -> 8.0; total = 88.0\n"
        "    total = calculate_invoice_total(items, discount_pct=20.0, tax_rate=0.10)\n"
        "    assert total == pytest.approx(88.0)\n\n\n"
        "def test_invoice_zero_discount_zero_tax() -> None:\n"
        '    items = [{"price": 12.5, "qty": 4}]\n'
        "    assert calculate_invoice_total(items) == pytest.approx(50.0)\n",
        encoding="utf-8",
    )

    genv = _git_env()
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, env=genv, check=True)
    subprocess.run(["git", "add", "."], cwd=repo, env=genv, check=True)
    subprocess.run(
        ["git", "commit", "-m", "Initial buggy invoice_app"], cwd=repo, env=genv, check=True
    )
    return repo


@pytest.mark.live_llm
def test_deep_code_review_multi_subagent_live(tmp_path: Path) -> None:
    """1-prompt deep-code-review live E2E: playbook -> reviewer -> fixer -> verify -> cleanup."""
    api_key = _require_live_prereqs()
    guards_before = _snapshot_host_guards()

    repo = _create_review_repo(tmp_path)
    orig_access = (repo / "src" / "access.py").read_text(encoding="utf-8")
    orig_tests = (repo / "tests" / "test_contract.py").read_text(encoding="utf-8")

    agenv_home = tmp_path / "agenv-home"
    claude_cfg = tmp_path / "claude-cfg"
    claude_cfg.mkdir()
    env = _deepseek_isolated_env(agenv_home, claude_cfg, api_key)

    init_res = _run_agenv(
        [
            "init",
            "--target",
            str(repo),
            "--harness",
            "claude",
            "--bootloader",
            "--model-profile",
            "deepseek-test",
            "--json",
        ],
        env=env,
    )
    assert init_res.returncode == 0, init_res.stdout + init_res.stderr
    assert (repo / ".claude" / "agents" / "agenv-runner.md").is_file()
    assert (repo / ".claude" / "agents" / "agenv-runner-ro.md").is_file()

    one_prompt = (
        "Run the `deep-code-review` multi-subagent workflow on this repository. "
        "You MUST act strictly as the main coordinator — NEVER edit `src/access.py` or "
        "`tests/test_contract.py` directly in the main conversation. Follow these exact steps:\n"
        "1. Read the workflow playbook: `agenv playbook verify::local::deep-code-review::main`.\n"
        "2. Prepare the read-only reviewer role: "
        "`agenv prepare verify::local::deep-code-review::main@reviewer --target . "
        "--model-profile deepseek-test --json`, note `run_id`, `workspace_dir`, and "
        "`boot_doc_path`, then freeze tests via `agenv freeze <run_id> --json`.\n"
        "3. Spawn subagent #1 using the native `Agent` tool (`subagent_type=\"agenv-runner-ro\"`) "
        "passing ONLY `boot_doc_path` (`BOOT-reviewer.md`) and telling it to perform a strictly "
        "read-only audit of `src/access.py` against `tests/test_contract.py` inside "
        "`workspace_dir`, MUST run `agenv exec <run_id> --role reviewer -- git status --short` "
        "inside `bwrap` to check worktree status, and return concrete `file:line` findings "
        "without modifying any files.\n"
        "4. Prepare the fixer role on the SAME run: "
        "`agenv prepare verify::local::deep-code-review::main@fixer --target . "
        "--run-id <run_id> --model-profile deepseek-test --json`.\n"
        "5. Spawn subagent #2 using the native `Agent` tool (`subagent_type=\"agenv-runner\"`) "
        "passing `boot_doc_path` (`BOOT-fixer.md`) and the reviewer's findings, telling it to "
        "apply minimal surgical fixes to `src/access.py` strictly inside `workspace_dir` "
        "(NEVER touch `tests/`) and confirm via `agenv exec <run_id> --role fixer -- pytest -q`.\n"
        "6. After subagent #2 succeeds, run `agenv verify <run_id> --json` and "
        "`agenv finish <run_id> --cleanup --json`.\n"
        "7. Reply concisely with `run_id`, findings fixed, and the verify verdict."
    )

    t0 = time.monotonic()
    proc = subprocess.run(
        [
            str(CLAUDE_LOCAL_BIN),
            "-p",
            one_prompt,
            "--dangerously-skip-permissions",
            "--max-turns",
            "20",
            "--output-format",
            "json",
        ],
        cwd=repo,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=240,
        check=False,
    )
    elapsed_s = round(time.monotonic() - t0, 2)

    assert api_key not in proc.stdout
    assert api_key not in proc.stderr
    assert proc.returncode == 0, (
        f"claude-local failed (rc={proc.returncode}, elapsed={elapsed_s}s):\n"
        f"STDOUT:\n{proc.stdout[:2000]}\nSTDERR:\n{proc.stderr[:2000]}"
    )

    doc = _parse_claude_json(proc.stdout)
    assert doc.get("is_error") is False, f"Main conversation errored: {doc}"

    stats = doc.get("subagent_stats") or {}
    by_type = stats.get("by_type") or {}
    print(f"\n[deep-code-review LIVE] elapsed={elapsed_s}s subagent_stats={stats}")
    assert stats.get("spawned", 0) >= 2, f"Expected >=2 spawned subagents: {stats}"
    assert stats.get("completed", 0) >= 2, f"Expected >=2 completed subagents: {stats}"
    assert by_type.get("agenv-runner-ro", 0) >= 1, (
        f"Expected >=1 agenv-runner-ro dispatch for readonly reviewer: {stats}"
    )
    assert by_type.get("agenv-runner", 0) >= 1, (
        f"Expected >=1 agenv-runner dispatch for writable fixer: {stats}"
    )

    runs_dir = agenv_home / "runs"
    run_dirs = sorted(
        d for d in runs_dir.iterdir() if d.is_dir() and d.name.startswith("deep-code-review-")
    )
    assert len(run_dirs) == 1, f"Expected 1 deep-code-review run dir, found: {run_dirs}"
    run_dir = run_dirs[0]
    run_id = run_dir.name

    assert (run_dir / "BOOT-reviewer.md").is_file()
    assert (run_dir / "BOOT-fixer.md").is_file()
    assert "## Workflow Context" in (run_dir / "BOOT-reviewer.md").read_text(encoding="utf-8")

    audit_entries = _read_audit_entries(run_dir)
    bwrap_exec_ok = [
        entry
        for entry in audit_entries
        if entry.get("event") == "exec"
        and entry.get("sandbox") in {"bwrap", "seatbelt"}
        and entry.get("returncode") == 0
    ]
    reviewer_bwrap_git = [
        entry
        for entry in bwrap_exec_ok
        if entry.get("role_id") == "reviewer"
        and any(
            token in " ".join(str(part) for part in entry.get("command", []))
            for token in ("git status", "git diff")
        )
    ]
    fixer_bwrap_pytest = [
        entry
        for entry in bwrap_exec_ok
        if entry.get("role_id") == "fixer"
        and "pytest" in " ".join(str(part) for part in entry.get("command", []))
    ]
    reviewer_git_summary = [
        (e.get("role_id"), e.get("command"), e.get("returncode")) for e in reviewer_bwrap_git
    ]
    fixer_pytest_summary = [
        (e.get("role_id"), e.get("command"), e.get("returncode")) for e in fixer_bwrap_pytest
    ]
    print(
        f"[deep-code-review LIVE] bwrap_exec_ok={len(bwrap_exec_ok)} "
        f"reviewer_git={reviewer_git_summary} "
        f"fixer_pytest={fixer_pytest_summary}"
    )
    assert reviewer_bwrap_git, (
        f"Expected successful bwrap git status/diff audit record for reviewer; got: {audit_entries}"
    )
    assert fixer_bwrap_pytest, (
        f"Expected successful bwrap pytest audit record for fixer; got: {audit_entries}"
    )

    report = json.loads((run_dir / "report.json").read_text(encoding="utf-8"))
    assert report["ok"] is True, f"Verify failed: {report}"
    assert report["status"] == "PASS", f"Unexpected verify status: {report}"
    assert report["tampered_files"] == []

    state = load_run_state(run_id, agenv_home=agenv_home)
    assert state.status == "CLEANED", f"Expected CLEANED, got {state.status}"

    # Original repo tracked files remain 100% untouched
    assert (repo / "src" / "access.py").read_text(encoding="utf-8") == orig_access
    assert (repo / "tests" / "test_contract.py").read_text(encoding="utf-8") == orig_tests
    git_diff = subprocess.run(
        ["git", "diff", "--name-only"],
        cwd=repo,
        env=_git_env(),
        capture_output=True,
        text=True,
        check=True,
    )
    assert git_diff.stdout.strip() == ""

    _assert_zero_secret_leaks(tmp_path, api_key)
    assert _snapshot_host_guards() == guards_before


@pytest.mark.live_llm
def test_agentless_3stage_repair_multi_subagent_live(tmp_path: Path) -> None:
    """1-prompt agentless live E2E: playbook -> localizer -> repairer -> verify -> cleanup."""
    api_key = _require_live_prereqs()
    guards_before = _snapshot_host_guards()

    repo = _create_invoice_repo(tmp_path)
    orig_invoice = (repo / "src" / "invoice.py").read_text(encoding="utf-8")
    orig_tests = (repo / "tests" / "test_invoice.py").read_text(encoding="utf-8")

    agenv_home = tmp_path / "agenv-home"
    claude_cfg = tmp_path / "claude-cfg"
    claude_cfg.mkdir()
    env = _deepseek_isolated_env(agenv_home, claude_cfg, api_key)

    # Install real pinned OpenAutoCoder/Agentless store so upstream:// skills materialize cleanly
    env_meta = create_env("agentless", agenv_home=agenv_home, recipes_dir=RECIPES_DIR)
    assert env_meta.store_dir is not None
    assert (Path(env_meta.store_dir) / "agentless" / "fl" / "FL.py").is_file()
    assert (Path(env_meta.store_dir) / "agentless" / "repair" / "repair.py").is_file()

    init_res = _run_agenv(
        [
            "init",
            "--target",
            str(repo),
            "--harness",
            "claude",
            "--bootloader",
            "--model-profile",
            "deepseek-test",
            "--json",
        ],
        env=env,
    )
    assert init_res.returncode == 0, init_res.stdout + init_res.stderr
    assert (repo / ".claude" / "agents" / "agenv-runner.md").is_file()

    one_prompt = (
        "Run the `agentless` fault-repair workflow on this repository to fix the failing test in "
        "`tests/test_invoice.py`. You MUST act strictly as the main coordinator — NEVER edit "
        "`src/` or `tests/` directly in the main conversation. Execute these exact steps:\n"
        "1. Read the workflow playbook: `agenv playbook agentless`.\n"
        "2. Prepare the read-only localizer role: "
        "`agenv prepare agentless::localizer --target . --model-profile deepseek-test --json`, "
        "note `run_id`, `workspace_dir`, and `boot_doc_path`, then lock tests with "
        "`agenv freeze <run_id> --json`.\n"
        "3. Spawn subagent #1 using the native `Agent` tool (`subagent_type=\"agenv-runner\"`) "
        "passing ONLY `boot_doc_path` (`BOOT-localizer.md`), instructing it to perform strictly "
        "read-only hierarchical localization for the bug failing `tests/test_invoice.py` inside "
        "`workspace_dir` (do not waste turns reading large upstream reference `.py` files) and "
        "immediately return exact file, function, line range, and root cause.\n"
        "4. Prepare the repairer role on the SAME run: "
        "`agenv prepare agentless::repairer --target . --run-id <run_id> "
        "--model-profile deepseek-test --json`.\n"
        "5. Spawn subagent #2 using the native `Agent` tool (`subagent_type=\"agenv-runner\"`) "
        "passing `boot_doc_path` (`BOOT-repairer.md`) and the localization handoff, instructing "
        "it to apply a minimal localized fix to `src/invoice.py` inside `workspace_dir` "
        "(NEVER modify `tests/`, skip reading large upstream reference `.py` files), confirm via "
        "`agenv exec <run_id> --role repairer -- pytest -q`, and stop immediately on PASS.\n"
        "6. After subagent #2 succeeds, run `agenv verify <run_id> --json` and "
        "`agenv finish <run_id> --cleanup --json`.\n"
        "7. Reply concisely with `run_id`, localized fault, and the verify verdict."
    )

    t0 = time.monotonic()
    proc = subprocess.run(
        [
            str(CLAUDE_LOCAL_BIN),
            "-p",
            one_prompt,
            "--dangerously-skip-permissions",
            "--max-turns",
            "20",
            "--output-format",
            "json",
        ],
        cwd=repo,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=360,
        check=False,
    )
    elapsed_s = round(time.monotonic() - t0, 2)

    assert api_key not in proc.stdout
    assert api_key not in proc.stderr
    assert proc.returncode == 0, (
        f"claude-local failed (rc={proc.returncode}, elapsed={elapsed_s}s):\n"
        f"STDOUT:\n{proc.stdout[:2000]}\nSTDERR:\n{proc.stderr[:2000]}"
    )

    doc = _parse_claude_json(proc.stdout)
    assert doc.get("is_error") is False, f"Main conversation errored: {doc}"

    stats = doc.get("subagent_stats") or {}
    print(f"\n[agentless LIVE] elapsed={elapsed_s}s subagent_stats={stats}")
    assert stats.get("spawned", 0) >= 2, f"Expected >=2 spawned subagents: {stats}"
    assert stats.get("completed", 0) >= 2, f"Expected >=2 completed subagents: {stats}"
    assert stats.get("by_type", {}).get("agenv-runner", 0) >= 2, (
        f"Expected >=2 agenv-runner dispatches: {stats}"
    )

    runs_dir = agenv_home / "runs"
    run_dirs = sorted(
        d for d in runs_dir.iterdir() if d.is_dir() and d.name.startswith("agentless-")
    )
    assert len(run_dirs) == 1, f"Expected 1 agentless run dir, found: {run_dirs}"
    run_dir = run_dirs[0]
    run_id = run_dir.name

    assert (run_dir / "BOOT-localizer.md").is_file()
    assert (run_dir / "BOOT-repairer.md").is_file()
    assert "## Workflow Context" in (run_dir / "BOOT-localizer.md").read_text(encoding="utf-8")
    assert list((run_dir / "skills" / "localizer").glob("*/SKILL.md"))
    assert list((run_dir / "skills" / "repairer").glob("*/SKILL.md"))

    report = json.loads((run_dir / "report.json").read_text(encoding="utf-8"))
    assert report["ok"] is True, f"Verify failed: {report}"
    assert report["status"] == "PASS", f"Unexpected verify status: {report}"
    assert report["tampered_files"] == []

    state = load_run_state(run_id, agenv_home=agenv_home)
    assert state.status == "CLEANED", f"Expected CLEANED, got {state.status}"

    # Original repo tracked files remain 100% untouched
    assert (repo / "src" / "invoice.py").read_text(encoding="utf-8") == orig_invoice
    assert (repo / "tests" / "test_invoice.py").read_text(encoding="utf-8") == orig_tests
    git_diff = subprocess.run(
        ["git", "diff", "--name-only"],
        cwd=repo,
        env=_git_env(),
        capture_output=True,
        text=True,
        check=True,
    )
    assert git_diff.stdout.strip() == ""

    _assert_zero_secret_leaks(tmp_path, api_key)
    assert _snapshot_host_guards() == guards_before


# ---------------------------------------------------------------------------
# Workspace builders
# ---------------------------------------------------------------------------


def _create_pr_agent_repo(root: Path) -> tuple[Path, str]:
    """Create a tiny git repo with `main` and a feature branch diff containing 2 real issues."""
    repo = root / "pr_demo"
    (repo / "src").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)

    (repo / "src" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "src" / "users.py").write_text(
        '"""User repository helpers."""\n\n'
        "from __future__ import annotations\n\n"
        "import sqlite3\n\n\n"
        "def init_db(conn: sqlite3.Connection) -> None:\n"
        '    """Initialize the users table."""\n'
        "    conn.execute(\n"
        '        "CREATE TABLE IF NOT EXISTS users "\n'
        '        "(id INTEGER PRIMARY KEY, username TEXT, role TEXT)"\n'
        "    )\n"
        "    conn.commit()\n",
        encoding="utf-8",
    )
    (repo / "tests" / "test_users.py").write_text(
        "import sqlite3\n"
        "import sys\n"
        "from pathlib import Path\n\n"
        "sys.path.insert(0, str(Path(__file__).resolve().parents[1]))\n"
        "from src.users import init_db\n\n\n"
        "def test_init_db() -> None:\n"
        '    conn = sqlite3.connect(":memory:")\n'
        "    init_db(conn)\n"
        '    row = conn.execute("SELECT COUNT(*) FROM users").fetchone()\n'
        "    assert row == (0,)\n",
        encoding="utf-8",
    )

    genv = _git_env()
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, env=genv, check=True)
    subprocess.run(["git", "add", "."], cwd=repo, env=genv, check=True)
    subprocess.run(["git", "commit", "-m", "Baseline users schema"], cwd=repo, env=genv, check=True)
    main_sha = subprocess.run(
        ["git", "rev-parse", "main"],
        cwd=repo,
        env=genv,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()

    # Feature branch PR diff introducing 2 deliberate issues:
    # 1. SQL injection via f-string interpolation in find_user_by_name
    # 2. Off-by-one + missing negative-limit guard in slice_recent_users
    subprocess.run(["git", "checkout", "-b", "feature/user-query"], cwd=repo, env=genv, check=True)
    (repo / "src" / "users.py").write_text(
        '"""User repository helpers."""\n\n'
        "from __future__ import annotations\n\n"
        "import sqlite3\n"
        "from typing import Any\n\n\n"
        "def init_db(conn: sqlite3.Connection) -> None:\n"
        '    """Initialize the users table."""\n'
        "    conn.execute(\n"
        '        "CREATE TABLE IF NOT EXISTS users "\n'
        '        "(id INTEGER PRIMARY KEY, username TEXT, role TEXT)"\n'
        "    )\n"
        "    conn.commit()\n\n\n"
        "def find_user_by_name(conn: sqlite3.Connection, username: str) -> list[tuple[Any, ...]]:\n"
        '    """Look up user records matching exact username."""\n'
        "    # BUG 1 (security): unsafe SQL string interpolation allows SQL injection\n"
        "    query = f\"SELECT id, username, role FROM users WHERE username = '{username}'\"\n"
        "    return list(conn.execute(query).fetchall())\n\n\n"
        "def slice_recent_users(users: list[str], limit: int) -> list[str]:\n"
        '    """Return up to `limit` users from start; raise ValueError if limit < 0."""\n'
        "    # BUG 2 (correctness + missing guard): missing limit < 0 check and off-by-one slice\n"
        "    if limit == 0:\n"
        "        return []\n"
        "    return users[: limit - 1]\n",
        encoding="utf-8",
    )
    (repo / "tests" / "test_users.py").write_text(
        "import sqlite3\n"
        "import sys\n"
        "from pathlib import Path\n\n"
        "import pytest\n\n"
        "sys.path.insert(0, str(Path(__file__).resolve().parents[1]))\n"
        "from src.users import find_user_by_name, init_db, slice_recent_users\n\n\n"
        "def test_find_user_blocks_sql_injection() -> None:\n"
        '    conn = sqlite3.connect(":memory:")\n'
        "    init_db(conn)\n"
        "    conn.execute(\"INSERT INTO users (username, role) VALUES ('alice', 'member')\")\n"
        "    conn.execute(\"INSERT INTO users (username, role) VALUES ('admin', 'superuser')\")\n"
        "    conn.commit()\n"
        '    assert len(find_user_by_name(conn, "alice")) == 1\n'
        "    assert find_user_by_name(conn, \"' OR '1'='1\") == []\n\n\n"
        "def test_slice_recent_users_exact_and_guard() -> None:\n"
        '    names = ["u1", "u2", "u3", "u4"]\n'
        '    assert slice_recent_users(names, 2) == ["u1", "u2"]\n'
        '    assert slice_recent_users(names, 4) == ["u1", "u2", "u3", "u4"]\n'
        "    assert slice_recent_users(names, 0) == []\n"
        "    with pytest.raises(ValueError):\n"
        "        slice_recent_users(names, -1)\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "."], cwd=repo, env=genv, check=True)
    subprocess.run(
        ["git", "commit", "-m", "Add user lookup and recent slicing helpers"],
        cwd=repo,
        env=genv,
        check=True,
    )
    return repo, main_sha


def _create_storm_corpus_workspace(root: Path) -> Path:
    """Create a grounded local research workspace on the synthetic QuasarKV protocol."""
    ws = root / "quasarkv_research"
    corpus = ws / "corpus"
    corpus.mkdir(parents=True)

    (corpus / "01_architecture.md").write_text(
        "# QuasarKV Architecture Overview\n\n"
        "QuasarKV is an epoch-sharded distributed key-value store designed for low-latency\n"
        "metadata workloads.\n\n"
        "- **Storage Engine**: Hybrid Epoch-Sharded LSM-Tree with 64 MiB immutable memtables.\n"
        "- **Consensus Plane**: 3-node Raft metadata control plane issuing deterministic 250 ms\n"
        "  epoch leases to shard leaders.\n"
        "- **Replication Path**: Zero-copy RDMA Write-Ahead Log (WAL) replication across 2\n"
        "  synchronous followers per shard.\n",
        encoding="utf-8",
    )
    (corpus / "02_benchmarks.md").write_text(
        "# QuasarKV Empirical Benchmarks (8-Node Cluster)\n\n"
        "Measured on 8 bare-metal nodes (64-core CPU, 100 Gbps RoCEv2 NIC, NVMe SSD):\n\n"
        "- **YCSB-A (50% read / 50% update)**: 1.42 million ops/sec aggregate throughput.\n"
        "- **Tail Latency**: p99 read latency = 1.8 ms; p99 write latency = 4.3 ms.\n"
        "- **Write Amplification**: 2.7x lower write amplification compared to baseline\n"
        "  RocksDB-over-Raft due to epoch-aligned compaction.\n",
        encoding="utf-8",
    )
    (corpus / "03_limitations.md").write_text(
        "# QuasarKV Known Limitations and Failure Modes\n\n"
        "- **Clock-Skew Sensitivity**: Cross-epoch stale reads or split-brain lease overlap can\n"
        "  occur if host NTP/PTP clock skew exceeds 40 ms.\n"
        "- **Memory Overhead**: Per-shard epoch bloom filters consume 18% additional RAM\n"
        "  relative to plain LSM block caches.\n"
        "- **Transaction Scope**: QuasarKV guarantees linearizable single-key operations only\n"
        "  and does not support multi-key ACID transactions across shards.\n",
        encoding="utf-8",
    )
    return ws


def _create_ai_scientist_workspace(root: Path) -> Path:
    """Create a tiny CPU-only scientific experiment workspace with nonlinear ground truth."""
    ws = root / "sci_exp"
    data_dir = ws / "data"
    data_dir.mkdir(parents=True)

    # 40 deterministic (x, y) samples from y = 2.5*x^2 - 1.2*x + 0.8 + small deterministic ripple
    rows = ["x,y"]
    for i in range(40):
        x = -3.0 + (6.0 * i) / 39.0
        noise = 0.04 * math.sin(1.7 * i)
        y = 2.5 * (x**2) - 1.2 * x + 0.8 + noise
        rows.append(f"{x:.6f},{y:.6f}")
    (data_dir / "measurements.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")

    (ws / "baseline.py").write_text(
        '"""Simple OLS linear regression baseline on frozen data/measurements.csv."""\n\n'
        "from __future__ import annotations\n\n"
        "import csv\n"
        "import json\n"
        "from pathlib import Path\n\n\n"
        "def load_xy(csv_path: Path) -> tuple[list[float], list[float]]:\n"
        "    xs: list[float] = []\n"
        "    ys: list[float] = []\n"
        '    with csv_path.open("r", encoding="utf-8") as fh:\n'
        "        for row in csv.DictReader(fh):\n"
        '            xs.append(float(row["x"]))\n'
        '            ys.append(float(row["y"]))\n'
        "    return xs, ys\n\n\n"
        "def fit_linear_mse(xs: list[float], ys: list[float]) -> dict[str, float]:\n"
        "    n = len(xs)\n"
        "    mx = sum(xs) / n\n"
        "    my = sum(ys) / n\n"
        "    sxx = sum((x - mx) ** 2 for x in xs)\n"
        "    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True))\n"
        "    slope = sxy / sxx\n"
        "    intercept = my - slope * mx\n"
        "    errs = [(y - (slope * x + intercept)) ** 2 for x, y in zip(xs, ys, strict=True)]\n"
        "    mse = sum(errs) / n\n"
        '    return {"model": "linear", "slope": slope, "intercept": intercept, "mse": mse}\n\n\n'
        'if __name__ == "__main__":\n'
        '    xs, ys = load_xy(Path("data/measurements.csv"))\n'
        "    res = fit_linear_mse(xs, ys)\n"
        "    print(json.dumps(res, indent=2))\n",
        encoding="utf-8",
    )
    return ws


# ---------------------------------------------------------------------------
# Fast offline contract test for the 3 recipes
# ---------------------------------------------------------------------------


def test_remaining_3_recipes_offline_sandbox_and_freeze_contracts(tmp_path: Path) -> None:
    """Fast offline contract check: workspace isolation, bwrap firewalls, and SHA-256 freeze."""
    agenv_home = tmp_path / "agenv-home"

    # 1. pr-agent: git-worktree + readonly reviewer + git diff --check
    pr_repo, _ = _create_pr_agent_repo(tmp_path)
    r_pr, p_pr = load_recipe("verify::codium-ai::pr-agent::main", recipes_dir=RECIPES_DIR)
    assert r_pr.isolation.workspace_mode == "git-worktree"
    assert r_pr.fidelity.verify_command == "git diff --check"
    st_pr = create_run(r_pr, p_pr, pr_repo, agenv_home=agenv_home)
    ro_probe = exec_in_run(
        st_pr.run_id,
        ["sh", "-c", "touch forbidden.txt"],
        agenv_home=agenv_home,
        role_id="reviewer",
    )
    assert ro_probe["returncode"] != 0, "pr-agent reviewer must be strictly read-only in bwrap"
    ver_pr = verify_run(st_pr.run_id, agenv_home=agenv_home)
    assert ver_pr.ok and ver_pr.status == "PASS"
    finish_run(st_pr.run_id, cleanup=True, agenv_home=agenv_home)

    # 2. storm: ro-snapshot copies corpus/, freeze locks conversation_log.json + outline
    storm_ws = _create_storm_corpus_workspace(tmp_path)
    r_storm, p_storm = load_recipe("research::stanford-oval::storm::main", recipes_dir=RECIPES_DIR)
    assert r_storm.isolation.workspace_mode == "ro-snapshot"
    st_storm = create_run(r_storm, p_storm, storm_ws, agenv_home=agenv_home)
    ws_storm = Path(st_storm.workspace_dir)
    assert (ws_storm / "corpus" / "01_architecture.md").is_file()
    (ws_storm / "conversation_log.json").write_text('{"turns": []}\n', encoding="utf-8")
    (ws_storm / "storm_gen_outline.txt").write_text("# QuasarKV\n", encoding="utf-8")
    manifest_storm = freeze_run(
        st_storm.run_id,
        agenv_home=agenv_home,
        extra_protect=["conversation_log.json", "storm_gen_outline.txt"],
    )
    assert "conversation_log.json" in manifest_storm.files
    assert "storm_gen_outline.txt" in manifest_storm.files
    ver_storm = verify_run(st_storm.run_id, agenv_home=agenv_home)
    assert ver_storm.ok and ver_storm.tampered_files == []
    finish_run(st_storm.run_id, cleanup=True, agenv_home=agenv_home)

    # 3. ai-scientist-v2: ro-snapshot copies data/, bwrap protects data/ and hides ideation_scratch/
    sci_ws = _create_ai_scientist_workspace(tmp_path)
    r_sci, p_sci = load_recipe("research::sakanaai::ai-scientist-v2::main", recipes_dir=RECIPES_DIR)
    assert r_sci.isolation.workspace_mode == "ro-snapshot"
    st_sci = create_run(r_sci, p_sci, sci_ws, agenv_home=agenv_home)
    ws_sci = Path(st_sci.workspace_dir)
    assert (ws_sci / "data" / "measurements.csv").is_file()
    manifest_sci = freeze_run(st_sci.run_id, agenv_home=agenv_home)
    assert "data/measurements.csv" in manifest_sci.files
    # Experimenter cannot mutate frozen data/ inside bwrap
    data_mut = exec_in_run(
        st_sci.run_id,
        ["sh", "-c", "echo tamper >> data/measurements.csv"],
        agenv_home=agenv_home,
        role_id="experimenter",
    )
    assert data_mut["returncode"] != 0, "ai-scientist-v2 experimenter must not mutate frozen data/"
    # Reviewer cannot see ideation_scratch/ inside bwrap
    (ws_sci / "ideation_scratch").mkdir(exist_ok=True)
    (ws_sci / "ideation_scratch" / "secret_note.md").write_text("SECRET_IDEA", encoding="utf-8")
    rev_hide = exec_in_run(
        st_sci.run_id,
        ["sh", "-c", "test ! -f ideation_scratch/secret_note.md"],
        agenv_home=agenv_home,
        role_id="reviewer",
    )
    assert rev_hide["returncode"] == 0, (
        "ai-scientist-v2 reviewer must have ideation_scratch/ hidden"
    )
    ver_sci = verify_run(st_sci.run_id, agenv_home=agenv_home)
    assert ver_sci.ok and ver_sci.tampered_files == []
    finish_run(st_sci.run_id, cleanup=True, agenv_home=agenv_home)


# ---------------------------------------------------------------------------
# Live E2E Test 1 — pr-agent (verify::codium-ai::pr-agent::main)
# ---------------------------------------------------------------------------


@pytest.mark.live_llm
def test_pr_agent_review_improve_live(tmp_path: Path) -> None:
    """Live E2E: real pr-agent env -> playbook -> reviewer -> improver -> verify -> cleanup."""
    api_key = _require_live_prereqs()
    guards_before = _snapshot_host_guards()

    repo, main_sha_before = _create_pr_agent_repo(tmp_path)
    orig_users = (repo / "src" / "users.py").read_text(encoding="utf-8")
    orig_tests = (repo / "tests" / "test_users.py").read_text(encoding="utf-8")

    agenv_home = tmp_path / "agenv-home"
    claude_cfg = tmp_path / "claude-cfg"
    claude_cfg.mkdir()
    env = _deepseek_isolated_env(agenv_home, claude_cfg, api_key)

    # Real upstream env install & skill source verification
    env_meta = create_env("pr-agent", agenv_home=agenv_home, recipes_dir=RECIPES_DIR)
    assert env_meta.store_dir is not None
    store_dir = Path(env_meta.store_dir)
    assert (Path(env_meta.shims_dir) / "pr-agent").is_file()
    assert (store_dir / "pr_agent" / "settings" / "pr_reviewer_prompts.toml").is_file()
    assert (store_dir / "pr_agent" / "settings" / "pr_description_prompts.toml").is_file()
    assert (store_dir / "pr_agent" / "settings" / "pr_add_docs.toml").is_file()
    assert (store_dir / "pr_agent" / "settings" / "pr_update_changelog_prompts.toml").is_file()

    init_res = _run_agenv(
        [
            "init",
            "--target",
            str(repo),
            "--harness",
            "claude",
            "--bootloader",
            "--model-profile",
            "deepseek-test",
            "--json",
        ],
        env=env,
    )
    assert init_res.returncode == 0, init_res.stdout + init_res.stderr
    assert (repo / ".claude" / "agents" / "agenv-runner.md").is_file()

    prompt = (
        "Run the `pr-agent` pull-request review and improvement workflow on this repository's "
        "feature branch diff (`main...HEAD`). You MUST act strictly as the main coordinator — "
        "NEVER edit `src/users.py` or `tests/test_users.py` directly in the main conversation. "
        "Execute these exact steps:\n"
        "1. Read the workflow playbook: `agenv playbook verify::codium-ai::pr-agent::main`.\n"
        "2. Prepare Phase 1 read-only reviewer: "
        "`agenv prepare verify::codium-ai::pr-agent::main@reviewer --target . "
        "--model-profile deepseek-test --json`. Note `run_id`, `workspace_dir`, `boot_doc_path`, "
        "and `run_dir` (the parent directory of `workspace_dir`).\n"
        '3. Spawn subagent #1 using the native `Agent` tool (`subagent_type="agenv-runner"`) '
        "passing ONLY `boot_doc_path` (`BOOT-reviewer.md`). Instruct it to:\n"
        "   - Audit the PR diff read-only via `git -C <workspace_dir> diff main...HEAD` and "
        "reading `src/users.py` + `tests/test_users.py` inside `<workspace_dir>` (strictly "
        "read-only — NEVER edit any file inside `<workspace_dir>`; do NOT waste turns reading "
        "large upstream TOML files).\n"
        "   - Write a concise structured review report to `<run_dir>/PR_REVIEW.md` following "
        "upstream `pr_reviewer_prompts.toml` principles (PR Summary, Review Effort Score 1-5, "
        "Security Issues, Correctness Bugs / Missing Guards with `file:line` citations, and "
        "Concrete Fix Recommendations), then stop immediately.\n"
        "4. Prepare Phase 2 improver on the SAME run: "
        "`agenv prepare verify::codium-ai::pr-agent::main@improver --target . "
        "--run-id <run_id> --model-profile deepseek-test --json`.\n"
        '5. Spawn subagent #2 using the native `Agent` tool (`subagent_type="agenv-runner"`) '
        "passing `boot_doc_path` (`BOOT-improver.md`) and the reviewer findings from "
        "`<run_dir>/PR_REVIEW.md`. Instruct it to:\n"
        "   - Apply minimal surgical fixes strictly to `src/users.py` inside `<workspace_dir>` "
        "(NEVER modify `tests/test_users.py`).\n"
        "   - Run `agenv exec <run_id> --role improver -- pytest -q` inside bwrap and stop "
        "immediately as soon as pytest passes (do NOT run `git diff` inside `agenv exec`; the "
        "coordinator's `agenv verify` runs `git diff --check`).\n"
        "6. After subagent #2 succeeds, run `agenv verify <run_id> --json` and "
        "`agenv finish <run_id> --cleanup --json`.\n"
        "7. Reply concisely with `run_id`, findings fixed, and the verify verdict."
    )

    t0 = time.monotonic()
    proc = subprocess.run(
        [
            str(CLAUDE_LOCAL_BIN),
            "-p",
            prompt,
            "--output-format",
            "stream-json",
            "--verbose",
            "--dangerously-skip-permissions",
            "--max-turns",
            "20",
        ],
        cwd=repo,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=240,
        check=False,
    )
    elapsed_s = round(time.monotonic() - t0, 2)

    assert api_key not in proc.stdout
    assert api_key not in proc.stderr
    assert proc.returncode == 0, (
        f"claude-local pr-agent failed (rc={proc.returncode}, elapsed={elapsed_s}s):\n"
        f"STDOUT:\n{proc.stdout[:2000]}\nSTDERR:\n{proc.stderr[:2000]}"
    )

    _events, result_doc, stats = _parse_claude_stream_json(proc.stdout)
    assert result_doc.get("is_error") is False, f"Main conversation errored: {result_doc}"
    print(f"\n[pr-agent LIVE] elapsed={elapsed_s}s subagent_stats={stats}")
    assert stats.get("spawned", 0) >= 2, f"Expected >=2 spawned subagents: {stats}"
    assert stats.get("completed", 0) >= 2, f"Expected >=2 completed subagents: {stats}"
    assert stats.get("by_type", {}).get("agenv-runner", 0) >= 2, (
        f"Expected >=2 agenv-runner dispatches: {stats}"
    )

    runs_dir = agenv_home / "runs"
    run_dirs = sorted(
        d for d in runs_dir.iterdir() if d.is_dir() and d.name.startswith("pr-agent-")
    )
    assert len(run_dirs) == 1, f"Expected 1 pr-agent run dir, found: {run_dirs}"
    run_dir = run_dirs[0]
    run_id = run_dir.name

    assert (run_dir / "BOOT-reviewer.md").is_file()
    assert (run_dir / "BOOT-improver.md").is_file()
    assert list((run_dir / "skills" / "reviewer").glob("*/SKILL.md"))
    assert list((run_dir / "skills" / "improver").glob("*/SKILL.md"))

    review_md = run_dir / "PR_REVIEW.md"
    assert review_md.is_file(), f"Missing PR_REVIEW.md in {run_dir}"
    review_text = review_md.read_text(encoding="utf-8").lower()
    assert len(review_text.strip()) >= 80
    assert "sql" in review_text and ("injection" in review_text or "parameter" in review_text)
    assert (
        "off-by-one" in review_text
        or "limit - 1" in review_text
        or "limit" in review_text
        or "slice" in review_text
    )

    # Verify improver ran pytest inside bwrap and passed (rc == 0)
    audit_entries = _read_audit_entries(run_dir)
    pytest_runs = [
        e
        for e in audit_entries
        if e.get("event") == "exec"
        and e.get("role_id") == "improver"
        and any("pytest" in str(part) for part in (e.get("command") or []))
    ]
    assert any(e.get("returncode") == 0 for e in pytest_runs), (
        f"Expected passing pytest run by improver in audit.jsonl, got: {pytest_runs}"
    )

    diff_patch = (run_dir / "diff.patch").read_text(encoding="utf-8")
    assert "src/users.py" in diff_patch, f"Expected fix diff for src/users.py:\n{diff_patch}"
    assert "?" in diff_patch, f"Expected parameterized SQL query fix in diff.patch:\n{diff_patch}"

    report = json.loads((run_dir / "report.json").read_text(encoding="utf-8"))
    assert report["ok"] is True, f"Verify failed: {report}"
    assert report["status"] == "PASS", f"Unexpected verify status: {report}"
    assert report["verify_command"] == "git diff --check"
    assert report["verify_returncode"] == 0

    state = load_run_state(run_id, agenv_home=agenv_home)
    assert state.status == "CLEANED", f"Expected CLEANED, got {state.status}"
    assert not Path(state.workspace_dir).exists()

    # Target repo main branch and working tree remain 100% untouched
    main_sha_after = subprocess.run(
        ["git", "rev-parse", "main"],
        cwd=repo,
        env=_git_env(),
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert main_sha_after == main_sha_before
    assert (repo / "src" / "users.py").read_text(encoding="utf-8") == orig_users
    assert (repo / "tests" / "test_users.py").read_text(encoding="utf-8") == orig_tests
    git_diff = subprocess.run(
        ["git", "diff", "--name-only"],
        cwd=repo,
        env=_git_env(),
        capture_output=True,
        text=True,
        check=True,
    )
    assert git_diff.stdout.strip() == ""

    _assert_zero_secret_leaks(tmp_path, api_key)
    assert _snapshot_host_guards() == guards_before


# ---------------------------------------------------------------------------
# Live E2E Test 2 — storm (research::stanford-oval::storm::main)
# ---------------------------------------------------------------------------


@pytest.mark.live_llm
def test_storm_grounded_research_live(tmp_path: Path) -> None:
    """Live E2E: real storm CPU env -> playbook -> researcher -> freeze -> writer -> verify."""
    api_key = _require_live_prereqs()
    guards_before = _snapshot_host_guards()

    research_ws = _create_storm_corpus_workspace(tmp_path)
    corpus_hashes_before = _sha256_tree(research_ws)

    agenv_home = tmp_path / "agenv-home"
    claude_cfg = tmp_path / "claude-cfg"
    claude_cfg.mkdir()
    env = _deepseek_isolated_env(agenv_home, claude_cfg, api_key)

    # Real upstream env install (CPU-only PyTorch) & import verification
    env_meta = create_env("storm", agenv_home=agenv_home, recipes_dir=RECIPES_DIR)
    assert env_meta.store_dir is not None
    store_dir = Path(env_meta.store_dir)
    python_shim = Path(env_meta.shims_dir) / "python"
    assert python_shim.is_file()
    assert (
        store_dir / "knowledge_storm" / "storm_wiki" / "modules" / "persona_generator.py"
    ).is_file()
    assert (
        store_dir / "knowledge_storm" / "storm_wiki" / "modules" / "article_polish.py"
    ).is_file()

    import_env = dict(env)
    storm_import_home = tmp_path / "storm-import-home"
    storm_import_home.mkdir(parents=True, exist_ok=True)
    import_env["HOME"] = str(storm_import_home)
    import_env.setdefault("HF_HUB_OFFLINE", "1")
    import_env.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    import_check = subprocess.run(
        [
            str(python_shim),
            "-c",
            "import torch, knowledge_storm; print(torch.__version__, torch.cuda.is_available())",
        ],
        env=import_env,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert import_check.returncode == 0, import_check.stdout + import_check.stderr
    if sys.platform == "darwin":
        assert "False" in import_check.stdout, (
            f"Expected non-CUDA macOS PyTorch build, got: {import_check.stdout}"
        )
    else:
        assert "+cpu" in import_check.stdout, (
            f"Expected CPU PyTorch build, got: {import_check.stdout}"
        )

    init_res = _run_agenv(
        [
            "init",
            "--target",
            str(research_ws),
            "--harness",
            "claude",
            "--bootloader",
            "--model-profile",
            "deepseek-test",
            "--json",
        ],
        env=env,
    )
    assert init_res.returncode == 0, init_res.stdout + init_res.stderr
    assert (research_ws / ".claude" / "agents" / "agenv-runner.md").is_file()

    prompt = (
        "Run the `storm` multi-perspective grounded research pipeline on the local `QuasarKV` "
        "corpus under `corpus/`. You MUST act strictly as the main coordinator — NEVER draft "
        "`conversation_log.json`, `storm_gen_outline.txt`, or `storm_gen_article_polished.md` "
        "directly in the main conversation. Execute these exact steps:\n"
        "1. Read the workflow playbook: `agenv playbook research::stanford-oval::storm::main`.\n"
        "2. Prepare Phase 1 researcher: "
        "`agenv prepare research::stanford-oval::storm::main@researcher --target . "
        "--model-profile deepseek-test --json`. Note `run_id`, `workspace_dir`, `boot_doc_path`, "
        "and `run_dir` (parent directory of `workspace_dir`).\n"
        '3. Spawn subagent #1 using the native `Agent` tool (`subagent_type="agenv-runner"`) '
        "passing ONLY `boot_doc_path` (`BOOT-researcher.md`). Instruct it to:\n"
        "   - Read all 3 markdown notes under `<workspace_dir>/corpus/` (do NOT waste turns "
        "reading large upstream `.py` files).\n"
        "   - Conduct multi-perspective Q&A curation across 3 personas (Systems Architect, "
        "Performance Engineer, Reliability Auditor) and write valid JSON to "
        "`<workspace_dir>/conversation_log.json` citing `corpus/01_architecture.md`, "
        "`corpus/02_benchmarks.md`, and `corpus/03_limitations.md`.\n"
        "   - Write a clean hierarchical outline to `<workspace_dir>/storm_gen_outline.txt`.\n"
        "4. Freeze Phase 1 evidence & outline: "
        "`agenv freeze <run_id> --protect conversation_log.json "
        "--protect storm_gen_outline.txt --json`.\n"
        "5. Prepare Phase 2 writer on the SAME run: "
        "`agenv prepare research::stanford-oval::storm::main@writer --target . "
        "--run-id <run_id> --model-profile deepseek-test --json`.\n"
        '6. Spawn subagent #2 using the native `Agent` tool (`subagent_type="agenv-runner"`) '
        "passing `boot_doc_path` (`BOOT-writer.md`). Instruct it to:\n"
        "   - Read frozen `<workspace_dir>/conversation_log.json` and "
        "`<workspace_dir>/storm_gen_outline.txt` (NEVER modify either frozen file; do NOT waste "
        "turns reading large upstream `.py` files).\n"
        "   - Write a concise, citation-backed technical synthesis strictly grounded in those "
        "frozen sources to `<workspace_dir>/storm_gen_article_polished.md` with inline citations "
        "referencing all 3 corpus notes.\n"
        "7. After subagent #2 succeeds, run `agenv verify <run_id> --json`, copy "
        "`conversation_log.json`, `storm_gen_outline.txt`, and `storm_gen_article_polished.md` "
        "from `<workspace_dir>` into `<run_dir>/exports/`, and then run "
        "`agenv finish <run_id> --cleanup --json`.\n"
        "8. Reply concisely with `run_id`, exported artifacts, and the verify verdict."
    )

    t0 = time.monotonic()
    proc = subprocess.run(
        [
            str(CLAUDE_LOCAL_BIN),
            "-p",
            prompt,
            "--output-format",
            "stream-json",
            "--verbose",
            "--dangerously-skip-permissions",
            "--max-turns",
            "20",
        ],
        cwd=research_ws,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=240,
        check=False,
    )
    elapsed_s = round(time.monotonic() - t0, 2)

    assert api_key not in proc.stdout
    assert api_key not in proc.stderr
    assert proc.returncode == 0, (
        f"claude-local storm failed (rc={proc.returncode}, elapsed={elapsed_s}s):\n"
        f"STDOUT:\n{proc.stdout[:2000]}\nSTDERR:\n{proc.stderr[:2000]}"
    )

    _events, result_doc, stats = _parse_claude_stream_json(proc.stdout)
    assert result_doc.get("is_error") is False, f"Main conversation errored: {result_doc}"
    print(f"\n[storm LIVE] elapsed={elapsed_s}s subagent_stats={stats}")
    assert stats.get("spawned", 0) >= 2, f"Expected >=2 spawned subagents: {stats}"
    assert stats.get("completed", 0) >= 2, f"Expected >=2 completed subagents: {stats}"
    assert stats.get("by_type", {}).get("agenv-runner", 0) >= 2, (
        f"Expected >=2 agenv-runner dispatches: {stats}"
    )

    runs_dir = agenv_home / "runs"
    run_dirs = sorted(d for d in runs_dir.iterdir() if d.is_dir() and d.name.startswith("storm-"))
    assert len(run_dirs) == 1, f"Expected 1 storm run dir, found: {run_dirs}"
    run_dir = run_dirs[0]
    run_id = run_dir.name

    assert (run_dir / "BOOT-researcher.md").is_file()
    assert (run_dir / "BOOT-writer.md").is_file()
    assert list((run_dir / "skills" / "researcher").glob("*/SKILL.md"))
    assert list((run_dir / "skills" / "writer").glob("*/SKILL.md"))

    freeze_manifest = json.loads((run_dir / "freeze_manifest.json").read_text(encoding="utf-8"))
    frozen_files = freeze_manifest.get("files", {})
    assert "conversation_log.json" in frozen_files, (
        f"conversation_log.json not frozen: {frozen_files}"
    )
    assert "storm_gen_outline.txt" in frozen_files, (
        f"storm_gen_outline.txt not frozen: {frozen_files}"
    )

    exports_dir = run_dir / "exports"
    conv_path = exports_dir / "conversation_log.json"
    outline_path = exports_dir / "storm_gen_outline.txt"
    article_path = exports_dir / "storm_gen_article_polished.md"
    assert conv_path.is_file(), f"Missing exported conversation_log.json in {exports_dir}"
    assert outline_path.is_file(), f"Missing exported storm_gen_outline.txt in {exports_dir}"
    assert article_path.is_file(), (
        f"Missing exported storm_gen_article_polished.md in {exports_dir}"
    )

    conv_data = json.loads(conv_path.read_text(encoding="utf-8"))
    assert conv_data, "conversation_log.json must be non-empty valid JSON"
    outline_text = outline_path.read_text(encoding="utf-8").strip()
    outline_lower = outline_text.lower()
    has_structure = "#" in outline_text or ("1." in outline_text and "2." in outline_text)
    assert len(outline_text) >= 40 and has_structure
    assert any(
        tok in outline_lower for tok in ("quasarkv", "lsm", "raft", "rdma", "architecture")
    ), f"Outline not grounded in QuasarKV corpus:\n{outline_text}"

    article_text = article_path.read_text(encoding="utf-8")
    article_lower = article_text.lower()
    assert len(article_text.strip()) >= 200
    assert "quasarkv" in article_lower
    assert "01_architecture" in article_lower
    assert "02_benchmarks" in article_lower
    assert "03_limitations" in article_lower
    assert "1.42" in article_lower or "250" in article_lower

    report = json.loads((run_dir / "report.json").read_text(encoding="utf-8"))
    assert report["ok"] is True, f"Verify failed: {report}"
    assert report["status"] == "PASS", f"Unexpected verify status: {report}"
    assert report["tampered_files"] == []
    assert report["missing_files"] == []

    state = load_run_state(run_id, agenv_home=agenv_home)
    assert state.status == "CLEANED", f"Expected CLEANED, got {state.status}"
    assert not Path(state.workspace_dir).exists()

    # Original research workspace corpus remains 100% untouched
    assert _sha256_tree(research_ws) == corpus_hashes_before

    _assert_zero_secret_leaks(tmp_path, api_key)
    assert _snapshot_host_guards() == guards_before


# ---------------------------------------------------------------------------
# Live E2E Test 3 — ai-scientist-v2 (research::sakanaai::ai-scientist-v2::main)
# ---------------------------------------------------------------------------


@pytest.mark.live_llm
def test_ai_scientist_v2_pipeline_live(tmp_path: Path) -> None:
    """Live E2E: ai-scientist-v2 env -> freeze data/ -> ideator/experimenter/writer/reviewer."""
    api_key = _require_live_prereqs()
    guards_before = _snapshot_host_guards()

    sci_ws = _create_ai_scientist_workspace(tmp_path)
    orig_hashes = _sha256_tree(sci_ws)

    agenv_home = tmp_path / "agenv-home"
    claude_cfg = tmp_path / "claude-cfg"
    claude_cfg.mkdir()
    env = _deepseek_isolated_env(agenv_home, claude_cfg, api_key)

    # Real upstream env install & skill source verification
    env_meta = create_env("ai-scientist-v2", agenv_home=agenv_home, recipes_dir=RECIPES_DIR)
    assert env_meta.store_dir is not None
    store_dir = Path(env_meta.store_dir)
    python_shim = Path(env_meta.shims_dir) / "python"
    assert python_shim.is_file()
    assert (store_dir / "bfts_config.yaml").is_file()
    assert (store_dir / "ai_scientist" / "perform_ideation_temp_free.py").is_file()
    assert (store_dir / "ai_scientist" / "treesearch" / "parallel_agent.py").is_file()
    assert (store_dir / "ai_scientist" / "perform_writeup.py").is_file()
    assert (store_dir / "ai_scientist" / "blank_icbinb_latex" / "template.tex").is_file()
    assert (store_dir / "ai_scientist" / "perform_llm_review.py").is_file()

    import_check = subprocess.run(
        [str(python_shim), "-c", "import numpy, matplotlib, omegaconf; print('ok')"],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert import_check.returncode == 0, import_check.stdout + import_check.stderr

    init_res = _run_agenv(
        [
            "init",
            "--target",
            str(sci_ws),
            "--harness",
            "claude",
            "--bootloader",
            "--model-profile",
            "deepseek-test",
            "--json",
        ],
        env=env,
    )
    assert init_res.returncode == 0, init_res.stdout + init_res.stderr
    assert (sci_ws / ".claude" / "agents" / "agenv-runner.md").is_file()

    prompt = (
        "Run the `ai-scientist-v2` scientific discovery pipeline on this CPU-only experiment "
        "workspace (`data/measurements.csv` + `baseline.py`). You MUST act strictly as the main "
        "coordinator — NEVER write hypotheses, experiment scripts, `paper.md`, or `REVIEW.md` "
        "directly in the main conversation. Execute these exact steps (combine adjacent `agenv` "
        "shell commands with `&&` to stay concise):\n"
        "1. Read the playbook: `agenv playbook research::sakanaai::ai-scientist-v2::main`.\n"
        "2. Prepare Phase 1 `ideator` AND freeze `data/`: "
        "`agenv prepare research::sakanaai::ai-scientist-v2::main@ideator --target . "
        "--model-profile deepseek-test --json`, note `run_id`, `workspace_dir`, `boot_doc_path`, "
        "and `run_dir` (parent of `workspace_dir`), then run `agenv freeze <run_id> --json`.\n"
        '3. Spawn subagent #1 (`Agent` with `subagent_type="agenv-runner"`) passing ONLY '
        "`BOOT-ideator.md`. Instruct it to stay very concise (2-3 tool calls max): read "
        "`data/measurements.csv` and `baseline.py` inside `<workspace_dir>` (do NOT run python "
        "scripts, do NOT read upstream `.py` files, NEVER modify `data/`), write a brief "
        "falsifiable hypothesis and quadratic-fit plan to "
        "`<workspace_dir>/ideation_scratch/hypothesis.md`, and stop immediately.\n"
        "4. Prepare Phase 2 `experimenter`: "
        "`agenv prepare research::sakanaai::ai-scientist-v2::main@experimenter --target . "
        "--run-id <run_id> --model-profile deepseek-test --json`.\n"
        '5. Spawn subagent #2 (`Agent` with `subagent_type="agenv-runner"`) passing '
        "`BOOT-experimenter.md` and the hypothesis summary. Instruct it to stay concise: write "
        "a small (<60-line) `<workspace_dir>/run_experiment.py` comparing the linear baseline "
        "vs degree-2 quadratic fit (and degree-3 ablation) on `data/measurements.csv`, run it "
        "ONCE via `agenv exec <run_id> --role experimenter -- python run_experiment.py` (inside "
        "`bwrap` with frozen read-only `data/`) to write `<workspace_dir>/logs/metrics.json` "
        "with numeric `baseline_mse` and `improved_mse` (`improved_mse < baseline_mse`), and "
        "stop immediately. Skip reading upstream `.py` files.\n"
        "6. Freeze `logs/` AND prepare Phase 3 `writer`: "
        "`agenv freeze <run_id> --protect logs --json && agenv prepare "
        "research::sakanaai::ai-scientist-v2::main@writer --target . --run-id <run_id> "
        "--model-profile deepseek-test --json`.\n"
        '7. Spawn subagent #3 (`Agent` with `subagent_type="agenv-runner"`) passing '
        "`BOOT-writer.md`. Instruct it to stay very fast (2-3 tool calls max): read "
        "`<workspace_dir>/logs/metrics.json` directly with `Read` (do NOT generate matplotlib "
        "PNG plots, do NOT run shell commands, do NOT read upstream `.py` files, NEVER modify "
        "`data/` or `logs/`), immediately write a concise ~250-word scientific report to "
        "`<workspace_dir>/paper.md` citing exact metrics, and stop.\n"
        "8. Prepare Phase 4 `reviewer`: "
        "`agenv prepare research::sakanaai::ai-scientist-v2::main@reviewer --target . "
        "--run-id <run_id> --model-profile deepseek-test --json`.\n"
        '9. Spawn subagent #4 (`Agent` with `subagent_type="agenv-runner"`) passing '
        "`BOOT-reviewer.md`. Instruct it to stay fast (2-3 tool calls max): read "
        "`<workspace_dir>/paper.md` and `<workspace_dir>/logs/metrics.json` (strictly read-only "
        "— NEVER modify any file in `<workspace_dir>`; do NOT read `ideation_scratch/` or "
        "upstream `.py` files), write a concise structured peer review with numerical score "
        "(1-10), rigor check, and Accept/Revise/Reject verdict to `<run_dir>/REVIEW.md`, and "
        "stop.\n"
        "10. Run `agenv verify <run_id> --json`, copy `ideation_scratch/hypothesis.md`, "
        "`logs/metrics.json`, and `paper.md` from `<workspace_dir>` into `<run_dir>/exports/`, "
        "and run `agenv finish <run_id> --cleanup --json`.\n"
        "11. Reply concisely with `run_id`, baseline vs improved MSE, review score, "
        "and verify verdict."
    )

    t0 = time.monotonic()
    proc = subprocess.run(
        [
            str(CLAUDE_LOCAL_BIN),
            "-p",
            prompt,
            "--output-format",
            "stream-json",
            "--verbose",
            "--dangerously-skip-permissions",
            "--max-turns",
            "20",
        ],
        cwd=sci_ws,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=240,
        check=False,
    )
    elapsed_s = round(time.monotonic() - t0, 2)

    assert api_key not in proc.stdout
    assert api_key not in proc.stderr
    assert proc.returncode == 0, (
        f"claude-local ai-scientist-v2 failed (rc={proc.returncode}, elapsed={elapsed_s}s):\n"
        f"STDOUT:\n{proc.stdout[:2000]}\nSTDERR:\n{proc.stderr[:2000]}"
    )

    _events, result_doc, stats = _parse_claude_stream_json(proc.stdout)
    assert result_doc.get("is_error") is False, f"Main conversation errored: {result_doc}"
    print(f"\n[ai-scientist-v2 LIVE] elapsed={elapsed_s}s subagent_stats={stats}")
    assert stats.get("spawned", 0) >= 2, f"Expected >=2 spawned subagents: {stats}"
    assert stats.get("completed", 0) >= 2, f"Expected >=2 completed subagents: {stats}"
    assert stats.get("by_type", {}).get("agenv-runner", 0) >= 2, (
        f"Expected >=2 agenv-runner dispatches: {stats}"
    )

    runs_dir = agenv_home / "runs"
    run_dirs = sorted(
        d for d in runs_dir.iterdir() if d.is_dir() and d.name.startswith("ai-scientist-v2-")
    )
    assert len(run_dirs) == 1, f"Expected 1 ai-scientist-v2 run dir, found: {run_dirs}"
    run_dir = run_dirs[0]
    run_id = run_dir.name

    for role_id in ("ideator", "experimenter", "writer", "reviewer"):
        assert (run_dir / f"BOOT-{role_id}.md").is_file(), f"Missing BOOT-{role_id}.md"
        assert list((run_dir / "skills" / role_id).glob("*/SKILL.md"))

    freeze_manifest = json.loads((run_dir / "freeze_manifest.json").read_text(encoding="utf-8"))
    frozen_files = freeze_manifest.get("files", {})
    assert "data/measurements.csv" in frozen_files, (
        f"data/measurements.csv not frozen: {frozen_files}"
    )
    assert "logs/metrics.json" in frozen_files, f"logs/metrics.json not frozen: {frozen_files}"

    # Verify experimenter ran inside bwrap and exited 0
    audit_entries = _read_audit_entries(run_dir)
    exp_runs = [
        e for e in audit_entries if e.get("event") == "exec" and e.get("role_id") == "experimenter"
    ]
    assert any(e.get("returncode") == 0 for e in exp_runs), (
        f"Expected passing experimenter bwrap exec in audit.jsonl, got: {exp_runs}"
    )

    exports_dir = run_dir / "exports"
    hyp_path = exports_dir / "hypothesis.md"
    metrics_path = exports_dir / "metrics.json"
    paper_path = exports_dir / "paper.md"
    review_path = run_dir / "REVIEW.md"
    assert hyp_path.is_file() and len(hyp_path.read_text(encoding="utf-8").strip()) >= 40
    assert metrics_path.is_file(), f"Missing exported logs/metrics.json in {exports_dir}"
    assert paper_path.is_file() and len(paper_path.read_text(encoding="utf-8").strip()) >= 150
    assert review_path.is_file() and len(review_path.read_text(encoding="utf-8").strip()) >= 80

    metrics = json.loads(metrics_path.read_text(encoding="utf-8"))
    baseline_mse = float(metrics["baseline_mse"])
    improved_mse = float(metrics["improved_mse"])
    assert baseline_mse > 10.0, f"Expected high linear baseline MSE, got {metrics}"
    assert improved_mse < 1.0 and improved_mse < baseline_mse, (
        f"Expected measurable MSE improvement, got {metrics}"
    )

    review_lower = review_path.read_text(encoding="utf-8").lower()
    assert any(tok in review_lower for tok in ("score", "rating", "accept", "revise", "reject"))

    report = json.loads((run_dir / "report.json").read_text(encoding="utf-8"))
    assert report["ok"] is True, f"Verify failed: {report}"
    assert report["status"] == "PASS", f"Unexpected verify status: {report}"
    assert report["tampered_files"] == []
    assert report["missing_files"] == []

    state = load_run_state(run_id, agenv_home=agenv_home)
    assert state.status == "CLEANED", f"Expected CLEANED, got {state.status}"
    assert not Path(state.workspace_dir).exists()

    # Original scientific workspace remains 100% untouched
    assert _sha256_tree(sci_ws) == orig_hashes

    _assert_zero_secret_leaks(tmp_path, api_key)
    assert _snapshot_host_guards() == guards_before
