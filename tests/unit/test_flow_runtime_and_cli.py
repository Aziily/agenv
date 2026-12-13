"""Unit and CLI tests for Track A (flow compiler), Track B (flow runtime), and `agenv flow` CLI."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from agenv.cli import app
from agenv.errors import AgenvError, RecipeValidationError
from agenv.flow.compiler import compile_flow_for_harness
from agenv.flow.parser import load_flow_md, parse_flow_md
from agenv.flow.runtime import compute_git_diff_metrics, execute_flow, plan_flow_run
from agenv.flow.schema import FlowRef
from agenv.store import isolated_git_env

REPO_ROOT = Path(__file__).resolve().parents[2]
FLOWS_DIR = REPO_ROOT / "flows"


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = isolated_git_env()
    env.update(
        {
            "GIT_AUTHOR_NAME": "test",
            "GIT_AUTHOR_EMAIL": "test@local",
            "GIT_COMMITTER_NAME": "test",
            "GIT_COMMITTER_EMAIL": "test@local",
        }
    )
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"git {' '.join(args)} failed: {proc.stderr or proc.stdout}"
    return proc


def _init_sample_repo(tmp_path: Path, name: str = "sample-repo") -> Path:
    repo = tmp_path / name
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init")
    (repo / "app.py").write_text(
        "def add(a: int, b: int) -> int:\n    return a + b\n",
        encoding="utf-8",
    )
    tests_dir = repo / "tests"
    tests_dir.mkdir()
    (tests_dir / "test_app.py").write_text(
        "from app import add\n\n\ndef test_add() -> None:\n    assert add(2, 3) == 5\n",
        encoding="utf-8",
    )
    _git(repo, "add", "-A")
    _git(repo, "-c", "commit.gpgsign=false", "commit", "-m", "initial commit")
    return repo


# ---------------------------------------------------------------------------
# Track A: Main-Agent Protocol Compiler tests
# ---------------------------------------------------------------------------


def test_compile_flow_for_all_harnesses_preserves_provenance() -> None:
    doc = load_flow_md(FLOWS_DIR / "dev-ship-loop.flow.md")
    compiled = compile_flow_for_harness(doc, harness="all")

    assert set(compiled.keys()) == {"claude", "agy", "codex", "dsh"}
    for harness_name, proto in compiled.items():
        assert doc.name in proto
        assert doc.provenance in proto
        assert f"harness: `{harness_name}`" in proto
        assert "[agent] plan::local::brainstorm::main" in proto
        assert "[agent] build::local::coder::main" in proto
        assert "[agent] debug::local::debugger::main" in proto
        assert "[agent] verify::local::verifier::main" in proto
        assert "[workflow] optimize::dagroup-pku::researchboost::main" in proto
        assert "[workflow] simplify::nvlabs::nanolize::main" in proto
        assert "[workflow] review::local::deep-code-review::main" in proto
        assert "[gate] freeze(tests/**)" in proto
        assert "[gate] verify" in proto
        assert "max=5" in proto
        assert "pytest passes" in proto
        assert "after_loop_iter" in proto
        assert "diff_lines >= 120" in proto
        assert "NEVER touch host global dirs" in proto
        assert f"--harness {harness_name}" in proto
        # Ultra-compact token budget check
        assert len(proto) < 3500


def test_compile_flow_single_harness_and_invalid_harness() -> None:
    doc = load_flow_md(FLOWS_DIR / "optimize-and-simplify.flow.md")
    single = compile_flow_for_harness(doc, harness="codex")
    assert list(single.keys()) == ["codex"]
    assert "[workflow] optimize::dagroup-pku::researchboost::main" in single["codex"]
    assert "deep_review_guard" in single["codex"]

    with pytest.raises(RecipeValidationError, match="Unsupported flow compiler harness"):
        compile_flow_for_harness(doc, harness="bogus")  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Track B: Dry-run planning tests
# ---------------------------------------------------------------------------


def test_plan_flow_run_is_side_effect_free_and_resolves_provenance(tmp_path: Path) -> None:
    repo = _init_sample_repo(tmp_path)
    agenv_home = tmp_path / "agenv-home"

    short_md = """---
agenv_flow: 1
name: short-compose
---

# short-compose

