---
description: Core development invariants, security rules, and coding standards for agenv
---

# `agenv` Development Rules (Antigravity / `agy`)

Refer to `../SPEC.md` for full architecture, schema, and milestone requirements.

1. **Zero Global Pollution**:
   - All tests MUST redirect `AGENV_HOME` to `tmp_path` and `CLAUDE_CONFIG_DIR` to a temporary directory.
   - Never hardcode writes to `~/.claude/`, `~/.gemini/`, `~/.codex/`, `~/.dsh/`, or `~/.config/`; keep all harness files strictly project-local or under `$AGENV_HOME`.
   - Keep all Antigravity customizations project-scoped under `.agents/`.

2. **Secret Safety**:
   - Never print or persist `DEEPSEEK_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, or `OPENAI_API_KEY` in logs, `state.json`, `BOOT.md`, test fixtures, or Git commits.
   - Route all log/audit outputs through `agenv.redaction.SecretRedactingFilter` / `redact_secrets`.

3. **Test-First & Low-Cost Discipline**:
   - Prioritize zero-API-cost unit tests and mock contract tests (`uv run pytest -m "not live_llm"`).
   - Mark live DeepSeek E2E tests with `@pytest.mark.live_llm`, default to `deepseek-flash`, and set explicit `--max-turns` and timeouts (default `180s`).

4. **High-Fidelity Upstream Alignment**:
   - Preserve upstream `bwrap` sandboxing, role firewalls (Author vs. Test Designer; Formulator vs. Optimizer), read-only Frozen Judge mounts, and SHA-256 verification.
   - Never silently downgrade to an unsafe mode when dependencies are missing.

5. **Code Style**:
   - Python 3.11+, `uv`, `pydantic` v2, `typer` (with `--json` on all core commands), `pytest`, `ruff`.
