# `agpkg` Development Rules (Claude Code)

Refer to `README.md`, `docs/DEVELOPMENT.md`, `docs/ADAPTER_GUIDE.md`, and `SECURITY.md` for full architecture, sandbox threat model, and contributor standards.

## Hard Invariants & Execution Rules

1. **Zero Global Pollution**:
   - All tests MUST set `AGPKG_HOME` to `tmp_path` and isolate `CLAUDE_CONFIG_DIR`, `CODEX_HOME`, and `DSH_HOME` under `tmp_path`.
   - Never hardcode writes to `~/.claude/`, `~/.gemini/`, `~/.codex/`, `~/.dsh/`, or `~/.config/`; keep all harness files strictly project-local or under `$AGPKG_HOME`.
   - Use isolated local harness launchers (`~/bin/claude-local`, `~/bin/agy-local`, `~/bin/codex-local`, `~/bin/dsh-local`, configured with `$AGPKG_HARNESS_DIR` as documented in `docs/DEVELOPMENT.md`) during development and verification.

2. **Secret Safety**:
   - NEVER print, log, snapshot, or commit `DEEPSEEK_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `OPENAI_API_KEY`, or any provider API key / bearer token in logs, `state.json`, `BOOT.md`, tests, or git commits.
   - Always pass logs and diagnostic payloads through `agpkg.redaction.redact_secrets` / `SecretRedactingFilter`.
   - Keep credentials strictly in `.env.local` (gitignored, mode `0600`).

3. **Test-First & Low-Cost Discipline**:
   - Run zero-API-cost unit and contract tests first (`uv run pytest -m "not live_llm and not docker_cleanroom" -q`).
   - Follow the `tests/` layout: `tests/helpers/`, `tests/fixtures/`, `tests/unit/`, `tests/integration/`, and `tests/e2e/{harnesses,workflows,benchmarks}/`.
   - Mark any live LLM E2E test with `@pytest.mark.live_llm`, default to `deepseek-flash`, and enforce strict `--max-turns` and timeout limits (default `180s`).

4. **High-Fidelity Upstream Alignment (No Shortcuts)**:
   - When wrapping upstream workflows (such as `NVlabs/nanolize` or `DAGroup-PKU/ResearchBoost-Agent`), NEVER remove or bypass OS sandboxing (`bwrap` on Linux, `seatbelt` / `docker` on macOS/cross-platform), role firewalls, read-only Frozen Judge mounts, or SHA-256 tamper verification.
   - Surface missing system dependencies or sandbox errors explicitly; never silently downgrade to an unsafe mode.

5. **Code Style & Tooling**:
   - Python 3.11+, managed with `uv`.
   - Core schemas: `pydantic` v2 (strictly for `agpkg.toml` schema & run-state validation, never an LLM framework).
   - CLI: `typer` (all core commands MUST support `--json` output for main-agent consumption).
   - Testing & linting: `pytest` and `ruff`.
