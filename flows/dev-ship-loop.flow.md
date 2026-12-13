---
agenv_flow: 1
name: dev-ship-loop
provenance: flow::local::dev-ship-loop::main
harnesses: [claude, agy, codex, dsh]
---

# dev-ship-loop

> Plan with brainstorm, freeze tests, iterate coder + conditional debugger until green, polish large diffs via optimization/simplification/review hook, and independently verify before shipping.

## Flow
1. `[agent] plan::local::brainstorm::main`
2. `[gate] freeze(tests/**)`
3. `loop` (max=5, until: `pytest passes`):
   - `[agent] build::local::coder::main`
   - `[agent] debug::local::debugger::main` (when: `tests_failed`)
4. `[agent] verify::local::verifier::main`
5. `[gate] verify`

## Hooks
- **polish_large_diff** (on: `after_loop_iter`, when: `diff_lines >= 120 OR main_agent: diff feels complex or shows performance regressions`): run `[workflow] optimize::dagroup-pku::researchboost::main` -> `[workflow] simplify::nvlabs::nanolize::main` -> `[workflow] review::local::deep-code-review::main`
