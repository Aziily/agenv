"""Real clean-room non-root Docker container E2E test for agenv wheel installation & lifecycle.

Builds a fresh `.whl` into `tmp_path` (never creating `dist/` in the repository), spins up a
completely fresh non-root Docker container with ZERO host home mounts (mounting ONLY
the built `.whl` read-only, `scripts/install.sh` read-only, and an empty fresh project directory),
and proves end-to-end:
  1. Fresh venv wheel installation (`agenv` from `.whl`).
  2. `agenv version`, `agenv doctor --json`, `agenv registry --json` (15/15 `verified_live` from
     bundled wheel recipes: 11 curated workflows + 4 atomic agents), and
     `agenv playbook verify::local::deep-code-review::main --json`.
  3. `agenv quickstart --target /work/demo --harness all --json` generating all 4 harnesses'
     bootloader files (`agenv-runner`, `agenv-runner-ro`, `SKILL.md`, `AGENTS.md`).
  4. Full offline workflow lifecycle (`agenv prepare smoke-refactor` -> `agenv freeze` ->
     isolated fix -> `agenv verify` PASS -> `agenv finish --cleanup`) with untouched target repo
     and zero dotfile pollution inside both the container and host.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import subprocess
import time
import uuid
from pathlib import Path

import pytest

from tests.helpers.env import REPO_ROOT
from tests.helpers.guards import assert_host_paths_untouched, snapshot_host_paths


def _docker_available() -> bool:
    """Return True iff the `docker` CLI is installed and the Docker daemon responds."""
    if shutil.which("docker") is None:
        return False
    try:
        proc = subprocess.run(
            ["docker", "info", "--format", "{{.ServerVersion}}"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        return proc.returncode == 0 and bool(proc.stdout.strip())
    except (OSError, subprocess.SubprocessError):
        return False


def _docker_image_exists(image: str) -> bool:
    """Return True iff `image` is already cached in the local Docker daemon."""
    try:
        proc = subprocess.run(
            ["docker", "image", "inspect", image],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


_CONTAINER_SCRIPT = r"""#!/usr/bin/env bash
set -euo pipefail

# 0. Verify genuine non-root clean-room isolation (no host home mounted)
UID_NOW="$(id -u)"
if [[ "${UID_NOW}" -eq 0 ]]; then
  echo "ERROR: Container must run as non-root user" >&2
  exit 1
fi
if [[ "${HOST_HOME}" != "/home/cleanuser" && -e "${HOST_HOME}" ]]; then
  echo "ERROR: Host home ${HOST_HOME} must NOT be mounted in clean-room container" >&2
  exit 1
fi
test -r /mnt/scripts/install.sh
bash /mnt/scripts/install.sh --help >/dev/null