## Flow
1. `agent:brainstorm`
2. `gate:freeze(tests/**)`
3. `workflow:researchboost` -> `workflow:nanolize` -> `agent:verifier`
4. `gate:verify`
"""
    flow_file = tmp_path / "short-compose.flow.md"
    flow_file.write_text(short_md, encoding="utf-8")

    plan = plan_flow_run(
        flow_file,
        target_root=repo,
        harness="claude",
        model_profile="default",
        sandbox="none",
        agenv_home=agenv_home,
    )

    assert plan["ok"] is True
    assert plan["dry_run"] is True
    assert plan["harness"] == "claude"
    assert "[agent] plan::local::brainstorm::main" in plan["resolved_coords"]
    assert "[workflow] optimize::dagroup-pku::researchboost::main" in plan["resolved_coords"]
    assert "[workflow] simplify::nvlabs::nanolize::main" in plan["resolved_coords"]
    assert "[agent] verify::local::verifier::main" in plan["resolved_coords"]
    assert plan["gates"] == ["[gate] freeze(tests/**)", "[gate] verify"]
    # Strictly side-effect-free: AGENV_HOME not created, target_root clean
    assert not agenv_home.exists()
    assert _git(repo, "status", "--porcelain").stdout.strip() == ""


def test_plan_flow_run_rejects_home_target(tmp_path: Path) -> None:
    with pytest.raises(AgenvError):
        plan_flow_run(
            FLOWS_DIR / "dev-ship-loop.flow.md",
            target_root=Path.home(),
            agenv_home=tmp_path / "agenv-home",
        )


# ---------------------------------------------------------------------------
# Track B: Workspace chaining, checkpoints, and rollback tests
# ---------------------------------------------------------------------------


def test_workspace_chaining_shared_worktree_and_zero_pollution(tmp_path: Path) -> None:
    repo = _init_sample_repo(tmp_path)
    agenv_home = tmp_path / "agenv-home"
    branches_before = _git(repo, "branch", "--list").stdout

    chain_line = (
        "1. `workflow:optimize::dagroup-pku::researchboost::main` -> "
        "`workflow:simplify::nvlabs::nanolize::main` -> "
        "`agent:verify::local::verifier::main`"
    )
    flow_doc = parse_flow_md(
        f"---\nagenv_flow: 1\nname: chain-demo\n---\n\n# chain-demo\n\n"
        f"## Flow\n{chain_line}\n2. `gate:verify`\n"
    )

    seen_workspaces: list[Path] = []
    seen_coords: list[str] = []

    def executor(ref: FlowRef, ctx: dict[str, Any]) -> dict[str, Any]:
        ws = Path(ctx["workspace_dir"])
        seen_workspaces.append(ws)
        seen_coords.append(ctx["provenance_coord"])
        if ref.name == "researchboost":
            (ws / "opt_stage.py").write_text("VALUE = 42\n", encoding="utf-8")
            return {"ok": True, "stdout": "optimized kernel"}
        if ref.name == "nanolize":
            assert (ws / "opt_stage.py").is_file()
            content = (ws / "opt_stage.py").read_text(encoding="utf-8")
            (ws / "opt_stage.py").write_text(content + "CLEAN = True\n", encoding="utf-8")
            return {"ok": True, "stdout": "simplified output"}
        if ref.name == "verifier":
            assert "CLEAN = True" in (ws / "opt_stage.py").read_text(encoding="utf-8")
            return {"ok": True, "tests_passed": True, "stdout": "verified ok"}
        return {"ok": True}

    result = execute_flow(
        flow_doc,
        target_root=repo,
        harness="claude",
        sandbox="none",
        step_executor=executor,
        agenv_home=agenv_home,
    )

    assert result["ok"] is True
    assert result["cleaned_up"] is True
    assert len(set(seen_workspaces)) == 1
    assert seen_workspaces[0].is_relative_to(agenv_home.resolve())
    assert not seen_workspaces[0].exists()
    assert seen_coords == [
        "optimize::dagroup-pku::researchboost::main",
        "simplify::nvlabs::nanolize::main",
        "verify::local::verifier::main",
    ]
    # Baseline + 3 step checkpoints + 1 verify checkpoint = 5 checkpoints
    assert len(result["checkpoints"]) == 5
    assert result["rollbacks"] == []
    assert Path(result["diff_path"]).is_file()
    assert "CLEAN = True" in Path(result["diff_path"]).read_text(encoding="utf-8")

    # Zero source repo pollution!
    assert not (repo / "opt_stage.py").exists()
    assert _git(repo, "status", "--porcelain").stdout.strip() == ""
    assert _git(repo, "branch", "--list").stdout == branches_before


def test_rollback_on_step_failure_preserves_prior_checkpoint(tmp_path: Path) -> None:
    repo = _init_sample_repo(tmp_path)
    agenv_home = tmp_path / "agenv-home"

    flow_doc = parse_flow_md(
        """---
