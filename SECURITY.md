# Security Policy

`agenv` is designed around **defense in depth**, **fail-closed isolation**, and **honest security boundaries**. This document explains what `agenv` enforces at the OS and cryptographic layers, where its boundaries stop, and how to report security vulnerabilities responsibly.

---

## Threat Model & Sandbox Architecture

### What `agenv` Protects Against

1. **OS-Level Subprocess Command Sandboxing (`agenv exec`)**
   - **Linux (`bwrap` / Bubblewrap)**: Runs commands in unprivileged mount, PID, and IPC namespaces with a read-only root filesystem, writable bind mounts restricted to `workspace_dir` (and explicit `extra_expose_paths`), read-only bind overlays on `readonly_paths`, empty `tmpfs` / `/dev/null` masks on `hidden_paths`, and host dotdir masking (`~/.claude`, `~/.gemini`, `~/.codex`, `~/.dsh`, `~/.ssh`, `~/.gnupg`, `~/.aws`, `~/.kube`) resolved against both `$HOME` and the OS `passwd` home directory (with `~/.config` additionally blocked in worktree `.git` directory validation).
   - **macOS (`seatbelt` / `/usr/bin/sandbox-exec`)**: Generates a per-invocation SBPL policy (`0600`, removed in `finally`) enforcing:
     - Default-deny `file-write*` outside `workspace_dir`, `/dev/{null,stdout,stderr,fd}`, explicit `extra_rw_paths`, and a per-invocation `0700` scratch directory routed to `TMPDIR`/`TEMP`/`TMP`/`XDG_CACHE_HOME` (force-cleaned in `finally`; global `/tmp` and `/private/tmp` are **never** blanket-allowed for writes).
     - Hardlink denial (`(deny file-link)`), ancestor directory rename/unlink protection (`(deny file-write-unlink ...)` on intermediate ancestors of nested `readonly_paths`/`hidden_paths`), cross-process signal isolation (`(deny signal)` + `(allow signal (target same-sandbox))`), and explicit Mach IPC blocks for Keychain (`SecurityServer`/`securityd.xpc`), clipboard (`pasteboard.1`), and LaunchServices.
     - Explicit `file-write*` denies on `readonly_paths` and pinned worktree `.git` metadata; and explicit `file-read*` + `file-write*` denies on `hidden_paths` (mirrored onto `<target_repo>/<hidden_path>` when using `git-worktree`), unconditional sibling `0600` secret backups in `ws.parent`, and sensitive host paths (`~/.claude`, `~/.gemini`, `~/.codex`, `~/.dsh`, `~/.ssh`, `~/.gnupg`, `~/.aws`, `~/.kube`, `~/Library/Keychains`, `~/.netrc`, `~/.git-credentials`, `~/.npmrc`, `~/.pypirc`, `~/.docker`).
     - On macOS, recipes requesting `sandbox = "bwrap"` or `"auto"` resolve cleanly to `seatbelt` (or `docker` if Seatbelt is unavailable) and **fail closed** rather than silently downgrading to `none`. `agenv doctor` runs a live `sandbox-exec` kernel probe (`seatbelt_sandbox`).
   - **Cross-Platform (`docker`)**: Executes commands inside a non-root container (`--user uid:gid`), mounts `readonly_paths` read-only, masks `hidden_paths` with empty `tmpfs` or `/dev/null`, masks sibling secret manifests, strips host secret environment variables unless explicitly passed through, and leaves no lingering containers.

2. **Git Worktree `.git` Read-Only Pinning**
   - When `workspace_mode = "git-worktree"`, `agenv` validates `<workspace_dir>/.git` (`gitdir:` and `commondir`) against `allowed_git_root`, rejects any symlink ancestors or out-of-tree targets, verifies genuine Git metadata markers, and exposes the Git directory **read-only**. Subagents can inspect `git status` and `git diff` without being able to overwrite `.git/hooks`, target-repo refs, or host files.

3. **SHA-256 Frozen Judge Tamper Detection (`FAIL_TAMPERED`) & Sandboxed `agenv verify`**
   - `agenv freeze` hashes every regular file matched by `fidelity.hash_protected_globs` and `isolation.readonly_paths` using SHA-256 (explicitly refusing symlinks).
   - `agenv verify` re-validates all frozen paths before executing `fidelity.verify_command`. Any modification, deletion, or symlink swap causes verification to fail immediately with status `FAIL_TAMPERED` and exit code `5`.
   - When `state.sandbox != "none"`, `agenv verify` executes `verify_command` inside the configured OS sandbox with minimal allowlisted environment variables (zero ambient LLM API keys), preserving `state.extra_expose_paths` and scoping exposure strictly to the active agent's environment directory. Operators running inside an outer container without nested sandboxing can explicitly pass `agenv verify --sandbox none`.

4. **Atomic `0600` MCP Secret Backups Masked in Sandboxes**
   - When merging scoped MCP server entries into project-local harness configs (`.mcp.json`, `.agents/mcp_config.json`, `.codex/config.toml`), pre-existing user configuration backups (`claude_mcp_restore.json`, `agy_mcp_restore.json`, `codex_mcp_restore.json`, `codex_mcp_previous_sections.toml`) and `runner-env.json` are written atomically with mode `0600` from creation (`O_NOFOLLOW`, avoiding any `0644 -> 0600` window) and are explicitly masked/denied inside sandboxed `agenv exec` invocations.

