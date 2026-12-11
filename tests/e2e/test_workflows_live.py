"""Live multi-subagent E2E tests for playbook-driven workflows on normal Claude Code.

Verifies two curated multi-phase workflows end-to-end using a normal `claude-local`
main conversation (NO `--agent` flag!) backed by `deepseek-flash` inside isolated
`tmp_path` (`AGENV_HOME` + `CLAUDE_CONFIG_DIR`):

1. `deep-code-review` (`review::local::deep-code-review::main`):
   1-prompt playbook discovery -> freeze `tests/**` -> readonly `reviewer` subagent
   -> surgical `fixer` subagent (with `tests/` readonly) -> `agenv verify` -> `agenv finish`.
2. `agentless` (`repair::openautocoder::agentless::main`):
   Real `create_env("agentless")` pinned upstream store -> 1-prompt playbook discovery ->
   freeze `tests/**/*.py` -> readonly `localizer` subagent -> `repairer` subagent
   -> `agenv verify` -> `agenv finish`.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from agenv.env_manager import create_env  # noqa: E402
from agenv.runner import load_run_state  # noqa: E402

CLAUDE_LOCAL_BIN = Path("/home/antigravity/bin/claude-local")
ENV_LOCAL_FILE = REPO_ROOT / ".env.local"
RECIPES_DIR = REPO_ROOT / "recipes"


def _load_env_file_vars(path: Path) -> dict[str, str]:
    parsed: dict[str, str] = {}
    if not path.is_file():
        return parsed
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if value.startswith("${") and value.endswith("}"):
            ref = value[2:-1]
            value = parsed.get(ref, os.environ.get(ref, value))
        parsed[key] = value
    return parsed


def _require_live_prereqs() -> str:
    if not CLAUDE_LOCAL_BIN.is_file():
        pytest.skip(f"Standalone claude-local not found at {CLAUDE_LOCAL_BIN}")
    file_env = _load_env_file_vars(ENV_LOCAL_FILE)
    api_key = os.environ.get("DEEPSEEK_API_KEY") or file_env.get("DEEPSEEK_API_KEY", "")
    if not api_key:
        pytest.skip("DEEPSEEK_API_KEY not configured in environment or .env.local")
    return api_key


def _deepseek_isolated_env(agenv_home: Path, claude_cfg: Path, api_key: str) -> dict[str, str]:
    env = os.environ.copy()
    venv_bin = str(Path(sys.executable).parent)
    env["PATH"] = f"{venv_bin}{os.pathsep}{env.get('PATH', '')}"
    env["AGENV_HOME"] = str(agenv_home)
    env["CLAUDE_CONFIG_DIR"] = str(claude_cfg)
    env["XDG_CACHE_HOME"] = str(agenv_home / "cache")
    env["CODEX_HOME"] = str(agenv_home / "codex-home")
    env["DSH_HOME"] = str(agenv_home / "dsh-home")
    env.update(
        {
            "DEEPSEEK_API_KEY": api_key,
            "ANTHROPIC_BASE_URL": "https://api.deepseek.com/anthropic",
            "ANTHROPIC_AUTH_TOKEN": api_key,
            "ANTHROPIC_MODEL": "deepseek-flash[1m]",
            "ANTHROPIC_DEFAULT_OPUS_MODEL": "deepseek-flash[1m]",
            "ANTHROPIC_DEFAULT_SONNET_MODEL": "deepseek-flash[1m]",
            "ANTHROPIC_DEFAULT_HAIKU_MODEL": "deepseek-flash",
            "CLAUDE_CODE_SUBAGENT_MODEL": "deepseek-flash",
            "OPENAI_BASE_URL": "https://api.deepseek.com",
            "OPENAI_API_KEY": api_key,
            "AGENV_TEST_MODEL": "deepseek-flash",
        }
    )
    return env


def _git_env() -> dict[str, str]:
    env = os.environ.copy()
    env["GIT_CONFIG_GLOBAL"] = os.devnull
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_AUTHOR_NAME"] = "agenv-e2e"
    env["GIT_AUTHOR_EMAIL"] = "agenv-e2e@example.invalid"
    env["GIT_COMMITTER_NAME"] = "agenv-e2e"
    env["GIT_COMMITTER_EMAIL"] = "agenv-e2e@example.invalid"
    return env


def _run_agenv(args: list[str], *, env: dict[str, str], cwd: Path | None = None) -> Any:
    agenv_bin = Path(sys.executable).parent / "agenv"
    return subprocess.run(
        [str(agenv_bin), *args],
        cwd=cwd or REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def _parse_claude_json(stdout: str) -> dict[str, Any]:
    text = stdout.strip()
    if text.startswith("{"):
        return json.loads(text)
    for line in reversed(text.splitlines()):
        stripped = line.strip()
        if stripped.startswith("{") and stripped.endswith("}"):
            return json.loads(stripped)
    raise AssertionError(f"Could not parse Claude JSON output:\n{stdout[:2000]}")


def _assert_zero_secret_leaks(root: Path, api_key: str) -> None:
    for path in root.rglob("*"):
        if path.is_symlink() or not path.is_file():
            continue
        if path.name == "runner-env.json":
            raise AssertionError(f"runner-env.json was not cleaned up: {path}")
        try:
            raw = path.read_bytes()
        except OSError:
            continue
        assert api_key.encode("utf-8") not in raw, f"API key leaked into {path}"


def _snapshot_host_guards() -> dict[str, bool]:
    home = Path.home()
    return {
        ".claude": (home / ".claude").exists(),
        ".gemini/config": (home / ".gemini" / "config").exists(),
        ".codex": (home / ".codex").exists(),
        ".dsh": (home / ".dsh").exists(),
    }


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

    one_prompt = (
        "Run the `deep-code-review` multi-subagent workflow on this repository. "
        "You MUST act strictly as the main coordinator — NEVER edit `src/access.py` or "
        "`tests/test_contract.py` directly in the main conversation. Follow these exact steps:\n"
        "1. Read the workflow playbook: `agenv playbook review::local::deep-code-review::main`.\n"
        "2. Prepare the read-only reviewer role: "
        "`agenv prepare review::local::deep-code-review::main@reviewer --target . "
        "--model-profile deepseek-test --json`, note `run_id`, `workspace_dir`, and "
        "`boot_doc_path`, then freeze tests via `agenv freeze <run_id> --json`.\n"
        "3. Spawn subagent #1 using the native `Agent` tool (`subagent_type=\"agenv-runner\"`) "
        "passing ONLY `boot_doc_path` (`BOOT-reviewer.md`) and telling it to perform a strictly "
        "read-only audit of `src/access.py` against `tests/test_contract.py` inside "
        "`workspace_dir` and return concrete `file:line` findings without modifying any files.\n"
        "4. Prepare the fixer role on the SAME run: "
        "`agenv prepare review::local::deep-code-review::main@fixer --target . "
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
    print(f"\n[deep-code-review LIVE] elapsed={elapsed_s}s subagent_stats={stats}")
    assert stats.get("spawned", 0) >= 2, f"Expected >=2 spawned subagents: {stats}"
    assert stats.get("completed", 0) >= 2, f"Expected >=2 completed subagents: {stats}"
    assert stats.get("by_type", {}).get("agenv-runner", 0) >= 2, (
        f"Expected >=2 agenv-runner dispatches: {stats}"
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