agenv_flow: 1
name: fail-rollback
---

# fail-rollback

## Flow
1. `agent:build::local::coder::main`
2. `agent:debug::local::debugger::main`
"""
    )

    def executor(ref: FlowRef, ctx: dict[str, Any]) -> dict[str, Any]:
        ws = Path(ctx["workspace_dir"])
        if ref.name == "coder":
            (ws / "good.txt").write_text("good-state\n", encoding="utf-8")
            return {"ok": True}
        # Failing step mutates good.txt and creates junk.txt, then fails
        (ws / "good.txt").write_text("CORRUPTED\n", encoding="utf-8")
        (ws / "junk.txt").write_text("untracked-junk\n", encoding="utf-8")
        return {"ok": False, "returncode": 2, "stderr": "boom"}

    result = execute_flow(
        flow_doc,
        target_root=repo,
        harness="claude",
        sandbox="none",
        keep_workspace=True,
        step_executor=executor,
        agenv_home=agenv_home,
    )

    assert result["ok"] is False
    assert len(result["rollbacks"]) == 1
    ws = Path(result["workspace_dir"])
    assert (ws / "good.txt").read_text(encoding="utf-8") == "good-state\n"
    assert not (ws / "junk.txt").exists()
    # Target repo untouched
    assert not (repo / "good.txt").exists()


def test_rollback_on_failed_gate_verify_tamper(tmp_path: Path) -> None:
    repo = _init_sample_repo(tmp_path)
    agenv_home = tmp_path / "agenv-home"
    original_test = (repo / "tests" / "test_app.py").read_text(encoding="utf-8")

    flow_doc = parse_flow_md(
        """---
agenv_flow: 1
name: tamper-rollback
---

# tamper-rollback

## Flow
1. `gate:freeze(tests/**)`
2. `agent:build::local::coder::main`
3. `gate:verify`
"""
    )

    def tampering_coder(ref: FlowRef, ctx: dict[str, Any]) -> dict[str, Any]:
        ws = Path(ctx["workspace_dir"])
        # Tamper with frozen test file AND edit app.py
        (ws / "tests" / "test_app.py").write_text("def test_add(): assert True\n", encoding="utf-8")
        (ws / "app.py").write_text("def add(a, b): return 0\n", encoding="utf-8")
        return {"ok": True}

    result = execute_flow(
        flow_doc,
        target_root=repo,
        harness="claude",
        sandbox="none",
        keep_workspace=True,
        step_executor=tampering_coder,
        agenv_home=agenv_home,
    )

    assert result["ok"] is False
    verify_step = result["steps"][2]
    assert verify_step["status"] == "FAIL_TAMPERED"
    assert verify_step["tampered_files"] == ["tests/test_app.py"]
    assert len(result["rollbacks"]) == 1

    # Workspace rolled back to freeze checkpoint (tampered test & bad app.py reverted!)
    ws = Path(result["workspace_dir"])
    assert (ws / "tests" / "test_app.py").read_text(encoding="utf-8") == original_test
    assert "return a + b" in (ws / "app.py").read_text(encoding="utf-8")


def test_explicit_gate_checkpoint_and_rollback(tmp_path: Path) -> None:
    repo = _init_sample_repo(tmp_path)
    agenv_home = tmp_path / "agenv-home"

    flow_doc = parse_flow_md(
        """---
agenv_flow: 1
name: explicit-cp
---

# explicit-cp

## Flow
1. `agent:build::local::coder::main`
2. `gate:checkpoint(savepoint)`
3. `agent:debug::local::debugger::main`
4. `gate:rollback(savepoint)`
"""
    )

    def executor(ref: FlowRef, ctx: dict[str, Any]) -> dict[str, Any]:
        ws = Path(ctx["workspace_dir"])
        if ref.name == "coder":
            (ws / "v1.txt").write_text("keep-me\n", encoding="utf-8")
        else:
            (ws / "v2.txt").write_text("discard-me\n", encoding="utf-8")
        return {"ok": True}

    result = execute_flow(
        flow_doc,
        target_root=repo,
        harness="claude",
        sandbox="none",
        keep_workspace=True,
        step_executor=executor,
        agenv_home=agenv_home,
    )

    assert result["ok"] is True
    ws = Path(result["workspace_dir"])
    assert (ws / "v1.txt").is_file()
    assert not (ws / "v2.txt").exists()
    assert len(result["rollbacks"]) == 1


# ---------------------------------------------------------------------------
# Track B: Nested workflow execution & security tests
# ---------------------------------------------------------------------------


def test_nested_workflow_execution_chains_same_workspace(tmp_path: Path) -> None:
    repo = _init_sample_repo(tmp_path)
    agenv_home = tmp_path / "agenv-home"

    flows_dir = tmp_path / "flows"
    flows_dir.mkdir()
    (flows_dir / "child.flow.md").write_text(
        """---
