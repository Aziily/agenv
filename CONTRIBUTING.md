# Contributing to `agenv`

Thank you for your interest in contributing to `agenv`! We welcome bug reports, workflow recipes, derivative recipes, harness adapters, sandbox improvements, and documentation updates.

Please read our [Code of Conduct](CODE_OF_CONDUCT.md) and [Security Policy](SECURITY.md) before opening an issue or pull request.

---

## 1. Local Development Setup

`agenv` targets Python 3.11+ and uses [`uv`](https://docs.astral.sh/uv/) for environment and dependency management.

```bash
git clone https://github.com/Aziily/agenv.git
cd agenv

# Create/sync virtual environment with dev dependencies (pytest, ruff)
uv sync --dev

# Verify local prerequisites and sandbox backends
uv run agenv doctor --json

# Lint and static checks
uv run ruff check .

# Run the fast, zero-API-cost offline test suite
uv run pytest -m "not live_llm and not docker_cleanroom" -q
```

For isolated harness testing (`claude`, `agy`, `codex`, `dsh`), local protocol bridges, and live E2E test guidelines (both Linux and macOS), see [`docs/DEVELOPMENT.md`](docs/DEVELOPMENT.md).

---

## 2. How to Contribute a New Workflow Recipe (Declarative-First)

`agenv` recipes live under `recipes/<name>/` and package multi-step **Workflow Agents** (role topology, isolated `.venv`/shims/env-scoped `[[mcp]]` tools, isolation firewalls, Frozen Judge checks, and an orchestration playbook) using **pure declarative Schema v1.0 / v1.1 `agenv.toml`**.

> **Architecture Boundary (Declarative-First):** New upstream recipes **must not** add per-repository Python glue to `src/agenv/integrations/`. Express isolated dependencies, `.pth` wiring, CLI shims, env-scoped `[[mcp]]` servers, read-only/hidden paths, and verification commands declaratively inside `agenv.toml`. Core environment isolation stays decoupled from optional modules (`bridges/`, `flow/html_compiler.py`).

### Step 1: Scaffold with `agenv recipe new` (or `agenv wrap`)

Start by scaffolding and auto-pinning an upstream repo to a 40-char SHA:

```bash
uv run agenv recipe new <name> --kind <plan|build|optimize|verify|research> \
  --from-repo github:<owner>/<repo> --install --json
```

(Or use `uv run agenv wrap https://github.com/<owner>/<repo> --out recipes/<name>` for deep repo inspection; use `--dry-run` to preview without writing files.)

### Step 2: Complete the Schema v1.1 Checklist

Before submitting a recipe PR, verify every item below:

- **40-character commit SHA pinning**: Any recipe with a remote `[agent].upstream_repo` (`https://`, `ssh://`, `git@`, `git://`) **must** pin an exact 40-hex-character commit SHA in `[agent].upstream_ref` (never a mutable branch like `main` or a tag).
- **4-level `[lineage]` coordinate**: Set `kind`, `source`, `branch = "main"`, and an honest `tier` (`"experimental"`, `"install_tested"`, or `"verified_live"`).
- **Workflow playbook (`workflow.md`)**: Include `recipes/<name>/workflow.md` referenced by `[workflow].guide = "local://workflow.md"`, plus `recommended_flow` and concise orchestration notes explaining stages, handoff artifacts, and checkpoints.
- **Role prompts & read-only separation**: Define `[[roles]]` with clear `id`, `phase`, `prompt_source` (`local://...` or `upstream://...`), and `allowed_tools`. Mark read-only roles (e.g., `reviewer`, `triage`, `localizer`, `auditor`, `verify`) with `readonly = true` so the coordinator dispatches `agenv-runner-ro`.
- **Sandbox & Frozen Judge protection**:
  - Set `[isolation]` (`workspace_mode`, `sandbox`, `readonly_paths`, `hidden_paths`).
  - Set `[fidelity]` (`hash_protected_globs` for immutable tests/evaluators/judges, `verify_command`, and `cleanup_command` if the workflow spawns background processes).
  - Never weaken or bypass upstream sandboxing, role firewalls, or verification guards.
- **Zero path escapes**: All `local://` and `upstream://` paths must remain strictly inside the recipe directory or pinned upstream store (no `..` traversal or external symlinks).

### Step 3: Test Locally via `agenv recipe add` & `agenv playbook`

Validate your recipe end-to-end as an external user would install and inspect it:

```bash
# Install your local recipe directory into an isolated $AGENV_HOME
AGENV_HOME=/tmp/agenv-recipe-test uv run agenv recipe add ./recipes/<name>

# Inspect the rendered workflow playbook and role topology
AGENV_HOME=/tmp/agenv-recipe-test uv run agenv playbook <name>
AGENV_HOME=/tmp/agenv-recipe-test uv run agenv roles <name> --json

# Run catalog, schema, and playbook unit tests
uv run pytest tests/unit/test_schema.py tests/unit/test_catalog.py tests/unit/test_playbook.py -q
```

If your recipe belongs in the curated bundled catalog under `recipes/`, also add a unit test or verify that existing catalog validation passes cleanly.

---

## 3. How to Contribute a Derivative Recipe

Derivative recipes specialize an existing base workflow (for example, domain-specific optimization rules or language-specific review criteria) **without copying upstream source code or duplicating base invariants**.

### Create a Derivative Branch

```bash
uv run agenv derive <base_ref> \
  --branch <domain-branch> \
  --overlay-notes "Concise summary of the domain specialization" \
  --prompt-overlay path/to/overlay.md
```

By default, derivatives are written to `recipes/derivatives/<agent>--<branch>/` (or under `$AGENV_HOME/recipes/derivatives/` when installed from a wheel).

### Check Lineage & Sync Status

Inspect the ancestry graph and verify that every derivative's `parent_upstream_ref` matches its parent's pinned `upstream_ref`:

```bash
uv run agenv lineage
uv run agenv sync-check --strict
```

`agenv sync-check --strict` exits with code `1` if any derivative is `drifted` or `orphaned`.

### Rebase After a Parent SHA Bump

When a base recipe updates its pinned `upstream_ref`, rebase derivatives atomically:

```bash
uv run agenv rebase <derivative-coord-or-slug>
uv run agenv sync-check --strict
```

---

## 4. Adding a New Harness Adapter

To add support for a new coding agent harness (such as Cursor, Windsurf, OpenCode, or Gemini CLI), follow the technical checklist in [`docs/ADAPTER_GUIDE.md`](docs/ADAPTER_GUIDE.md).

---

## 5. Pull Request Expectations

Before marking a PR ready for review, verify:

1. **Linting is clean**: `uv run ruff check .` passes with zero warnings or errors.
2. **Offline tests pass**: `uv run pytest -m "not live_llm and not docker_cleanroom" -q` passes 100%.
3. **Zero secret leaks**: Never commit API keys, bearer tokens, `.env.local`, or unredacted transcripts. Route logs, state files, and CLI payloads through `agenv.redaction.redact_secrets` / `SecretRedactingFilter`.
4. **Zero host dotfile pollution**: Code and tests must never write to `~/.claude`, `~/.gemini`, `~/.codex`, `~/.dsh`, or `~/.config`. Always isolate `AGENV_HOME` and harness config directories under `tmp_path` in tests.
5. **Reproducible recipes**: Remote upstream recipes pin 40-char commit SHAs, preserve upstream security/fidelity invariants, and pass `agenv sync-check --strict` if derivatives exist.
6. **Portable documentation**: Never commit machine-specific absolute home paths in docs, rules, tests, or scripts.
