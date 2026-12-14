# `recipes/` — Curated Multi-Step Workflow Agent Catalog

Declarative Workflow Agent recipes (`recipes/<name>/agenv.toml` and `recipes/derivatives/<name>--<branch>/agenv.toml`) following Schema v1.0/v1.1.

Every entry in `recipes/` is either a focused **atomic `[agent]`** (`brainstorm`, `coder`, `debugger`, `verifier`, `smoke-refactor`) or a **multi-stage `[workflow]`** paired with a `workflow.md` playbook (`[workflow]`) that explains its role topology, isolation firewalls, handoff artifacts, and orchestration loops for the host's main agent.

> Reusable MCP capability servers (`serena`, `browser-use`) live separately under [`tools/`](../tools/README.md) so the workflow registry stays focused on end-to-end workflows.

## Catalog (15/15 Recipes `verified_live` across 5 Canonical Domains: `plan`, `build`, `optimize`, `verify`, `research`)

| Recipe | Canonical Coordinate | Tier | Mode | Roles |
| --- | --- | --- | --- | --- |
| `brainstorm` | `plan::local::brainstorm::main` | `verified_live` | `native_subagent` | `brainstorm` |
| `coder` | `build::local::coder::main` | `verified_live` | `native_subagent` | `coder` |
| `debugger` | `build::local::debugger::main` | `verified_live` | `native_subagent` | `debugger` |
| `agentless` | `build::openautocoder::agentless::main` | `verified_live` | `multi_phase_subagent` | `localizer`, `repairer`, `validator` |
| `smoke-refactor` | `build::local::smoke-refactor::main` | `verified_live` | `native_subagent` | `worker` |
| `researchboost` | `optimize::dagroup-pku::researchboost::main` | `verified_live` | `multi_phase_subagent` | `formulator`, `optimizer` |
| `researchboost--asm-opt` | `optimize::local::researchboost::asm-opt` | `verified_live` | `multi_phase_subagent` | `formulator`, `optimizer` |
| `nanolize` | `optimize::nvlabs::nanolize::main` | `verified_live` | `mcp_orchestrated` | `orchestrator`, `discover`, `run`, `verify` |
| `openevolve` | `optimize::codelion::openevolve::main` | `verified_live` | `hybrid` | `evolver`, `evaluator_auditor` |
| `verifier` | `verify::local::verifier::main` | `verified_live` | `native_subagent` | `verifier` |
| `deep-code-review` | `verify::local::deep-code-review::main` | `verified_live` | `multi_phase_subagent` | `triage`, `reviewer`, `fixer` |
| `pr-agent` | `verify::codium-ai::pr-agent::main` | `verified_live` | `hybrid` | `reviewer`, `improver` |
| `trailofbits-skills` | `verify::trailofbits::trailofbits-skills::main` | `verified_live` | `native_subagent` | `auditor`, `triage` |
| `storm` | `research::stanford-oval::storm::main` | `verified_live` | `multi_phase_subagent` | `researcher`, `writer` |
| `ai-scientist-v2` | `research::sakanaai::ai-scientist-v2::main` | `verified_live` | `multi_phase_subagent` | `ideator`, `experimenter`, `writer`, `reviewer` |

Inspect any workflow's playbook before orchestrating it:

```bash
agenv registry
agenv playbook deep-code-review
```