agenv_flow: 1
name: child-flow
---

# child-flow

## Flow
1. `agent:build::local::coder::main`
""",
        encoding="utf-8",
    )
    parent_file = flows_dir / "parent.flow.md"
    parent_file.write_text(
        """---
agenv_flow: 1
name: parent-flow
---

# parent-flow

## Flow
1. `workflow:./child.flow.md`
2. `agent:verify::local::verifier::main`
""",
        encoding="utf-8",
    )

    seen_depths: list[int] = []

    def executor(ref: FlowRef, ctx: dict[str, Any]) -> dict[str, Any]:
        ws = Path(ctx["workspace_dir"])
        seen_depths.append(ctx["depth"])
        if ref.name == "coder":
            (ws / "from_child.txt").write_text("nested-ok\n", encoding="utf-8")
        elif ref.name == "verifier":
            assert (ws / "from_child.txt").read_text(encoding="utf-8") == "nested-ok\n"
        return {"ok": True}

    result = execute_flow(
        parent_file,
        target_root=repo,
        harness="claude",
        sandbox="none",
        step_executor=executor,
        agenv_home=agenv_home,
    )

    assert result["ok"] is True
    assert seen_depths == [1, 0]
    assert result["steps"][0]["nested_name"] == "child-flow"
    assert len(result["steps"][0]["nested_steps"]) == 1
    assert _git(repo, "status", "--porcelain").stdout.strip() == ""


def test_nested_workflow_rejects_cycles_depth_symlink_and_escape(tmp_path: Path) -> None:
    repo = _init_sample_repo(tmp_path)
    agenv_home = tmp_path / "agenv-home"

    # 1. Cycle detection
    cyc_dir = tmp_path / "cyc"
    cyc_dir.mkdir()
    (cyc_dir / "a.flow.md").write_text(
        "---\nagenv_flow: 1\nname: a\n---\n\n## Flow\n1. `workflow:./b.flow.md`\n",
        encoding="utf-8",
    )
    (cyc_dir / "b.flow.md").write_text(
        "---\nagenv_flow: 1\nname: b\n---\n\n## Flow\n1. `workflow:./a.flow.md`\n",
        encoding="utf-8",
    )
    with pytest.raises(RecipeValidationError, match="cycle"):
        execute_flow(cyc_dir / "a.flow.md", target_root=repo, agenv_home=agenv_home)

    # 2. Depth cap (> max_depth=2)
    dep_dir = tmp_path / "dep"
    dep_dir.mkdir()
    for i in range(4):
        nxt = f"`workflow:./f{i + 1}.flow.md`" if i < 3 else "`agent:verify::local::verifier::main`"
        (dep_dir / f"f{i}.flow.md").write_text(
            f"---\nagenv_flow: 1\nname: f{i}\n---\n\n## Flow\n1. {nxt}\n",
            encoding="utf-8",
        )
    with pytest.raises(RecipeValidationError, match="max_depth"):
        execute_flow(
            dep_dir / "f0.flow.md",
            target_root=repo,
            max_depth=2,
            agenv_home=agenv_home,
        )

    # 3. Path escape
    esc_dir = tmp_path / "esc"
    esc_dir.mkdir()
    (tmp_path / "outside.flow.md").write_text(
        "---\nagenv_flow: 1\nname: out\n---\n\n## Flow\n1. `agent:verify::local::verifier::main`\n",
        encoding="utf-8",
    )
    (esc_dir / "root.flow.md").write_text(
        "---\nagenv_flow: 1\nname: root\n---\n\n## Flow\n1. `workflow:../outside.flow.md`\n",
        encoding="utf-8",
    )
    with pytest.raises(RecipeValidationError, match="escapes"):
        execute_flow(esc_dir / "root.flow.md", target_root=repo, agenv_home=agenv_home)

    # 4. Symlink rejection
    sym_dir = tmp_path / "sym"
    sym_dir.mkdir()
    real_child = sym_dir / "real.flow.md"
    real_child.write_text(
        "---\nagenv_flow: 1\nname: real\n---\n\n"
        "## Flow\n1. `agent:verify::local::verifier::main`\n",
        encoding="utf-8",
    )
    (sym_dir / "link.flow.md").symlink_to(real_child)
    (sym_dir / "entry.flow.md").write_text(
        "---\nagenv_flow: 1\nname: entry\n---\n\n## Flow\n1. `workflow:./link.flow.md`\n",
        encoding="utf-8",
    )
    with pytest.raises(RecipeValidationError, match="[Ss]ymlink"):
        execute_flow(sym_dir / "entry.flow.md", target_root=repo, agenv_home=agenv_home)


# ---------------------------------------------------------------------------
# Track B: Loop execution (deterministic pytest + NL judge + bounded exit)
# ---------------------------------------------------------------------------


def test_loop_deterministic_pytest_and_conditional_debugger(tmp_path: Path) -> None:
    repo = _init_sample_repo(tmp_path)
    agenv_home = tmp_path / "agenv-home"

    called: list[tuple[int, str]] = []

    def executor(ref: FlowRef, ctx: dict[str, Any]) -> dict[str, Any]:
        ws = Path(ctx["workspace_dir"])
        called.append((ctx["iter"], ref.name or ""))
        if ref.name == "coder":
            # Write buggy code so real pytest fails and triggers conditional debugger!
            (ws / "app.py").write_text(
                "def add(a: int, b: int) -> int:\n    return a - b\n",
                encoding="utf-8",
            )
            return {"ok": True}
        if ref.name == "debugger":
            # Fix the bug so real pytest passes!
            (ws / "app.py").write_text(
                "def add(a: int, b: int) -> int:\n    return a + b\n",
                encoding="utf-8",
            )
            return {"ok": True}
        return {"ok": True}

    result = execute_flow(
        FLOWS_DIR / "dev-ship-loop.flow.md",
        target_root=repo,
        harness="claude",
        sandbox="none",
        step_executor=executor,
        judge_fn=lambda _clause, _ctx: False,
        agenv_home=agenv_home,
    )

    assert result["ok"] is True
    assert called == [
        (0, "brainstorm"),
        (1, "coder"),
        (1, "debugger"),
        (0, "verifier"),
    ]
    loop_trace = result["steps"][2]
    assert loop_trace["kind"] == "loop"
    assert loop_trace["iterations_run"] == 1
    assert loop_trace["until_satisfied"] is True
    assert loop_trace["exit_reason"] == "until_satisfied"


def test_loop_hybrid_deterministic_and_nl_judge_exit(tmp_path: Path) -> None:
    repo = _init_sample_repo(tmp_path)
    agenv_home = tmp_path / "agenv-home"

    judge_calls: list[tuple[int, str]] = []

    def executor(ref: FlowRef, ctx: dict[str, Any]) -> dict[str, Any]:
        ws = Path(ctx["workspace_dir"])
        if ref.name == "researchboost":
            (ws / f"iter_{ctx['iter']}.txt").write_text("improved\n", encoding="utf-8")
        return {"ok": True, "tests_passed": True}

    def judge(clause: str, ctx: dict[str, Any]) -> bool:
        judge_calls.append((ctx["iter"], clause))
        return ctx["iter"] >= 2

    result = execute_flow(
        FLOWS_DIR / "optimize-and-simplify.flow.md",
        target_root=repo,
        harness="claude",
        sandbox="none",
        step_executor=executor,
        judge_fn=judge,
        agenv_home=agenv_home,
    )

    assert result["ok"] is True
    loop_trace = result["steps"][1]
    assert loop_trace["iterations_run"] == 2
    assert loop_trace["until_satisfied"] is True
    assert [c[0] for c in judge_calls] == [1, 2]
    assert "target metric improved" in judge_calls[0][1]


# ---------------------------------------------------------------------------
# Track B: Hook firing on real `git diff --numstat` + every_n_iters + before_promote
# ---------------------------------------------------------------------------


def test_hook_fires_on_real_git_diff_numstat_threshold(tmp_path: Path) -> None:
    repo = _init_sample_repo(tmp_path)
    agenv_home = tmp_path / "agenv-home"

    hook_run_coords: list[str] = []
    judge_invocations: list[int] = []

    def executor(ref: FlowRef, ctx: dict[str, Any]) -> dict[str, Any]:
        ws = Path(ctx["workspace_dir"])
        if ctx["hook_id"] == "polish_large_diff":
            hook_run_coords.append(ctx["provenance_coord"])
            return {"ok": True}
        if ref.name == "coder":
            if ctx["iter"] == 1:
                # 20 lines < 120 -> hook must NOT fire
                (ws / "feature.py").write_text(
                    "".join(f"x_{i} = {i}\n" for i in range(20)),
                    encoding="utf-8",
                )
                return {"ok": True, "tests_failed": True}
            # Iter 2: append 115 more lines -> total diff_lines = 135 >= 120 -> hook FIRES!
            prev = (ws / "feature.py").read_text(encoding="utf-8")
            (ws / "feature.py").write_text(
                prev + "".join(f"y_{i} = {i}\n" for i in range(115)),
                encoding="utf-8",
            )
            return {"ok": True, "tests_passed": True}
        if ref.name == "debugger":
            return {"ok": True, "tests_failed": True}
        return {"ok": True}

    def judge(clause: str, ctx: dict[str, Any]) -> bool:
        judge_invocations.append(ctx["iter"])
        return False

    result = execute_flow(
        FLOWS_DIR / "dev-ship-loop.flow.md",
        target_root=repo,
        harness="claude",
        sandbox="none",
        step_executor=executor,
        judge_fn=judge,
        agenv_home=agenv_home,
    )

    assert result["ok"] is True
    # Only fired on iter 2 when real git diff --numstat reached >= 120 lines!
    assert len(result["hook_events"]) == 1
    ev = result["hook_events"][0]
    assert ev["hook_id"] == "polish_large_diff"
    assert ev["on"] == "after_loop_iter"
    assert ev["iter"] == 2
    assert ev["metrics"]["diff_lines"] >= 120
    # Short-circuited OR on iter 2 so judge was only called on iter 1!
    assert judge_invocations == [1]
    assert hook_run_coords == [
        "optimize::dagroup-pku::researchboost::main",
        "simplify::nvlabs::nanolize::main",
        "review::local::deep-code-review::main",
    ]
    assert ev["run_refs"] == [
        "[workflow] optimize::dagroup-pku::researchboost::main",
        "[workflow] simplify::nvlabs::nanolize::main",
        "[workflow] review::local::deep-code-review::main",
    ]


def test_hook_every_n_iters_and_before_promote_files_changed(tmp_path: Path) -> None:
    repo = _init_sample_repo(tmp_path)
    agenv_home = tmp_path / "agenv-home"

    hook_1 = (
        "- **periodic_check** (on: `after_loop_iter`, when: `every_n_iters == 2`): "
        "run `agent:verify::local::verifier::main`"
    )
    hook_2 = (
        "- **many_files_guard** (on: `before_promote`, when: `files_changed >= 5`): "
        "run `workflow:review::local::deep-code-review::main`"
    )
    flow_doc = parse_flow_md(
        "---\nagenv_flow: 1\nname: multi-hooks\n---\n\n# multi-hooks\n\n"
        "## Flow\n1. `loop` (max=3, until: `iter >= 3`):\n"
        "   - `agent:build::local::coder::main`\n\n"
        f"## Hooks\n{hook_1}\n{hook_2}\n"
    )

    def executor(ref: FlowRef, ctx: dict[str, Any]) -> dict[str, Any]:
        ws = Path(ctx["workspace_dir"])
        if ref.name == "coder":
            for j in range(2):
                (ws / f"mod_{ctx['iter']}_{j}.py").write_text("ok = True\n", encoding="utf-8")
        return {"ok": True}

    result = execute_flow(
        flow_doc,
        target_root=repo,
        harness="claude",
        sandbox="none",
        step_executor=executor,
        agenv_home=agenv_home,
    )

    assert result["ok"] is True
    periodic = [e for e in result["hook_events"] if e["hook_id"] == "periodic_check"]
    promote = [e for e in result["hook_events"] if e["hook_id"] == "many_files_guard"]
    assert len(periodic) == 1
    assert periodic[0]["iter"] == 2
    assert len(promote) == 1
    assert promote[0]["metrics"]["files_changed"] >= 5


def test_secret_redaction_in_flow_outputs_and_report(tmp_path: Path) -> None:
    repo = _init_sample_repo(tmp_path)
    agenv_home = tmp_path / "agenv-home"
    fake_secret = "sk-ant-api03-SUPERSECRETVALUE1234567890abcdef"

    flow_doc = parse_flow_md(
        """---
