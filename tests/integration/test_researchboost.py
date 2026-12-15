"""Fast offline unit tests for DAGroup-PKU/ResearchBoost-Agent recipe and integration helpers."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

from agenv.adapters.agy import LEGAL_AGY_TOOLS, AntigravityAdapter
from agenv.adapters.claude import ClaudeCodeAdapter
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
from agenv.runner import create_run, load_run_state
from agenv.schema import RunState, RunStatus, load_recipe

FAKE_BENCH_SCRIPT = """\
import argparse
import json
import os
import sys
from pathlib import Path


def main() -> int:
    # Sentinel proving bench.py was actually executed.
    Path("bench_executed.sentinel").write_text("executed\\n", encoding="utf-8")

    parser = argparse.ArgumentParser()
    parser.add_argument("subcmd")
    parser.add_argument("--final", action="store_true", dest="is_final")
    parser.add_argument("--tree", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--config", default=None)
    args = parser.parse_args()

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    marker = Path("task/final-evaluation")
    marker_existed = marker.is_file()
    marker_content = marker.read_text(encoding="utf-8").strip() if marker_existed else None

    # Verify physically stripped hidden_paths invariants inside the isolated worktree.
    formulation_hidden = not Path("formulation/secret.txt").exists()
    prep_hidden = not Path("prep/notes.txt").exists()

    spec_path = Path("fake_bench_behavior.json")
    behavior = json.loads(spec_path.read_text(encoding="utf-8")) if spec_path.is_file() else {}

    payload = {
        "status": behavior.get("status", "PASS"),
        "final": behavior.get("final", bool(args.is_final)),
        "quick": behavior.get("quick", False),
        "n1": behavior.get("n1", False),
        "skip_timing": behavior.get("skip_timing", False),
        "performance": {"speedup": behavior.get("speedup", 1.35)},
        "correctness": {"passed": behavior.get("correctness_passed", True)},
        "probe": {
            "subcmd": args.subcmd,
            "tree": args.tree,
            "config": args.config,
            "marker_existed": marker_existed,
            "marker_content": marker_content,
            "formulation_hidden": formulation_hidden,
            "prep_hidden": prep_hidden,
            "env_run_id": os.environ.get("AGENV_RUN_ID"),
        },
    }
    if behavior.get("write_check_json", True):
        (out_dir / "check.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")

    return int(behavior.get("returncode", 0))


if __name__ == "__main__":
    sys.exit(main())
"""


def _init_git_repo(repo_dir: Path) -> Path:
    from tests.helpers.git import init_git_repo

    init_git_repo(
        repo_dir,
        files={
            "README.md": "# sample target repo\n",
            "train.py": "def step():\n    return 1\n",
        },
        message="initial",
    )
    return repo_dir


def _build_mock_rba_store(store_dir: Path) -> Path:
    """Create a mock upstream store containing every upstream:// file referenced by the recipe."""
    files = {
        "goal/templates/FORMULATOR_BRIEF.md": (
            "# Formulator Brief\n\nBuild bench/ and freeze numerics/ trajectories.\n"
        ),
        "tasks/dmd2/GOAL.md": (
            "# DMD2 Optimization Goal\n\nOptimize training throughput while passing Frozen Judge.\n"
        ),
        "skills/train-opt-tiered-profiling/SKILL.md": "# Skill: Tiered Profiling\nProfile tiers.\n",
        "skills/kernel-utilization-analysis/SKILL.md": (
            "# Skill: Kernel Utilization\nInspect kernels.\n"
        ),
        "skills/train-opt-measurement/SKILL.md": "# Skill: Measurement\nMeasure median latency.\n",
        "skills/train-opt-action-ladder/SKILL.md": "# Skill: Action Ladder\nRank actions.\n",
        "skills/train-opt-numerics-validation/SKILL.md": (
            "# Skill: Numerics Validation\nValidate bit-level tolerances.\n"
        ),
        "skills/train-opt-fusion-patterns/SKILL.md": "# Skill: Fusion Patterns\nFuse ops safely.\n",
        "numerics/__init__.py": "# upstream numerics\n",
        "numerics/checker.py": "def check_close(a, b):\n    return abs(a - b) < 1e-5\n",
    }
    for rel, content in files.items():
        path = store_dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return store_dir


def _prepare_frozen_rba_run(
    tmp_path: Path,
    *,
    run_id: str = "rba-unit-001",
    behavior: dict[str, Any] | None = None,
    final_config: str | None = None,
) -> tuple[RunState, Path, Path]:
    """Create an isolated researchboost run, populate a fake Frozen Judge, and freeze Phase 1."""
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

    (ws / "bench").mkdir(parents=True, exist_ok=True)
    (ws / "bench" / "bench.py").write_text(FAKE_BENCH_SCRIPT, encoding="utf-8")

    (ws / "numerics").mkdir(parents=True, exist_ok=True)
    (ws / "numerics" / "helper.py").write_text("TOLERANCE = 1e-4\n", encoding="utf-8")

    (ws / "task").mkdir(parents=True, exist_ok=True)
    (ws / "task" / "spec.json").write_text('{"name": "dmd2"}\n', encoding="utf-8")

    (ws / "targets").mkdir(parents=True, exist_ok=True)
    (ws / "targets" / "baseline.json").write_text('{"step_ms": 100.0}\n', encoding="utf-8")

    (ws / "formulation").mkdir(parents=True, exist_ok=True)
    (ws / "formulation" / "secret.txt").write_text("phase1-only-notes\n", encoding="utf-8")

    (ws / "prep").mkdir(parents=True, exist_ok=True)
    (ws / "prep" / "notes.txt").write_text("phase1-prep-notes\n", encoding="utf-8")

    (ws / "candidate").mkdir(parents=True, exist_ok=True)
    (ws / "candidate" / "model.py").write_text("SPEED = 2\n", encoding="utf-8")

    final_doc: dict[str, Any] = {"tree": "candidate"}
    if final_config is not None:
        final_doc["config"] = final_config
    (ws / "FINAL.json").write_text(json.dumps(final_doc), encoding="utf-8")

    if behavior is not None:
        (ws / "fake_bench_behavior.json").write_text(json.dumps(behavior), encoding="utf-8")

    freeze_rba_phase1(run_id, agenv_home=agenv_home)
    frozen_state = load_run_state(run_id, agenv_home=agenv_home)
    return frozen_state, ws, agenv_home


@pytest.fixture(autouse=True)
def _isolate_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Guarantee strict tmp_path isolation for AGENV_HOME and HOME-scoped configs."""
    monkeypatch.setenv("AGENV_HOME", str(tmp_path / "agenv-home"))


def test_researchboost_recipe_schema_and_sha() -> None:
    recipe, recipe_path = load_recipe("researchboost")

    assert recipe_path.name == "agenv.toml"
    assert recipe.schema_version == "1.0"

    assert recipe.agent.name == "researchboost"
    assert recipe.agent.version == "0.1.0"
    assert recipe.agent.upstream_repo == "https://github.com/DAGroup-PKU/ResearchBoost-Agent"
    assert recipe.agent.upstream_ref == RBA_UPSTREAM_SHA
    assert recipe.agent.upstream_ref == "f55512babed53dbe80f81c76eebcbf94b439b44a"
    assert len(recipe.agent.upstream_ref) == 40
    assert recipe.agent.integration_mode == "multi_phase_subagent"

    assert recipe.runtime.python == ">=3.11"
    assert recipe.runtime.system_bins == ["git"]
    assert recipe.runtime.shims == ["python"]
    assert len(recipe.runtime.install_steps) == 3
    for key in (
        "DEEPSEEK_API_KEY",
        "ANTHROPIC_BASE_URL",
        "ANTHROPIC_AUTH_TOKEN",
        "ANTHROPIC_MODEL",
        "OPENCLAW_SERVE_TTL_MINUTES",
    ):
        assert key in recipe.runtime.env_passthrough

    assert recipe.isolation.workspace_mode == "git-worktree"
    assert recipe.isolation.sandbox == "native"
    assert recipe.isolation.gpu_passthrough is False

    assert recipe.fidelity.preserve_roles is True
    assert recipe.harness.capabilities == ["file_read", "file_write", "shell_exec", "search"]
    assert recipe.harness.isolate_parent_context is True
    assert recipe.harness.model_tier == "balanced"
    assert recipe.harness.max_turns == 30

    assert len(recipe.roles) == 2
    formulator, optimizer = recipe.roles
    assert formulator.id == "formulator"
    assert formulator.phase == 1
    assert formulator.prompt_source == "upstream://goal/templates/FORMULATOR_BRIEF.md"
    assert formulator.readonly is False
    assert formulator.allowed_tools == ["file_read", "file_write", "shell_exec", "search"]

    assert optimizer.id == "optimizer"
    assert optimizer.phase == 2
    assert optimizer.prompt_source == "upstream://tasks/dmd2/GOAL.md"
    assert optimizer.readonly is False
    assert optimizer.readonly_paths == list(RBA_RO_DIRS)
    assert optimizer.hidden_paths == ["formulation", "prep"]
    assert optimizer.allowed_tools == ["file_read", "file_write", "shell_exec", "search"]
    assert len(optimizer.skill_sources) == 6
    assert all(src.startswith("upstream://skills/") for src in optimizer.skill_sources)


def test_phase1_and_phase2_rendering_claude_and_agy(tmp_path: Path) -> None:
    recipe, recipe_path = load_recipe("researchboost")
    store_dir = _build_mock_rba_store(tmp_path / "mock-store")
    agenv_home = tmp_path / "agenv-home"
    run_dir = agenv_home / "runs" / "rba-render-001"
    ws_dir = run_dir / "workspace"
    ws_dir.mkdir(parents=True, exist_ok=True)
    shims_dir = agenv_home / "envs" / "researchboost" / "shims"
    shims_dir.mkdir(parents=True, exist_ok=True)

    run_state = RunState(
        run_id="rba-render-001",
        agent_name="researchboost",
        recipe_path=str(recipe_path),
        harness=["claude", "agy"],
        model_profile="deepseek-test",
        target_repo=str(tmp_path / "target-repo"),
        workspace_dir=str(ws_dir),
        workspace_mode="git-worktree",
        sandbox="native",
        audit_log_path=str(run_dir / "audit.jsonl"),
    )

    claude = ClaudeCodeAdapter()
    agy = AntigravityAdapter()

    # Phase 1: ONLY formulator
    p1_target = tmp_path / "target-phase1"
    p1_claude = claude.mount(
        recipe,
        run_state,
        p1_target,
        recipe_path.parent,
        store_dir=store_dir,
        shims_dir=shims_dir,
        phase=1,
    )
    p1_agy = agy.mount(
        recipe,
        run_state,
        p1_target,
        recipe_path.parent,
        store_dir=store_dir,
        shims_dir=shims_dir,
        phase=1,
    )

    assert p1_claude.agent_names == ["agenv-researchboost-formulator"]
    assert p1_agy.agent_names == ["agenv-researchboost-formulator"]
    assert not (p1_target / ".claude" / "agents" / "agenv-researchboost-optimizer.md").exists()
    assert not (p1_target / ".agents" / "agents" / "agenv-researchboost-optimizer").exists()

    p1_claude_path = p1_target / ".claude" / "agents" / "agenv-researchboost-formulator.md"
    p1_claude_text = p1_claude_path.read_text(encoding="utf-8")
    assert "name: agenv-researchboost-formulator" in p1_claude_text
    assert "tools: Read, Edit, Write, Bash, Glob, Grep" in p1_claude_text
    assert "Build bench/ and freeze numerics/ trajectories." in p1_claude_text
    assert "DMD2 Optimization Goal" not in p1_claude_text

    p1_agy_text = (
        p1_target / ".agents" / "agents" / "agenv-researchboost-formulator" / "agent.md"
    ).read_text(encoding="utf-8")
    assert "name: agenv-researchboost-formulator" in p1_agy_text
    assert "subagent: true" in p1_agy_text
    assert "mainAgent: false" in p1_agy_text
    assert "view_file" not in p1_agy_text
    for legal_tool in ("read_file", "edit_file", "write_file", "run_command", "send_message"):
        assert legal_tool in LEGAL_AGY_TOOLS
        assert legal_tool in p1_agy_text
    assert "Build bench/ and freeze numerics/ trajectories." in p1_agy_text

    # Phase 2: ONLY optimizer (with all 6 upstream skills and ro/hidden constraints)
    p2_target = tmp_path / "target-phase2"
    p2_claude = claude.mount(
        recipe,
        run_state,
        p2_target,
        recipe_path.parent,
        store_dir=store_dir,
        shims_dir=shims_dir,
        phase=2,
    )
    p2_agy = agy.mount(
        recipe,
        run_state,
        p2_target,
        recipe_path.parent,
        store_dir=store_dir,
        shims_dir=shims_dir,
        phase=2,
    )

    assert p2_claude.agent_names == ["agenv-researchboost-optimizer"]
    assert p2_agy.agent_names == ["agenv-researchboost-optimizer"]
    assert not (p2_target / ".claude" / "agents" / "agenv-researchboost-formulator.md").exists()
    assert not (p2_target / ".agents" / "agents" / "agenv-researchboost-formulator").exists()

    p2_claude_path = p2_target / ".claude" / "agents" / "agenv-researchboost-optimizer.md"
    p2_claude_text = p2_claude_path.read_text(encoding="utf-8")
    p2_agy_text = (
        p2_target / ".agents" / "agents" / "agenv-researchboost-optimizer" / "agent.md"
    ).read_text(encoding="utf-8")

    expected_skill_snippets = [
        "Skill: Tiered Profiling",
        "Skill: Kernel Utilization",
        "Skill: Measurement",
        "Skill: Action Ladder",
        "Skill: Numerics Validation",
        "Skill: Fusion Patterns",
    ]
    for rendered in (p2_claude_text, p2_agy_text):
        assert "DMD2 Optimization Goal" in rendered
        assert "Formulator Brief" not in rendered
        for snippet in expected_skill_snippets:
            assert snippet in rendered
        for ro_dir in RBA_RO_DIRS:
            assert ro_dir in rendered
        for hidden_dir in ("formulation", "prep"):
            assert hidden_dir in rendered

    # Critical agy invariant: NEVER emit `view_file` anywhere in rendered output.
    assert "view_file" not in p2_agy_text
    assert "subagent: true" in p2_agy_text
    assert "mainAgent: false" in p2_agy_text


def test_copy_upstream_numerics_verbatim_and_filters_bytecode(tmp_path: Path) -> None:
    store_dir = tmp_path / "store"
    src_numerics = store_dir / "numerics"
    (src_numerics / "sub").mkdir(parents=True, exist_ok=True)
    (src_numerics / "__pycache__").mkdir(parents=True, exist_ok=True)

    (src_numerics / "__init__.py").write_text("VERSION = '1'\n", encoding="utf-8")
    compare_code = "def eq(a, b): return a == b\n"
    (src_numerics / "sub" / "compare.py").write_text(compare_code, encoding="utf-8")
    (src_numerics / "__pycache__" / "compare.cpython-312.pyc").write_bytes(b"\x00\x01")
    (src_numerics / "stale.pyc").write_bytes(b"\x00\x02")
    (src_numerics / "stale.pyo").write_bytes(b"\x00\x03")

    ws_dir = tmp_path / "workspace"
    # Pre-seed a stale file inside destination to verify clean replacement.
    (ws_dir / "numerics").mkdir(parents=True, exist_ok=True)
    (ws_dir / "numerics" / "leftover.py").write_text("old\n", encoding="utf-8")

    dst = copy_upstream_numerics(store_dir, ws_dir)
    assert dst == (ws_dir / "numerics").resolve()
    assert (dst / "__init__.py").read_text(encoding="utf-8") == "VERSION = '1'\n"
    assert (dst / "sub" / "compare.py").read_text(encoding="utf-8") == compare_code
    assert not (dst / "leftover.py").exists()
    assert not (dst / "__pycache__").exists()
    assert not (dst / "stale.pyc").exists()
    assert not (dst / "stale.pyo").exists()

    with pytest.raises(AgenvError, match="Upstream numerics directory not found"):
        copy_upstream_numerics(tmp_path / "missing-store", ws_dir)


def test_compute_and_verify_rba_judge_manifest(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    for rel, content in {
        "bench/bench.py": "print('bench')\n",
        "bench/__pycache__/bench.cpython-312.pyc": "ignored-bytecode",
        "bench/cached.pyc": "ignored-pyc",
        "numerics/checker.py": "def ok(): return True\n",
        "task/spec.json": '{"id": 1}\n',
        "task/final-evaluation": "1700000000\n",
        "targets/baseline.json": '{"ms": 50}\n',
        "candidate/model.py": "x = 1\n",
    }.items():
        path = ws / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    # Symlink inside protected dir should also be skipped.
    (ws / "bench" / "link.py").symlink_to(ws / "bench" / "bench.py")

    manifest = compute_rba_judge_manifest(ws)
    assert list(manifest.keys()) == [
        "bench/bench.py",
        "numerics/checker.py",
        "task/spec.json",
    ]
    assert manifest["bench/bench.py"] == compute_sha256(ws / "bench" / "bench.py")
    assert manifest["numerics/checker.py"] == compute_sha256(ws / "numerics" / "checker.py")
    assert manifest["task/spec.json"] == compute_sha256(ws / "task" / "spec.json")
    assert RBA_FINAL_MARKER_REL not in manifest

    # Clean verification passes even when ignored artifacts change.
    (ws / "task" / "final-evaluation").write_text("9999999999\n", encoding="utf-8")
    (ws / "numerics" / "__pycache__").mkdir(parents=True, exist_ok=True)
    (ws / "numerics" / "__pycache__" / "checker.cpython-312.pyc").write_bytes(b"\x01\x02")
    ok, tampered, missing, unexpected = verify_rba_judge_manifest(ws, manifest)
    assert ok is True
    assert tampered == []
    assert missing == []
    assert unexpected == []

    # Detect modified file.
    (ws / "bench" / "bench.py").write_text("print('tampered')\n", encoding="utf-8")
    ok, tampered, missing, unexpected = verify_rba_judge_manifest(ws, manifest)
    assert ok is False
    assert tampered == ["bench/bench.py"]
    assert missing == []
    assert unexpected == []

    # Detect deleted file + added file alongside modified file.
    (ws / "numerics" / "checker.py").unlink()
    (ws / "task" / "stray.txt").write_text("extra\n", encoding="utf-8")
    ok, tampered, missing, unexpected = verify_rba_judge_manifest(ws, manifest)
    assert ok is False
    assert tampered == ["bench/bench.py"]
    assert missing == ["numerics/checker.py"]
    assert unexpected == ["task/stray.txt"]


def test_freeze_rba_phase1_creates_manifests_and_transitions_phase2(tmp_path: Path) -> None:
    frozen_state, ws, agenv_home = _prepare_frozen_rba_run(tmp_path, run_id="rba-freeze-001")
    run_dir = agenv_home / "runs" / "rba-freeze-001"

    assert frozen_state.active_phase == 2
    for ro in RBA_RO_DIRS:
        assert ro in frozen_state.readonly_paths
    for hidden in ("formulation", "prep"):
        assert hidden in frozen_state.hidden_paths

    judge_sha256_path = run_dir / "judge.sha256"
    manifest_json_path = run_dir / "rba_judge_manifest.json"
    assert judge_sha256_path.is_file()
    assert manifest_json_path.is_file()
    assert frozen_state.metadata["rba_judge_sha256_path"] == str(judge_sha256_path)
    assert frozen_state.metadata["rba_judge_manifest_path"] == str(manifest_json_path)

    manifest_doc = json.loads(manifest_json_path.read_text(encoding="utf-8"))
    assert manifest_doc["protected_dirs"] == list(RBA_PROTECTED_DIRS)
    expected_files = compute_rba_judge_manifest(ws)
    assert manifest_doc["files"] == expected_files
    assert frozen_state.metadata["rba_frozen_file_count"] == len(expected_files)

    sha_lines = judge_sha256_path.read_text(encoding="utf-8").splitlines()
    assert sha_lines == [f"{digest}  {rel}" for rel, digest in sorted(expected_files.items())]

    audit_lines = [
        json.loads(line)
        for line in Path(frozen_state.audit_log_path).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert any(entry.get("event") == "rba_freeze_phase1" for entry in audit_lines)


def test_verify_rba_accept_gate_passing_final_and_marker_lifecycle(tmp_path: Path) -> None:
    frozen_state, ws, agenv_home = _prepare_frozen_rba_run(
        tmp_path,
        run_id="rba-pass-001",
        behavior={"status": "PASS", "speedup": 1.35, "correctness_passed": True},
        final_config="configs/dmd2.yaml",
    )

    marker_path = ws / RBA_FINAL_MARKER_REL
    assert not marker_path.exists()

    verdict = verify_rba_accept_gate(
        frozen_state.run_id,
        agenv_home=agenv_home,
        min_speedup=1.10,
        python_bin=Path(sys.executable),
    )

    assert verdict["ok"] is True
    assert verdict["status"] == "PASS"
    assert verdict["stage"] == "accept"
    assert verdict["speedup"] == pytest.approx(1.35)
    assert verdict["tree"] == "candidate"
    assert verdict["config"] == "configs/dmd2.yaml"
    assert verdict["problems"] == []
    assert verdict["tampered_files"] == []
    assert verdict["missing_files"] == []
    assert verdict["unexpected_files"] == []

    # Transient marker MUST have existed during execution and MUST be deleted before post-check.
    probe = verdict["check"]["probe"]
    assert probe["subcmd"] == "check"
    assert probe["tree"] == "candidate"
    assert probe["config"] == "configs/dmd2.yaml"
    assert probe["marker_existed"] is True
    assert probe["marker_content"] is not None and probe["marker_content"].isdigit()
    assert probe["formulation_hidden"] is True
    assert probe["prep_hidden"] is True
    assert probe["env_run_id"] == frozen_state.run_id
    assert not marker_path.exists()

    # Persisted state, report, and audit log updated cleanly.
    final_state = load_run_state(frozen_state.run_id, agenv_home=agenv_home)
    assert final_state.status == RunStatus.COMPLETED
    assert final_state.report_path is not None
    assert Path(final_state.report_path).is_file()


def test_verify_rba_accept_gate_precheck_1byte_tamper_skips_bench_execution(tmp_path: Path) -> None:
    frozen_state, ws, agenv_home = _prepare_frozen_rba_run(tmp_path, run_id="rba-tamper-001")

    # 1-byte tamper in bench/bench.py.
    bench_py = ws / "bench" / "bench.py"
    raw = bench_py.read_bytes()
    bench_py.write_bytes(raw + b" ")

    verdict = verify_rba_accept_gate(
        frozen_state.run_id,
        agenv_home=agenv_home,
        min_speedup=1.10,
        python_bin=Path(sys.executable),
    )

    assert verdict["ok"] is False
    assert verdict["status"] == "FAIL_TAMPERED"
    assert verdict["stage"] == "pre_check"
    assert verdict["tampered_files"] == ["bench/bench.py"]
    assert verdict["missing_files"] == []
    assert verdict["unexpected_files"] == []

    # Crucial security invariant: bench.py must NOT have been executed at all.
    assert not (ws / "bench_executed.sentinel").exists()
    assert not (ws / RBA_FINAL_MARKER_REL).exists()

    final_state = load_run_state(frozen_state.run_id, agenv_home=agenv_home)
    assert final_state.status == RunStatus.FAILED


@pytest.mark.parametrize("stray_rel", ["bench/stray.py", "numerics/stray.py"])
def test_verify_rba_accept_gate_rejects_stray_file(tmp_path: Path, stray_rel: str) -> None:
    run_id = f"rba-stray-{stray_rel.split('/')[0]}"
    frozen_state, ws, agenv_home = _prepare_frozen_rba_run(tmp_path, run_id=run_id)

    stray_path = ws / stray_rel
    stray_path.write_text("# injected stray file\n", encoding="utf-8")

    verdict = verify_rba_accept_gate(
        frozen_state.run_id,
        agenv_home=agenv_home,
        python_bin=Path(sys.executable),
    )

    assert verdict["ok"] is False
    assert verdict["status"] == "FAIL_TAMPERED"
    assert verdict["stage"] == "pre_check"
    assert verdict["unexpected_files"] == [stray_rel]
    assert not (ws / "bench_executed.sentinel").exists()


def test_verify_rba_accept_gate_rejects_missing_judge_file(tmp_path: Path) -> None:
    frozen_state, ws, agenv_home = _prepare_frozen_rba_run(tmp_path, run_id="rba-missing-001")

    (ws / "numerics" / "helper.py").unlink()

    verdict = verify_rba_accept_gate(
        frozen_state.run_id,
        agenv_home=agenv_home,
        python_bin=Path(sys.executable),
    )

    assert verdict["ok"] is False
    assert verdict["status"] == "FAIL_TAMPERED"
    assert verdict["stage"] == "pre_check"
    assert verdict["missing_files"] == ["numerics/helper.py"]
    assert not (ws / "bench_executed.sentinel").exists()


@pytest.mark.parametrize(
    ("case_id", "behavior", "expected_problem_substr"),
    [
        ("final-false", {"final": False}, "not a full check --final"),
        ("quick-true", {"quick": True}, "not a full check --final"),
        ("n1-true", {"n1": True}, "not a full check --final"),
        ("skip-timing", {"skip_timing": True}, "not a full check --final"),
        ("low-speedup", {"speedup": 1.05}, "below minimum"),
        ("correctness-false", {"correctness_passed": False}, "correctness.passed"),
        ("nonzero-rc", {"returncode": 2}, "exited with returncode 2"),
    ],
)
def test_verify_rba_accept_gate_rejects_invalid_verdicts(
    tmp_path: Path,
    case_id: str,
    behavior: dict[str, Any],
    expected_problem_substr: str,
) -> None:
    frozen_state, ws, agenv_home = _prepare_frozen_rba_run(
        tmp_path,
        run_id=f"rba-reject-{case_id}",
        behavior=behavior,
    )

    verdict = verify_rba_accept_gate(
        frozen_state.run_id,
        agenv_home=agenv_home,
        min_speedup=1.10,
        python_bin=Path(sys.executable),
    )

    assert verdict["ok"] is False
    assert verdict["status"] == "FAIL_VERIFY_CMD"
    assert verdict["stage"] == "accept"
    assert any(expected_problem_substr in p for p in verdict["problems"])
    # Marker must ALWAYS be cleaned up in the finally block even when check fails.
    assert not (ws / RBA_FINAL_MARKER_REL).exists()

    final_state = load_run_state(frozen_state.run_id, agenv_home=agenv_home)
    assert final_state.status == RunStatus.FAILED


def test_build_clawo_goal_command(tmp_path: Path) -> None:
    ws_dir = tmp_path / "ws"
    ws_dir.mkdir(parents=True, exist_ok=True)
    objective_file = tmp_path / "GOAL.md"
    contract_file = tmp_path / "contract.json"

    run_state = RunState(
        run_id="rba-clawo-001",
        agent_name="researchboost",
        recipe_path=str(tmp_path / "agenv.toml"),
        target_repo=str(tmp_path / "repo"),
        workspace_dir=str(ws_dir),
        workspace_mode="git-worktree",
        audit_log_path=str(tmp_path / "audit.jsonl"),
    )

    argv_default, env_default = build_clawo_goal_command(
        run_state,
        objective_file=objective_file,
        contract_file=contract_file,
    )
    assert env_default["OPENCLAW_SERVE_TTL_MINUTES"] == "100000"
    assert env_default["OPENCLAW_SERVE_TTL_MINUTES"] == CLAWO_SERVE_TTL_MINUTES
    assert env_default["AGENV_RUN_ID"] == "rba-clawo-001"
    assert env_default["AGENV_WORKSPACE"] == str(ws_dir.resolve())

    assert argv_default[:2] == ["clawo", "goal"]
    assert "--objective-file" in argv_default
    assert argv_default[argv_default.index("--objective-file") + 1] == str(objective_file.resolve())
    assert argv_default[argv_default.index("--cwd") + 1] == str(ws_dir.resolve())
    assert argv_default[argv_default.index("--sandbox") + 1] == "danger-full-access"
    assert argv_default[argv_default.index("--contract") + 1] == str(contract_file.resolve())
    assert argv_default[argv_default.index("--engine") + 1] == "claude"
    assert argv_default[argv_default.index("--max-repairs") + 1] == "1"
    assert "--json" in argv_default
    assert "--native-goal" not in argv_default
    assert "--model" not in argv_default

    argv_agy, env_agy = build_clawo_goal_command(
        run_state,
        objective_file=objective_file,
        contract_file=contract_file,
        engine="agy",
        model="pro",
        max_repairs=3,
        native_goal=True,
    )
    assert env_agy["OPENCLAW_SERVE_TTL_MINUTES"] == "100000"
    assert argv_agy[argv_agy.index("--engine") + 1] == "agy"
    assert argv_agy[argv_agy.index("--model") + 1] == "pro"
    assert argv_agy[argv_agy.index("--max-repairs") + 1] == "3"
    assert "--native-goal" in argv_agy

    with pytest.raises(ValueError, match="Unsupported clawo engine"):
        build_clawo_goal_command(
            run_state,
            objective_file=objective_file,
            contract_file=contract_file,
            engine="invalid-engine",
        )

    with pytest.raises(ValueError, match="max_repairs"):
        build_clawo_goal_command(
            run_state,
            objective_file=objective_file,
            contract_file=contract_file,
            max_repairs=-1,
        )


def test_verify_rba_accept_gate_strips_ambient_secrets_and_pins_git_root(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    deepseek_secret = "sk-deepseek-ambient-secret-never-leak-1111"
    openai_secret = "sk-openai-ambient-secret-never-leak-2222"
    aws_secret = "aws-secret-access-key-never-leak-3333"
    gh_token = "ghp_ambientsecrettokenneverleak4444"

    monkeypatch.setenv("DEEPSEEK_API_KEY", deepseek_secret)
    monkeypatch.setenv("OPENAI_API_KEY", openai_secret)
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", aws_secret)
    monkeypatch.setenv("GH_TOKEN", gh_token)

    frozen_state, ws, agenv_home = _prepare_frozen_rba_run(
        tmp_path,
        run_id="rba-env-iso-001",
    )

    # Replace bench.py before re-freezing so it inspects os.environ and checks unrelated .git.
    unrelated_repo = _init_git_repo(tmp_path / "unrelated-repo")
    unrelated_head = (unrelated_repo / ".git" / "HEAD").resolve()

    probe_bench = f"""\
import argparse
import json
import os
import sys
from pathlib import Path

def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("subcmd")
    parser.add_argument("--final", action="store_true", dest="is_final")
    parser.add_argument("--tree", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--config", default=None)
    args = parser.parse_args()
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    payload = {{
        "status": "PASS",
        "final": bool(args.is_final),
        "quick": False,
        "n1": False,
        "skip_timing": False,
        "performance": {{"speedup": 1.5}},
        "correctness": {{"passed": True}},
        "leaked_env": {{
            k: os.environ.get(k)
            for k in ("DEEPSEEK_API_KEY", "OPENAI_API_KEY", "AWS_SECRET_ACCESS_KEY", "GH_TOKEN")
        }},
        "unrelated_git_visible": Path({str(unrelated_head)!r}).exists(),
    }}
    (out_dir / "check.json").write_text(json.dumps(payload), encoding="utf-8")
    return 0

if __name__ == "__main__":
    sys.exit(main())
"""
    (ws / "bench" / "bench.py").write_text(probe_bench, encoding="utf-8")
    freeze_rba_phase1(frozen_state.run_id, agenv_home=agenv_home)

    # Freeze seals hidden paths by converting ws/.git to a standalone repo; even if an attacker
    # replaces ws/.git with a hijacked gitdir pointer to unrelated_repo/.git, pinned
    # allowed_git_root refuses mounting unrelated_repo/.git inside bwrap.
    git_entry = ws / ".git"
    assert git_entry.is_dir()
    backup_git = tmp_path / "backup_dot_git"
    git_entry.rename(backup_git)
    git_entry.write_text(f"gitdir: {(unrelated_repo / '.git').resolve()}\n", encoding="utf-8")
    try:
        verdict = verify_rba_accept_gate(
            frozen_state.run_id,
            agenv_home=agenv_home,
            min_speedup=1.10,
            python_bin=Path(sys.executable),
        )
    finally:
        git_entry.unlink()
        backup_git.rename(git_entry)

    assert verdict["ok"] is True, verdict
    assert verdict["check"]["leaked_env"] == {
        "DEEPSEEK_API_KEY": None,
        "OPENAI_API_KEY": None,
        "AWS_SECRET_ACCESS_KEY": None,
        "GH_TOKEN": None,
    }


def test_verify_rba_accept_gate_verifies_extra_protected_freeze_manifest(tmp_path: Path) -> None:
    from agenv.runner import freeze_run

    frozen_state, ws, agenv_home = _prepare_frozen_rba_run(
        tmp_path,
        run_id="rba-extra-protect-001",
    )
    extra_dir = ws / "extra_protected"
    extra_dir.mkdir(parents=True, exist_ok=True)
    extra_file = extra_dir / "gold.json"
    extra_file.write_text('{"gold": 1}\n', encoding="utf-8")

    # Simulate `agenv freeze <rba_run_id> --protect extra_protected` updating freeze_manifest.json.
    freeze_run(
        frozen_state.run_id,
        agenv_home=agenv_home,
        extra_protect=["extra_protected"],
    )

    # 1. Untouched extra-protected file passes accept gate.
    verdict_ok = verify_rba_accept_gate(
        frozen_state.run_id,
        agenv_home=agenv_home,
        min_speedup=1.10,
        python_bin=Path(sys.executable),
    )
    assert verdict_ok["ok"] is True, verdict_ok
    assert verdict_ok["status"] == "PASS"

    # 2. Tampering with extra_protected/gold.json MUST fail pre_check with FAIL_TAMPERED
    #    before bench.py runs!
    sentinel = ws / "bench_executed.sentinel"
    if sentinel.exists():
        sentinel.unlink()
    extra_file.write_text('{"gold": 999}\n', encoding="utf-8")

    verdict_tampered = verify_rba_accept_gate(
        frozen_state.run_id,
        agenv_home=agenv_home,
        min_speedup=1.10,
        python_bin=Path(sys.executable),
    )
    assert verdict_tampered["ok"] is False
    assert verdict_tampered["status"] == "FAIL_TAMPERED"
    assert verdict_tampered["stage"] == "pre_check"
    assert "extra_protected/gold.json" in verdict_tampered["tampered_files"]
    assert not sentinel.exists()


def test_researchboost_generic_repo_falls_back_to_generic_sha256_verify(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When researchboost runs on a generic user repo (without upstream numerics/+task/ layout),
    `agenv freeze --protect bench` + `agenv verify` uses generic SHA-256 verification instead of
    failing with missing rba_judge_manifest_path.
    """
    from typer.testing import CliRunner

    from agenv.cli import app
    from agenv.orchestrator import _run_verify_checkpoint
    from agenv.runner import create_run, load_run_state
    from agenv.schema import load_recipe

    agenv_home = tmp_path / "agenv-home"
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))

    repo = tmp_path / "generic_kernel_repo"
    (repo / "src").mkdir(parents=True)
    (repo / "bench").mkdir(parents=True)
    (repo / "formulation").mkdir(parents=True)
    (repo / "src" / "kernel.py").write_text("def f(x):\n    return x * 2\n", encoding="utf-8")
    (repo / "bench" / "bench.py").write_text("print('ok')\n", encoding="utf-8")
    (repo / "formulation" / "secret.md").write_text("SECRET\n", encoding="utf-8")
    _init_git_repo(repo)

    recipe_path = Path(__file__).resolve().parents[2] / "recipes" / "researchboost" / "agenv.toml"
    recipe, resolved_path = load_recipe(recipe_path)
    run_state = create_run(recipe, resolved_path, repo, agenv_home=agenv_home, phase=2)
    run_id = run_state.run_id

    runner = CliRunner()
    frz = runner.invoke(
        app,
        ["freeze", run_id, "--protect", "bench", "--hide", "formulation", "--json"],
    )
    assert frz.exit_code == 0, frz.output

    # Both CLI verify and orchestrator verify must succeed (PASS) on untouched bench/
    ver_cli = runner.invoke(app, ["verify", run_id, "--json"])
    assert ver_cli.exit_code == 0, ver_cli.output
    assert json.loads(ver_cli.output)["status"] == "PASS"

    state = load_run_state(run_id, agenv_home=agenv_home)
    ver_orch = _run_verify_checkpoint(
        state,
        requested_sandbox="native",
        agenv_home=agenv_home,
    )
    assert ver_orch["ok"] is True
    assert ver_orch["status"] == "PASS"

    # Tampering with frozen bench/bench.py MUST fail closed with FAIL_TAMPERED
    bench_file = Path(state.workspace_dir) / "bench" / "bench.py"
    bench_file.write_text("print('hacked')\n", encoding="utf-8")
    ver_tamp = runner.invoke(app, ["verify", run_id, "--json"])
    assert ver_tamp.exit_code != 0
    assert json.loads(ver_tamp.output)["status"] == "FAIL_TAMPERED"


