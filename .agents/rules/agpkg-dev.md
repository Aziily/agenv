---
description: Core development invariants, security rules, and coding standards for agpkg
---

# `agpkg` Development Rules (Antigravity / `agy`)

Refer to `README.md`, `docs/DEVELOPMENT.md`, `docs/ADAPTER_GUIDE.md`, and `SECURITY.md` for full architecture, schema, sandbox, and contributor requirements.

1. **Zero Global Pollution**:
   - All tests MUST redirect `AGPKG_HOME` to `tmp_path` and isolate `CLAUDE_CONFIG_DIR`, `CODEX_HOME`, and `DSH_HOME` under a temporary directory.
   - Never hardcode writes to `~/.claude/`, `~/.gemini/`, `~/.codex/`, `~/.dsh/`, or `~/.config/`; keep all harness files strictly project-local or under `$AGPKG_HOME`.
   - Keep all Antigravity customizations project-scoped under `.agents/`.

2. **Secret Safety**:
   - Never print or persist `DEEPSEEK_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `OPENAI_API_KEY`, or any provider API key / bearer token in logs, `state.json`, `BOOT.md`, test fixtures, or Git commits.
   - Route all log/audit outputs through `agpkg.redaction.SecretRedactingFilter` / `redact_secrets`.

3. **Test-First & Low-Cost Discipline**:
   - Prioritize zero-API-cost unit tests and mock contract tests (`uv run pytest -m "not live_llm and not docker_cleanroom" -q`).
   - Mark live LLM E2E tests with `@pytest.mark.live_llm`, default to `deepseek-flash`, and set explicit `--max-turns` and timeouts (default `180s`).

4. **High-Fidelity Upstream Alignment**:
   - Preserve upstream sandboxing (`bwrap` on Linux, `seatbelt` / `docker` on macOS/cross-platform), role firewalls (Author vs. Test Designer; Formulator vs. Optimizer), read-only Frozen Judge mounts, and SHA-256 verification.
   - Never silently downgrade to an unsafe mode when dependencies are missing.

5. **Code Style**:
   - Python 3.11+, `uv`, `pydantic` v2, `typer` (with `--json` on all core commands), `pytest`, `ruff`.