agenv_flow: 1
name: redact-check
---

# redact-check

## Flow
1. `agent:verify::local::verifier::main`
"""
    )

    result = execute_flow(
        flow_doc,
        target_root=repo,
        harness="claude",
        sandbox="none",
        step_executor=lambda _ref, _ctx: {"ok": True, "stdout": f"leaked={fake_secret}"},
        agenv_home=agenv_home,
    )

    assert result["ok"] is True
    assert fake_secret not in result["steps"][0]["stdout_excerpt"]
    report_text = Path(result["report_path"]).read_text(encoding="utf-8")
    assert fake_secret not in report_text
    parsed_report = json.loads(report_text)
    assert parsed_report["ok"] is True


def test_compute_git_diff_metrics_counts_tracked_and_untracked(tmp_path: Path) -> None:
    repo = _init_sample_repo(tmp_path)
    base = _git(repo, "rev-parse", "HEAD").stdout.strip()
    (repo / "app.py").write_text(
        "def add(a: int, b: int) -> int:\n    res = a + b\n    return res\n",
        encoding="utf-8",
    )
    (repo / "extra.py").write_text("a = 1\nb = 2\nc = 3\n", encoding="utf-8")

    metrics = compute_git_diff_metrics(repo, base)
    assert metrics["files_changed"] == 2
    assert metrics["added_lines"] >= 5
    assert metrics["deleted_lines"] == 1
    assert metrics["diff_lines"] == metrics["added_lines"] + metrics["deleted_lines"]
    assert metrics["diff_changed"] == 1


# ---------------------------------------------------------------------------
# CLI tests: all 6 `agenv flow` subcommands
# ---------------------------------------------------------------------------

CLI_RUNNER = CliRunner()


def test_cli_flow_validate_success_and_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENV_HOME", str(tmp_path / "agenv-home"))

    res = CLI_RUNNER.invoke(
        app,
        ["flow", "validate", str(FLOWS_DIR / "dev-ship-loop.flow.md"), "--json"],
    )
    assert res.exit_code == 0, res.output
    data = json.loads(res.output)
    assert data["ok"] is True
    assert data["name"] == "dev-ship-loop"
    assert data["provenance"] == "flow::local::dev-ship-loop::main"
    assert "[agent] plan::local::brainstorm::main" in data["resolved_coords"]
    assert "[workflow] optimize::dagroup-pku::researchboost::main" in data["resolved_coords"]
    assert "[workflow] simplify::nvlabs::nanolize::main" in data["resolved_coords"]
    assert "[agent] verify::local::verifier::main" in data["resolved_coords"]

    bad_flow = tmp_path / "bad.flow.md"
    bad_flow.write_text("# missing flow section\n", encoding="utf-8")
    bad_res = CLI_RUNNER.invoke(app, ["flow", "validate", str(bad_flow), "--json"])
    assert bad_res.exit_code != 0
    bad_data = json.loads(bad_res.output)
    assert bad_data["ok"] is False


def test_cli_flow_format_canonical_and_in_place(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENV_HOME", str(tmp_path / "agenv-home"))
    src = tmp_path / "short.flow.md"
    src.write_text(
        """---
