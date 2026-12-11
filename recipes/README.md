# `recipes/` — Curated Multi-Step Workflow Agent Catalog

Declarative Workflow Agent recipes (`recipes/<name>/agenv.toml` and `recipes/derivatives/<name>--<branch>/agenv.toml`) following Schema v1.0/v1.1.

Every entry in `recipes/` is a genuine, structured **Workflow Agent** paired with a `workflow.md` playbook (`[workflow]`) that explains its role topology, isolation firewalls, handoff artifacts, and flexible orchestration loops for the host's main agent.

> Reusable MCP capability servers (`serena`, `browser-use`) live separately under [`tools/`](../tools/README.md) so the workflow registry stays focused on end-to-end workflows.

## Catalog (11/11 Workflows `verified_live`: 10 Base + 1 Derivative)

| Workflow | Canonical Coordinate | Tier | Mode | Roles |
| --- | --- | --- | --- | --- |
| `nanolize` | `simplify::nvlabs::nanolize::main` | `verified_live` | `mcp_orchestrated` | `orchestrator`, `discover`, `run`, `verify` |
| `researchboost` | `optimize::dagroup-pku::researchboost::main` | `verified_live` | `multi_phase_subagent` | `formulator`, `optimizer` |
| `researchboost--asm-opt` | `optimize::local::researchboost::asm-opt` | `verified_live` | `multi_phase_subagent` | `formulator`, `optimizer` |
| `openevolve` | `evolve::codelion::openevolve::main` | `verified_live` | `hybrid` | `evolver`, `evaluator_auditor` |
| `agentless` | `repair::openautocoder::agentless::main` | `verified_live` | `multi_phase_subagent` | `localizer`, `repairer`, `validator` |
| `deep-code-review` | `review::local::deep-code-review::main` | `verified_live` | `multi_phase_subagent` | `triage`, `reviewer`, `fixer` |
| `trailofbits-skills` | `security::trailofbits::trailofbits-skills::main` | `verified_live` | `native_subagent` | `auditor`, `triage` |
| `storm` | `research::stanford-oval::storm::main` | `verified_live` | `multi_phase_subagent` | `researcher`, `writer` |
| `ai-scientist-v2` | `science::sakanaai::ai-scientist-v2::main` | `verified_live` | `multi_phase_subagent` | `ideator`, `experimenter`, `writer`, `reviewer` |
| `pr-agent` | `review::codium-ai::pr-agent::main` | `verified_live` | `hybrid` | `reviewer`, `improver` |
| `smoke-refactor` | `smoke::local::smoke-refactor::main` | `verified_live` | `native_subagent` | `worker` |

Inspect any workflow's playbook before orchestrating it:

```bash
agenv registry
agenv playbook deep-code-review
```
