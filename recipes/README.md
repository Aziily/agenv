# `recipes/`

Declarative agent environment recipes (`recipes/<name>/agenv.toml`) following Schema v1 (`SPEC.md` Section 4.1).

Planned initial benchmark recipes:
- **Tier 0**: `recipes/smoke-refactor/` — fast offline/CI smoke fixture with read-only contract test
- **Tier 1**: `recipes/nanolize/` — high-fidelity MCP-orchestrated integration for `NVlabs/nanolize`
- **Tier 2**: `recipes/researchboost/` — multi-phase `rba-formulator` -> `agenv freeze` -> `rba-optimizer` -> deterministic accept gate for `DAGroup-PKU/ResearchBoost-Agent`
