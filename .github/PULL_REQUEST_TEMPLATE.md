## Summary

<!-- Concise summary of what this PR changes and why. Link related issues (e.g. Closes #123). -->

## Type of Change

- [ ] Bug fix
- [ ] New feature / enhancement
- [ ] Workflow recipe or derivative recipe
- [ ] Harness adapter or sandbox improvement
- [ ] Documentation / governance / CI

## Verification

<!-- Paste exact commands run and summarize results (never paste secrets or API keys). -->

- `uv run ruff check .`
- `uv run pytest -m "not live_llm and not docker_cleanroom" -q`

## Checklist

- [ ] `uv run ruff check .` passes with zero errors
- [ ] `uv run pytest -m "not live_llm and not docker_cleanroom" -q` passes 100%
- [ ] Zero secrets, API keys, bearer tokens, or `.env.local` values in code, tests, logs, or docs
- [ ] Zero host dotfile pollution (no writes to `~/.claude`, `~/.gemini`, `~/.codex`, `~/.dsh`, or `~/.config`; tests isolate `AGENV_HOME` under `tmp_path`)
- [ ] No machine-specific absolute home paths introduced in code, scripts, rules, or docs
- [ ] If adding or updating a recipe: remote `upstream_ref` pins a 40-char commit SHA, `workflow.md` is updated, upstream sandbox/judge invariants are preserved, and `agenv sync-check --strict` passes
