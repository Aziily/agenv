# `agenv` Workspace Instructions

See `CLAUDE.md`, `.agents/rules/agenv-dev.md`, and `docs/DEVELOPMENT.md` for full architecture and hard invariants.

Quick local commands:
- Run offline test suite: `uv run pytest -m "not live_llm"`
- Lint & format check: `uv run ruff check .`
- Verify environment prerequisites: `uv run agenv doctor --json`
- Verify DeepSeek dual-protocol API: `uv run python scripts/check_deepseek.py`
- Standalone isolated harnesses (zero host dotfile pollution):
  - Claude Code (DeepSeek Anthropic API): `../bin/claude-local`
  - Antigravity CLI (isolated HOME): `../bin/agy-local`
  - OpenAI Codex CLI (isolated `CODEX_HOME`, paired with `agenv bridge responses`): `../bin/codex-local`
  - DeepSeek Harness (isolated `DSH_HOME`): `../bin/dsh-local`

Test suite layout:
- `tests/helpers/` & `tests/fixtures/`: shared env, CLI, git, secret/host guards, adapter & repo fixtures
- `tests/unit/`: fast offline unit & contract tests
- `tests/integration/`: offline integration tests (`nanolize`, `researchboost`)
- `tests/e2e/{harnesses,workflows,benchmarks}/`: live E2E suites (`@pytest.mark.live_llm`)
