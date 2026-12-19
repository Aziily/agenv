# ResearchBoost ASM-Opt Derivative Playbook (`optimize::local::researchboost::asm-opt`)

Lineage derivative of `optimize::dagroup-pku::researchboost::main` specialized for **x86-64 / ARM64 C + SIMD / inline assembly kernel optimization** (`gcc`, `objdump`, AVX2/FMA/AVX-512/NEON) while preserving 100% of ResearchBoost's **Frozen Judge** anti-tamper workflow.

## Role Topology & Firewalls

| Phase | Role | Mode | Isolation Firewall | Key Artifacts |
| --- | --- | --- | --- | --- |
| 1 | `formulator` | `readonly = false` | Full worktree access; builds C/ASM benchmark + reference harness | `bench/`, `numerics/`, `task/`, scalar reference & baseline timing |
| 2 | `optimizer` | `readonly = false` | `bwrap` **read-only**: `bench/`, `numerics/`, `task/`, `targets/`; **hidden**: `formulation/`, `prep/` | Vectorized C/SIMD/inline-asm kernel + `FINAL.json` |

### Inherited & Derivative Invariants
- **Frozen Judge Integrity**: `bench/`, `numerics/`, `task/`, and `targets/` stay read-only in `bwrap` and SHA-256 frozen after Phase 1. Do not weaken ULP/bit-exact tolerances or tamper with compiler flags inside `bench/`.
- **Architecture-Safe Portability**: Guard ISA-specific paths (`#if defined(__AVX2__) && defined(__FMA__)`, `#elif defined(__aarch64__)`) with a portable scalar fallback and handle tail elements (`n % width != 0`) cleanly without out-of-bounds access.
- **Lineage Sync**: Track upstream parent updates via `agpkg sync-check` and `agpkg rebase optimize::local::researchboost::asm-opt`.

## Recommended Flexible Flow

```text
agpkg prepare -> formulator -> agpkg freeze -> optimizer
  -> [loop: ISA probe & objdump -> algorithmic/tiling -> SIMD intrinsics / inline asm -> Frozen Judge check]
  -> agpkg verify -> agpkg finish --cleanup
```

1. **Phase 1 — `formulator`**: Spawn `optimize::local::researchboost::asm-opt@formulator` to build the C/Python benchmark harness (`bench/`), lock the reference scalar baseline, and confirm `gcc`/`objdump` compile and run cleanly inside `bwrap`.
2. **Freeze Checkpoint**: Run `agpkg freeze <run_id>` to SHA-256 lock `bench/`, `numerics/`, `task/`, and `targets/`.
3. **Phase 2 — `optimizer`**: Spawn `optimize::local::researchboost::asm-opt@optimizer` to step through the measurement-driven ladder:
   - Probe ISA (`uname -m`, `/proc/cpuinfo`, `gcc -march=native`) and inspect hot-loop disassembly (`objdump -d -S -M intel`).
   - Apply cache blocking/tiling, `restrict` aliasing fixes, and branchless inner loops.
   - Vectorize via intrinsics (`<immintrin.h>` / `<arm_neon.h>`) or GNU inline assembly (`__asm__ volatile` with accurate clobbers and 4–8 accumulators), verifying ULP/bit-exact accuracy after each change.
   - **Retry guidance**: If a SIMD/asm pass fails numerics or regresses throughput, revert that single edit and try the next rung on the action ladder.
4. **Accept Gate**: Record winning candidate metadata in `FINAL.json`, run `agpkg verify <run_id>`, and call `agpkg finish <run_id> --cleanup`.
