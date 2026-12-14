"""Regression tests for Round-1 /cr, /cq, ResearchBoost, Nanolize, and usability fixes."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from agenv.env_manager import env_name_for_recipe
from agenv.errors import RecipeValidationError
from agenv.fidelity import build_freeze_manifest, verify_freeze_manifest
from agenv.flow.html_compiler import compile_flow_html
from agenv.flow.parser import parse_flow_md
from agenv.flow.runtime import execute_flow
from agenv.paths import sanitize_json_value
from agenv.recipe_authoring import scaffold_recipe
from agenv.recipe_store import remove_installed_recipe
from agenv.schema import load_recipe


def _init_git_repo(repo_dir: Path) -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    (repo_dir / "src").mkdir(exist_ok=True)
    (repo_dir / "src" / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo_dir), "init", "-b", "main", "-q"], check=True)
    subprocess.run(["git", "-C", str(repo_dir), "config", "user.name", "agenv test"], check=True)
    subprocess.run(
        ["git", "-C", str(repo_dir), "config", "user.email", "test@agenv.local"], check=True
    )
    subprocess.run(["git", "-C", str(repo_dir), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo_dir), "commit", "-q", "-m", "init"], check=True)


def test_freeze_manifest_protects_workspace_dot_and_detects_tamper(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    (repo / "README.txt").write_text("baseline\n", encoding="utf-8")

    manifest = build_freeze_manifest(repo, globs=[], protected_dirs=["."])
    assert "src/app.py" in manifest.files
    assert "README.txt" in manifest.files
    assert not any(k.startswith(".git/") or k == ".git" for k in manifest.files)

    ok_before, tampered_before, _, _ = verify_freeze_manifest(repo, manifest)
    assert ok_before is True
    assert tampered_before == []

    (repo / "src" / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
    ok_after, tampered_after, _, _ = verify_freeze_manifest(repo, manifest)
    assert ok_after is False
    assert "src/app.py" in tampered_after


def test_derivative_env_names_do_not_collide_with_parent() -> None:
    parent_recipe, _ = load_recipe("optimize::dagroup-pku::researchboost::main")
    deriv_recipe, _ = load_recipe("optimize::local::researchboost::asm-opt")
    assert env_name_for_recipe(parent_recipe) == "researchboost"
    assert env_name_for_recipe(deriv_recipe) == "researchboost--asm-opt"


def test_recipe_authoring_rejects_credentialed_repo_url_and_readonly_verify_default(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    with pytest.raises(RecipeValidationError, match="embedded credentials"):
        scaffold_recipe(
            "bad-cred",
            kind="verify",
            from_repo="https://user:supersecret@github.com/org/repo.git",
            out_dir=tmp_path / "bad-cred",
            agenv_home=home,
        )

    res = scaffold_recipe(
        "ro-audit",
        kind="verify",
        readonly=True,
        out_dir=tmp_path / "ro-audit",
        install=True,
        agenv_home=home,
    )
    assert res["ok"] is True
    recipe, _ = load_recipe(Path(res["recipe_path"]))
    assert recipe.fidelity.verify_command == ""
    assert recipe.workflow.recommended_flow == ["ro-audit"]

    # remove_installed_recipe accepts canonical 4-level coordinate
    rm = remove_installed_recipe(res["coord"], agenv_home=home)
    assert rm["ok"] is True
    assert rm["coord"] == "verify::local::ro-audit::main"


def test_flow_rollback_truncates_checkpoints_and_judge_exception_fails_closed(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    home = tmp_path / "home"

    flow_md = """---
agenv_flow: 1
name: rollback-and-judge-check
provenance: flow::local::rollback-and-judge-check::main
harnesses: [claude]
---

# rollback-and-judge-check

## Flow
1. `[tool] gate::checkpoint`
2. `[agent] build::local::coder::main`
3. `[tool] gate::rollback`
4. `[tool] loop` (max=1, until: `main_agent: always raises`):
   - `[agent] build::local::coder::main`
"""
    doc = parse_flow_md(flow_md, resolve_recipes=True, agenv_home=home)
    call_count = 0

    def fake_exec(ref: Any, ctx: dict[str, Any]) -> dict[str, Any]:
        nonlocal call_count
        call_count += 1
        ws = Path(ctx["workspace_dir"])
        (ws / "src" / "app.py").write_text(f"VALUE = {call_count + 1}\n", encoding="utf-8")
        return {"ok": True, "returncode": 0, "tests_failed": call_count == 1}

    def exploding_judge(clause: str, ctx: dict[str, Any]) -> bool:
        raise RuntimeError("judge crashed with sk-secret1234567890abcdef")

    result = execute_flow(
        doc,
        target_root=repo,
        task="test rollback & fail-closed judge",
        harness="claude",
        sandbox="none",
        agenv_home=home,
        step_executor=fake_exec,
        judge_fn=exploding_judge,
    )
    assert result["ok"] is True
    # Rollback truncated the rolled-back step-2 checkpoint before loop step-4 ran
    labels = [c["label"] for c in result["checkpoints"]]
    assert "step-2:coder" not in labels
    # Exploding judge_fn failed closed (False) and redacted secret
    loop_trace = [s for s in result["steps"] if s["kind"] == "loop"][0]
    nl_rec = loop_trace["iterations"][0]["until_eval"]["nl"][0]
    assert nl_rec["result"] is False
    assert "sk-secret1234567890abcdef" not in nl_rec["reason"]


def test_compile_flow_html_redacts_secrets_and_bulk_sanitize_matches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-envsecret1234567890abcd")
    doc = parse_flow_md(
        """---
agenv_flow: 1
name: safe-html
provenance: flow::local::safe-html::main
harnesses: [claude]
---

# safe-html

> Uses token sk-envsecret1234567890abcd in prose

## Flow
1. `[agent] plan::local::brainstorm::main`
""",
        resolve_recipes=True,
    )
    html_out = compile_flow_html(doc)
    assert "sk-envsecret1234567890abcd" not in html_out

    sanitized = sanitize_json_value(
        {
            "ok": True,
            "id": "x",
            "token": "sk-envsecret1234567890abcd",
            "url": "https://user:pass123@example.com/repo",
        }
    )
    assert sanitized["ok"] is True
    assert sanitized["id"] == "x"
    assert "sk-envsecret1234567890abcd" not in sanitized["token"]
    assert "pass123" not in sanitized["url"]


def test_extract_final_assistant_text_returns_only_final_codex_message() -> None:
    import json

    from agenv.orchestrator import _extract_final_assistant_text

    codex_jsonl = "\n".join(
        [
            json.dumps(
                {
                    "type": "item.completed",
                    "item": {"type": "agent_message", "text": "Inspecting diff first..."},
                }
            ),
            json.dumps(
                {
                    "type": "item.completed",
                    "item": {
                        "type": "agent_message",
                        "text": '{"verdict": true, "reason": "clean diff"}',
                    },
                }
            ),
        ]
    )
    final_txt = _extract_final_assistant_text("codex", codex_jsonl)
    assert final_txt == '{"verdict": true, "reason": "clean diff"}'


def test_site_docs_use_only_canonical_5_domains() -> None:
    import re

    repo_root = Path(__file__).resolve().parents[2]
    site_workflows = (repo_root / "site" / "data" / "workflows.js").read_text(encoding="utf-8")
    for legacy in (
        "simplify::",
        "evolve::",
        "repair::",
        "review::",
        "science::",
        "security::",
        "smoke::",
    ):
        assert not re.search(rf"(?<![a-z0-9_-]){re.escape(legacy)}", site_workflows), (
            f"Found stale legacy coordinate {legacy} in site/"
        )

