"""Fast offline integration tests for ResearchBoost-Agent recipe, Frozen Judge, and accept gate."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from agenv.adapters.agy import LEGAL_AGY_TOOLS, AntigravityAdapter
from agenv.adapters.claude import ClaudeCodeAdapter
from agenv.cli import app
from agenv.errors import AgenvError
from agenv.fidelity import compute_sha256
from agenv.integrations.researchboost import (
    CLAWO_SERVE_TTL_MINUTES,
    RBA_FINAL_MARKER_REL,
    RBA_PROTECTED_DIRS,
    RBA_RO_DIRS,
    RBA_UPSTREAM_SHA,
    build_clawo_goal_command,
    compute_rba_judge_manifest,
    copy_upstream_numerics,
    freeze_rba_phase1,
    verify_rba_accept_gate,
    verify_rba_judge_manifest,
)
from agenv.orchestrator import _run_verify_checkpoint
from agenv.runner import create_run, freeze_run, load_run_state
from agenv.schema import RunState, RunStatus, load_recipe
from tests.helpers.git import init_git_repo

FAKE_BENCH_SCRIPT = """\
import argparse, json, os, sys
from pathlib import Path

def main() -> int:
    Path("bench_executed.sentinel").write_text("executed\\n", encoding="utf-8")
    p = argparse.ArgumentParser()
    p.add_argument("subcmd")
    p.add_argument("--final", action="store_true", dest="is_final")
    p.add_argument("--tree", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--config", default=None)
    args = p.parse_args()
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    marker = Path("task/final-evaluation")
    spec = Path("fake_bench_behavior.json")
    beh = json.loads(spec.read_text("utf-8")) if spec.is_file() else {}
    payload = {
        "status": beh.get("status", "PASS"),
        "final": beh.get("final", bool(args.is_final)),
        "quick": beh.get("quick", False),
        "n1": beh.get("n1", False),
        "skip_timing": beh.get("skip_timing", False),
        "performance": {"speedup": beh.get("speedup", 1.35)},
        "correctness": {"passed": beh.get("correctness_passed", True)},
        "probe": {
            "subcmd": args.subcmd, "tree": args.tree, "config": args.config,
            "marker_existed": marker.is_file(),
            "marker_content": marker.read_text("utf-8").strip() if marker.is_file() else None,
            "formulation_hidden": not Path("formulation/secret.txt").exists(),
            "prep_hidden": not Path("prep/notes.txt").exists(),
            "env_run_id": os.environ.get("AGENV_RUN_ID"),
        },
    }
    if beh.get("write_check_json", True):
        (out_dir / "check.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return int(beh.get("returncode", 0))

if __name__ == "__main__":
    sys.exit(main())
"""


def _init_git_repo(repo_dir: Path) -> Path:
    init_git_repo(
        repo_dir,
        files={"README.md": "# sample target repo\n", "train.py": "def step():\n    return 1\n"},
        message="initial",
    )
    return repo_dir


def _build_mock_rba_store(store_dir: Path) -> Path:
    files = {
        "goal/templates/FORMULATOR_BRIEF.md": (
            "# Formulator Brief\n\nBuild bench/ and freeze numerics/.\n"
        ),
        "tasks/dmd2/GOAL.md": "# DMD2 Optimization Goal\n\nPass Frozen Judge.\n",
        "skills/train-opt-tiered-profiling/SKILL.md": "# Skill: Tiered Profiling\n",
        "skills/kernel-utilization-analysis/SKILL.md": "# Skill: Kernel Utilization\n",
        "skills/train-opt-measurement/SKILL.md": "# Skill: Measurement\n",
        "skills/train-opt-action-ladder/SKILL.md": "# Skill: Action Ladder\n",
        "skills/train-opt-numerics-validation/SKILL.md": "# Skill: Numerics Validation\n",
        "skills/train-opt-fusion-patterns/SKILL.md": "# Skill: Fusion Patterns\n",
        "numerics/__init__.py": "# upstream numerics\n",
        "numerics/checker.py": "def check_close(a, b):\n    return abs(a - b) < 1e-5\n",
    }
    for rel, content in files.items():
        p = store_dir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    return store_dir


def _prepare_frozen_rba_run(
    tmp_path: Path,
    *,
    run_id: str = "rba-unit-001",
    behavior: dict[str, Any] | None = None,
    final_config: str | None = None,
) -> tuple[RunState, Path, Path]:
    agenv_home = tmp_path / "agenv-home"
    target_repo = _init_git_repo(tmp_path / "target-repo")
    recipe, recipe_path = load_recipe("researchboost")
    state = create_run(
        recipe,
        recipe_path,
        target_repo,
        agenv_home=agenv_home,
        run_id=run_id,
        harness=["claude", "agy"],
        model_profile="deepseek-test",
        phase=1,
    )
    ws = Path(state.workspace_dir)
    for rel, content in {
        "bench/bench.py": FAKE_BENCH_SCRIPT,
        "numerics/helper.py": "TOLERANCE = 1e-4\n",
        "task/spec.json": '{"name": "dmd2"}\n',
        "targets/baseline.json": '{"step_ms": 100.0}\n',
        "formulation/secret.txt": "phase1-only-notes\n",
        "prep/notes.txt": "phase1-prep-notes\n",
        "candidate/model.py": "SPEED = 2\n",
    }.items():
        p = ws / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")

    final_doc: dict[str, Any] = {"tree": "candidate"}
    if final_config is not None:
        final_doc["config"] = final_config
    (ws / "FINAL.json").write_text(json.dumps(final_doc), encoding="utf-8")
    if behavior is not None:
        (ws / "fake_bench_behavior.json").write_text(json.dumps(behavior), encoding="utf-8")

    freeze_rba_phase1(run_id, agenv_home=agenv_home)
    return load_run_state(run_id, agenv_home=agenv_home), ws, agenv_home


@pytest.fixture(autouse=True)
def _isolate_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENV_HOME", str(tmp_path / "agenv-home"))


def test_researchboost_recipe_schema_and_sha() -> None:
    rec, path = load_recipe("researchboost")
    assert path.name == "agenv.toml" and rec.schema_version == "1.0"
    assert rec.agent.upstream_repo == "https://github.com/DAGroup-PKU/ResearchBoost-Agent"
    assert rec.agent.upstream_ref == RBA_UPSTREAM_SHA == "f55512babed53dbe80f81c76eebcbf94b439b44a"
    assert rec.agent.integration_mode == "multi_phase_subagent"
    assert rec.runtime.shims == ["python"] and len(rec.runtime.install_steps) == 3
    for key in (
        "DEEPSEEK_API_KEY",
        "ANTHROPIC_BASE_URL",
        "ANTHROPIC_AUTH_TOKEN",
        "OPENCLAW_SERVE_TTL_MINUTES",
    ):
        assert key in rec.runtime.env_passthrough
    assert rec.isolation.gpu_passthrough is False and rec.fidelity.preserve_roles is True

    formulator, optimizer = rec.roles
    assert formulator.id == "formulator" and formulator.phase == 1
    assert formulator.prompt_source == "upstream://goal/templates/FORMULATOR_BRIEF.md"
    assert optimizer.id == "optimizer" and optimizer.phase == 2
    assert optimizer.prompt_source == "upstream://tasks/dmd2/GOAL.md"
    assert optimizer.readonly_paths == list(RBA_RO_DIRS)
    assert optimizer.hidden_paths == ["formulation", "prep"]
    assert len(optimizer.skill_sources) == 6
    assert all(s.startswith("upstream://skills/") for s in optimizer.skill_sources)


def test_phase1_and_phase2_rendering_claude_and_agy(tmp_path: Path) -> None:
    rec, path = load_recipe("researchboost")
    store_dir = _build_mock_rba_store(tmp_path / "mock-store")
    run_dir = tmp_path / "agenv-home" / "runs" / "rba-render-001"
    ws_dir, shims_dir = (
        run_dir / "workspace",
        tmp_path / "agenv-home" / "envs" / "researchboost" / "shims",
    )
    ws_dir.mkdir(parents=True)
    shims_dir.mkdir(parents=True)
    state = RunState(
        run_id="rba-render-001",
        agent_name="researchboost",
        recipe_path=str(path),
        harness=["claude", "agy"],
        model_profile="deepseek-test",
        target_repo=str(tmp_path / "target-repo"),
        workspace_dir=str(ws_dir),
        workspace_mode="git-worktree",
        sandbox="native",
        audit_log_path=str(run_dir / "audit.jsonl"),
    )
    claude, agy = ClaudeCodeAdapter(), AntigravityAdapter()

    # Phase 1: ONLY formulator
    p1 = tmp_path / "target-phase1"
    assert claude.mount(
        rec, state, p1, path.parent, store_dir=store_dir, shims_dir=shims_dir, phase=1
    ).agent_names == ["agenv-researchboost-formulator"]
    assert agy.mount(
        rec, state, p1, path.parent, store_dir=store_dir, shims_dir=shims_dir, phase=1
    ).agent_names == ["agenv-researchboost-formulator"]
    assert not (p1 / ".claude" / "agents" / "agenv-researchboost-optimizer.md").exists()
    p1_c = (p1 / ".claude" / "agents" / "agenv-researchboost-formulator.md").read_text("utf-8")
    p1_a = (p1 / ".agents" / "agents" / "agenv-researchboost-formulator" / "agent.md").read_text(
        "utf-8"
    )
    assert "Build bench/ and freeze numerics/." in p1_c and "DMD2 Optimization Goal" not in p1_c
    assert "subagent: true" in p1_a and "mainAgent: false" in p1_a and "view_file" not in p1_a
    assert all(
        t in LEGAL_AGY_TOOLS and t in p1_a
        for t in ("read_file", "edit_file", "write_file", "run_command", "send_message")
    )

    # Phase 2: ONLY optimizer with all 6 upstream skills and ro/hidden paths
    p2 = tmp_path / "target-phase2"
    assert claude.mount(
        rec, state, p2, path.parent, store_dir=store_dir, shims_dir=shims_dir, phase=2
    ).agent_names == ["agenv-researchboost-optimizer"]
    assert agy.mount(
        rec, state, p2, path.parent, store_dir=store_dir, shims_dir=shims_dir, phase=2
    ).agent_names == ["agenv-researchboost-optimizer"]
    assert not (p2 / ".claude" / "agents" / "agenv-researchboost-formulator.md").exists()
    p2_c = (p2 / ".claude" / "agents" / "agenv-researchboost-optimizer.md").read_text("utf-8")
    p2_a = (p2 / ".agents" / "agents" / "agenv-researchboost-optimizer" / "agent.md").read_text(
        "utf-8"
    )
    skills = [
        "Skill: Tiered Profiling",
        "Skill: Kernel Utilization",
        "Skill: Measurement",
        "Skill: Action Ladder",
        "Skill: Numerics Validation",
        "Skill: Fusion Patterns",
    ]
    for txt in (p2_c, p2_a):
        assert "DMD2 Optimization Goal" in txt and "Formulator Brief" not in txt
        assert all(s in txt for s in skills)
        assert all(d in txt for d in (*RBA_RO_DIRS, "formulation", "prep"))
    assert "view_file" not in p2_a and "subagent: true" in p2_a


def test_copy_upstream_numerics_and_judge_manifest_lifecycle(tmp_path: Path) -> None:
    store = tmp_path / "store"
    (store / "numerics" / "sub").mkdir(parents=True)
    (store / "numerics" / "__pycache__").mkdir(parents=True)
    (store / "numerics" / "__init__.py").write_text("VERSION = '1'\n", encoding="utf-8")
    (store / "numerics" / "sub" / "compare.py").write_text(
        "def eq(a, b): return a == b\n", encoding="utf-8"
    )
    (store / "numerics" / "__pycache__" / "c.pyc").write_bytes(b"\x00\x01")
    (store / "numerics" / "stale.pyc").write_bytes(b"\x00\x02")

    ws = tmp_path / "workspace"
    (ws / "numerics").mkdir(parents=True)
    (ws / "numerics" / "leftover.py").write_text("old\n", encoding="utf-8")
    dst = copy_upstream_numerics(store, ws)
    assert dst == (ws / "numerics").resolve() and not (dst / "leftover.py").exists()
    assert not (dst / "__pycache__").exists() and not (dst / "stale.pyc").exists()
    assert (dst / "sub" / "compare.py").is_file()
    with pytest.raises(AgenvError, match="Upstream numerics directory not found"):
        copy_upstream_numerics(tmp_path / "missing-store", ws)

    # Judge manifest computation & tamper/missing/unexpected detection
    jws = tmp_path / "jws"
    for rel, content in {
        "bench/bench.py": "print('bench')\n",
        "bench/__pycache__/b.pyc": "ign",
        "numerics/checker.py": "def ok(): return True\n",
        "task/spec.json": '{"id": 1}\n',
        "task/final-evaluation": "1700\n",
        "candidate/model.py": "x = 1\n",
    }.items():
        p = jws / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    (jws / "bench" / "link.py").symlink_to(jws / "bench" / "bench.py")

    manifest = compute_rba_judge_manifest(jws)
    assert list(manifest) == ["bench/bench.py", "numerics/checker.py", "task/spec.json"]
    assert manifest["bench/bench.py"] == compute_sha256(jws / "bench" / "bench.py")
    assert RBA_FINAL_MARKER_REL not in manifest

    (jws / "task" / "final-evaluation").write_text("9999\n", encoding="utf-8")
    assert verify_rba_judge_manifest(jws, manifest) == (True, [], [], [])

    (jws / "bench" / "bench.py").write_text("print('tampered')\n", encoding="utf-8")
    (jws / "numerics" / "checker.py").unlink()
    (jws / "task" / "stray.txt").write_text("extra\n", encoding="utf-8")
    assert verify_rba_judge_manifest(jws, manifest) == (
        False,
        ["bench/bench.py"],
        ["numerics/checker.py"],
        ["task/stray.txt"],
    )


def test_freeze_rba_phase1_and_accept_gate_passing_lifecycle(tmp_path: Path) -> None:
    frozen, ws, agenv_home = _prepare_frozen_rba_run(
        tmp_path,
        run_id="rba-pass-001",
        behavior={"status": "PASS", "speedup": 1.35, "correctness_passed": True},
        final_config="configs/dmd2.yaml",
    )
    run_dir = agenv_home / "runs" / "rba-pass-001"
    assert frozen.active_phase == 2
    assert set(RBA_RO_DIRS) <= set(frozen.readonly_paths)
    assert {"formulation", "prep"} <= set(frozen.hidden_paths)

    sha_path, manifest_path = run_dir / "judge.sha256", run_dir / "rba_judge_manifest.json"
    expected_files = compute_rba_judge_manifest(ws)
    assert json.loads(manifest_path.read_text("utf-8"))["files"] == expected_files
    assert json.loads(manifest_path.read_text("utf-8"))["protected_dirs"] == list(
        RBA_PROTECTED_DIRS
    )
    assert sha_path.read_text("utf-8").splitlines() == [
        f"{d}  {rel}" for rel, d in sorted(expected_files.items())
    ]
    audit = [
        json.loads(line)
        for line in Path(frozen.audit_log_path).read_text("utf-8").splitlines()
        if line.strip()
    ]
    assert any(e.get("event") == "rba_freeze_phase1" for e in audit)

    marker = ws / RBA_FINAL_MARKER_REL
    assert not marker.exists()
    verdict = verify_rba_accept_gate(
        frozen.run_id, agenv_home=agenv_home, min_speedup=1.10, python_bin=Path(sys.executable)
    )
    assert verdict["ok"] is True and verdict["status"] == "PASS" and verdict["stage"] == "accept"
    assert verdict["speedup"] == pytest.approx(1.35) and verdict["config"] == "configs/dmd2.yaml"
    probe = verdict["check"]["probe"]
    assert probe["marker_existed"] is True and probe["marker_content"].isdigit()
    assert probe["formulation_hidden"] is True and probe["prep_hidden"] is True
    assert probe["env_run_id"] == frozen.run_id and not marker.exists()

    final_state = load_run_state(frozen.run_id, agenv_home=agenv_home)
    assert (
        final_state.status == RunStatus.COMPLETED and Path(final_state.report_path or "").is_file()
    )


def test_verify_rba_accept_gate_precheck_tamper_stray_and_missing_skip_bench(
    tmp_path: Path,
) -> None:
    frozen, ws, agenv_home = _prepare_frozen_rba_run(tmp_path, run_id="rba-tamper-001")
    sentinel = ws / "bench_executed.sentinel"

    # 1. 1-byte tamper in bench/bench.py fails pre_check without running bench.py
    bench_py = ws / "bench" / "bench.py"
    orig_bench = bench_py.read_bytes()
    bench_py.write_bytes(orig_bench + b" ")
    v_tamp = verify_rba_accept_gate(
        frozen.run_id, agenv_home=agenv_home, min_speedup=1.10, python_bin=Path(sys.executable)
    )
    assert (
        v_tamp["ok"] is False
        and v_tamp["status"] == "FAIL_TAMPERED"
        and v_tamp["stage"] == "pre_check"
    )
    assert v_tamp["tampered_files"] == ["bench/bench.py"] and not sentinel.exists()
    assert load_run_state(frozen.run_id, agenv_home=agenv_home).status == RunStatus.FAILED
    bench_py.write_bytes(orig_bench)

    # 2. Stray files in bench/ and numerics/ fail pre_check without running bench.py
    for stray_rel in ("bench/stray.py", "numerics/stray.py"):
        stray = ws / stray_rel
        stray.write_text("# injected\n", encoding="utf-8")
        v_stray = verify_rba_accept_gate(
            frozen.run_id, agenv_home=agenv_home, python_bin=Path(sys.executable)
        )
        assert v_stray["status"] == "FAIL_TAMPERED" and v_stray["unexpected_files"] == [stray_rel]
        assert not sentinel.exists()
        stray.unlink()

    # 3. Missing frozen judge file fails pre_check without running bench.py
    (ws / "numerics" / "helper.py").unlink()
    v_miss = verify_rba_accept_gate(
        frozen.run_id, agenv_home=agenv_home, python_bin=Path(sys.executable)
    )
    assert v_miss["status"] == "FAIL_TAMPERED" and v_miss["missing_files"] == ["numerics/helper.py"]
    assert not sentinel.exists()


def test_verify_rba_accept_gate_rejects_all_invalid_verdicts_and_cleans_marker(
    tmp_path: Path,
) -> None:
    frozen, ws, agenv_home = _prepare_frozen_rba_run(tmp_path, run_id="rba-reject-all")
    cases = [
        ({"final": False}, "not a full check --final"),
        ({"quick": True}, "not a full check --final"),
        ({"n1": True}, "not a full check --final"),
        ({"skip_timing": True}, "not a full check --final"),
        ({"speedup": 1.05}, "below minimum"),
        ({"correctness_passed": False}, "correctness.passed"),
        ({"returncode": 2}, "exited with returncode 2"),
    ]
    for behavior, expected_substr in cases:
        (ws / "fake_bench_behavior.json").write_text(json.dumps(behavior), encoding="utf-8")
        verdict = verify_rba_accept_gate(
            frozen.run_id, agenv_home=agenv_home, min_speedup=1.10, python_bin=Path(sys.executable)
        )
        assert verdict["ok"] is False and verdict["status"] == "FAIL_VERIFY_CMD"
        assert verdict["stage"] == "accept"
        assert any(expected_substr in p for p in verdict["problems"]), (
            behavior,
            verdict["problems"],
        )
        assert not (ws / RBA_FINAL_MARKER_REL).exists()
        assert load_run_state(frozen.run_id, agenv_home=agenv_home).status == RunStatus.FAILED


def test_build_clawo_goal_command(tmp_path: Path) -> None:
    ws_dir = tmp_path / "ws"
    ws_dir.mkdir()
    obj, contract = tmp_path / "GOAL.md", tmp_path / "contract.json"
    state = RunState(
        run_id="rba-clawo-001",
        agent_name="researchboost",
        recipe_path=str(tmp_path / "agenv.toml"),
        target_repo=str(tmp_path / "repo"),
        workspace_dir=str(ws_dir),
        workspace_mode="git-worktree",
        audit_log_path=str(tmp_path / "audit.jsonl"),
    )

    argv, env = build_clawo_goal_command(state, objective_file=obj, contract_file=contract)
    assert env["OPENCLAW_SERVE_TTL_MINUTES"] == CLAWO_SERVE_TTL_MINUTES == "100000"
    assert env["AGENV_RUN_ID"] == "rba-clawo-001" and env["AGENV_WORKSPACE"] == str(
        ws_dir.resolve()
    )
    assert argv[:2] == ["clawo", "goal"] and "--json" in argv
    assert argv[argv.index("--engine") + 1] == "claude"
    assert argv[argv.index("--sandbox") + 1] == "danger-full-access"
    assert "--native-goal" not in argv and "--model" not in argv

    argv_agy, _ = build_clawo_goal_command(
        state,
        objective_file=obj,
        contract_file=contract,
        engine="agy",
        model="pro",
        max_repairs=3,
        native_goal=True,
    )
    assert argv_agy[argv_agy.index("--engine") + 1] == "agy"
    assert argv_agy[argv_agy.index("--model") + 1] == "pro"
    assert argv_agy[argv_agy.index("--max-repairs") + 1] == "3" and "--native-goal" in argv_agy

    with pytest.raises(ValueError, match="Unsupported clawo engine"):
        build_clawo_goal_command(state, objective_file=obj, contract_file=contract, engine="bad")
    with pytest.raises(ValueError, match="max_repairs"):
        build_clawo_goal_command(state, objective_file=obj, contract_file=contract, max_repairs=-1)


def test_verify_rba_accept_gate_strips_ambient_secrets_and_pins_git_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for k, v in {
        "DEEPSEEK_API_KEY": "sk-deepseek-ambient-secret-1111",
        "OPENAI_API_KEY": "sk-openai-ambient-secret-2222",
        "AWS_SECRET_ACCESS_KEY": "aws-secret-3333",
        "GH_TOKEN": "ghp_ambientsecret4444",
    }.items():
        monkeypatch.setenv(k, v)

    frozen, ws, agenv_home = _prepare_frozen_rba_run(tmp_path, run_id="rba-env-iso-001")
    unrelated = _init_git_repo(tmp_path / "unrelated-repo")
    (ws / "bench" / "bench.py").write_text(
        "import argparse, json, os, sys\nfrom pathlib import Path\n"
        "p = argparse.ArgumentParser()\n"
        "p.add_argument('subcmd'); p.add_argument('--final', action='store_true', dest='f')\n"
        "p.add_argument('--tree', required=True); p.add_argument('--out', required=True)\n"
        "p.add_argument('--config', default=None); a = p.parse_args()\n"
        "Path(a.out).mkdir(parents=True, exist_ok=True)\n"
        "Path(a.out, 'check.json').write_text(json.dumps({'status': 'PASS', 'final': a.f, "
        "'quick': False, 'n1': False, 'skip_timing': False, 'performance': {'speedup': 1.5}, "
        "'correctness': {'passed': True}, 'leaked_env': {k: os.environ.get(k) for k in "
        "('DEEPSEEK_API_KEY', 'OPENAI_API_KEY', 'AWS_SECRET_ACCESS_KEY', 'GH_TOKEN')}}))\n"
        "sys.exit(0)\n",
        encoding="utf-8",
    )
    freeze_rba_phase1(frozen.run_id, agenv_home=agenv_home)

    git_entry = ws / ".git"
    assert git_entry.is_dir()
    backup_git = tmp_path / "backup_dot_git"
    git_entry.rename(backup_git)
    git_entry.write_text(f"gitdir: {(unrelated / '.git').resolve()}\n", encoding="utf-8")
    try:
        verdict = verify_rba_accept_gate(
            frozen.run_id, agenv_home=agenv_home, min_speedup=1.10, python_bin=Path(sys.executable)
        )
    finally:
        git_entry.unlink()
        backup_git.rename(git_entry)

    assert verdict["ok"] is True
    assert all(v is None for v in verdict["check"]["leaked_env"].values())


def test_verify_rba_accept_gate_verifies_extra_protected_freeze_manifest(tmp_path: Path) -> None:
    frozen, ws, agenv_home = _prepare_frozen_rba_run(tmp_path, run_id="rba-extra-protect-001")
    extra_file = ws / "extra_protected" / "gold.json"
    extra_file.parent.mkdir(parents=True)
    extra_file.write_text('{"gold": 1}\n', encoding="utf-8")
    freeze_run(frozen.run_id, agenv_home=agenv_home, extra_protect=["extra_protected"])

    v_ok = verify_rba_accept_gate(
        frozen.run_id, agenv_home=agenv_home, min_speedup=1.10, python_bin=Path(sys.executable)
    )
    assert v_ok["ok"] is True and v_ok["status"] == "PASS"

    sentinel = ws / "bench_executed.sentinel"
    sentinel.unlink(missing_ok=True)
    extra_file.write_text('{"gold": 999}\n', encoding="utf-8")
    v_tamp = verify_rba_accept_gate(
        frozen.run_id, agenv_home=agenv_home, min_speedup=1.10, python_bin=Path(sys.executable)
    )
    assert v_tamp["ok"] is False and v_tamp["status"] == "FAIL_TAMPERED"
    assert (
        v_tamp["stage"] == "pre_check" and "extra_protected/gold.json" in v_tamp["tampered_files"]
    )
    assert not sentinel.exists()


def test_researchboost_generic_repo_falls_back_to_generic_sha256_verify(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    agenv_home = tmp_path / "agenv-home"
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))
    repo = tmp_path / "generic_kernel_repo"
    for rel, txt in {
        "src/kernel.py": "def f(x):\n    return x * 2\n",
        "bench/bench.py": "print('ok')\n",
        "formulation/secret.md": "SECRET\n",
    }.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(txt, encoding="utf-8")
    _init_git_repo(repo)

    recipe_path = Path(__file__).resolve().parents[2] / "recipes" / "researchboost" / "agenv.toml"
    recipe, resolved = load_recipe(recipe_path)
    run_id = create_run(recipe, resolved, repo, agenv_home=agenv_home, phase=2).run_id

    runner = CliRunner()
    assert (
        runner.invoke(
            app, ["freeze", run_id, "--protect", "bench", "--hide", "formulation", "--json"]
        ).exit_code
        == 0
    )

    ver_cli = runner.invoke(app, ["verify", run_id, "--json"])
    assert ver_cli.exit_code == 0 and json.loads(ver_cli.output)["status"] == "PASS"

    state = load_run_state(run_id, agenv_home=agenv_home)
    ver_orch = _run_verify_checkpoint(state, requested_sandbox="native", agenv_home=agenv_home)
    assert ver_orch["ok"] is True and ver_orch["status"] == "PASS"

    (Path(state.workspace_dir) / "bench" / "bench.py").write_text(
        "print('hacked')\n", encoding="utf-8"
    )
    ver_tamp = runner.invoke(app, ["verify", run_id, "--json"])
    assert ver_tamp.exit_code != 0 and json.loads(ver_tamp.output)["status"] == "FAIL_TAMPERED"