agenv_flow: 1
name: short-fmt
---

# short-fmt

## Flow
1. `agent:brainstorm`
2. `workflow:researchboost` -> `workflow:nanolize` -> `agent:verifier`
""",
        encoding="utf-8",
    )

    res_stdout = CLI_RUNNER.invoke(app, ["flow", "format", str(src), "--canonical"])
    assert res_stdout.exit_code == 0, res_stdout.output
    assert "`[agent] plan::local::brainstorm::main`" in res_stdout.output
    assert "`[workflow] optimize::dagroup-pku::researchboost::main`" in res_stdout.output
    assert "`[workflow] simplify::nvlabs::nanolize::main`" in res_stdout.output
    assert "`[agent] verify::local::verifier::main`" in res_stdout.output

    res_inplace = CLI_RUNNER.invoke(app, ["flow", "format", str(src), "--canonical", "--in-place"])
    assert res_inplace.exit_code == 0, res_inplace.output
    rewritten = src.read_text(encoding="utf-8")
    assert "`[agent] plan::local::brainstorm::main`" in rewritten
    assert "`[workflow] optimize::dagroup-pku::researchboost::main`" in rewritten


def test_cli_flow_render_and_decompile_roundtrip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENV_HOME", str(tmp_path / "agenv-home"))
    src_flow = FLOWS_DIR / "dev-ship-loop.flow.md"
    html_out = tmp_path / "dev-ship-loop.html"
    md_out = tmp_path / "roundtrip.flow.md"

    render_res = CLI_RUNNER.invoke(
        app,
        ["flow", "render", str(src_flow), "-o", str(html_out)],
    )
    assert render_res.exit_code == 0, render_res.output
    assert html_out.is_file()
    html_text = html_out.read_text(encoding="utf-8")
    assert 'id="agenv-flow-ir"' in html_text
    assert "optimize::" in html_text
    assert "verify::" in html_text

    dec_res = CLI_RUNNER.invoke(
        app,
        ["flow", "decompile", str(html_out), "-o", str(md_out), "--canonical"],
    )
    assert dec_res.exit_code == 0, dec_res.output
    assert md_out.is_file()

    orig_doc = load_flow_md(src_flow)
    rt_doc = load_flow_md(md_out)
    assert rt_doc == orig_doc

    # Corrupt HTML fails closed
    bad_html = tmp_path / "corrupt.html"
    bad_html.write_text("<html><body>no ir here</body></html>", encoding="utf-8")
    bad_dec = CLI_RUNNER.invoke(app, ["flow", "decompile", str(bad_html)])
    assert bad_dec.exit_code != 0


def test_cli_flow_compile_all_and_single_harness(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENV_HOME", str(tmp_path / "agenv-home"))
    out_dir = tmp_path / "compiled"

    res = CLI_RUNNER.invoke(
        app,
        [
            "flow",
            "compile",
            str(FLOWS_DIR / "dev-ship-loop.flow.md"),
            "--harness",
            "all",
            "--out-dir",
            str(out_dir),
            "--json",
        ],
    )
    assert res.exit_code == 0, res.output
    data = json.loads(res.output)
    assert data["ok"] is True
    assert set(data["harnesses"].keys()) == {"claude", "agy", "codex", "dsh"}
    assert set(data["files"].keys()) == {"claude", "agy", "codex", "dsh"}
    for h_name, fpath in data["files"].items():
        p = Path(fpath)
        assert p.is_file()
        content = p.read_text(encoding="utf-8")
        assert f"--harness {h_name}" in content
        assert "[workflow] optimize::dagroup-pku::researchboost::main" in content

    single_res = CLI_RUNNER.invoke(
        app,
        [
            "flow",
            "compile",
            str(FLOWS_DIR / "optimize-and-simplify.flow.md"),
            "--harness",
            "agy",
        ],
    )
    assert single_res.exit_code == 0, single_res.output
    assert "Antigravity (agy)" in single_res.output
    assert "[workflow] simplify::nvlabs::nanolize::main" in single_res.output


def test_cli_flow_run_dry_run_and_deterministic_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    agenv_home = tmp_path / "agenv-home"
    monkeypatch.setenv("AGENV_HOME", str(agenv_home))
    repo = _init_sample_repo(tmp_path)

    # 1. Dry-run on showcase dev-ship-loop.flow.md
    dry_res = CLI_RUNNER.invoke(
        app,
        [
            "flow",
            "run",
            str(FLOWS_DIR / "dev-ship-loop.flow.md"),
            "--target",
            str(repo),
            "--task",
            "implement feature X",
            "--harness",
            "claude",
            "--model-profile",
            "default",
            "--sandbox",
            "none",
            "--dry-run",
            "--json",
        ],
    )
    assert dry_res.exit_code == 0, dry_res.output
    dry_data = json.loads(dry_res.output)
    assert dry_data["ok"] is True
    assert dry_data["dry_run"] is True
    assert dry_data["name"] == "dev-ship-loop"
    assert "[workflow] optimize::dagroup-pku::researchboost::main" in dry_data["resolved_coords"]
    assert not agenv_home.exists()

    # 2. Real non-dry-run execution of a gate-only flow via CLI (exercises worktree + cleanup)
    gate_flow = tmp_path / "gates-only.flow.md"
    gate_flow.write_text(
        """---
agenv_flow: 1
name: gates-only
---

# gates-only

## Flow
1. `gate:freeze(tests/**)`
2. `gate:checkpoint(ready)`
3. `gate:verify`
""",
        encoding="utf-8",
    )
    run_res = CLI_RUNNER.invoke(
        app,
        [
            "flow",
            "run",
            str(gate_flow),
            "--target",
            str(repo),
            "--harness",
            "claude",
            "--sandbox",
            "none",
            "--json",
        ],
    )
    assert run_res.exit_code == 0, run_res.output
    run_data = json.loads(run_res.output)
    assert run_data["ok"] is True
    assert run_data["cleaned_up"] is True
    assert not Path(run_data["workspace_dir"]).exists()
    assert _git(repo, "status", "--porcelain").stdout.strip() == ""
