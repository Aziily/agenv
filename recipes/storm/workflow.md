# Stanford STORM Workflow Playbook (`research::stanford-oval::storm::main`)

Multi-perspective deep research and citation-grounded long-form synthesis pipeline (`stanford-oval/storm`) separating **Persona-Driven Knowledge Curation & Outlining** from **Citation-Strict Article Synthesis & Polish**.

## Role Topology & Firewalls

| Phase | Role | Mode | Isolation Firewall | Key Artifacts |
| --- | --- | --- | --- | --- |
| 1 | `researcher` | `readonly = false` (`ro-snapshot`) | Isolated snapshot workspace; `HF_HOME` inside `$AGENV_HOME/cache` | `conversation_log.json`, `url_to_info.json`, `storm_gen_outline.txt` |
| 2 | `writer` | `readonly = false` | `bwrap` **read-only**: `conversation_log.json`, `storm_gen_outline.txt` | `storm_gen_article.txt`, `storm_gen_article_polished.txt` |

### Non-Negotiable Grounding Firewalls
- **Frozen Evidence Boundary**: Phase 2 (`writer`) cannot edit `conversation_log.json` or `storm_gen_outline.txt`. Every factual claim in the article must cite a source collected in Phase 1 — never invent URLs or facts.
- **Multi-Perspective Coverage**: Phase 1 (`researcher`) generates 3–5 distinct expert personas (technical, empirical, historical, failure-mode) before drafting the outline to avoid single-angle bias.

## Recommended Flexible Flow

```text
agenv prepare -> researcher -> agenv freeze (evidence + outline) -> writer
  -> [if coverage gaps or weak citations surface: loop back to researcher for targeted Q&A -> re-freeze -> writer]
  -> agenv verify -> agenv finish --cleanup
```

1. **Phase 1 — `researcher`**: Spawn `storm::researcher` with the topic and scope. It generates complementary personas, executes grounded Q&A curation, saves structured sources in `conversation_log.json` (and `url_to_info.json`), and builds the hierarchical outline in `storm_gen_outline.txt`.
2. **Freeze Evidence**: Call `agenv freeze <run_id> --protect conversation_log.json --protect storm_gen_outline.txt --json` so Phase 1 evidence cannot be altered during drafting.
3. **Phase 2 — `writer`**: Spawn `storm::writer` to draft `storm_gen_article.txt` section-by-section strictly from the frozen evidence, then polish into `storm_gen_article_polished.txt` (or `.md`, adding an executive summary and eliminating cross-section duplication without dropping citations).
   - **Targeted Gap Loop**: If `writer` flags an outline section lacking primary evidence, pause drafting, run a focused `researcher` pass for that sub-question, update/re-freeze `conversation_log.json`, and resume `writer`.
4. **Verify, Export & Cleanup**: Run `agenv verify <run_id> --json` to prove frozen evidence is intact, export `storm_gen_article_polished.txt` (or `.md`, with citations), and call `agenv finish <run_id> --cleanup`.

### Native Upstream Engine Mode (`STORMWikiRunner`)
To drive upstream `knowledge_storm.STORMWikiRunner` directly (instead of subagent synthesis) while preserving the frozen Phase 1 evidence boundary and redirecting `$HOME/.storm_local_cache` + `HF_HOME` strictly inside the sandboxed workspace, use `agenv.integrations.storm`:
`run_storm_engine_phase1(...)` → `freeze_storm_phase1(...)` → `run_storm_engine_phase2(...)` → `verify_run(...)`.
