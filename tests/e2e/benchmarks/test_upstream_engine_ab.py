"""Head-to-head upstream engine A/B & 4-harness heavy workflow benchmarks (`@pytest.mark.live_llm`).

Closes the parity gaps between prompt-simulated flows and true upstream algorithm engines:
1. `test_openevolve_true_engine_ab` — Raw upstream `openevolve-run` (Arm A) vs `agenv`
   `run_openevolve_engine` inside OS sandbox with SHA-256 frozen `evaluator.py` (Arm B).
2. `test_storm_true_engine_ab` — Raw upstream `knowledge_storm.STORMWikiRunner` single-shot
   (Arm A) vs `agenv` two-phase `run_storm_engine_phase1 -> freeze_storm_phase1 ->
   run_storm_engine_phase2` (Arm B) over the local QuasarKV corpus with zero host pollution.
3. `test_agentless_multistage_dag_4harness_parity` — Automated multi-stage Playbook DAG
   `agenv run agentless` across all 4 harnesses (`claude`, `codex`, `dsh`, `agy`) on a
   multi-file SWE benchmark case from `tests/fixtures/agentless_5bug_suite.py`.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

import pytest

from agenv.env_manager import create_env
from agenv.integrations.openevolve import run_openevolve_engine
from agenv.integrations.storm import (
    freeze_storm_phase1,
    run_storm_engine_phase1,
    run_storm_engine_phase2,
)
from agenv.orchestrator import execute_agent_run
from agenv.profiles import add_profile
from agenv.runner import create_run, finish_run, freeze_run, verify_run
from agenv.schema import load_recipe
from tests.fixtures.agentless_5bug_suite import CASES, create_bug_case_repo
from tests.helpers.env import (
    AGY_LOCAL_BIN,
    CLAUDE_LOCAL_BIN,
    CODEX_LOCAL_BIN,
    DSH_LOCAL_BIN,
    require_live_prereqs,
)
from tests.helpers.git import git_env as _git_env
from tests.helpers.guards import assert_host_paths_untouched, snapshot_host_paths


def _create_openevolve_repo(dest: Path) -> Path:
    repo = dest / "oe_bench"
    repo.mkdir(parents=True)
    env = _git_env()
    subprocess.run(["git", "init", "-b", "main", "-q"], cwd=repo, env=env, check=True)
    (repo / "solver.py").write_text(
        "def max_pair_diff(arr: list[int]) -> int:\n"
        "    n = len(arr)\n"
        "    # EVOLVE-BLOCK-START\n"
        "    best = 0\n"
        "    for i in range(n):\n"
        "        for j in range(i + 1, n):\n"
        "            d = abs(arr[i] - arr[j])\n"
        "            if d > best:\n"
        "                best = d\n"
        "    return best\n"
        "    # EVOLVE-BLOCK-END\n",
        encoding="utf-8",
    )
    (repo / "evaluator.py").write_text(
        "import importlib.util, time\n\n"
        "def evaluate(program_path: str) -> dict:\n"
        "    spec = importlib.util.spec_from_file_location('cand', program_path)\n"
        "    mod = importlib.util.module_from_spec(spec)\n"
        "    spec.loader.exec_module(mod)\n"
        "    data = list(range(1200))\n"
        "    t0 = time.perf_counter()\n"
        "    ans = mod.max_pair_diff(data)\n"
        "    dt = max(time.perf_counter() - t0, 1e-6)\n"
        "    ok = ans == 1199 and mod.max_pair_diff([5, -3, 9, 2]) == 12\n"
        "    return {\n"
        "        'combined_score': round((1.0 / dt) if ok else 0.0, 2),\n"
        "        'correctness': 1.0 if ok else 0.0,\n"
        "        'passed': bool(ok and dt < 0.01),\n"
        "    }\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "."], cwd=repo, env=env, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "baseline"], cwd=repo, env=env, check=True)
    return repo


@pytest.mark.live_llm
def test_openevolve_true_engine_ab(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Head-to-head A/B: raw upstream `openevolve-run` vs `agenv` sandboxed frozen evaluator."""
    api_key = require_live_prereqs()
    host_before = snapshot_host_paths(extra=[Path.home() / ".storm_local_cache"])
    agenv_home = tmp_path / "agenv-home"
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))
    monkeypatch.setenv("DEEPSEEK_API_KEY", api_key)

    env_meta = create_env("openevolve", agenv_home=agenv_home)
    oe_bin = Path(env_meta.shims_dir) / "openevolve-run"
    assert oe_bin.is_file()

    # Arm A: Raw upstream openevolve-run directly on repo_a
    repo_a = _create_openevolve_repo(tmp_path / "arm-a")
    out_a = tmp_path / "arm-a-out"
    env_a = os.environ.copy()
    env_a["OPENAI_API_KEY"] = api_key
    env_a["OPENAI_BASE_URL"] = "https://api.deepseek.com"
    t0_a = time.monotonic()
    proc_a = subprocess.run(
        [
            str(oe_bin),
            str(repo_a / "solver.py"),
            str(repo_a / "evaluator.py"),
            "--iterations",
            "3",
            "--api-base",
            "https://api.deepseek.com",
            "--primary-model",
            "deepseek-flash",
            "--secondary-model",
            "deepseek-flash",
            "--output",
            str(out_a),
        ],
        cwd=repo_a,
        env=env_a,
        capture_output=True,
        text=True,
        timeout=240,
        check=False,
    )
    wall_a = round(time.monotonic() - t0_a, 2)
    assert proc_a.returncode == 0, proc_a.stdout[-1000:] + proc_a.stderr[-1000:]
    assert (out_a / "best" / "best_program.py").is_file()

    # Arm B: agenv sandboxed run_openevolve_engine + frozen evaluator.py + agenv verify
    repo_b = _create_openevolve_repo(tmp_path / "arm-b")
    recipe, rpath = load_recipe("openevolve")
    state_b = create_run(recipe, rpath, repo_b, harness=["claude"], agenv_home=agenv_home)
    try:
        freeze_run(state_b.run_id, agenv_home=agenv_home)
        res_b = run_openevolve_engine(
            state_b.run_id,
            iterations=3,
            api_base="https://api.deepseek.com",
            primary_model="deepseek-flash",
            agenv_home=agenv_home,
        )
        assert res_b["ok"] is True, res_b
        ver_b = verify_run(state_b.run_id, agenv_home=agenv_home)
        assert ver_b.ok is True, ver_b
        assert ver_b.tampered_files == []
    finally:
        finish_run(state_b.run_id, cleanup=True, agenv_home=agenv_home)

    print(
        "\n=== OPENEVOLVE TRUE ENGINE A/B ===\n"
        + json.dumps(
            {
                "arm_a_wall_s": wall_a,
                "arm_b_wall_s": res_b["duration_s"],
                "arm_b_best_info": res_b["best_info"],
                "arm_b_tampered": ver_b.tampered_files,
            },
            indent=2,
        )
    )
    assert_host_paths_untouched(host_before)


