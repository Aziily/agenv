---
agenv_flow: 1
name: optimize-and-simplify
provenance: flow::local::optimize-and-simplify::main
harnesses: [claude, agy, codex, dsh]
---

# optimize-and-simplify

> Direct 2nd-level workflow composition: iteratively optimize with ResearchBoost, simplify with Nanolize, audit read-only with verifier, and enforce deterministic verification.

## Flow
1. `[gate] freeze(tests/**)`
2. `loop` (max=3, until: `pytest passes AND main_agent: target metric improved and diff is clean`):
   - `[workflow] optimize::dagroup-pku::researchboost::main` -> `[workflow] simplify::nvlabs::nanolize::main` -> `[agent] verify::local::verifier::main` -> `[gate] verify`

## Hooks
- **deep_review_guard** (on: `before_promote`, when: `files_changed >= 5`): run `[workflow] review::local::deep-code-review::main`
