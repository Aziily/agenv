## Summary

<!-- Concise summary of what this PR changes and why. Link related issues (e.g. Closes #123). -->

## Contribution Track (Match PR Title Prefix)

Use Conventional Commits for PR titles: `fix(<scope>): ...`, `feat(<scope>): ...`, `export(<agent>): ...`, `docs(<scope>): ...`, `refactor(<scope>): ...`, `chore(<scope>): ...`.

- [ ] `fix:` Bug fix (regression test added)
- [ ] `feat:` New feature, CLI capability, Flow primitive, or Harness adapter enhancement
- [ ] `export:` Onboard a new upstream agent (`recipes/<name>/`) or env tool pack (`tools/<name>/`)
- [ ] `docs:` Documentation, benchmarks, or interactive site update
- [ ] `refactor:` / `chore:` Internal cleanup, packaging, or CI maintenance

## Verification Commands & Results

<!-- Paste exact commands run and summarize outcomes. NEVER paste API keys, tokens, or private host paths. -->

- `uv run ruff check .`
- `uv run pytest tests/unit tests/integration -q`
- *(If `export:` PR)* `uv run agenv recipe validate recipes/<name> --json` & `uv run agenv sync-check --strict`

## Required Gate Checklist

See [`CONTRIBUTING.md`](https://github.com/Aziily/agenv/blob/main/CONTRIBUTING.md) and [`docs/ARCHITECTURE.md`](https://github.com/Aziily/agenv/blob/main/docs/ARCHITECTURE.md) for full engineering standards.

- [ ] `uv run ruff check .` passes with zero errors
- [ ] `uv run pytest tests/unit tests/integration -q` passes 100%
- [ ] **Zero secret leaks**: no API keys, bearer tokens, `.env.local` values, or unredacted transcripts in code, tests, logs, or docs
- [ ] **Zero host dotfile pollution**: no writes to `~/.claude`, `~/.gemini`, `~/.codex`, `~/.dsh`, or `~/.config`; tests isolate `AGENV_HOME` under `tmp_path`
- [ ] **Portable paths**: no machine-specific absolute home paths in code, scripts, rules, or docs
- [ ] **Docs & wheel parity**: updated relevant docs (`README.md`, `docs/ARCHITECTURE.md`, `CHANGELOG.md`) and verified wheel packaging when adding bundled recipes/tools

## Additional Gate for `export:` (New Agent / Tool Pack) PRs

- [ ] Standardized layout: `agenv.toml`, `upstream.lock`, `install.sh`, `workflow.md`, `prompts/`
- [ ] Remote `[agent].upstream_ref` pins an exact **40-character commit SHA** (no mutable branch/tag)
- [ ] Purely declarative — **no per-repo Python glue** added to `src/agenv/integrations/`
- [ ] Every role declares explicit `readonly`, `allowed_tools`, and reasonable `max_turns` budgets
- [ ] Upstream sandbox, role firewall, and Frozen Judge invariants are preserved (with honest `lineage.tier`: `experimental` / `install_tested` / `verified_live`)
- [ ] Updated catalog tests / `agenv sync-check --strict` pass cleanly
