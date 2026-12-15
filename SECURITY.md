# Security Policy

`agenv` is designed around **lightweight native isolation**, **deterministic cryptographic verification**, and **honest security boundaries**. Rather than shipping a custom OS kernel sandbox wrapper that fights each coding harness's own sandbox, `agenv` delegates process sandboxing to **each Harness's native sandbox** while enforcing workspace isolation, physical hidden-path stripping, zero global pollution, secret redaction, and host-side SHA-256 tamper detection.

---

## Threat Model & Isolation Architecture

### What `agenv` Protects Against

1. **Native Harness Subagent Sandboxing + Isolated `harness-home`**
   - Every harness runs with its own native permission and sandbox controls inside a run-scoped `harness-home`:
     - **Claude Code (`claude`)**: Isolated `HOME` & `CLAUDE_CONFIG_DIR` inside `run_dir`, plus `--disallowedTools Edit,Write,NotebookEdit` (and `Bash` when shell is disallowed) for read-only roles.
     - **OpenAI Codex CLI (`codex`)**: Isolated `CODEX_HOME` inside `run_dir`, running natively in `--sandbox read-only` (RO roles) or `--sandbox workspace-write` (RW roles) on both Linux and macOS.
     - **DeepSeek Harness (`dsh`)**: Isolated `DSH_HOME` & `DSH_AGENTS_HOME` inside `run_dir`, running natively in `--permission-mode read-only` or `--permission-mode workspace-write`.
     - **Antigravity CLI (`agy`)**: Isolated `HOME` & `GEMINI_CLI_HOME` inside `run_dir`, enforcing `--mode plan` for read-only roles.
   - Subprocesses launched by `agenv` receive a strict non-secret allowlist of baseline environment variables plus explicitly declared `runtime.env_passthrough` keys — unrelated ambient host credentials (`AWS_*`, `GH_TOKEN`, etc.) are never copied.

2. **Ephemeral `git-worktree` / `ro-snapshot` + Physical `hidden_paths` Stripping & Git-History Sealing**
   - Every run executes inside an ephemeral workspace under `$AGENV_HOME/runs/<run_id>/workspace`. Your source repository stays completely untouched until you explicitly accept a verified patch via `agenv apply`.
   - Any path declared in `isolation.hidden_paths` (or added via `agenv freeze --hide`, e.g., `formulation/`, `prep/` in ResearchBoost) is **physically removed from the ephemeral workspace AND sealed from git history** (`seal_workspace_for_hidden_paths` detaches the parent `.git` worktree pointer and initializes a standalone single-commit baseline containing only non-hidden files, while your source repository remains untouched). This prevents both filesystem reads (`Read`/`Glob`/`Grep`) and `git show HEAD:<hidden>` / `git log` history exfiltration.

3. **Deterministic Host-Side SHA-256 Tamper Detection (`agenv freeze` / `agenv verify`)**
   - `agenv freeze` hashes every regular file matched by `fidelity.hash_protected_globs` and `isolation.readonly_paths` using SHA-256, records safe relative in-workspace symlink targets (e.g. test fixture symlinks) while refusing absolute, dangling, or escaping symlinks, and ignores transient Python `__pycache__` / `*.pyc` artifacts.
   - `agenv verify` re-validates every frozen file and symlink target on the host **before** running `fidelity.verify_command` (in a minimal allowlisted env with zero ambient LLM API keys). Any 1-byte edit, deletion, injected file, symlink swap, or symlink retargeting causes immediate `FAIL_TAMPERED` (exit code `5`).
   - `agenv apply` is fail-closed: it refuses to apply any run whose `report.json` is missing, tampered, failed, or outside `run_dir`, and rejects dirty target repos (ignoring only untracked `agenv`-generated harness stubs such as `.claude/` and `CLAUDE.md`).

4. **Atomic `0600` MCP Secret Backups & Per-Run Scoped `[[mcp]]`**
   - When merging scoped MCP server entries into project-local harness configs (`.mcp.json`, `.agents/mcp_config.json`, `.codex/config.toml`), pre-existing user configuration backups and `runner-env.json` are written atomically with mode `0600` (`O_NOFOLLOW`) and cleanly restored on `agenv finish --cleanup`.

