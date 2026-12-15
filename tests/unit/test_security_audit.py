"""Regression tests for security, isolation, and correctness audit fixes."""

from __future__ import annotations

import json
import logging
import os
import stat
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from agenv.env_manager import _render_install_step, create_env
from agenv.errors import AgenvError, RecipeValidationError, RunStateError
from agenv.fidelity import build_freeze_manifest, verify_freeze_manifest
from agenv.integrations.nanolize import (
    _ensure_isolated_test_env,
    probe_nanolize_mcp_stdio,
    validate_nanolize_job_id,
    verify_nanolize_job,
)
from agenv.integrations.researchboost import (
    RBA_FINAL_MARKER_REL,
    freeze_rba_phase1,
    verify_rba_accept_gate,
    verify_rba_judge_manifest,
)
from agenv.paths import (
    get_envs_dir,
    run_dir_for,
    sanitize_json_value,
    validate_run_id,
    write_redacted_json,
    write_redacted_text,
)
from agenv.redaction import SecretRedactingFilter, redact_secrets
from agenv.runner import (
    _terminate_pid,
    create_run,
    exec_in_run,
    finish_run,
    freeze_run,
    load_run_state,
    verify_run,
)
from agenv.schema import AgentMeta, EnvMetadata, Recipe, RunState, RunStatus, load_recipe
from agenv.store import fetch_upstream
from agenv.workspace import _rmtree_force, prepare_workspace, strip_hidden_paths
from tests.helpers.git import git as _git