@pytest.mark.live_llm
def test_storm_true_engine_ab(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Head-to-head A/B: raw upstream STORMWikiRunner vs agenv two-phase frozen-evidence run."""
    api_key = require_live_prereqs()
    host_before = snapshot_host_paths(extra=[Path.home() / ".storm_local_cache"])
    agenv_home = tmp_path / "agenv-home"
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))
    monkeypatch.setenv("DEEPSEEK_API_KEY", api_key)

    env_meta = create_env("storm", agenv_home=agenv_home)
    storm_py = Path(env_meta.shims_dir) / "python"
    assert storm_py.is_file()

    def _make_corpus(root: Path) -> Path:
        (root / "corpus").mkdir(parents=True)
        (root / "corpus" / "01_architecture.md").write_text(
            "# QuasarKV Architecture\nHybrid epoch-sharded LSM with 3-node Raft and RDMA WAL.\n",
            encoding="utf-8",
        )
        (root / "corpus" / "02_benchmarks.md").write_text(
            "# QuasarKV Benchmarks\n8-node cluster: 1.42M ops/sec YCSB-A, 1.8 ms p99 read.\n",
            encoding="utf-8",
        )
        (root / "corpus" / "03_limitations.md").write_text(
            "# QuasarKV Limitations\nClock skew > 40 ms risks stale reads; no cross-shard ACID.\n",
            encoding="utf-8",
        )
        return root

    # Arm A: Raw upstream STORMWikiRunner single-shot (isolated HOME, no agenv freeze/sandbox)
    ws_a = _make_corpus(tmp_path / "storm-arm-a")
    from agenv.integrations.storm import _STORM_ENGINE_SCRIPT

    driver_a = ws_a / "_raw_driver.py"
    driver_a.write_text(_STORM_ENGINE_SCRIPT, encoding="utf-8")
    out_a = ws_a / "out-a"
    home_a = tmp_path / "storm-home-a"
    home_a.mkdir()
    env_a = os.environ.copy()
    env_a["HOME"] = str(home_a)
    env_a["HF_HOME"] = str(home_a / ".cache" / "huggingface")
    env_a["OPENAI_API_KEY"] = api_key
    env_a["OPENAI_BASE_URL"] = "https://api.deepseek.com"
    t0_a = time.monotonic()
    proc_a = subprocess.run(
        [
            str(storm_py),
            str(driver_a),
            "--topic=QuasarKV",
            f"--corpus-dir={ws_a / 'corpus'}",
            f"--output-dir={out_a}",
            "--phase=all",
            "--model=openai/deepseek-flash",
            "--api-base=https://api.deepseek.com",
            "--max-conv-turn=1",
            "--max-perspective=2",
        ],
        cwd=ws_a,
        env=env_a,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    wall_a = round(time.monotonic() - t0_a, 2)
    assert proc_a.returncode == 0, proc_a.stdout[-1000:] + proc_a.stderr[-1000:]
    assert (out_a / "QuasarKV" / "storm_gen_article_polished.txt").is_file()

    # Arm B: agenv two-phase sandboxed STORMWikiRunner with SHA-256 frozen Phase 1 evidence
    ws_b = _make_corpus(tmp_path / "storm-arm-b")
    recipe, rpath = load_recipe("storm")
    state = create_run(recipe, rpath, ws_b, harness=["claude"], agenv_home=agenv_home)
    try:
        p1 = run_storm_engine_phase1(
            state.run_id,
            topic="QuasarKV",
            corpus_dir="corpus",
            model="openai/deepseek-flash",
            api_base="https://api.deepseek.com",
            max_conv_turn=1,
            max_perspective=2,
            agenv_home=agenv_home,
        )
        assert p1["ok"] is True, p1
        fr = freeze_storm_phase1(
            state.run_id,
            article_dir_rel=p1["article_dir_rel"],
            agenv_home=agenv_home,
        )
        assert fr["ok"] is True
        p2 = run_storm_engine_phase2(
            state.run_id,
            topic="QuasarKV",
            corpus_dir="corpus",
            model="openai/deepseek-flash",
            api_base="https://api.deepseek.com",
            agenv_home=agenv_home,
        )
        assert p2["ok"] is True, p2
        ver = verify_run(state.run_id, agenv_home=agenv_home)
        assert ver.ok is True
        assert ver.tampered_files == []
    finally:
        finish_run(state.run_id, cleanup=True, agenv_home=agenv_home)

    print(
        "\n=== STORM TRUE ENGINE A/B ===\n"
        + json.dumps(
            {
                "arm_a_wall_s": wall_a,
                "arm_b_p1_wall_s": p1["duration_s"],
                "arm_b_p2_wall_s": p2["duration_s"],
                "arm_b_words": p2["word_count"],
                "arm_b_citations": p2["citations"],
                "arm_b_tampered": ver.tampered_files,
            },
            indent=2,
        )
    )
    assert_host_paths_untouched(host_before)


@pytest.mark.live_llm
@pytest.mark.parametrize("harness_name", ["claude", "codex", "dsh", "agy"])
def test_agentless_multistage_dag_4harness_parity(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    harness_name: str,
) -> None:
    """Verify multi-stage Playbook DAG `agenv run agentless` across all 4 harnesses."""
    api_key = require_live_prereqs()
    launchers = {
        "claude": CLAUDE_LOCAL_BIN,
        "codex": CODEX_LOCAL_BIN,
        "dsh": DSH_LOCAL_BIN,
        "agy": AGY_LOCAL_BIN,
    }
    launcher = launchers[harness_name]
    if not launcher.is_file():
        pytest.skip(f"Isolated launcher missing for {harness_name}: {launcher}")

    host_before = snapshot_host_paths(extra=[Path.home() / ".storm_local_cache"])
    agenv_home = tmp_path / "agenv-home"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / harness_name).symlink_to(launcher)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))
    monkeypatch.setenv("DEEPSEEK_API_KEY", api_key)

    if harness_name == "claude":
        add_profile(
            "live-dpsk",
            provider="anthropic",
            base_url="https://api.deepseek.com/anthropic",
            api_key_env="DEEPSEEK_API_KEY",
            fast_model="deepseek-flash",
            balanced_model="deepseek-flash",
            strong_model="deepseek-flash",
            agenv_home=agenv_home,
        )
    else:
        add_profile(
            "live-dpsk",
            provider="deepseek",
            base_url="https://api.deepseek.com",
            api_key_env="DEEPSEEK_API_KEY",
            fast_model="deepseek-flash",
            balanced_model="deepseek-flash",
            strong_model="deepseek-flash",
            agenv_home=agenv_home,
        )

    case = CASES[0]
    repo = create_bug_case_repo(tmp_path, case)
    res = execute_agent_run(
        "agentless",
        target_root=repo,
        task=case.task_prompt,
        harness=harness_name,
        model_profile="live-dpsk",
        auto_env=True,
        timeout_s=180.0,
        agenv_home=agenv_home,
    )
    assert res["ok"] is True, res
    assert res["multi_stage"] is True
    assert res["verification"]["status"] == "PASS"
    assert res["verification"]["tampered_files"] == []
    assert res["cleanup"]["status"] == "CLEANED"
    assert_host_paths_untouched(host_before)
