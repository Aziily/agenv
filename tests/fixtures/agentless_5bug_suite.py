"""5-bug realistic multi-file Python SWE benchmark suite for Agentless A/B & 4-harness parity.

Modeled after real SWE-bench library defects across 5 distinct domains:
1. `config_parser`  — quoted inline comments & escaped quote handling across lexer/parser
2. `schedule_tz`    — UTC offset conversion & half-open interval overlap boundary
3. `ttl_lru_cache`  — TTL expiry eviction before capacity check & LRU recency refresh
4. `sql_builder`    — identifier double-quote escaping & parameterized LIKE wildcard escaping
5. `schema_merge`   — non-mutating deep merge & `list_mode="append"` semantics

Each fixture creates a clean git repo whose `tests/` are initially failing (reproducing the
bug) and frozen via SHA-256 during `agpkg` repair runs.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

from tests.helpers.git import git_env as _git_env


@dataclass(frozen=True)
class BugBenchmarkCase:
    """Descriptor for one multi-file Python bug repository in the 5-bug suite."""

    case_id: str
    title: str
    task_prompt: str
    files: dict[str, str]


CASES: tuple[BugBenchmarkCase, ...] = (
    BugBenchmarkCase(
        case_id="config_parser",
        title="Quoted inline comment & escaped quote parser bug",
        task_prompt=(
            "Fix the bugs in `src/lexer.py` and `src/parser.py` so `pytest -q` passes. "
            "Do NOT modify `tests/`."
        ),
        files={
            "src/__init__.py": "",
            "src/lexer.py": (
                "def strip_inline_comment(line: str) -> str:\n"
                "    # BUG: naively splits on '#' even when inside double quotes\n"
                "    if '#' in line:\n"
                "        return line.split('#', 1)[0].strip()\n"
                "    return line.strip()\n"
            ),
            "src/parser.py": (
                "from src.lexer import strip_inline_comment\n\n"
                "def parse_config(text: str) -> dict[str, str]:\n"
                "    result: dict[str, str] = {}\n"
                "    for raw in text.splitlines():\n"
                "        cleaned = strip_inline_comment(raw)\n"
                "        if not cleaned or '=' not in cleaned:\n"
                "            continue\n"
                "        key, val = cleaned.split('=', 1)\n"
                "        key = key.strip()\n"
                "        val = val.strip()\n"
                "        # BUG: strips quotes without unescaping \\\" sequences\n"
                "        if len(val) >= 2 and val[0] == '\"' and val[-1] == '\"':\n"
                "            val = val[1:-1]\n"
                "        result[key] = val\n"
                "    return result\n"
            ),
            "tests/test_parser.py": (
                "import sys\nfrom pathlib import Path\n"
                "sys.path.insert(0, str(Path(__file__).resolve().parents[1]))\n"
                "from src.parser import parse_config\n\n"
                "def test_hash_inside_quotes_preserved():\n"
                "    cfg = parse_config('color = \"#ff00aa\" # primary accent\\n')\n"
                "    assert cfg == {'color': '#ff00aa'}\n\n"
                "def test_escaped_quotes_unescaped():\n"
                "    cfg = parse_config('greeting = \"say \\\\\"hi\\\\\" # now\" # note\\n')\n"
                "    assert cfg == {'greeting': 'say \"hi\" # now'}\n\n"
                "def test_unquoted_comment_stripped():\n"
                "    cfg = parse_config('mode = fast # comment\\n# full line\\n')\n"
                "    assert cfg == {'mode': 'fast'}\n"
            ),
        },
    ),
    BugBenchmarkCase(
        case_id="schedule_tz",
        title="UTC offset sign & half-open interval overlap bug",
        task_prompt=(
            "Fix the bugs in `src/tz_utils.py` and `src/calendar.py` so `pytest -q` passes. "
            "Do NOT modify `tests/`."
        ),
        files={
            "src/__init__.py": "",
            "src/tz_utils.py": (
                "def to_utc_minutes(local_minutes: int, utc_offset_hours: int) -> int:\n"
                "    # BUG: adds offset instead of subtracting (UTC+8 10:00 -> 02:00 UTC)\n"
                "    return local_minutes + utc_offset_hours * 60\n"
            ),
            "src/calendar.py": (
                "from src.tz_utils import to_utc_minutes\n\n"
                "def intervals_overlap(a: tuple[int, int], b: tuple[int, int]) -> bool:\n"
                "    # Half-open [start, end): adjacent [0, 60) and [60, 120) do NOT overlap\n"
                "    # BUG: uses <= instead of <\n"
                "    return a[0] <= b[1] and b[0] <= a[1]\n\n"
                "def has_conflict(\n"
                "    ev1: tuple[int, int, int],\n"
                "    ev2: tuple[int, int, int],\n"
                ") -> bool:\n"
                "    u1 = (to_utc_minutes(ev1[0], ev1[2]), to_utc_minutes(ev1[1], ev1[2]))\n"
                "    u2 = (to_utc_minutes(ev2[0], ev2[2]), to_utc_minutes(ev2[1], ev2[2]))\n"
                "    return intervals_overlap(u1, u2)\n"
            ),
            "tests/test_calendar.py": (
                "import sys\nfrom pathlib import Path\n"
                "sys.path.insert(0, str(Path(__file__).resolve().parents[1]))\n"
                "from src.calendar import has_conflict, intervals_overlap\n"
                "from src.tz_utils import to_utc_minutes\n\n"
                "def test_utc_conversion():\n"
                "    # 10:00 at UTC+8 is 02:00 UTC (120 min)\n"
                "    assert to_utc_minutes(600, 8) == 120\n"
                "    # 10:00 at UTC-5 is 15:00 UTC (900 min)\n"
                "    assert to_utc_minutes(600, -5) == 900\n\n"
                "def test_adjacent_intervals_no_overlap():\n"
                "    assert intervals_overlap((0, 60), (60, 120)) is False\n"
                "    assert intervals_overlap((0, 61), (60, 120)) is True\n\n"
                "def test_cross_timezone_conflict():\n"
                "    # 10:00-11:00 UTC+8 (02:00-03:00 UTC) vs 02:30-03:30 UTC+0\n"
                "    assert has_conflict((600, 660, 8), (150, 210, 0)) is True\n"
                "    # 10:00-11:00 UTC+8 (02:00-03:00 UTC) vs 03:00-04:00 UTC+0 (adjacent)\n"
                "    assert has_conflict((600, 660, 8), (180, 240, 0)) is False\n"
            ),
        },
    ),
    BugBenchmarkCase(
        case_id="ttl_lru_cache",
        title="TTL expiry & LRU recency eviction bug",
        task_prompt=(
            "Fix the bugs in `src/cache.py` so `pytest -q` passes. Do NOT modify `tests/`."
        ),
        files={
            "src/__init__.py": "",
            "src/clock.py": (
                "class FakeClock:\n"
                "    def __init__(self, start: float = 0.0) -> None:\n"
                "        self.now = start\n"
                "    def advance(self, seconds: float) -> None:\n"
                "        self.now += seconds\n"
                "    def __call__(self) -> float:\n"
                "        return self.now\n"
            ),
            "src/cache.py": (
                "from collections import OrderedDict\n"
                "from collections.abc import Callable\n\n"
                "class TTLLRUCache:\n"
                "    def __init__(\n"
                "        self, maxsize: int, ttl: float, clock: Callable[[], float]\n"
                "    ) -> None:\n"
                "        self.maxsize = maxsize\n"
                "        self.ttl = ttl\n"
                "        self.clock = clock\n"
                "        self._data: OrderedDict[str, tuple[object, float]] = OrderedDict()\n\n"
                "    def get(self, key: str, default: object = None) -> object:\n"
                "        if key not in self._data:\n"
                "            return default\n"
                "        val, exp = self._data[key]\n"
                "        if self.clock() >= exp:\n"
                "            del self._data[key]\n"
                "            return default\n"
                "        # BUG: does not mark key as recently used\n"
                "        return val\n\n"
                "    def set(self, key: str, value: object) -> None:\n"
                "        now = self.clock()\n"
                "        # BUG: does not purge expired entries before capacity eviction\n"
                "        if key in self._data:\n"
                "            del self._data[key]\n"
                "        elif len(self._data) >= self.maxsize:\n"
                "            self._data.popitem(last=False)\n"
                "        self._data[key] = (value, now + self.ttl)\n"
            ),
            "tests/test_cache.py": (
                "import sys\nfrom pathlib import Path\n"
                "sys.path.insert(0, str(Path(__file__).resolve().parents[1]))\n"
                "from src.cache import TTLLRUCache\n"
                "from src.clock import FakeClock\n\n"
                "def test_lru_refreshes_on_get():\n"
                "    clk = FakeClock()\n"
                "    c = TTLLRUCache(maxsize=2, ttl=100.0, clock=clk)\n"
                "    c.set('a', 1)\n"
                "    c.set('b', 2)\n"
                "    assert c.get('a') == 1  # 'a' is now MRU, 'b' is LRU\n"
                "    c.set('c', 3)\n"
                "    assert c.get('a') == 1\n"
                "    assert c.get('b') is None\n"
                "    assert c.get('c') == 3\n\n"
                "def test_expired_entries_purged_before_lru_eviction():\n"
                "    clk = FakeClock()\n"
                "    c = TTLLRUCache(maxsize=2, ttl=10.0, clock=clk)\n"
                "    c.set('old', 1)\n"
                "    clk.advance(6.0)\n"
                "    c.set('fresh', 2)\n"
                "    # Touch 'old' so it becomes MRU while still expiring at t=10\n"
                "    assert c.get('old') == 1\n"
                "    clk.advance(5.0)  # 'old' expired at t=10, 'fresh' valid until t=16\n"
                "    c.set('new', 3)\n"
                "    assert c.get('old') is None\n"
                "    assert c.get('fresh') == 2\n"
                "    assert c.get('new') == 3\n"
            ),
        },
    ),
    BugBenchmarkCase(
        case_id="sql_builder",
        title="SQL identifier quoting & LIKE wildcard escaping bug",
        task_prompt=(
            "Fix the bugs in `src/dialect.py` so `pytest -q` passes. "
            "Do NOT modify `tests/`."
        ),
        files={
            "src/__init__.py": "",
            "src/dialect.py": (
                "def quote_ident(name: str) -> str:\n"
                "    # BUG: fails to double embedded double-quotes per ANSI SQL\n"
                "    return f'\"{name}\"'\n\n"
                "def escape_like(pattern: str) -> str:\n"
                "    # BUG: does not escape literal backslash, %, or _\n"
                "    return pattern\n"
            ),
            "src/query.py": (
                "from src.dialect import escape_like, quote_ident\n\n"
                "def build_prefix_query(\n"
                "    table: str, column: str, prefix: str\n"
                ") -> tuple[str, list[str]]:\n"
                "    sql = (\n"
                "        f\"SELECT * FROM {quote_ident(table)} \"\n"
                "        f\"WHERE {quote_ident(column)} LIKE ? ESCAPE '\\\\'\"\n"
                "    )\n"
                "    return sql, [escape_like(prefix) + '%']\n"
            ),
            "tests/test_query.py": (
                "import sys\nfrom pathlib import Path\n"
                "sys.path.insert(0, str(Path(__file__).resolve().parents[1]))\n"
                "from src.dialect import escape_like, quote_ident\n"
                "from src.query import build_prefix_query\n\n"
                "def test_quote_ident_escapes_double_quotes():\n"
                "    assert quote_ident('users') == '\"users\"'\n"
                "    assert quote_ident('my\"table') == '\"my\"\"table\"'\n\n"
                "def test_escape_like_wildcards_and_backslash():\n"
                "    assert escape_like('100%_raw\\\\path') == '100\\\\%\\\\_raw\\\\\\\\path'\n\n"
                "def test_build_prefix_query():\n"
                "    sql, params = build_prefix_query('a\"b', 'col', '50%_off')\n"
                "    assert '\"a\"\"b\"' in sql\n"
                "    assert params == ['50\\\\%\\\\_off%']\n"
            ),
        },
    ),
    BugBenchmarkCase(
        case_id="schema_merge",
        title="In-place mutation aliasing & deep merge list_mode bug",
        task_prompt=(
            "Fix the bugs in `src/merger.py` so `pytest -q` passes. Do NOT modify `tests/`."
        ),
        files={
            "src/__init__.py": "",
            "src/merger.py": (
                "from typing import Any\n\n"
                "def deep_merge(\n"
                "    base: dict[str, Any],\n"
                "    override: dict[str, Any],\n"
                "    *,\n"
                "    list_mode: str = 'replace',\n"
                ") -> dict[str, Any]:\n"
                "    # BUG 1: mutates base in place and shallow-copies nested dicts/lists\n"
                "    # BUG 2: does not deep-merge nested dicts or support list_mode='append'\n"
                "    out = base\n"
                "    for k, v in override.items():\n"
                "        out[k] = v\n"
                "    return out\n"
            ),
            "tests/test_merger.py": (
                "import sys\nfrom pathlib import Path\n"
                "sys.path.insert(0, str(Path(__file__).resolve().parents[1]))\n"
                "from src.merger import deep_merge\n\n"
                "def test_deep_merge_preserves_base_immutability():\n"
                "    base = {'db': {'host': 'localhost', 'port': 5432}, 'tags': ['a']}\n"
                "    merged = deep_merge(base, {'db': {'port': 6432}, 'tags': ['b']})\n"
                "    assert merged == {'db': {'host': 'localhost', 'port': 6432}, 'tags': ['b']}\n"
                "    assert base == {'db': {'host': 'localhost', 'port': 5432}, 'tags': ['a']}\n\n"
                "def test_deep_merge_list_append_mode():\n"
                "    base = {'tags': ['a'], 'nested': {'items': [1]}}\n"
                "    over = {'tags': ['b'], 'nested': {'items': [2]}}\n"
                "    merged = deep_merge(base, over, list_mode='append')\n"
                "    assert merged == {'tags': ['a', 'b'], 'nested': {'items': [1, 2]}}\n"
                "    assert base == {'tags': ['a'], 'nested': {'items': [1]}}\n"
            ),
        },
    ),
)


def create_bug_case_repo(dest_root: Path, case: BugBenchmarkCase) -> Path:
    """Materialize a clean git repo for one benchmark bug case (verified failing baseline)."""
    repo = dest_root / case.case_id
    repo.mkdir(parents=True, exist_ok=True)
    for rel, content in case.files.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    env = _git_env()
    subprocess.run(["git", "init", "-b", "main", "-q"], cwd=repo, env=env, check=True)
    subprocess.run(["git", "add", "-A"], cwd=repo, env=env, check=True)
    subprocess.run(
        ["git", "commit", "-q", "-m", f"baseline: {case.case_id}"],
        cwd=repo,
        env=env,
        check=True,
    )
    return repo
