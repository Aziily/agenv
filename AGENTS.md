# `agenv` Workspace Instructions

See `CLAUDE.md`, `.agents/rules/agenv-dev.md`, and `../SPEC.md` for full architecture and hard invariants.

Quick local commands:
- Run unit tests: `uv run pytest -m "not live_llm"`
- Lint & format check: `uv run ruff check .`
- Verify environment prerequisites: `uv run agenv doctor --json`
- Verify DeepSeek dual-protocol API: `uv run python scripts/check_deepseek.py`
- Standalone Claude Code (DeepSeek Anthropic API, isolated config): `../bin/claude-local`
- Standalone Antigravity CLI (isolated HOME): `../bin/agy-local`