5. **Secret Scrubbing (`src/agenv/redaction.py`)**
   - `redact_secrets()` and `SecretRedactingFilter` scrub known provider secret environment variables (`DEEPSEEK_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY`, `GOOGLE_API_KEY`, `GH_TOKEN`, `GITHUB_TOKEN`, `HF_TOKEN`, `AWS_SECRET_ACCESS_KEY`, `OPENROUTER_API_KEY`), any environment variable ending in `_API_KEY`, `_AUTH_TOKEN`, `_ACCESS_TOKEN`, `_SECRET_KEY`, or `_PRIVATE_KEY`, common API token prefixes, `Authorization` / `x-api-key` headers, and URL-embedded credentials before writing logs, `state.json`, `audit.jsonl`, `report.json`, or CLI JSON output.

6. **Loopback-Only Protocol Bridges**
   - `agenv bridge responses` and `agenv bridge gemini` enforce `LOOPBACK_HOSTS` (`127.0.0.1`, `localhost`, `::1`) via `validate_loopback_host()` and refuse to bind to non-loopback interfaces (`0.0.0.0`, external IPs).

7. **Zero Host Dotfile Pollution**
   - `guard_not_home_target()` refuses to mount or initialize project-local harness files inside `$HOME`. `agenv` never edits `~/.bashrc`, `~/.profile`, `~/.claude`, `~/.gemini`, `~/.codex`, `~/.dsh`, or `~/.config`.

---

### Explicit Security Boundaries & Honest Limitations

We want operators to understand **exact** enforcement boundaries rather than rely on security theater:

1. **Built-In Harness File Tools Run in the Harness Process**
   - `agenv exec` enforces OS-level sandboxing (`bwrap`, `seatbelt`, `docker`) on **shell commands**.
   - However, a coding agent harness's own built-in file tools (e.g., `Read`, `Edit`, `Write`, `Glob`, `Grep`, `read_file`, `edit_file`) execute inside the **host harness process**, not inside `agenv exec`.
   - Unless you wrap the harness process itself inside an OS sandbox or container, a model using built-in file-read tools could read `hidden_paths` on disk, and a model using built-in file-write tools could attempt to edit `readonly_paths`.
   - **Mitigation**: For write integrity, `agenv freeze` + `agenv verify` cryptographically detects any modification to Frozen Judge files (`FAIL_TAMPERED`) regardless of which tool wrote the file. For strict read-side secrecy of `hidden_paths` against adversarial prompts, run the harness itself inside a container or outer sandbox.

2. **LLM Prompt Compliance vs. Kernel Enforcement**
   - System prompt contracts (`BOOT*.md`), read-only bootloader definitions (`agenv-runner-ro`), and role firewalls are enforced via **harness tool allowlists + LLM instruction compliance** for native tools, and via **kernel/OS enforcement** for `agenv exec` subprocesses.
   - Prompt instructions are never treated as a substitute for OS isolation or SHA-256 tamper verification.

3. **Recipe Installation & MCP Execution Trust Boundary**
   - `agenv env create` executes a recipe's `runtime.install_steps` (inside an isolated `$AGENV_HOME` virtual environment) and `[[mcp]]` spawns declared MCP server processes locally.
   - Remote recipes must pin 40-char commit SHAs in `upstream_ref`, and `agenv recipe add` rejects path traversal and escaping symlinks, but **installing a third-party recipe still trusts its code**. Review unfamiliar `agenv.toml` files and upstream commits before running `agenv env create`.

4. **Network Egress**
   - Default `bwrap` and `seatbelt` profiles do not sever outbound network access because many workflows invoke package managers or model APIs. For air-gapped or strict egress-controlled runs, use `--sandbox docker` with appropriate Docker network controls or host firewall rules.

5. **macOS `sandbox-exec` Status**
   - Apple marks `/usr/bin/sandbox-exec` as deprecated in macOS documentation, though it remains present and functional across current macOS releases. If Apple removes or restricts `sandbox-exec` in a future macOS release, switch to `--sandbox docker` (or set `AGENV_SANDBOX=docker`).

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

To help us reproduce and patch the issue quickly, please include:

- `agenv version` output and Python version
- Operating system and sandbox backend (`bwrap`, `seatbelt`, or `docker`)
- Affected harness (`claude`, `agy`, `codex`, `dsh`) if applicable
- Redacted `agenv doctor --json` output (double-check that no secrets or host credentials are included)
- Minimal reproduction steps or proof-of-concept
- Description of the security impact (e.g., sandbox escape, secret leakage, symlink traversal, tamper bypass)

### Response Process

- **Acknowledgement**: Within **72 hours** of receiving a report.
- **Triage & Fix**: We will confirm severity, develop and verify a fix with regression tests, and coordinate a disclosure timeline with you.
- **Credit**: Reporters are credited in release notes and the security advisory unless they prefer to remain anonymous.