5. **Secret Scrubbing (`src/agenv/redaction.py`)**
   - `redact_secrets()` and `SecretRedactingFilter` scrub known provider secret environment variables (`DEEPSEEK_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY`, `GOOGLE_API_KEY`, `GH_TOKEN`, `GITHUB_TOKEN`, `HF_TOKEN`, `AWS_SECRET_ACCESS_KEY`, `OPENROUTER_API_KEY`), any variable ending in `_API_KEY`, `_AUTH_TOKEN`, `_ACCESS_TOKEN`, `_SECRET_KEY`, or `_PRIVATE_KEY`, common API token prefixes, `Authorization` / `x-api-key` headers, and URL-embedded credentials before persisting logs, `state.json`, `audit.jsonl`, `report.json`, or CLI JSON output.

6. **Loopback-Only Protocol Bridges with Per-Run Random Auth Tokens**
   - Optional `agenv bridge responses` and `agenv bridge gemini` enforce `LOOPBACK_HOSTS` (`127.0.0.1`, `localhost`, `::1`), require a per-run cryptographic bearer token, and keep real upstream API keys strictly inside bridge memory.

7. **Zero Host Dotfile Pollution**
   - `guard_not_home_target()` refuses to mount or initialize project-local harness files inside `$HOME`. `agenv` never edits `~/.bashrc`, `~/.profile`, `~/.claude`, `~/.gemini`, `~/.codex`, `~/.dsh`, or `~/.config`.

---

### Explicit Security Boundaries & Honest Limitations

We want operators to understand **exact** enforcement boundaries:

1. **Process-Level Sandboxing Depends on the Selected Harness**
   - `agenv` delegates OS-level syscall/filesystem confinement to the active Harness (`codex --sandbox workspace-write|read-only`, `dsh --permission-mode workspace-write|read-only`, `claude` tool allowlists, `agy --mode plan`).
   - If you run adversarial untrusted code or require hard OS-level network egress blocking, run the Harness or `agenv` inside a container or VM.
   - **Write Integrity Guarantee**: Even if a tool modifies a frozen test or judge file inside the ephemeral worktree, host-side `agenv verify` cryptographically detects any 1-byte change (`FAIL_TAMPERED`) and `agenv apply` refuses to touch your source repo.

2. **Recipe Installation & MCP Execution Trust Boundary**
   - `agenv env create` executes a recipe's `runtime.install_steps` (inside an isolated `$AGENV_HOME` virtual environment) and `[[mcp]]` spawns declared MCP server processes locally.
   - Remote recipes must pin 40-char commit SHAs in `upstream_ref`, and `agenv recipe add` rejects path traversal and escaping symlinks, but **installing a third-party recipe still trusts its code**. Review unfamiliar `agenv.toml` files and upstream commits before running `agenv install` or `agenv env create`.

---

## Supported Versions

| Version | Supported |
| --- | --- |
| `0.1.x` (latest minor) | Yes |
| `< 0.1.0` | No |

---

## Reporting a Vulnerability

**Please do not report security vulnerabilities through public GitHub issues.**

Instead, report vulnerabilities privately using **GitHub Security Advisories**:

- [Open a Private Security Advisory](https://github.com/Aziily/agenv/security/advisories/new)

### What to Include

- `agenv version` output and Python version
- Operating system and affected harness (`claude`, `agy`, `codex`, `dsh`)
- Redacted `agenv doctor --json` output (double-check that no secrets or host credentials are included)
- Minimal reproduction steps or proof-of-concept and security impact description

### Response Process

- **Acknowledgement**: Within **72 hours** of receiving a report.
- **Triage & Fix**: We will confirm severity, develop and verify a fix with regression tests, and coordinate a disclosure timeline with you.
- **Credit**: Reporters are credited in release notes and the security advisory unless they prefer to remain anonymous.