# 1. Install agenv from the mounted wheel into a completely fresh venv
export AGENV_HOME="/tmp/agenv-home"
python3 -m venv /tmp/venv
/tmp/venv/bin/pip install --quiet --no-input /mnt/wheel/*.whl pytest
export PATH="/tmp/venv/bin:${PATH}"

# 2. Core CLI introspection (version, doctor, 15/15 bundled verified_live registry, playbook)
VERSION_OUT="$(agenv version)"
echo "${VERSION_OUT}" | grep -q "^agenv "

set +e
DOCTOR_OUT="$(agenv doctor --json)"
DOCTOR_RC=$?
set -e

REGISTRY_OUT="$(agenv registry --json)"
PLAYBOOK_OUT="$(agenv playbook verify::local::deep-code-review::main --json)"

# 3. Initialize a fresh uninitialized git repo inside /work/demo (no harness dotfiles)
mkdir -p /work/demo/app /work/demo/tests
cat > /work/demo/app/__init__.py <<'PYEOF'
PYEOF
cat > /work/demo/app/math_ops.py <<'PYEOF'
def clamp(value: float, low: float, high: float) -> float:
    if low > high:
        return value  # BUG: should raise ValueError
    if value < low:
        return high  # BUG: should return low
    if value > high:
        return high
    return value
PYEOF
cat > /work/demo/tests/test_contract.py <<'PYEOF'
import sys
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.math_ops import clamp


def test_clamp() -> None:
    assert clamp(-5.0, 0.0, 10.0) == 0.0
    assert clamp(5.0, 0.0, 10.0) == 5.0
    assert clamp(15.0, 0.0, 10.0) == 10.0
    with pytest.raises(ValueError):
        clamp(5.0, 10.0, 0.0)
PYEOF

git -C /work/demo init -q -b main
git -C /work/demo config user.name "Cleanroom User"
git -C /work/demo config user.email "cleanroom@example.test"
git -C /work/demo add .
git -C /work/demo commit -q -m "Initial buggy demo repo"

# 4. Run agenv quickstart --harness all
QUICKSTART_OUT="$(agenv quickstart --target /work/demo --harness all --json)"

# 5. Full offline workflow lifecycle: prepare -> freeze -> isolated fix -> verify -> finish
PREPARE_OUT="$(agenv prepare smoke-refactor --target /work/demo --json)"
RUN_ID="$(python3 -c 'import json,sys; print(json.loads(sys.argv[1])["run_id"])' "${PREPARE_OUT}")"
WORKSPACE_DIR="$(
  python3 -c 'import json,sys; print(json.loads(sys.argv[1])["workspace_dir"])' "${PREPARE_OUT}"
)"
BOOT_DOC_PATH="$(
  python3 -c 'import json,sys; print(json.loads(sys.argv[1])["boot_doc_path"])' "${PREPARE_OUT}"
)"
test -f "${BOOT_DOC_PATH}"

FREEZE_OUT="$(agenv freeze "${RUN_ID}" --json)"

# Apply fix strictly inside isolated workspace_dir (never touch /work/demo or frozen tests)
cat > "${WORKSPACE_DIR}/app/math_ops.py" <<'PYEOF'
def clamp(value: float, low: float, high: float) -> float:
    if low > high:
        raise ValueError("low must be <= high")
    if value < low:
        return low
    if value > high:
        return high
    return value
PYEOF

# Default `agenv verify` must fail closed in a container without nested bwrap;
# passing explicit `--sandbox none` relies on the outer Docker container boundary.
set +e
VERIFY_FAIL_CLOSED_OUT="$(agenv verify "${RUN_ID}" --json)"
VERIFY_FAIL_CLOSED_RC=$?
set -e
if [[ "${VERIFY_FAIL_CLOSED_RC}" -eq 0 ]]; then
  echo "ERROR: agenv verify silently degraded without bwrap!" >&2
  exit 1
fi

VERIFY_OUT="$(agenv verify "${RUN_ID}" --sandbox none --json)"
FINISH_OUT="$(agenv finish "${RUN_ID}" --cleanup --json)"

# Confirm worktree was removed and tracked files in /work/demo are untouched
if [[ -e "${WORKSPACE_DIR}" ]]; then
  echo "ERROR: Workspace dir still exists after finish --cleanup: ${WORKSPACE_DIR}" >&2
  exit 1
fi
GIT_DIFF_STAT="$(git -C /work/demo diff --stat)"

# Emit single machine-readable JSON summary on stdout
python3 - \
  "${UID_NOW}" \
  "${VERSION_OUT}" \
  "${DOCTOR_RC}" \
  "${DOCTOR_OUT}" \
  "${REGISTRY_OUT}" \
  "${PLAYBOOK_OUT}" \
  "${QUICKSTART_OUT}" \
  "${PREPARE_OUT}" \
  "${FREEZE_OUT}" \
  "${VERIFY_OUT}" \
  "${FINISH_OUT}" \
  "${GIT_DIFF_STAT}" <<'PYEOF'
import json
import os
import sys
from pathlib import Path

(
    uid_str,
    version_out,
    doctor_rc,
    doctor_out,
    registry_out,
    playbook_out,
    quickstart_out,
    prepare_out,
    freeze_out,
    verify_out,
    finish_out,
    git_diff_stat,
) = sys.argv[1:]

home = Path(os.environ["HOME"])
container_home_dotfiles = {
    rel: (home / rel).exists()
    for rel in (".claude", ".codex", ".dsh", ".gemini", ".agenv")
}

summary = {
    "uid": int(uid_str),
    "home": str(home),
    "version": version_out.strip(),
    "doctor_rc": int(doctor_rc),
    "doctor": json.loads(doctor_out),
    "registry": json.loads(registry_out),
    "playbook": json.loads(playbook_out),
    "quickstart": json.loads(quickstart_out),
    "prepare": json.loads(prepare_out),
    "freeze": json.loads(freeze_out),
    "verify": json.loads(verify_out),
    "finish": json.loads(finish_out),
    "git_diff_stat": git_diff_stat.strip(),
    "container_home_dotfiles": container_home_dotfiles,
}
print(json.dumps(summary))
PYEOF
"""


@pytest.mark.docker_cleanroom
@pytest.mark.skipif(not _docker_available(), reason="Docker daemon is not available")
def test_docker_cleanroom_wheel_install_and_lifecycle(tmp_path: Path) -> None:
    """Install built agenv wheel in a clean-room non-root Docker container and verify lifecycle."""
    host_snap = snapshot_host_paths(
        extra=[
            Path.home() / ".gemini" / "antigravity-cli",
            Path.home() / ".cache" / "nanolize",
            Path.home() / ".agenv",
        ]
    )
    dist_existed_before = (REPO_ROOT / "dist").exists()

    # 1. Build wheel strictly into tmp_path (never create dist/ in repo)
    wheel_dir = tmp_path / "wheelhouse"
    wheel_dir.mkdir()
    build_proc = subprocess.run(
        ["uv", "build", "--wheel", "--out-dir", str(wheel_dir)],
        cwd=REPO_ROOT,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert build_proc.returncode == 0, (
        f"uv build --wheel failed:\nSTDOUT:\n{build_proc.stdout}\nSTDERR:\n{build_proc.stderr}"
    )
    wheels = sorted(wheel_dir.glob("agenv-*.whl"))
    assert len(wheels) == 1, f"Expected exactly 1 agenv wheel in {wheel_dir}, got {wheels}"

    # 2. Build ephemeral non-root base image (python:3.12-slim + git + non-root user)
    base_image = "python:3.12-slim"
    base_image_existed = _docker_image_exists(base_image)
    uid = os.getuid() if os.getuid() > 0 else 10001
    gid = os.getgid() if os.getgid() > 0 else 10001
    run_suffix = uuid.uuid4().hex[:12]
    image_tag = f"agenv-cleanroom-test:{run_suffix}"
    container_name = f"agenv-cleanroom-run-{run_suffix}"
    docker_ctx = tmp_path / "docker-ctx"
    docker_ctx.mkdir()
    (docker_ctx / "Dockerfile").write_text(
        f"FROM {base_image}\n"
        "RUN DEBIAN_FRONTEND=noninteractive apt-get update -qq \\\n"
        "    && apt-get install -y -qq --no-install-recommends git \\\n"
        "    && rm -rf /var/lib/apt/lists/*\n"
        f"RUN if ! getent group {gid} >/dev/null 2>&1; then "
        f"groupadd -g {gid} cleanuser; fi \\\n"
        f"    && if ! getent passwd {uid} >/dev/null 2>&1; then "
        f"useradd -m -d /home/cleanuser -u {uid} -g {gid} -s /bin/bash cleanuser; fi\n"
        f"RUN mkdir -p /home/cleanuser /work && chown {uid}:{gid} /home/cleanuser /work\n"
        f"USER {uid}:{gid}\n"
        "ENV HOME=/home/cleanuser\n"
        "WORKDIR /work\n",
        encoding="utf-8",
    )

    demo_dir = tmp_path / "demo"
    demo_dir.mkdir()
    script_path = tmp_path / "run_cleanroom.sh"
    script_path.write_text(_CONTAINER_SCRIPT, encoding="utf-8")
    script_path.chmod(0o755)

    install_sh = REPO_ROOT / "scripts" / "install.sh"
    assert install_sh.is_file()

    t0 = time.monotonic()
    try:
        img_proc = subprocess.run(
            ["docker", "build", "-q", "-t", image_tag, str(docker_ctx)],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
        )
        assert img_proc.returncode == 0, (
            f"docker build failed:\nSTDOUT:\n{img_proc.stdout}\nSTDERR:\n{img_proc.stderr}"
        )

        run_cmd = [
            "docker",
            "run",
            "--rm",
            "--name",
            container_name,
            "-e",
            f"HOST_HOME={Path.home()}",
            "-v",
            f"{wheel_dir}:/mnt/wheel:ro",
            "-v",
            f"{install_sh}:/mnt/scripts/install.sh:ro",
            "-v",
            f"{script_path}:/mnt/run_cleanroom.sh:ro",
            "-v",
            f"{demo_dir}:/work/demo:rw",
            image_tag,
            "bash",
            "/mnt/run_cleanroom.sh",
        ]
        run_proc = subprocess.run(
            run_cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
        )
        elapsed = round(time.monotonic() - t0, 2)
        assert run_proc.returncode == 0, (
            f"Clean-room Docker container failed (rc={run_proc.returncode}, elapsed={elapsed}s):\n"
            f"STDOUT:\n{run_proc.stdout[-3000:]}\nSTDERR:\n{run_proc.stderr[-3000:]}"
        )

        # Parse final JSON line from container output
        json_lines = [line.strip() for line in run_proc.stdout.splitlines() if line.strip()]
        assert json_lines, f"Empty stdout from container:\nSTDERR:\n{run_proc.stderr}"
        summary = json.loads(json_lines[-1])
    finally:
        # Always force-remove container first (handles timeout leaks) before removing images.
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            subprocess.run(
                ["docker", "rm", "-f", container_name],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            subprocess.run(
                ["docker", "rmi", "-f", image_tag],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
        if not base_image_existed:
            with contextlib.suppress(OSError, subprocess.SubprocessError):
                subprocess.run(
                    ["docker", "rmi", "-f", base_image],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=30,
                    check=False,
                )

    # Assert non-root execution inside clean-room container
    assert summary["uid"] > 0
    assert summary["home"] == "/home/cleanuser"
    assert summary["version"].startswith("agenv ")

    # Assert agenv doctor --json output structure & zero pollution inside container
    doctor = summary["doctor"]
    assert doctor["agenv_version"] == "0.1.0"
    assert doctor["binaries"]["git"]["available"] is True
    assert all(v is False for v in doctor["global_pollution_guard"].values())

    # Assert agenv registry --json returns 15/15 verified_live from bundled wheel recipes
    # (11 curated workflows + 4 atomic agent primitives)
    registry = summary["registry"]
    entries = registry["recipes"]
    assert registry["count"] == 15, f"Expected 15 bundled recipes, got {registry['count']}"
    assert len(entries) == 15
    verified_live = [e for e in entries if e.get("tier") == "verified_live"]
    assert len(verified_live) == 15, (
        f"Expected 15/15 verified_live recipes, got {len(verified_live)}/15: "
        f"{[(e['coord'], e.get('tier')) for e in entries]}"
    )
    coords = {e["coord"] for e in entries}
    for atomic_coord in (
        "plan::local::brainstorm::main",
        "build::local::coder::main",
        "build::local::debugger::main",
        "verify::local::verifier::main",
    ):
        assert atomic_coord in coords, f"Missing atomic recipe {atomic_coord} in bundled registry"
    assert all("_bundled_recipes" in str(e.get("recipe_path", "")) for e in entries), (
        f"Expected all recipes resolved from wheel _bundled_recipes: "
        f"{[e.get('recipe_path') for e in entries]}"
    )

    # Assert agenv playbook verify::local::deep-code-review::main --json
    playbook = summary["playbook"]
    assert playbook["ok"] is True
    assert playbook["coord"] == "verify::local::deep-code-review::main"
    assert [r["id"] for r in playbook["roles"]] == ["triage", "reviewer", "fixer"]

    # Assert agenv quickstart --target /work/demo --harness all --json generated all expected files
    quickstart = summary["quickstart"]
    assert quickstart["ok"] is True
    assert set(quickstart["selected_harnesses"]) == {"claude", "agy", "codex", "dsh"}
    expected_rel_files = [
        ".claude/agents/agenv-runner.md",
        ".claude/agents/agenv-runner-ro.md",
        ".claude/skills/agenv/SKILL.md",
        ".agents/agents/agenv-runner/agent.md",
        ".agents/agents/agenv-runner-ro/agent.md",
        ".agents/skills/agenv/SKILL.md",
        ".codex/agents/agenv-runner.toml",
        ".codex/agents/agenv-runner-ro.toml",
        ".codex/skills/agenv/SKILL.md",
        ".dsh/agenv-runner.yml",
        ".dsh/skills/agenv/SKILL.md",
        "AGENTS.md",
    ]
    for rel in expected_rel_files:
        assert (demo_dir / rel).is_file(), f"Missing quickstart generated file: {rel}"

    # Assert full offline workflow lifecycle: prepare -> freeze -> verify PASS -> finish CLEANED
    assert summary["prepare"]["ok"] is True
    assert summary["freeze"]["ok"] is True
    assert "tests/test_contract.py" in summary["freeze"]["files"]
    verify = summary["verify"]
    assert verify["ok"] is True, f"verify failed: {verify}"
    assert verify["status"] == "PASS", f"verify status != PASS: {verify}"
    assert verify["tampered_files"] == []
    finish = summary["finish"]
    assert finish["ok"] is True
    assert finish["status"] == "CLEANED"

    # Assert target demo repo tracked files untouched & zero container/host dotfile pollution
    assert summary["git_diff_stat"] == ""
    assert all(v is False for v in summary["container_home_dotfiles"].values()), (
        f"Container $HOME dotfiles polluted: {summary['container_home_dotfiles']}"
    )
    if not dist_existed_before:
        assert not (REPO_ROOT / "dist").exists(), "Unexpected dist/ created in repo root"
    assert_host_paths_untouched(host_snap)

    report = {
        "wall_s": elapsed,
        "wheel": wheels[0].name,
        "container_uid": summary["uid"],
        "version": summary["version"],
        "doctor_rc": summary["doctor_rc"],
        "registry_count": registry["count"],
        "verified_live_count": len(verified_live),
        "playbook_coord": playbook["coord"],
        "quickstart_files_verified": len(expected_rel_files),
        "run_id": summary["prepare"]["run_id"],
        "verify_status": verify["status"],
        "finish_status": finish["status"],
        "container_home_dotfiles": summary["container_home_dotfiles"],
    }
    print("\n=== DOCKER CLEAN-ROOM SUMMARY ===\n" + json.dumps(report, indent=2))