def _init_repo(repo: Path) -> Path:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Agenv Security Test")
    _git(repo, "config", "user.email", "sec@agenv.local")
    (repo / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    (repo / "tests").mkdir(exist_ok=True)
    (repo / "tests" / "test_ok.py").write_text("assert True\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "init")
    return repo


def _write_basic_recipe(
    recipe_dir: Path,
    *,
    name: str = "sec-agent",
    env_passthrough: list[str] | None = None,
    hash_protected_globs: list[str] | None = None,
    verify_command: str = "python3 -c 'print(\"ok\")'",
    cleanup_command: str = "",
) -> tuple[Recipe, Path]:
    recipe_dir.mkdir(parents=True, exist_ok=True)
    toml_text = (
        'schema_version = "1.0"\n\n'
        "[agent]\n"
        f"name = {json.dumps(name)}\n"
        'version = "0.1.0"\n'
        'description = "Security regression recipe"\n\n'
        "[runtime]\n"
        'system_bins = ["git"]\n'
        f"env_passthrough = {json.dumps(env_passthrough or [])}\n\n"
        "[isolation]\n"
        'workspace_mode = "git-worktree"\n'
        'sandbox = "native"\n\n'
        "[fidelity]\n"
        f"hash_protected_globs = {json.dumps(hash_protected_globs or [])}\n"
        f"verify_command = {json.dumps(verify_command)}\n"
        f"cleanup_command = {json.dumps(cleanup_command)}\n"
    )
    path = recipe_dir / "agenv.toml"
    path.write_text(toml_text, encoding="utf-8")
    return load_recipe(path)


# ---------------------------------------------------------------------------
# 1. run_id validation & paths.py hardening
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_id",
    [
        "",
        ".",
        "..",
        "../escape",
        "foo/bar",
        "foo\\bar",
        "/tmp/abs",
        "good..bad",
        "bad\x00id",
        "-leading-dash",
    ],
)
def test_validate_run_id_rejects_traversal_and_bad_chars(tmp_path: Path, bad_id: str) -> None:
    with pytest.raises(RunStateError, match="Invalid run_id"):
        validate_run_id(bad_id)
    with pytest.raises(RunStateError, match="Invalid run_id"):
        run_dir_for(bad_id, agenv_home=tmp_path)
    with pytest.raises(RunStateError, match="Invalid run_id"):
        load_run_state(bad_id, agenv_home=tmp_path)
    with pytest.raises(RunStateError, match="Invalid run_id"):
        freeze_run(bad_id, agenv_home=tmp_path)


def test_paths_redacts_dict_keys_and_writes_text_atomically(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret = "sk-dictkeysecret9988776655"
    monkeypatch.setenv("DEEPSEEK_API_KEY", secret)

    sanitized = sanitize_json_value({f"header-{secret}": f"val-{secret}"})
    assert all(secret not in k for k in sanitized)
    assert all(secret not in v for v in sanitized.values())

    json_out = tmp_path / "out.json"
    write_redacted_json(json_out, {f"key_{secret}": "ok"})
    raw_json = json_out.read_text(encoding="utf-8")
    assert secret not in raw_json
    assert isinstance(json.loads(raw_json), dict)

    txt_out = tmp_path / "out.txt"
    write_redacted_text(txt_out, f"token={secret}\n")
    assert secret not in txt_out.read_text(encoding="utf-8")
    assert not list(tmp_path.glob("*.tmp*"))


# ---------------------------------------------------------------------------
# 2. redaction.py JSON safety, quoted headers, URL creds & query params
# ---------------------------------------------------------------------------


def test_redaction_preserves_valid_json_and_masks_quoted_headers_and_urls() -> None:
    payload = {
        "plain_auth": "Authorization: Bearer super_secret_token_123",
        "plain_api": "x-api-key: another_secret_456",
        "quoted_headers": (
            '{"Authorization": "Bearer json_bearer_789", "x-api-key": "json_key_000"}'
        ),
        "git_url": "https://oauth2:ghp_secretpass999@github.com/org/repo.git",
        "query_url": "https://api.example.com/v1?api_key=my_query_key_123&token=tok_456&ok=1",
        "gh_pat": "ghp_1234567890abcdef1234567890abcdef1234",
    }
    serialized = json.dumps(payload, indent=2)
    redacted_serialized = redact_secrets(serialized)

    # Must remain valid JSON (closing quotes never consumed by \S+).
    parsed = json.loads(redacted_serialized)
    for forbidden in (
        "super_secret_token_123",
        "another_secret_456",
        "json_bearer_789",
        "json_key_000",
        "ghp_secretpass999",
        "my_query_key_123",
        "tok_456",
        "ghp_1234567890abcdef1234567890abcdef1234",
    ):
        assert forbidden not in redacted_serialized
    assert parsed["query_url"].endswith("&ok=1")
    assert "oauth2:[REDACTED]@github.com" in parsed["git_url"]


def test_redaction_masks_all_git_url_credential_formats_and_preserves_ssh_git_user() -> None:
    payload = {
        "https_user_pass": "https://alice:topSecretPass123@example.com/org/repo.git",
        "https_empty_user": "https://:emptyUserToken456@example.com/org/repo.git",
        "https_single_pat": "https://glpat-secretToken123456@gitlab.com/org/repo.git",
        "git_user_pass": "git://bot:gitProtocolSecret789@git.example.com/org/repo.git",
        "ssh_user_pass": "ssh://deploy:sshSecretPass321@git.example.com/org/repo.git",
        "benign_ssh_git": "ssh://git@github.com/org/repo.git",
    }
    serialized = json.dumps(payload)
    redacted_serialized = redact_secrets(serialized)
    parsed = json.loads(redacted_serialized)

    for forbidden in (
        "topSecretPass123",
        "emptyUserToken456",
        "glpat-secretToken123456",
        "gitProtocolSecret789",
        "sshSecretPass321",
    ):
        assert forbidden not in redacted_serialized

    assert parsed["https_user_pass"] == "https://alice:[REDACTED]@example.com/org/repo.git"
    assert parsed["https_empty_user"] == "https://:[REDACTED]@example.com/org/repo.git"
    assert parsed["https_single_pat"] == "https://[REDACTED]@gitlab.com/org/repo.git"
    assert parsed["git_user_pass"] == "git://bot:[REDACTED]@git.example.com/org/repo.git"
    assert parsed["ssh_user_pass"] == "ssh://deploy:[REDACTED]@git.example.com/org/repo.git"
    assert parsed["benign_ssh_git"] == "ssh://git@github.com/org/repo.git"


def test_redaction_masks_arbitrary_x_goog_api_key_in_text_and_logs() -> None:
    arbitrary_key = "custom-gw-token-not-aiza-or-sk-998877"
    samples = [
        f"X-Goog-Api-Key: {arbitrary_key}",
        f"x-goog-api-key={arbitrary_key}",
        json.dumps({"X-Goog-Api-Key": arbitrary_key, "ok": True}),
    ]
    for sample in samples:
        redacted = redact_secrets(sample)
        assert arbitrary_key not in redacted
        assert "[REDACTED]" in redacted

    # Serialized JSON with X-Goog-Api-Key must remain valid JSON after redaction.
    parsed_json = json.loads(redact_secrets(samples[2]))
    assert parsed_json == {"X-Goog-Api-Key": "[REDACTED]", "ok": True}

    # SecretRedactingFilter must redact X-Goog-Api-Key in msg, args, and exc_text.
    filt = SecretRedactingFilter()
    rec = logging.LogRecord(
        name="test.redaction",
        level=logging.WARNING,
        pathname=__file__,
        lineno=1,
        msg="Upstream header failed: %s",
        args=(f"X-Goog-Api-Key: {arbitrary_key}",),
        exc_info=None,
    )
    rec.exc_text = f"Traceback: x-goog-api-key: {arbitrary_key}"
    assert filt.filter(rec) is True
    assert arbitrary_key not in rec.getMessage()
    assert "[REDACTED]" in rec.getMessage()
    assert arbitrary_key not in (rec.exc_text or "")
    assert "[REDACTED]" in (rec.exc_text or "")

    rec_inline = logging.LogRecord(
        name="test.redaction",
        level=logging.WARNING,
        pathname=__file__,
        lineno=2,
        msg=f"Sent X-Goog-Api-Key: {arbitrary_key} to upstream",
        args=(),
        exc_info=None,
    )
    assert filt.filter(rec_inline) is True
    assert arbitrary_key not in rec_inline.getMessage()
    assert "[REDACTED]" in rec_inline.getMessage()


# ---------------------------------------------------------------------------
# 3. runner.py env_passthrough, finish --no-cleanup, rollback & killpg
# ---------------------------------------------------------------------------


def test_exec_enforces_env_passthrough_and_drops_ambient_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    agenv_home = tmp_path / "agenv-home"
    repo = _init_repo(tmp_path / "repo")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-ambient-secret-should-not-leak-1234")
    monkeypatch.setenv("UNLISTED_TOKEN", "unlisted-secret-value")
    monkeypatch.setenv("ALLOWED_CUSTOM_FLAG", "allowed-value-42")

    recipe, recipe_path = _write_basic_recipe(
        tmp_path / "recipe",
        name="env-gate",
        env_passthrough=["ALLOWED_CUSTOM_FLAG"],
    )
    create_run(recipe, recipe_path, repo, agenv_home=agenv_home, run_id="env-gate-1")

    res = exec_in_run(
        "env-gate-1",
        [
            "python3",
            "-c",
            (
                "import json, os; print(json.dumps({"
                "'ds': os.environ.get('DEEPSEEK_API_KEY'), "
                "'unlisted': os.environ.get('UNLISTED_TOKEN'), "
                "'allowed': os.environ.get('ALLOWED_CUSTOM_FLAG')"
                "}))"
            ),
        ],
        agenv_home=agenv_home,
    )
    assert res["returncode"] == 0, res["stderr"]
    observed = json.loads(res["stdout"])
    assert observed["ds"] is None
    assert observed["unlisted"] is None
    assert observed["allowed"] == "allowed-value-42"


def test_finish_no_cleanup_preserves_status_and_isolates_cleanup_command_env(
    tmp_path: Path,
) -> None:
    agenv_home = tmp_path / "agenv-home"
    repo = _init_repo(tmp_path / "repo")
    env_dump = tmp_path / "cleanup_env.json"

    recipe, recipe_path = _write_basic_recipe(
        tmp_path / "recipe",
        name="noclean-agent",
        cleanup_command=(
            f"python3 -c 'import json, os; "
            f"open({json.dumps(str(env_dump))}, \"w\").write(json.dumps({{"
            f"\"xdg\": os.environ.get(\"XDG_CACHE_HOME\"), "
            f"\"codex\": os.environ.get(\"CODEX_HOME\")}}))'"
        ),
    )
    state = create_run(recipe, recipe_path, repo, agenv_home=agenv_home, run_id="noclean-1")
    ver = verify_run("noclean-1", agenv_home=agenv_home)
    assert ver.ok is True
    assert load_run_state("noclean-1", agenv_home=agenv_home).status == RunStatus.COMPLETED

    # finish --no-cleanup must NOT set status=CLEANED and must isolate cleanup_command caches.
    res_no = finish_run("noclean-1", agenv_home=agenv_home, cleanup=False)
    assert res_no["status"] == RunStatus.COMPLETED.value
    assert res_no["workspace_cleaned"] is False
    assert Path(state.workspace_dir).is_dir()

    captured = json.loads(env_dump.read_text(encoding="utf-8"))
    assert captured["xdg"] == str((agenv_home / "cache").resolve())
    assert captured["codex"] == str((agenv_home / "runs" / "noclean-1" / "codex-home").resolve())

    # Because status is NOT CLEANED, verify_run and finish(cleanup=True) still work.
    ver2 = verify_run("noclean-1", agenv_home=agenv_home)
    assert ver2.ok is True
    res_yes = finish_run("noclean-1", agenv_home=agenv_home, cleanup=True)
    assert res_yes["status"] == RunStatus.CLEANED.value
    assert not Path(state.workspace_dir).exists()


def test_create_run_rolls_back_worktree_on_partial_failure(tmp_path: Path) -> None:
    agenv_home = tmp_path / "agenv-home"
    repo = _init_repo(tmp_path / "repo")
    recipe, recipe_path = _write_basic_recipe(
        tmp_path / "recipe",
        name="rollback-agent",
        hash_protected_globs=["/etc/passwd"],  # rejected by fidelity.py
    )
    with pytest.raises(RecipeValidationError):
        create_run(recipe, recipe_path, repo, agenv_home=agenv_home, run_id="rb-fail-1")

    assert not (agenv_home / "runs" / "rb-fail-1").exists()
    assert _git(repo, "branch", "--list", "agenv-run/rb-fail-1").stdout.strip() == ""


def test_terminate_pid_reaps_process_group_safely() -> None:
    # Spawn a new session leader that spawns a child sleep process.
    proc = subprocess.Popen(
        ["sh", "-c", "sleep 60 & echo $!; wait"],
        stdout=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        assert proc.stdout is not None
        child_pid = int(proc.stdout.readline().strip())
        assert _terminate_pid(proc.pid) is True
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            try:
                os.kill(child_pid, 0)
                time.sleep(0.05)
            except ProcessLookupError:
                break
        with pytest.raises(ProcessLookupError):
            os.kill(child_pid, 0)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)


# ---------------------------------------------------------------------------
# 4. Physical hidden_paths stripping & symlink-escape hardening
# ---------------------------------------------------------------------------


def test_strip_hidden_paths_removes_targets_and_rejects_escapes(tmp_path: Path) -> None:
    ws = tmp_path / "workspace"
    ws.mkdir(parents=True)
    outside = tmp_path / "outside-secret"
    outside.mkdir()
    (outside / "keep.txt").write_text("DO_NOT_DELETE\n", encoding="utf-8")

    # Normal hidden dir & file inside workspace are physically stripped.
    (ws / "formulation").mkdir()
    (ws / "formulation" / "notes.md").write_text("SECRET_FORMULATION\n", encoding="utf-8")
    (ws / "secret.txt").write_text("SECRET_FILE\n", encoding="utf-8")

    # Symlink inside workspace pointing outside is unlinked WITHOUT touching outside target.
    (ws / "escape_link").symlink_to(outside)

    removed = strip_hidden_paths(ws, ["formulation", "secret.txt", "escape_link"])
    assert removed == ["formulation", "secret.txt", "escape_link"]
    assert not (ws / "formulation").exists()
    assert not (ws / "secret.txt").exists()
    assert not (ws / "escape_link").exists()
    assert (outside / "keep.txt").read_text(encoding="utf-8") == "DO_NOT_DELETE\n"

    # Reject path traversal, absolute paths, and symlink ancestors.
    with pytest.raises(AgenvError, match="relative"):
        strip_hidden_paths(ws, [str(outside)])
    with pytest.raises(AgenvError, match="parent traversal"):
        strip_hidden_paths(ws, ["../outside-secret"])

    (ws / "link_dir").symlink_to(outside)
    with pytest.raises(AgenvError, match="symlink ancestor"):
        strip_hidden_paths(ws, ["link_dir/keep.txt"])
    assert (outside / "keep.txt").is_file()


# ---------------------------------------------------------------------------
# 5. fidelity.py symlink anti-tamper tests
# ---------------------------------------------------------------------------


def test_fidelity_detects_symlink_replacement_and_injected_symlinks(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    (ws / "tests").mkdir(parents=True)
    contract = ws / "tests" / "test_contract.py"
    contract.write_text("assert 1 == 1\n", encoding="utf-8")

    manifest = build_freeze_manifest(ws, globs=["tests/**"], protected_dirs=["tests"])

    # 1. Inject symlink pointing outside workspace -> must be caught in unexpected_files!
    outside = tmp_path / "outside.py"
    outside.write_text("EVIL = True\n", encoding="utf-8")
    (ws / "tests" / "injected_ext.py").symlink_to(outside)
    (ws / "tests" / "dangling.py").symlink_to(tmp_path / "nonexistent.py")

    ok, tampered, missing, unexpected = verify_freeze_manifest(ws, manifest)
    assert ok is False
    assert "tests/injected_ext.py" in unexpected
    assert "tests/dangling.py" in unexpected

    # 2. Replace protected file with a symlink pointing to identical bytes -> must be tampered!
    (ws / "tests" / "injected_ext.py").unlink()
    (ws / "tests" / "dangling.py").unlink()
    clone = tmp_path / "clone.py"
    clone.write_text("assert 1 == 1\n", encoding="utf-8")
    contract.unlink()
    contract.symlink_to(clone)

    ok2, tampered2, missing2, unexpected2 = verify_freeze_manifest(ws, manifest)
    assert ok2 is False
    assert "tests/test_contract.py" in tampered2


def test_fidelity_freezes_relative_internal_symlinks_and_rejects_escapes(tmp_path: Path) -> None:
    """Relative in-workspace symlinks (e.g. requests/tests/certs/*) freeze safely; escapes fail."""
    from agenv.errors import TamperDetectedError

    ws = tmp_path / "ws"
    (ws / "tests" / "certs" / "expired").mkdir(parents=True)
    (ws / "tests" / "certs" / "valid").mkdir(parents=True)
    (ws / "tests" / "certs" / "expired" / "ca.pem").write_text("CERT\n", encoding="utf-8")
    internal_link = ws / "tests" / "certs" / "valid" / "ca"
    internal_link.symlink_to("../expired")

    manifest = build_freeze_manifest(ws, globs=[], protected_dirs=["tests"])
    assert manifest.symlinks == {"tests/certs/valid/ca": "../expired"}
    ok, tampered, missing, unexpected = verify_freeze_manifest(ws, manifest)
    assert ok is True
    assert not tampered and not missing and not unexpected

    # Retargeting the frozen symlink must be caught as TAMPERED.
    (ws / "tests" / "certs" / "other").mkdir(parents=True)
    internal_link.unlink()
    internal_link.symlink_to("../other")
    ok_retarget, tampered_retarget, _, _ = verify_freeze_manifest(ws, manifest)
    assert ok_retarget is False
    assert "tests/certs/valid/ca" in tampered_retarget

    # Escaping symlink at freeze time MUST still fail closed with TamperDetectedError.
    outside = tmp_path / "outside.txt"
    outside.write_text("secret\n", encoding="utf-8")
    (ws / "tests" / "escape_link").symlink_to(outside)
    with pytest.raises(TamperDetectedError, match="unsafe symlinks"):
        build_freeze_manifest(ws, globs=[], protected_dirs=["tests"])


def test_redaction_preserves_words_ending_in_sk_dash() -> None:
    """Words like 'Asterisk-exception' or 'task-runner-config' must not corrupt git diffs."""
    from agenv.redaction import redact_secrets

    safe_line = "'asterisk-exception': {'id': 'Asterisk-exception', 'pkg': 'flask-sqlalchemy'}"
    assert redact_secrets(safe_line) == safe_line
    leaked = "OPENAI_API_KEY=sk-1234567890abcdef1234"
    assert "[REDACTED_KEY]" in redact_secrets(leaked)
    assert "sk-1234567890abcdef1234" not in redact_secrets(leaked)


# ---------------------------------------------------------------------------
# 6. researchboost.py symlink, FINAL.json & NaN speedup hardening
# ---------------------------------------------------------------------------


def _setup_rba_run(tmp_path: Path, run_id: str) -> tuple[Path, Path]:
    agenv_home = tmp_path / "agenv-home"
    repo = _init_repo(tmp_path / "target-repo")
    recipe, recipe_path = load_recipe("researchboost")
    state = create_run(recipe, recipe_path, repo, agenv_home=agenv_home, run_id=run_id)
    ws = Path(state.workspace_dir)
    (ws / "bench").mkdir(parents=True, exist_ok=True)
    (ws / "bench" / "bench.py").write_text(
        "import json, pathlib, sys\n"
        "out = pathlib.Path(sys.argv[sys.argv.index('--out') + 1])\n"
        "out.mkdir(parents=True, exist_ok=True)\n"
        "(out / 'check.json').write_text("
        "'{\"status\":\"PASS\",\"final\":true,\"performance\":{\"speedup\":NaN},"
        "\"correctness\":{\"passed\":true}}')\n",
        encoding="utf-8",
    )
    (ws / "numerics").mkdir(parents=True, exist_ok=True)
    (ws / "numerics" / "n.py").write_text("X = 1\n", encoding="utf-8")
    (ws / "task").mkdir(parents=True, exist_ok=True)
    (ws / "task" / "spec.json").write_text("{}\n", encoding="utf-8")
    (ws / "candidate").mkdir(parents=True, exist_ok=True)
    (ws / "FINAL.json").write_text('{"tree": "candidate"}\n', encoding="utf-8")
    freeze_rba_phase1(run_id, agenv_home=agenv_home)
    return ws, agenv_home


def test_rba_rejects_symlink_attacks_bad_final_json_and_nan_speedup(tmp_path: Path) -> None:
    # 1. Symlinked task/final-evaluation must NEVER overwrite host file.
    ws1, home1 = _setup_rba_run(tmp_path / "c1", "rba-sec-1")
    host_victim = tmp_path / "host_victim.txt"
    host_victim.write_text("ORIGINAL_HOST_CONTENT\n", encoding="utf-8")
    (ws1 / RBA_FINAL_MARKER_REL).symlink_to(host_victim)

    verdict1 = verify_rba_accept_gate(
        "rba-sec-1", agenv_home=home1, python_bin=Path(sys.executable)
    )
    assert verdict1["ok"] is False
    assert verdict1["status"] == "FAIL_TAMPERED"
    assert host_victim.read_text(encoding="utf-8") == "ORIGINAL_HOST_CONTENT\n"

    # 2. Symlink planted inside bench/ pointing outside bench/ fails verify_rba_judge_manifest.
    ws2, home2 = _setup_rba_run(tmp_path / "c2", "rba-sec-2")
    (ws2 / "bench" / "evil_link.py").symlink_to(ws2 / "FINAL.json")
    manifest2 = json.loads(
        (home2 / "runs" / "rba-sec-2" / "rba_judge_manifest.json").read_text(encoding="utf-8")
    )["files"]
    ok_m, _t, _m, unexpected_m = verify_rba_judge_manifest(ws2, manifest2)
    assert ok_m is False
    assert "bench/evil_link.py" in unexpected_m

    # 3. Symlinked runs/clawo-final is refused before host writes.
    ws3, home3 = _setup_rba_run(tmp_path / "c3", "rba-sec-3")
    outside_dir = tmp_path / "outside-runs"
    outside_dir.mkdir()
    (ws3 / "runs").mkdir()
    (ws3 / "runs" / "clawo-final").symlink_to(outside_dir)
    verdict3 = verify_rba_accept_gate(
        "rba-sec-3", agenv_home=home3, python_bin=Path(sys.executable)
    )
    assert verdict3["ok"] is False
    assert verdict3["status"] == "FAIL_TAMPERED"
    assert list(outside_dir.iterdir()) == []

    # 4. FINAL.json flag/path injection is rejected.
    ws4, home4 = _setup_rba_run(tmp_path / "c4", "rba-sec-4")
    for bad_final in (
        {"tree": "--quick"},
        {"tree": "../outside"},
        {"tree": "candidate", "config": "/etc/passwd"},
    ):
        (ws4 / "FINAL.json").write_text(json.dumps(bad_final), encoding="utf-8")
        verdict4 = verify_rba_accept_gate(
            "rba-sec-4", agenv_home=home4, python_bin=Path(sys.executable)
        )
        assert verdict4["ok"] is False
        assert verdict4["stage"] == "final_json"

    # 5. NaN speedup in check.json is rejected (never passes `nan < min_speedup`).
    ws5, home5 = _setup_rba_run(tmp_path / "c5", "rba-sec-5")
    verdict5 = verify_rba_accept_gate(
        "rba-sec-5", agenv_home=home5, python_bin=Path(sys.executable)
    )
    assert verdict5["ok"] is False
    assert verdict5["status"] == "FAIL_VERIFY_CMD"
    assert any("finite" in p for p in verdict5["problems"])


# ---------------------------------------------------------------------------
# 7. nanolize.py job_id validation, MCP stderr non-deadlock & test-env errors
# ---------------------------------------------------------------------------


def test_nanolize_job_id_validation_and_stderr_no_deadlock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for bad in ("", "..", "../escape", "a/b", "/abs", "bad\x00job"):
        with pytest.raises(AgenvError, match="Invalid nanolize job_id"):
            validate_nanolize_job_id(bad)
        with pytest.raises(AgenvError, match="Invalid nanolize job_id"):
            verify_nanolize_job(tmp_path, bad)

    # Mock MCP server emitting >128KB of stderr before answering initialize + tools/list.
    agenv_home = tmp_path / "agenv-home"
    run_dir = agenv_home / "runs" / "nano-stderr-1"
    ws_dir = run_dir / "workspace"
    ws_dir.mkdir(parents=True)
    shims_dir = agenv_home / "envs" / "nanolize" / "shims"
    shims_dir.mkdir(parents=True)
    fake_bin = shims_dir / "nanolize"
    fake_bin.write_text(
        f"#!{sys.executable}\n"
        "import json, sys\n"
        "sys.stderr.write('X' * (160 * 1024) + '\\n')\n"
        "sys.stderr.flush()\n"
        "for line in sys.stdin:\n"
        "    msg = json.loads(line)\n"
        "    if msg.get('method') == 'initialize':\n"
        "        print(json.dumps({'jsonrpc': '2.0', 'id': msg['id'], 'result': {}}), flush=True)\n"
        "    elif msg.get('method') == 'tools/list':\n"
        "        print(json.dumps({'jsonrpc': '2.0', 'id': msg['id'], 'result': "
        "{'tools': [{'name': 'ping'}]}}), flush=True)\n",
        encoding="utf-8",
    )
    fake_bin.chmod(0o755)

    env_meta = EnvMetadata(
        name="nanolize",
        version="1.0.0",
        recipe_path=str(tmp_path / "agenv.toml"),
        env_dir=str(agenv_home / "envs" / "nanolize"),
        shims_dir=str(shims_dir),
        shims=["nanolize"],
    )
    run_state = RunState(
        run_id="nano-stderr-1",
        agent_name="nanolize",
        recipe_path=str(tmp_path / "agenv.toml"),
        target_repo=str(tmp_path / "repo"),
        workspace_dir=str(ws_dir),
        workspace_mode="git-worktree",
        audit_log_path=str(run_dir / "audit.jsonl"),
    )
    res = probe_nanolize_mcp_stdio(env_meta, run_state, timeout_s=10.0)
    assert res["ok"] is True
    assert res["tools"] == ["ping"]

    # _ensure_isolated_test_env wraps subprocess.CalledProcessError into AgenvError.
    def _boom(*_args: Any, **_kwargs: Any) -> Any:
        raise subprocess.CalledProcessError(1, ["uv"], stderr="simulated venv failure")

    monkeypatch.setattr("agenv.integrations.nanolize.subprocess.run", _boom)
    with pytest.raises(AgenvError, match="simulated venv failure"):
        _ensure_isolated_test_env(tmp_path / "bad-venv", agenv_home)


# ---------------------------------------------------------------------------
# 8. env_manager.py, store.py, and workspace.py hardening
# ---------------------------------------------------------------------------


def test_env_manager_force_rollback_quoting_and_shim_no_recursion(tmp_path: Path) -> None:
    # 1. Context-aware quoting prevents shell injection on spaces/metachars.
    evil_store = Path("/tmp/dir with space;touch /tmp/pwned")
    rendered = _render_install_step(
        "echo {store_dir}/sub",
        agenv_home=tmp_path,
        env_dir=tmp_path,
        venv_dir=tmp_path / ".venv",
        shims_dir=tmp_path / "shims",
        cache_dir=tmp_path / "cache",
        store_dir=evil_store,
    )
    assert rendered == "echo '/tmp/dir with space;touch /tmp/pwned'/sub"

    # 2. force=True preserves existing working env if rebuild fails.
    agenv_home = tmp_path / "agenv-home"
    recipe_path = tmp_path / "r" / "agenv.toml"
    recipe_path.parent.mkdir(parents=True)
    recipe_path.write_text(
        'schema_version = "1.0"\n'
        '[agent]\nname = "keep-me"\nversion = "1.0.0"\ndescription = "good"\n'
        '[runtime]\nsystem_bins = ["git"]\ninstall_steps = ["echo ok > marker.txt"]\n'
        'shims = ["echo"]\n',
        encoding="utf-8",
    )
    meta = create_env(recipe_path, agenv_home=agenv_home)
    assert (Path(meta.env_dir) / "marker.txt").read_text(encoding="utf-8").strip() == "ok"

    # Break recipe and rebuild with force=True -> old env must be restored intact!
    recipe_path.write_text(
        'schema_version = "1.0"\n'
        '[agent]\nname = "keep-me"\nversion = "2.0.0"\ndescription = "bad"\n'
        '[runtime]\nsystem_bins = ["git"]\ninstall_steps = ["exit 1"]\n'
        'shims = ["echo"]\n',
        encoding="utf-8",
    )
    with pytest.raises(AgenvError, match="Install step 1 failed"):
        create_env(recipe_path, agenv_home=agenv_home, force=True)
    assert (Path(meta.env_dir) / "marker.txt").read_text(encoding="utf-8").strip() == "ok"
    assert (Path(meta.env_dir) / "env.json").is_file()

    # 3. Shim does not infinitely recurse when PATH has trailing slash or symlink to shims_dir.
    shims_dir = get_envs_dir(agenv_home) / "keep-me" / "shims"
    shims_link = tmp_path / "shims-symlink"
    shims_link.symlink_to(shims_dir)
    shim_env = os.environ.copy()
    shim_env["PATH"] = f"{shims_dir}/:{shims_link}:{shim_env.get('PATH', '')}"
    proc = subprocess.run(
        [str(shims_dir / "echo"), "SHIM_NO_LOOP"],
        env=shim_env,
        capture_output=True,
        text=True,
        timeout=5.0,
        check=True,
    )
    assert proc.stdout.strip() == "SHIM_NO_LOOP"


def test_store_rejects_flag_injection_and_workspace_guards(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "upstream")
    bad_recipe = Recipe(
        agent=AgentMeta(
            name="flag-inject",
            description="desc",
            upstream_repo=str(repo),
            upstream_ref="--upload-pack=touch /tmp/pwn",
        )
    )
    with pytest.raises(RecipeValidationError, match="Invalid upstream_ref"):
        fetch_upstream(bad_recipe, agenv_home=tmp_path / "home")

    # ro-snapshot refuses workspace inside target_repo (prevents infinite copytree recursion).
    with pytest.raises(AgenvError, match="inside target_repo"):
        prepare_workspace(repo, repo / ".agenv" / "runs" / "r1", "ro-snapshot", "r1")

    # _rmtree_force cleanly removes 0500 read-only subdirectories containing files.
    ro_parent = tmp_path / "ro-tree"
    ro_sub = ro_parent / "locked_dir"
    ro_sub.mkdir(parents=True)
    (ro_sub / "file.txt").write_text("locked\n", encoding="utf-8")
    os.chmod(ro_sub / "file.txt", stat.S_IRUSR)
    os.chmod(ro_sub, stat.S_IRUSR | stat.S_IXUSR)
    _rmtree_force(ro_parent)
    assert not ro_parent.exists()


def test_hidden_paths_seals_git_history_against_worktree_exfiltration(tmp_path: Path) -> None:
    """Hidden paths must not be recoverable via `git show HEAD:<hidden>` or `.git` pointer."""
    from agenv.runner import apply_run_patch, finish_run, freeze_run, verify_run

    agenv_home = tmp_path / "agenv-home"
    repo = _init_repo(tmp_path / "target-repo")
    (repo / "src").mkdir(exist_ok=True)
    (repo / "src" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "src" / "app.py").write_text("def score():\n    return 1\n", encoding="utf-8")
    (repo / "tests").mkdir(exist_ok=True)
    (repo / "tests" / "test_app.py").write_text(
        "import sys\nfrom pathlib import Path\n"
        "sys.path.insert(0, str(Path(__file__).resolve().parents[1]))\n"
        "from src.app import score\n\ndef test_score():\n    assert score() >= 1\n",
        encoding="utf-8",
    )
    (repo / "formulation").mkdir(exist_ok=True)
    canary = "CANARY_SECRET_HISTORY_LEAK_99182"
    (repo / "formulation" / "secret_hints.md").write_text(
        f"do not leak: {canary}\n", encoding="utf-8"
    )
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(
        ["git", "-c", "commit.gpgsign=false", "commit", "-m", "add app and secret formulation"],
        cwd=repo,
        check=True,
        capture_output=True,
    )

    recipe, recipe_path = load_recipe("coder")
    state = create_run(recipe, recipe_path, repo, agenv_home=agenv_home, run_id="seal-hidden-test")
    ws = Path(state.workspace_dir)
    assert (ws / "formulation" / "secret_hints.md").is_file()

    freeze_run(
        "seal-hidden-test",
        agenv_home=agenv_home,
        extra_protect=["tests"],
        extra_hide=["formulation"],
    )

    # 1. Hidden directory is physically gone AND `.git` is a standalone repo (not a worktree file).
    assert not (ws / "formulation").exists()
    assert (ws / ".git").is_dir() and not (ws / ".git").is_symlink()

    # 2. git show HEAD:<hidden> and git log --all MUST NOT recover the canary!
    show_proc = subprocess.run(
        ["git", "show", "HEAD:formulation/secret_hints.md"],
        cwd=ws,
        capture_output=True,
        text=True,
    )
    assert show_proc.returncode != 0
    assert canary not in show_proc.stdout
    assert canary not in show_proc.stderr

    log_proc = subprocess.run(
        ["git", "log", "--all", "-p"],
        cwd=ws,
        capture_output=True,
        text=True,
        check=True,
    )
    assert canary not in log_proc.stdout

    # 3. Normal edits in the sealed workspace still diff, verify, and apply cleanly
    # onto target_repo while preserving target_repo/formulation/ untouched.
    (ws / "src" / "app.py").write_text("def score():\n    return 42\n", encoding="utf-8")
    v = verify_run("seal-hidden-test", agenv_home=agenv_home)
    assert v.ok is True
    apply_res = apply_run_patch("seal-hidden-test", agenv_home=agenv_home)
    assert apply_res["applied"] is True
    assert "return 42" in (repo / "src" / "app.py").read_text(encoding="utf-8")
    assert canary in (repo / "formulation" / "secret_hints.md").read_text(encoding="utf-8")

    # 4. Cleanup succeeds cleanly with no lingering worktree/branch.
    finish_run("seal-hidden-test", agenv_home=agenv_home, cleanup=True)
    assert not ws.exists()


def test_apply_run_patch_ignores_untracked_agenv_stubs_but_blocks_user_dirty(
    tmp_path: Path,
) -> None:
    """agenv apply allows untracked .claude/CLAUDE.md stubs, still refuses user dirty files."""
    from agenv.errors import RunStateError
    from agenv.runner import apply_run_patch, finish_run, freeze_run, verify_run

    agenv_home = tmp_path / "agenv-home"
    repo = _init_repo(tmp_path / "repo")
    (repo / "app.py").write_text("X = 1\n", encoding="utf-8")
    (repo / "tests").mkdir(exist_ok=True)
    (repo / "tests" / "test_ok.py").write_text(
        "def test_ok():\n    assert True\n", encoding="utf-8"
    )
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(
        ["git", "-c", "commit.gpgsign=false", "commit", "-m", "init"],
        cwd=repo,
        check=True,
        capture_output=True,
    )

    recipe, recipe_path = load_recipe("coder")
    state = create_run(recipe, recipe_path, repo, agenv_home=agenv_home, run_id="apply-stubs-test")
    freeze_run("apply-stubs-test", agenv_home=agenv_home, extra_protect=["tests"])
    ws = Path(state.workspace_dir)
    (ws / "app.py").write_text("X = 2\n", encoding="utf-8")
    assert verify_run("apply-stubs-test", agenv_home=agenv_home).ok is True

    # Untracked agenv quickstart stubs must NOT block apply.
    (repo / ".claude" / "agents").mkdir(parents=True)
    (repo / ".claude" / "agents" / "agenv-runner.md").write_text("# stub\n", encoding="utf-8")
    (repo / "CLAUDE.md").write_text("# bootloader\n", encoding="utf-8")

    # Arbitrary untracked user file MUST still block apply (fail-closed).
    (repo / "user_dirty.txt").write_text("wip\n", encoding="utf-8")
    with pytest.raises(RunStateError, match="uncommitted changes"):
        apply_run_patch("apply-stubs-test", agenv_home=agenv_home)

    # Removing user_dirty.txt allows clean apply even with .claude/ and CLAUDE.md present.
    (repo / "user_dirty.txt").unlink()
    res = apply_run_patch("apply-stubs-test", agenv_home=agenv_home)
    assert res["applied"] is True
    assert "X = 2" in (repo / "app.py").read_text(encoding="utf-8")
    finish_run("apply-stubs-test", agenv_home=agenv_home, cleanup=True)
