# `recipes/` — Curated Agent & Workflow Catalog

Declarative Workflow Agent recipes (`recipes/<name>/agenv.toml` and `recipes/derivatives/<name>--<branch>/agenv.toml`) following Schema v1.0/v1.1.

Every entry in `recipes/` is either a focused **atomic `[agent]`** (`brainstorm`, `coder`, `debugger`, `verifier`) or a **multi-stage `[workflow]`** paired with a `workflow.md` playbook that explains its role topology, isolation firewalls, handoff artifacts, and orchestration loops for the host's main agent.

> Reusable env-scoped capability packs (`serena` LSP) live separately under [`tools/`](../tools/README.md) so the workflow registry stays focused on end-to-end agents and workflows.

## Catalog (11/11 Curated Recipes `verified_live` across 4 Domains: `plan`, `build`, `optimize`, `verify`)

| Recipe | Canonical Coordinate | Tier | Mode | Roles |
| --- | --- | --- | --- | --- |
| `brainstorm` | `plan::local::brainstorm::main` | `verified_live` | `native_subagent` | `brainstorm` |
| `coder` | `build::local::coder::main` | `verified_live` | `native_subagent` | `coder` |
| `debugger` | `build::local::debugger::main` | `verified_live` | `native_subagent` | `debugger` |
| `agentless` | `build::openautocoder::agentless::main` | `verified_live` | `multi_phase_subagent` | `localizer`, `repairer`, `validator` |
| `researchboost` | `optimize::dagroup-pku::researchboost::main` | `verified_live` | `multi_phase_subagent` | `formulator`, `optimizer` |
| `researchboost--asm-opt` | `optimize::local::researchboost::asm-opt` | `verified_live` | `multi_phase_subagent` | `formulator`, `optimizer` |
| `nanolize` | `optimize::nvlabs::nanolize::main` | `verified_live` | `mcp_orchestrated` | `orchestrator`, `discover`, `run`, `verify` |
| `openevolve` | `optimize::codelion::openevolve::main` | `verified_live` | `hybrid` | `evolver`, `evaluator_auditor` |
| `verifier` | `verify::local::verifier::main` | `verified_live` | `native_subagent` | `verifier` |
| `deep-code-review` | `verify::local::deep-code-review::main` | `verified_live` | `multi_phase_subagent` | `triage`, `reviewer`, `fixer` |
| `trailofbits-skills` | `verify::trailofbits::trailofbits-skills::main` | `verified_live` | `native_subagent` | `auditor`, `triage` |

Inspect any workflow's playbook before orchestrating it:

```bash
agenv registry
agenv playbook deep-code-review
```
