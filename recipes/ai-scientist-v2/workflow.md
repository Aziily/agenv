# AI-Scientist-v2 Workflow Playbook (`research::sakanaai::ai-scientist-v2::main`)

End-to-end automated scientific discovery pipeline (`SakanaAI/AI-Scientist-v2`) built on **Progressive Agentic Tree Search (BFTS)** with strict anti-fabrication firewalls between **Ideation**, **Experimentation**, **Manuscript Writing**, and **Independent Blind Peer Review**.

## Role Topology & Firewalls

| Phase | Role | Mode | Isolation Firewall | Key Artifacts |
| --- | --- | --- | --- | --- |
| 1 | `ideator` | `readonly = false` | Exploratory notes kept in `ideation_scratch/` | `ideas.json`, `ideation_scratch/` |
| 2 | `experimenter` | `readonly = false` | `bwrap` **read-only**: `data/` (SHA-256 protected) | Baseline/tuning/multi-seed/ablation runs + raw metrics under `logs/` |
| 3 | `writer` | `readonly = false` | `bwrap` **read-only**: `data/`, `logs/` | Publication plots + LaTeX manuscript (`blank_icbinb_latex`) |
| 4 | `reviewer` | `readonly = true` | **Read-only** `data/`, `logs/`; **hidden (`--tmpfs`)**: `ideation_scratch/` | Independent peer-review score & Accept / Revise / Reject verdict |

### Non-Negotiable Scientific Integrity Firewalls
- **Frozen Raw Data**: `data/` is read-only and SHA-256 protected throughout the entire run.
- **No Fabricated Numbers**: `writer` has read-only access to `logs/` and must derive every metric, variance, and figure directly from verified Phase 2 outputs.
- **Blind Peer Review**: `reviewer` cannot see `ideation_scratch/` and cannot edit the manuscript, preserving independent evaluation of statistical rigor and claims vs. raw `logs/`.

## Recommended Flexible Flow

```text
agenv prepare -> agenv freeze (data/) -> ideator -> experimenter
  -> agenv freeze (logs/) -> writer -> reviewer
  -> [if reviewer returns Revise: route back to experimenter (missing ablation/seeds) or writer (clarity/claims) -> re-review]
  -> agenv verify -> agenv finish --cleanup
```

1. **Prepare & Freeze Raw Data**: Prepare the isolated snapshot workspace (CPU-only unless GPU passthrough is explicitly configured) and freeze `data/**/*` via `agenv freeze <run_id> --json`.
2. **Phase 1 — `ideator`**: Spawn `ai-scientist-v2::ideator` to formulate falsifiable hypotheses, baseline comparisons, and ablation plans in `ideas.json` and `ideation_scratch/`.
3. **Phase 2 — `experimenter`**: Spawn `ai-scientist-v2::experimenter` to execute the 4 BFTS stages (working baseline -> methodological refinement -> multi-seed quantitative verification -> controlled ablations) and persist raw metrics under `logs/`.
4. **Phase 3 — `writer`**: Freeze `logs/` via `agenv freeze <run_id> --protect logs --json`, then spawn `ai-scientist-v2::writer` to generate plots and draft the manuscript grounded strictly in `data/` and `logs/`, explicitly reporting negative findings and seed variance.
5. **Phase 4 — `reviewer`**: Spawn `ai-scientist-v2::reviewer` in a fresh read-only context to cross-check every table/claim against `logs/` and issue an `Accept` / `Revise` / `Reject` verdict.
   - **Revision Loop**: On `Revise`, address missing ablations via `experimenter` or tighten claims/presentation via `writer`, then re-run `reviewer` (cap at 2 revision rounds).
6. **Verify & Cleanup**: Run `agenv verify <run_id> --json`, archive manuscript/logs, and call `agenv finish <run_id> --cleanup --json`.
