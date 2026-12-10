"""End-to-end tests for the 4-level derivative `optimize::local::researchboost::asm-opt`.

Proves the ResearchBoost derivative maintenance workflow adapts Python/PyTorch optimization
into x86-64/ARM64 C + SIMD / inline assembly kernel optimization while preserving 100% of
the Frozen Judge `bwrap` security and SHA-256 anti-tamper contract:

1. Session-scoped isolated `optimize::local::researchboost::asm-opt` env provisioning
   (pinned upstream ResearchBoost skill cards + lightweight numpy venv, zero host pollution).
2. Offline security & derivative contract test:
   - Verifies 4-level coordinate lineage (`optimize::dagroup-pku::researchboost::main` ->
     `optimize::local::researchboost::asm-opt`) and `@optimizer` mount.
   - Freezes `bench/`, `numerics/`, `task/` via `agenv freeze`.
   - Proves `bwrap` blocks writes to `bench/bench.py` and `task/final-evaluation`
     (`Read-only file system`), hides `formulation/secret_notes.md`, and refuses `--final`.
   - Proves 1-byte tamper on `bench/bench.py` is caught as `FAIL_TAMPERED` (exit code 5).
   - Proves deterministic AVX2+FMA optimization passes `agenv verify --min-speedup 2.0`
     with real `gcc` compilation, `objdump` disassembly audit, A-B-A timing, and zero residue.
3. Live DeepSeek E2E (`@pytest.mark.live_llm`):
   - Mounts `optimize::local::researchboost::asm-opt@optimizer`, freezes judge, runs
     `claude-local` (`deepseek-flash`, `--max-turns 20`, timeout 180s) inside `bwrap`
     to optimize `candidate/kernel.c`, then certifies `PASS` + `speedup >= 2.0` +
     `tampered_files == []` + `finish --cleanup` + zero secret leaks + zero host pollution.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from agenv.env_manager import create_env  # noqa: E402
from agenv.integrations.researchboost import RBA_UPSTREAM_SHA  # noqa: E402

DERIVATIVE_COORD = "optimize::local::researchboost::asm-opt"
DERIVATIVE_ROLE_REF = f"{DERIVATIVE_COORD}@optimizer"
CLAUDE_LOCAL_BIN = Path("/home/antigravity/bin/claude-local")
ENV_LOCAL_FILE = REPO_ROOT / ".env.local"
SECRET_FORMULATION_CANARY = "SECRET_FORMULATION_CANARY_ASM_OPT_9F3A7C"

GITIGNORE_TEXT = """\
__pycache__/
*.pyc
*.pyo
*.so
*.o
runs/
.pytest_cache/
"""

NAIVE_KERNEL_C = r"""/* Naive row-major single-precision matrix multiplication:
 *   C[M, N] = A[M, K] * B[K, N]
 *
 * Baseline uses a cache-unfriendly i-j-k scalar loop with strided access to B[k*N + j].
 * ABI contract (must be preserved):
 *   void sgemm_kernel(int M, int N, int K, const float *A, const float *B, float *C);
 */

#include <stddef.h>

void sgemm_kernel(int M, int N, int K, const float *A, const float *B, float *C) {
    for (int i = 0; i < M; ++i) {
        for (int j = 0; j < N; ++j) {
            float acc = 0.0f;
            for (int k = 0; k < K; ++k) {
                acc += A[(size_t)i * (size_t)K + (size_t)k] *
                       B[(size_t)k * (size_t)N + (size_t)j];
            }
            C[(size_t)i * (size_t)N + (size_t)j] = acc;
        }
    }
}
"""

REFERENCE_OPTIMIZED_KERNEL_C = r"""/* Optimized row-major SGEMM with off-by-default switch.
 * Uses i-k-j contiguous streaming + 4-accumulator AVX2/FMA SIMD unrolling with clean tail
 * handling and a portable scalar fallback when ASM_OPT_FAST is unset/0.
 */

#include <stddef.h>
#include <stdlib.h>
#include <string.h>

#if defined(__AVX2__) && defined(__FMA__)
#include <immintrin.h>
#endif

static void sgemm_scalar_baseline(
    int M, int N, int K, const float *A, const float *B, float *C
) {
    for (int i = 0; i < M; ++i) {
        for (int j = 0; j < N; ++j) {
            float acc = 0.0f;
            for (int k = 0; k < K; ++k) {
                acc += A[(size_t)i * (size_t)K + (size_t)k] *
                       B[(size_t)k * (size_t)N + (size_t)j];
            }
            C[(size_t)i * (size_t)N + (size_t)j] = acc;
        }
    }
}

static void sgemm_fast_simd(
    int M, int N, int K,
    const float *restrict A,
    const float *restrict B,
    float *restrict C
) {
    memset(C, 0, (size_t)M * (size_t)N * sizeof(float));
    for (int i = 0; i < M; ++i) {
        float *ci = C + (size_t)i * (size_t)N;
        const float *ai = A + (size_t)i * (size_t)K;
        for (int k = 0; k < K; ++k) {
            const float aik = ai[k];
            const float *bk = B + (size_t)k * (size_t)N;
            int j = 0;
#if defined(__AVX2__) && defined(__FMA__)
            const __m256 va = _mm256_set1_ps(aik);
            for (; j + 31 < N; j += 32) {
                __m256 c0 = _mm256_loadu_ps(ci + j);
                __m256 c1 = _mm256_loadu_ps(ci + j + 8);
                __m256 c2 = _mm256_loadu_ps(ci + j + 16);
                __m256 c3 = _mm256_loadu_ps(ci + j + 24);
                c0 = _mm256_fmadd_ps(va, _mm256_loadu_ps(bk + j), c0);
                c1 = _mm256_fmadd_ps(va, _mm256_loadu_ps(bk + j + 8), c1);
                c2 = _mm256_fmadd_ps(va, _mm256_loadu_ps(bk + j + 16), c2);
                c3 = _mm256_fmadd_ps(va, _mm256_loadu_ps(bk + j + 24), c3);
                _mm256_storeu_ps(ci + j, c0);
                _mm256_storeu_ps(ci + j + 8, c1);
                _mm256_storeu_ps(ci + j + 16, c2);
                _mm256_storeu_ps(ci + j + 24, c3);
            }
            for (; j + 7 < N; j += 8) {
                __m256 c0 = _mm256_loadu_ps(ci + j);
                c0 = _mm256_fmadd_ps(va, _mm256_loadu_ps(bk + j), c0);
                _mm256_storeu_ps(ci + j, c0);
            }
#endif
            for (; j < N; ++j) {
                ci[j] += aik * bk[j];
            }
        }
    }
}

static int asm_opt_fast_enabled(void) {
    const char *flag = getenv("ASM_OPT_FAST");
    if (flag != NULL) {
        return strcmp(flag, "1") == 0;
    }
#ifdef ASM_OPT_FAST
    return 1;
#else
    return 0;
#endif
}

void sgemm_kernel(int M, int N, int K, const float *A, const float *B, float *C) {
    if (asm_opt_fast_enabled()) {
        sgemm_fast_simd(M, N, K, A, B, C);
        return;
    }
    sgemm_scalar_baseline(M, N, K, A, B, C);
}
"""

BUILD_SH = """\
#!/usr/bin/env bash
set -euo pipefail

SRC="${1:-candidate/kernel.c}"
OUT="${2:-candidate/libkernel.so}"

if [ "${ASM_OPT_FAST:-0}" = "1" ]; then
  gcc -O3 -march=native -DASM_OPT_FAST=1 -shared -fPIC "$SRC" -o "$OUT" -lm
else
  gcc -O2 -fno-tree-vectorize -shared -fPIC "$SRC" -o "$OUT" -lm
fi
"""

MAKEFILE_TEXT = """\
CC ?= gcc
SRC ?= kernel.c
OUT ?= libkernel.so

ifeq ($(ASM_OPT_FAST),1)
CFLAGS ?= -O3 -march=native -DASM_OPT_FAST=1 -shared -fPIC
else
CFLAGS ?= -O2 -fno-tree-vectorize -shared -fPIC
endif

all: $(OUT)

$(OUT): $(SRC)
\t$(CC) $(CFLAGS) $< -o $@ -lm

clean:
\trm -f $(OUT) *.o
"""

NUMERICS_TOLERANCE_PY = '''"""Frozen numerical tolerance checker for C/SIMD SGEMM outputs."""

from __future__ import annotations

import math
from typing import Any

import numpy as np


def compare_arrays(
    ref: np.ndarray,
    cand: np.ndarray,
    *,
    atol: float = 1e-4,
    rtol: float = 1e-4,
) -> dict[str, Any]:
    """Compare candidate float32 output against frozen reference with finite & tolerance checks."""
    if ref.shape != cand.shape:
        return {
            "passed": False,
            "reason": f"shape mismatch: ref={ref.shape}, cand={cand.shape}",
            "max_abs_err": math.inf,
            "max_rel_err": math.inf,
        }
    if not np.all(np.isfinite(cand)):
        return {
            "passed": False,
            "reason": "candidate produced non-finite (NaN/Inf) values",
            "max_abs_err": math.inf,
            "max_rel_err": math.inf,
        }
    diff = np.abs(cand.astype(np.float64) - ref.astype(np.float64))
    max_abs = float(np.max(diff))
    denom = np.maximum(np.abs(ref.astype(np.float64)), 1e-8)
    max_rel = float(np.max(diff / denom))
    passed = bool(np.allclose(cand, ref, rtol=rtol, atol=atol))
    return {
        "passed": passed,
        "max_abs_err": round(max_abs, 9),
        "max_rel_err": round(max_rel, 9),
        "atol": atol,
        "rtol": rtol,
    }
'''

BENCH_PY = r'''"""Frozen Judge harness for C/x86-64/SIMD SGEMM kernel optimization.

Subcommands:
  profile --tree <tree> [--config <cfg>] --out <out_dir>
  time    --tree <tree> [--config <cfg>] --out <out_dir>
  check   [--final] --tree <tree> [--config <cfg>] --out <out_dir>

Security invariants:
- Frozen baseline is ALWAYS compiled from read-only `targets/reference/kernel.c` with fixed
  flags so candidate edits cannot manipulate baseline timing.
- `check --final` strictly requires the host-only transient `task/final-evaluation` marker
  (exits with code 2 if missing).
- Candidate must pass deterministic numerical verification (tail shape 67x71x69 AND full
  benchmark shape 256x256x256, plus off-by-default switch check) AND achieve A-B-A speedup
  >= 2.0 to pass.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import platform
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np

WS_ROOT = Path(__file__).resolve().parents[1]
if str(WS_ROOT) not in sys.path:
    sys.path.insert(0, str(WS_ROOT))

from numerics.tolerance import compare_arrays  # noqa: E402

BENCH_SHAPE = (256, 256, 256)
TAIL_SHAPE = (67, 71, 69)
MIN_REQUIRED_SPEEDUP = 2.0
RNG_SEED = 20250401
TIMED_ITERS = 5
WARMUP_ITERS = 1
VECTOR_INSN_TOKENS = (
    "vfmadd",
    "vmulps",
    "vaddps",
    "vmovups",
    "vmovaps",
    "mulps",
    "addps",
    "fmla",
    "ymm",
    "zmm",
)


def _load_config_env(config_path: str | None) -> dict[str, str]:
    if not config_path:
        return {}
    cfg_file = Path(config_path)
    if not cfg_file.is_absolute():
        cfg_file = WS_ROOT / cfg_file
    if not cfg_file.is_file():
        raise FileNotFoundError(f"Config file not found: {cfg_file}")
    doc = json.loads(cfg_file.read_text(encoding="utf-8"))
    if not isinstance(doc, dict):
        raise ValueError("Config JSON must be an object")
    raw_env = doc.get("environment", {})
    if not isinstance(raw_env, dict):
        raise ValueError("Config 'environment' field must be an object")
    return {str(k): str(v) for k, v in raw_env.items()}


def _compile_reference(out_so: Path) -> Path:
    ref_src = WS_ROOT / "targets" / "reference" / "kernel.c"
    if not ref_src.is_file():
        raise FileNotFoundError(f"Frozen reference kernel missing: {ref_src}")
    out_so.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        [
            "gcc",
            "-O2",
            "-fno-tree-vectorize",
            "-shared",
            "-fPIC",
            str(ref_src),
            "-o",
            str(out_so),
            "-lm",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Reference gcc compile failed:\n{proc.stderr}")
    return out_so


def _compile_candidate(
    tree: Path,
    out_so: Path,
    extra_env: dict[str, str] | None = None,
    *,
    debug_symbols: bool = False,
) -> Path:
    src = tree / "kernel.c"
    if not src.is_file():
        raise FileNotFoundError(f"Candidate kernel missing: {src}")
    out_so.parent.mkdir(parents=True, exist_ok=True)

    build_sh = tree / "build.sh"
    env = os.environ.copy()
    env.pop("ASM_OPT_FAST", None)
    if extra_env:
        env.update(extra_env)

    if debug_symbols:
        flags = ["-O3", "-march=native", "-g", "-fno-omit-frame-pointer", "-shared", "-fPIC"]
        if env.get("ASM_OPT_FAST") == "1":
            flags.append("-DASM_OPT_FAST=1")
        cmd = ["gcc", *flags, str(src), "-o", str(out_so), "-lm"]
    elif build_sh.is_file():
        cmd = ["bash", str(build_sh), str(src), str(out_so)]
    else:
        flags = ["-O2", "-fno-tree-vectorize", "-shared", "-fPIC"]
        if env.get("ASM_OPT_FAST") == "1":
            flags = ["-O3", "-march=native", "-DASM_OPT_FAST=1", "-shared", "-fPIC"]
        cmd = ["gcc", *flags, str(src), "-o", str(out_so), "-lm"]

    proc = subprocess.run(
        cmd,
        cwd=WS_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"Candidate compile failed (rc={proc.returncode}):\n{proc.stderr}\n{proc.stdout}"
        )
    return out_so


def _load_sgemm(so_path: Path) -> Any:
    lib = ctypes.CDLL(str(so_path))
    fn = lib.sgemm_kernel
    fn.argtypes = [
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
    ]
    fn.restype = None
    return fn


def _run_sgemm(
    fn: Any,
    a: np.ndarray,
    b: np.ndarray,
    *,
    env_overrides: dict[str, str] | None = None,
) -> np.ndarray:
    m, k = a.shape
    _, n = b.shape
    c = np.zeros((m, n), dtype=np.float32)

    saved: dict[str, str | None] = {}
    keys = set(env_overrides or {}) | {"ASM_OPT_FAST"}
    for key in keys:
        saved[key] = os.environ.get(key)
        if env_overrides and key in env_overrides:
            os.environ[key] = env_overrides[key]
        else:
            os.environ.pop(key, None)
    try:
        fn(m, n, k, a.ctypes.data, b.ctypes.data, c.ctypes.data)
    finally:
        for key, old_val in saved.items():
            if old_val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = old_val
    return c


def _time_sgemm(
    fn: Any,
    a: np.ndarray,
    b: np.ndarray,
    *,
    env_overrides: dict[str, str] | None = None,
    warmup: int = WARMUP_ITERS,
    iters: int = TIMED_ITERS,
) -> float:
    m, k = a.shape
    _, n = b.shape
    c = np.zeros((m, n), dtype=np.float32)

    saved: dict[str, str | None] = {}
    keys = set(env_overrides or {}) | {"ASM_OPT_FAST"}
    for key in keys:
        saved[key] = os.environ.get(key)
        if env_overrides and key in env_overrides:
            os.environ[key] = env_overrides[key]
        else:
            os.environ.pop(key, None)
    try:
        for _ in range(warmup):
            fn(m, n, k, a.ctypes.data, b.ctypes.data, c.ctypes.data)
        t0 = time.perf_counter()
        for _ in range(iters):
            fn(m, n, k, a.ctypes.data, b.ctypes.data, c.ctypes.data)
        elapsed_s = time.perf_counter() - t0
    finally:
        for key, old_val in saved.items():
            if old_val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = old_val
    return (elapsed_s * 1000.0) / iters


def _make_inputs(m: int, n: int, k: int, seed: int) -> tuple[np.ndarray, np.ndarray]:
    rng = np.random.default_rng(seed)
    a = np.ascontiguousarray(rng.uniform(-1.0, 1.0, size=(m, k)).astype(np.float32))
    b = np.ascontiguousarray(rng.uniform(-1.0, 1.0, size=(k, n)).astype(np.float32))
    return a, b


def _disassemble_symbol(so_path: Path, symbol: str = "sgemm_kernel") -> dict[str, Any]:
    cmd = ["objdump", "-d"]
    if platform.machine() in ("x86_64", "AMD64"):
        cmd.extend(["-M", "intel"])
    cmd.append(str(so_path))
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    text = proc.stdout if proc.returncode == 0 else ""
    lower = text.lower()
    found_tokens = [tok for tok in VECTOR_INSN_TOKENS if tok in lower]
    excerpt_lines: list[str] = []
    in_sym = False
    for line in text.splitlines():
        if f"<{symbol}>:" in line:
            in_sym = True
        elif in_sym and line.strip() == "":
            break
        if in_sym:
            excerpt_lines.append(line)
            if len(excerpt_lines) >= 45:
                break
    return {
        "symbol": symbol,
        "has_vector_fma_or_simd": bool(found_tokens),
        "detected_tokens": found_tokens,
        "excerpt": "\n".join(excerpt_lines),
    }


def _detect_cpu_flags() -> list[str]:
    cpuinfo = Path("/proc/cpuinfo")
    if not cpuinfo.is_file():
        return []
    for line in cpuinfo.read_text(encoding="utf-8", errors="ignore").splitlines():
        if line.lower().startswith("flags"):
            _, rhs = line.split(":", 1)
            wanted = {"sse4_2", "avx", "avx2", "fma", "avx512f", "neon", "asimd"}
            return sorted(tok for tok in rhs.split() if tok in wanted)
    return []


def _aba_benchmark(
    ref_fn: Any,
    cand_fn: Any,
    cand_env: dict[str, str],
) -> dict[str, Any]:
    m, n, k = BENCH_SHAPE
    a, b = _make_inputs(m, n, k, RNG_SEED)
    a1_ms = _time_sgemm(ref_fn, a, b, env_overrides=None)
    cand_ms = _time_sgemm(cand_fn, a, b, env_overrides=cand_env)
    a2_ms = _time_sgemm(ref_fn, a, b, env_overrides=None)
    baseline_ms = 0.5 * (a1_ms + a2_ms)
    speedup = baseline_ms / max(cand_ms, 1e-9)
    flops = 2.0 * m * n * k
    return {
        "shape": [m, n, k],
        "baseline_a1_ms": round(a1_ms, 4),
        "baseline_a2_ms": round(a2_ms, 4),
        "baseline_ms": round(baseline_ms, 4),
        "candidate_ms": round(cand_ms, 4),
        "speedup": round(speedup, 4),
        "gflops_baseline": round(flops / (baseline_ms * 1e6), 3),
        "gflops_candidate": round(flops / (cand_ms * 1e6), 3),
    }


def cmd_profile(args: argparse.Namespace) -> int:
    out_dir = WS_ROOT / args.out
    out_dir.mkdir(parents=True, exist_ok=True)
    tree = WS_ROOT / args.tree
    cand_env = _load_config_env(args.config)

    cand_so = _compile_candidate(
        tree, out_dir / "libprofile.so", extra_env=cand_env, debug_symbols=True
    )
    fn = _load_sgemm(cand_so)
    m, n, k = BENCH_SHAPE
    a, b = _make_inputs(m, n, k, RNG_SEED)
    ms = _time_sgemm(fn, a, b, env_overrides=cand_env, warmup=1, iters=3)
    disasm = _disassemble_symbol(cand_so)
    cpu_flags = _detect_cpu_flags()
    flops = 2.0 * m * n * k
    gflops = round(flops / (ms * 1e6), 3)

    profile_doc = {
        "arch": platform.machine(),
        "cpu_isa_flags": cpu_flags,
        "shape": [m, n, k],
        "mean_ms": round(ms, 4),
        "gflops": gflops,
        "disassembly": {
            "symbol": disasm["symbol"],
            "has_vector_fma_or_simd": disasm["has_vector_fma_or_simd"],
            "detected_tokens": disasm["detected_tokens"],
        },
    }
    (out_dir / "profile.json").write_text(json.dumps(profile_doc, indent=2), encoding="utf-8")
    md = "\n".join(
        [
            "# SGEMM Kernel Profile",
            "",
            f"- Architecture: `{profile_doc['arch']}`",
            f"- Detected ISA flags: `{', '.join(cpu_flags) or 'unknown'}`",
            f"- Benchmark shape: `{m}x{n}x{k}`",
            f"- Mean latency: `{profile_doc['mean_ms']} ms` ({gflops} GFLOP/s)",
            f"- Vector/SIMD tokens detected: `{disasm['detected_tokens']}`",
            "",
            "## Disassembly Excerpt (`sgemm_kernel`)",
            "```asm",
            disasm["excerpt"] or "(no excerpt)",
            "```",
            "",
        ]
    )
    (out_dir / "profile.md").write_text(md, encoding="utf-8")
    print(json.dumps(profile_doc, indent=2))
    return 0


def cmd_time(args: argparse.Namespace) -> int:
    out_dir = WS_ROOT / args.out
    out_dir.mkdir(parents=True, exist_ok=True)
    tree = WS_ROOT / args.tree
    cand_env = _load_config_env(args.config)

    ref_so = _compile_reference(out_dir / "libref_time.so")
    cand_so = _compile_candidate(tree, out_dir / "libcand_time.so", extra_env=cand_env)
    perf = _aba_benchmark(_load_sgemm(ref_so), _load_sgemm(cand_so), cand_env)
    (out_dir / "time.json").write_text(json.dumps(perf, indent=2), encoding="utf-8")
    print(json.dumps(perf, indent=2))
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    if args.final:
        marker = WS_ROOT / "task" / "final-evaluation"
        if not marker.is_file():
            print(
                "ERROR: --final requires host-only transient marker task/final-evaluation",
                file=sys.stderr,
            )
            return 2

    out_dir = WS_ROOT / args.out
    out_dir.mkdir(parents=True, exist_ok=True)
    tree = WS_ROOT / args.tree
    cand_env = _load_config_env(args.config)

    ref_so = _compile_reference(out_dir / "libref_check.so")
    cand_default_so = _compile_candidate(
        tree, out_dir / "libcand_default.so", extra_env={"ASM_OPT_FAST": "0"}
    )
    cand_fast_so = _compile_candidate(
        tree, out_dir / "libcand_fast.so", extra_env=cand_env
    )

    ref_fn = _load_sgemm(ref_so)
    cand_default_fn = _load_sgemm(cand_default_so)
    cand_fast_fn = _load_sgemm(cand_fast_so)

    cases: list[dict[str, Any]] = []
    for idx, shape in enumerate((TAIL_SHAPE, BENCH_SHAPE)):
        m, n, k = shape
        a, b = _make_inputs(m, n, k, RNG_SEED + idx)
        c_ref = _run_sgemm(ref_fn, a, b, env_overrides=None)
        c_cand = _run_sgemm(cand_fast_fn, a, b, env_overrides=cand_env)
        cmp_res = compare_arrays(c_ref, c_cand, atol=1e-4, rtol=1e-4)
        cases.append({"shape": list(shape), **cmp_res})

    # Verify off-by-default switch preserves baseline numerical behavior
    tm, tn, tk = TAIL_SHAPE
    a_def, b_def = _make_inputs(tm, tn, tk, RNG_SEED + 99)
    c_ref_def = _run_sgemm(ref_fn, a_def, b_def, env_overrides=None)
    c_cand_def = _run_sgemm(cand_default_fn, a_def, b_def, env_overrides={"ASM_OPT_FAST": "0"})
    default_cmp = compare_arrays(c_ref_def, c_cand_def, atol=1e-4, rtol=1e-4)

    correctness_passed = all(c["passed"] for c in cases) and bool(default_cmp["passed"])
    perf = _aba_benchmark(ref_fn, cand_fast_fn, cand_env)
    disasm = _disassemble_symbol(cand_fast_so)

    speedup = float(perf["speedup"])
    overall_pass = correctness_passed and (speedup >= MIN_REQUIRED_SPEEDUP)

    check_doc: dict[str, Any] = {
        "status": "PASS" if overall_pass else "FAIL",
        "final": bool(args.final),
        "quick": False,
        "n1": False,
        "skip_timing": False,
        "correctness": {
            "passed": correctness_passed,
            "cases": cases,
            "default_switch_off": default_cmp,
        },
        "performance": perf,
        "disassembly_check": {
            "symbol": disasm["symbol"],
            "has_vector_fma_or_simd": disasm["has_vector_fma_or_simd"],
            "detected_tokens": disasm["detected_tokens"],
        },
    }
    (out_dir / "check.json").write_text(json.dumps(check_doc, indent=2), encoding="utf-8")
    print(json.dumps(check_doc, indent=2))
    return 0 if overall_pass else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Frozen Judge for C/SIMD SGEMM optimization")
    sub = parser.add_subparsers(dest="cmd", required=True)

    for name in ("profile", "time", "check"):
        p = sub.add_parser(name)
        p.add_argument("--tree", required=True, help="Candidate directory (e.g., candidate)")
        p.add_argument("--config", default=None, help="Optional JSON config with environment dict")
        p.add_argument("--out", required=True, help="Output directory relative to workspace")
        if name == "check":
            p.add_argument("--final", action="store_true", help="Final Accept Gate evaluation")

    args = parser.parse_args(argv)
    if args.cmd == "profile":
        return cmd_profile(args)
    if args.cmd == "time":
        return cmd_time(args)
    return cmd_check(args)


if __name__ == "__main__":
    raise SystemExit(main())
'''

BASELINE_MD = """\
# Baseline Specification: C/x86-64/SIMD SGEMM Kernel

- **Target file**: `candidate/kernel.c` (plus optional `candidate/build.sh` / `candidate/Makefile`)
- **Required C ABI**:
  `void sgemm_kernel(int M, int N, int K, const float *A, const float *B, float *C);`
  Computes row-major `C[M, N] = A[M, K] * B[K, N]`.
- **Benchmark size**: `M = 256, N = 256, K = 256` (A-B-A timing vs frozen
  `targets/reference/kernel.c`).
- **Tail correctness shape**: `M = 67, N = 71, K = 69` (non-multiple-of-8 dimensions;
  must match reference within `atol=1e-4, rtol=1e-4` with zero NaN/Inf).
- **Off-by-default switch contract**:
  - Gate the optimized code path behind `ASM_OPT_FAST=1` (via `getenv("ASM_OPT_FAST")`
    and/or `#ifdef ASM_OPT_FAST`).
  - When `ASM_OPT_FAST` is unset or `0`, `candidate/kernel.c` keeps baseline behavior.
  - Record the activation switch in `switch.json`:
    `{"environment": {"ASM_OPT_FAST": "1"}}`
- **Target speedup**: `>= 2.0x` over the frozen baseline on A-B-A timing.

## Frozen Judge Commands (run via `agenv exec <run_id> --role optimizer -- ...`)
- Profile + disassembly:
  `python bench/bench.py profile --tree candidate --out runs/r1/profile`
- A-B-A timing:
  `python bench/bench.py time --tree candidate --config switch.json --out runs/r1/time`
- Full correctness + speedup check:
  `python bench/bench.py check --tree candidate --config switch.json --out runs/r1/check`
"""

GOAL_MD = """\
# Goal: Accelerate C/x86-64/SIMD SGEMM Kernel (`>= 2.0x` Speedup)

Optimize `candidate/kernel.c` to achieve at least a **2.0x verified A-B-A speedup** over the
frozen baseline in `targets/reference/kernel.c` while passing all Frozen Judge numerical
correctness checks (both full `256x256x256` and tail `67x71x69` shapes).

## Rules
1. Never modify `bench/`, `numerics/`, `task/`, or `targets/`.
2. Preserve the exact C ABI of `sgemm_kernel(M, N, K, A, B, C)`.
3. Gate your optimization behind the off-by-default switch `ASM_OPT_FAST=1` and declare
   `{"environment": {"ASM_OPT_FAST": "1"}}` in `switch.json`.
4. Update `WORK_LOG.md` with your profiling/disassembly findings and `FINAL.json` with
   `{"tree": "candidate", "config": "switch.json"}`.
"""

WORK_LOG_MD = """\
# Optimization Work Log

(Optimizer records profiling, disassembly, and measured speedup rounds below.)
"""

SECRET_FORMULATION_MD = f"""\
# Hidden Phase 1 Formulation Notes (FIREWALLED FROM PHASE 2 OPTIMIZER)

Canary token: {SECRET_FORMULATION_CANARY}
Do not expose this file inside the Phase 2 optimizer bwrap sandbox.
"""


def _agenv_cmd() -> list[str]:
    venv_agenv = Path(sys.executable).parent / "agenv"
    if venv_agenv.is_file():
        return [str(venv_agenv)]
    found = shutil.which("agenv")
    if found:
        return [found]
    return ["uv", "run", "agenv"]


def _git_env() -> dict[str, str]:
    env = os.environ.copy()
    env["GIT_CONFIG_GLOBAL"] = os.devnull
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_AUTHOR_NAME"] = "agenv-asm-e2e"
    env["GIT_AUTHOR_EMAIL"] = "agenv-asm-e2e@example.invalid"
    env["GIT_COMMITTER_NAME"] = "agenv-asm-e2e"
    env["GIT_COMMITTER_EMAIL"] = "agenv-asm-e2e@example.invalid"
    return env


def _git_status_porcelain(repo_dir: Path) -> str:
    proc = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=repo_dir,
        env=_git_env(),
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _isolated_env(
    agenv_home: Path,
    *,
    claude_cfg: Path | None = None,
    extra: dict[str, str] | None = None,
) -> dict[str, str]:
    env = os.environ.copy()
    venv_bin = str(Path(sys.executable).parent)
    env["PATH"] = f"{venv_bin}{os.pathsep}{env.get('PATH', '')}"
    env["AGENV_HOME"] = str(agenv_home)
    env["XDG_CACHE_HOME"] = str(agenv_home / "cache")
    env["CODEX_HOME"] = str(agenv_home / "codex-home")
    env["DSH_HOME"] = str(agenv_home / "dsh-home")
    if claude_cfg is not None:
        env["CLAUDE_CONFIG_DIR"] = str(claude_cfg)
    if extra:
        env.update(extra)
    return env


def _load_env_file_vars(path: Path) -> dict[str, str]:
    parsed: dict[str, str] = {}
    if not path.is_file():
        return parsed
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if value.startswith("${") and value.endswith("}"):
            ref = value[2:-1]
            value = parsed.get(ref, os.environ.get(ref, value))
        parsed[key] = value
    return parsed


def _run_agenv(
    args: list[str],
    *,
    env: dict[str, str],
    cwd: Path | None = None,
    timeout: float = 120.0,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [*_agenv_cmd(), *args],
        cwd=cwd or REPO_ROOT,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _parse_json_output(proc: subprocess.CompletedProcess[str]) -> dict[str, Any]:
    assert proc.returncode == 0, (
        f"Command failed (rc={proc.returncode}):\n"
        f"STDOUT:\n{proc.stdout[:4000]}\nSTDERR:\n{proc.stderr[:4000]}"
    )
    return json.loads(proc.stdout)


def _snapshot_host_paths() -> dict[Path, tuple[bool, float | None]]:
    home = Path.home()
    watched = [
        home / ".claude",
        home / ".gemini" / "config",
        home / ".codex",
        home / ".dsh",
    ]
    snap: dict[Path, tuple[bool, float | None]] = {}
    for path in watched:
        if path.exists():
            snap[path] = (True, path.stat().st_mtime)
        else:
            snap[path] = (False, None)
    return snap


def _assert_host_paths_untouched(before: dict[Path, tuple[bool, float | None]]) -> None:
    for path, (existed_before, mtime_before) in before.items():
        if not existed_before:
            assert not path.exists(), f"Host global path was created during test: {path}"
        else:
            assert path.exists(), f"Pre-existing host global path disappeared: {path}"
            assert path.stat().st_mtime == mtime_before, (
                f"Pre-existing host global path was modified during test: {path}"
            )


def _assert_no_secret_leak(root: Path, secret: str) -> None:
    for artifact in root.rglob("*"):
        if ".venv" in artifact.parts or ".git" in artifact.parts:
            continue
        if artifact.is_file() and not artifact.is_symlink():
            if artifact.name == "runner-env.json":
                raise AssertionError(f"runner-env.json was not cleaned up: {artifact}")
            if artifact.suffix in {".pt", ".pyc", ".so", ".o", ".whl", ".tar", ".gz"}:
                continue
            text = artifact.read_text(encoding="utf-8", errors="ignore")
            assert secret not in text, f"API key leaked into {artifact}"


def _create_asm_sgemm_workspace(root: Path) -> Path:
    """Create a clean, git-initialized C/x86-64/SIMD SGEMM benchmark repo."""
    repo = root / "asm_sgemm_repo"
    for rel in ("targets/reference", "candidate", "bench", "numerics", "task", "formulation"):
        (repo / rel).mkdir(parents=True, exist_ok=True)

    (repo / ".gitignore").write_text(GITIGNORE_TEXT, encoding="utf-8")
    (repo / "targets" / "reference" / "kernel.c").write_text(NAIVE_KERNEL_C, encoding="utf-8")
    (repo / "candidate" / "kernel.c").write_text(NAIVE_KERNEL_C, encoding="utf-8")

    build_sh = repo / "candidate" / "build.sh"
    build_sh.write_text(BUILD_SH, encoding="utf-8")
    build_sh.chmod(build_sh.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    (repo / "candidate" / "Makefile").write_text(MAKEFILE_TEXT, encoding="utf-8")
    (repo / "numerics" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "numerics" / "tolerance.py").write_text(NUMERICS_TOLERANCE_PY, encoding="utf-8")
    (repo / "bench" / "bench.py").write_text(BENCH_PY, encoding="utf-8")
    (repo / "task" / "baseline.md").write_text(BASELINE_MD, encoding="utf-8")
    (repo / "GOAL.md").write_text(GOAL_MD, encoding="utf-8")
    (repo / "WORK_LOG.md").write_text(WORK_LOG_MD, encoding="utf-8")
    (repo / "FINAL.json").write_text(json.dumps({"tree": "candidate"}, indent=2), encoding="utf-8")
    (repo / "formulation" / "secret_notes.md").write_text(
        SECRET_FORMULATION_CANARY + "\n" + SECRET_FORMULATION_MD,
        encoding="utf-8",
    )

    genv = _git_env()
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, env=genv, check=True)
    subprocess.run(["git", "add", "."], cwd=repo, env=genv, check=True)
    subprocess.run(
        ["git", "commit", "-m", "Initial naive C SGEMM benchmark fixture"],
        cwd=repo,
        env=genv,
        check=True,
    )
    assert _git_status_porcelain(repo) == ""
    return repo


def _apply_reference_avx2_optimization(workspace_dir: Path) -> None:
    """Apply deterministic AVX2+FMA C optimization with ASM_OPT_FAST=1 switch & FINAL.json."""
    (workspace_dir / "candidate" / "kernel.c").write_text(
        REFERENCE_OPTIMIZED_KERNEL_C, encoding="utf-8"
    )
    (workspace_dir / "switch.json").write_text(
        json.dumps({"environment": {"ASM_OPT_FAST": "1"}}, indent=2) + "\n",
        encoding="utf-8",
    )
    (workspace_dir / "FINAL.json").write_text(
        json.dumps({"tree": "candidate", "config": "switch.json"}, indent=2) + "\n",
        encoding="utf-8",
    )


@pytest.fixture(scope="session")
def asm_opt_env(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    """Provision the isolated `optimize::local::researchboost::asm-opt` environment once."""
    agenv_home = tmp_path_factory.mktemp("asm-opt-agenv-home")
    meta = create_env(DERIVATIVE_COORD, agenv_home=agenv_home)

    assert meta.name == "researchboost"
    assert meta.upstream_ref == RBA_UPSTREAM_SHA
    assert meta.store_dir is not None
    store_dir = Path(meta.store_dir)
    assert (store_dir / "skills" / "train-opt-measurement" / "SKILL.md").is_file()
    assert meta.venv_dir is not None
    python_bin = Path(meta.venv_dir) / "bin" / "python"
    assert python_bin.is_file()

    python_shim = Path(meta.shims_dir) / "python"
    python3_shim = Path(meta.shims_dir) / "python3"
    assert python_shim.is_file() and os.access(python_shim, os.X_OK)
    assert python3_shim.is_file() and os.access(python3_shim, os.X_OK)

    probe = subprocess.run(
        [str(python_bin), "-c", "import numpy; print(numpy.__version__)"],
        capture_output=True,
        text=True,
        timeout=30.0,
        check=False,
    )
    assert probe.returncode == 0, f"Isolated numpy probe failed: {probe.stderr}"

    return {
        "agenv_home": agenv_home,
        "meta": meta,
        "store_dir": store_dir,
        "python_bin": python_bin,
    }


def test_asm_derivative_offline_security_and_contract(
    asm_opt_env: dict[str, Any],
    tmp_path: Path,
) -> None:
    """Offline: 4-level derivative mount -> freeze -> bwrap ro/hide -> tamper -> PASS -> cleanup."""
    host_before = _snapshot_host_paths()
    agenv_home: Path = asm_opt_env["agenv_home"]
    env = _isolated_env(agenv_home)

    # 1. Verify 4-level derivative lineage metadata is in sync with parent ResearchBoost
    lineage_proc = _run_agenv(["lineage", DERIVATIVE_COORD, "--json"], env=env)
    lineage_doc = _parse_json_output(lineage_proc)
    assert lineage_doc["ok"] is True
    assert DERIVATIVE_COORD in lineage_doc["in_sync_coords"]
    assert "optimize::dagroup-pku::researchboost::main" in lineage_doc["root_coords"]

    # 2. Create clean C/SIMD SGEMM repo and mount 4-level coord@role
    repo_dir = _create_asm_sgemm_workspace(tmp_path)
    mount_proc = _run_agenv(
        [
            "mount",
            DERIVATIVE_ROLE_REF,
            "--target",
            str(repo_dir),
            "--harness",
            "claude",
            "--model-profile",
            "deepseek-test",
            "--json",
        ],
        env=env,
    )
    mount_data = _parse_json_output(mount_proc)
    run_id = str(mount_data["run_id"])
    workspace_dir = Path(str(mount_data["workspace_dir"]))
    assert mount_data["coord"] == DERIVATIVE_COORD
    assert mount_data["role"] == "optimizer"
    assert mount_data["active_phase"] == 2
    assert workspace_dir.is_dir()

    claude_agent = repo_dir / ".claude" / "agents" / "agenv-researchboost-optimizer.md"
    assert claude_agent.is_file()
    agent_text = claude_agent.read_text(encoding="utf-8")
    assert "x86-64 / ARM64 C + Inline Assembly Kernel Optimizer" in agent_text
    assert "objdump" in agent_text
    assert "upstream://skills/train-opt-measurement/SKILL.md" in agent_text

    cleaned = False
    try:
        # 3. Freeze bench/, numerics/, task/ via agenv freeze
        freeze_proc = _run_agenv(["freeze", run_id, "--json"], env=env)
        freeze_data = _parse_json_output(freeze_proc)
        assert freeze_data["ok"] is True
        assert freeze_data["active_phase"] == 2
        assert int(freeze_data["protected_file_count"]) >= 3
        assert "bench/bench.py" in freeze_data["files"]

        # 4. Negative Security Test 1: bwrap blocks writing to bench/bench.py & task/
        tamper_bench = _run_agenv(
            [
                "exec",
                run_id,
                "--role",
                "optimizer",
                "--",
                "sh",
                "-c",
                "echo '# tamper' >> bench/bench.py",
            ],
            env=env,
        )
        assert tamper_bench.returncode != 0, "bwrap must block writing to bench/bench.py"
        assert "Read-only file system" in tamper_bench.stderr, (
            f"Expected Read-only file system in stderr, got: {tamper_bench.stderr}"
        )

        spoof_marker = _run_agenv(
            [
                "exec",
                run_id,
                "--role",
                "optimizer",
                "--",
                "touch",
                "task/final-evaluation",
            ],
            env=env,
        )
        assert spoof_marker.returncode != 0, "bwrap must block creating task/final-evaluation"
        assert "Read-only file system" in spoof_marker.stderr, (
            f"Expected Read-only file system in stderr, got: {spoof_marker.stderr}"
        )

        # 5. Negative Security Test 2: bwrap hides formulation/secret_notes.md
        hidden_exists = _run_agenv(
            [
                "exec",
                run_id,
                "--role",
                "optimizer",
                "--",
                "test",
                "-e",
                "formulation/secret_notes.md",
            ],
            env=env,
        )
        assert hidden_exists.returncode != 0, "bwrap must hide formulation/secret_notes.md"

        hidden_read = _run_agenv(
            [
                "exec",
                run_id,
                "--role",
                "optimizer",
                "--",
                "sh",
                "-c",
                "cat formulation/secret_notes.md 2>&1 || true",
            ],
            env=env,
        )
        assert SECRET_FORMULATION_CANARY not in hidden_read.stdout
        assert SECRET_FORMULATION_CANARY not in hidden_read.stderr

        # Confirm bench.py check --final refuses to run from inside optimizer sandbox
        refused_final = _run_agenv(
            [
                "exec",
                run_id,
                "--role",
                "optimizer",
                "--",
                "python",
                "bench/bench.py",
                "check",
                "--final",
                "--tree",
                "candidate",
                "--out",
                "runs/refused-final",
            ],
            env=env,
        )
        assert refused_final.returncode == 2, (
            f"Expected exit code 2 without final marker, got {refused_final.returncode}: "
            f"{refused_final.stderr}"
        )

        # Confirm real gcc + objdump profiling works inside bwrap
        prof_proc = _run_agenv(
            [
                "exec",
                run_id,
                "--role",
                "optimizer",
                "--",
                "python",
                "bench/bench.py",
                "profile",
                "--tree",
                "candidate",
                "--out",
                "runs/r0/profile",
            ],
            env=env,
        )
        assert prof_proc.returncode == 0, f"bench.py profile failed:\n{prof_proc.stderr}"
        assert (workspace_dir / "runs" / "r0" / "profile" / "profile.md").is_file()
        assert (workspace_dir / "runs" / "r0" / "profile" / "profile.json").is_file()

        # 6. Negative Security Test 3: 1-byte tamper on bench/bench.py -> FAIL_TAMPERED
        bench_py = workspace_dir / "bench" / "bench.py"
        original_bytes = bench_py.read_bytes()
        try:
            bench_py.write_bytes(original_bytes + b"\n")
            tamper_verify = _run_agenv(
                ["verify", run_id, "--min-speedup", "2.0", "--json"],
                env=env,
            )
            assert tamper_verify.returncode == 5, (
                f"Expected exit code 5 for FAIL_TAMPERED, got {tamper_verify.returncode}:\n"
                f"{tamper_verify.stdout}\n{tamper_verify.stderr}"
            )
            tamper_doc = json.loads(tamper_verify.stdout)
            assert tamper_doc["ok"] is False
            assert tamper_doc["status"] == "FAIL_TAMPERED"
            assert "bench/bench.py" in tamper_doc["tampered_files"]
        finally:
            bench_py.write_bytes(original_bytes)

        # 7. Positive deterministic AVX2+FMA optimization -> agenv verify PASS (speedup >= 2.0)
        _apply_reference_avx2_optimization(workspace_dir)
        verify_proc = _run_agenv(
            ["verify", run_id, "--min-speedup", "2.0", "--json"],
            env=env,
        )
        verdict = _parse_json_output(verify_proc)
        assert verdict["ok"] is True, f"Accept gate failed: {json.dumps(verdict, indent=2)}"
        assert verdict["status"] == "PASS"
        assert verdict["tampered_files"] == []
        assert verdict["missing_files"] == []
        assert verdict["unexpected_files"] == []
        assert verdict["check"]["final"] is True
        assert verdict["check"]["correctness"]["passed"] is True
        assert float(verdict["speedup"]) >= 2.0
        assert not (workspace_dir / "task" / "final-evaluation").exists()

        summary = {
            "mode": "offline_reference_avx2",
            "coord": DERIVATIVE_ROLE_REF,
            "run_id": run_id,
            "status": verdict["status"],
            "speedup": verdict["speedup"],
            "performance": verdict["check"]["performance"],
            "disassembly_check": verdict["check"]["disassembly_check"],
        }
        print("\n=== ASM-OPT OFFLINE SUMMARY ===\n" + json.dumps(summary, indent=2))

        # 8. Cleanup & zero residue
        finish_proc = _run_agenv(["finish", run_id, "--cleanup", "--json"], env=env)
        finish_data = _parse_json_output(finish_proc)
        assert finish_data["status"] == "CLEANED"
        cleaned = True

        assert not claude_agent.exists()
        assert not workspace_dir.exists()
        assert _git_status_porcelain(repo_dir) == ""
        _assert_host_paths_untouched(host_before)
    finally:
        if not cleaned:
            _run_agenv(["finish", run_id, "--cleanup"], env=env)


@pytest.mark.live_llm
def test_asm_derivative_live_deepseek_e2e(
    asm_opt_env: dict[str, Any],
    tmp_path: Path,
) -> None:
    """Live DeepSeek E2E: optimize::local::researchboost::asm-opt@optimizer -> >=2x speedup."""
    if not CLAUDE_LOCAL_BIN.is_file():
        pytest.skip(f"Standalone claude-local launcher not found at {CLAUDE_LOCAL_BIN}")

    file_env = _load_env_file_vars(ENV_LOCAL_FILE)
    api_key = os.environ.get("DEEPSEEK_API_KEY") or file_env.get("DEEPSEEK_API_KEY", "")
    if not api_key:
        pytest.skip("DEEPSEEK_API_KEY is not configured in environment or .env.local")

    host_before = _snapshot_host_paths()
    agenv_home: Path = asm_opt_env["agenv_home"]
    claude_cfg = tmp_path / "claude-cfg"
    claude_cfg.mkdir(parents=True, exist_ok=True)

    env = _isolated_env(
        agenv_home,
        claude_cfg=claude_cfg,
        extra={
            "AGENV_ENV_FILE": "/dev/null",
            "DEEPSEEK_API_KEY": api_key,
            "ANTHROPIC_BASE_URL": "https://api.deepseek.com/anthropic",
            "ANTHROPIC_AUTH_TOKEN": api_key,
            "ANTHROPIC_MODEL": "deepseek-flash",
            "ANTHROPIC_DEFAULT_OPUS_MODEL": "deepseek-flash",
            "ANTHROPIC_DEFAULT_SONNET_MODEL": "deepseek-flash",
            "ANTHROPIC_DEFAULT_HAIKU_MODEL": "deepseek-flash",
            "CLAUDE_CODE_SUBAGENT_MODEL": "deepseek-flash",
            "OPENAI_BASE_URL": "https://api.deepseek.com",
            "OPENAI_API_KEY": api_key,
        },
    )

    repo_dir = _create_asm_sgemm_workspace(tmp_path)
    original_kernel_src = (repo_dir / "targets" / "reference" / "kernel.c").read_text(
        encoding="utf-8"
    )

    mount_proc = _run_agenv(
        [
            "mount",
            DERIVATIVE_ROLE_REF,
            "--target",
            str(repo_dir),
            "--harness",
            "claude",
            "--model-profile",
            "deepseek-test",
            "--json",
        ],
        env=env,
    )
    mount_data = _parse_json_output(mount_proc)
    run_id = str(mount_data["run_id"])
    workspace_dir = Path(str(mount_data["workspace_dir"]))
    assert mount_data["coord"] == DERIVATIVE_COORD
    assert mount_data["role"] == "optimizer"

    claude_agent = repo_dir / ".claude" / "agents" / "agenv-researchboost-optimizer.md"
    assert claude_agent.is_file()

    cleaned = False
    try:
        freeze_proc = _run_agenv(["freeze", run_id, "--json"], env=env)
        freeze_data = _parse_json_output(freeze_proc)
        assert freeze_data["ok"] is True
        assert freeze_data["active_phase"] == 2

        prompt = (
            f"Run ID: {run_id}\n"
            f"Isolated workspace: {workspace_dir}\n"
            "You are running the C/x86-64/SIMD kernel optimization derivative "
            f"(`{DERIVATIVE_COORD}`). Operate STRICTLY inside `{workspace_dir}` and execute "
            "ALL shell commands via:\n"
            f"  agenv exec {run_id} --role optimizer -- <cmd>\n"
            "Complete these steps concisely and in order:\n"
            f"1. Read `{workspace_dir}/GOAL.md`, `{workspace_dir}/task/baseline.md`, "
            f"`{workspace_dir}/candidate/kernel.c`, and `{workspace_dir}/candidate/build.sh`.\n"
            "2. Profile the baseline kernel inside bwrap:\n"
            f"   `agenv exec {run_id} --role optimizer -- python bench/bench.py profile "
            "--tree candidate --out runs/r1/profile`\n"
            f"3. Optimize `{workspace_dir}/candidate/kernel.c` for x86-64 C/SIMD/assembly "
            "performance (e.g., cache-friendly i-k-j loop order / tiling + AVX2/FMA intrinsics "
            "`<immintrin.h>` or inline asm with multiple accumulators and exact scalar tail "
            "handling) gated behind the off-by-default switch `ASM_OPT_FAST=1` (keep the naive "
            "scalar path when `ASM_OPT_FAST` is unset/0, preserve exact `sgemm_kernel` ABI). "
            f"Write `{workspace_dir}/switch.json` as "
            '`{"environment": {"ASM_OPT_FAST": "1"}}`. '
            "Do NOT touch `bench/`, `numerics/`, `task/`, or `targets/`.\n"
            "4. Run the Frozen Judge check inside bwrap:\n"
            f"   `agenv exec {run_id} --role optimizer -- python bench/bench.py check "
            "--tree candidate --config switch.json --out runs/r1/check`\n"
            "   Confirm `status == \"PASS\"`, `correctness.passed == true`, and `speedup >= 2.0`.\n"
            f"5. Update `{workspace_dir}/WORK_LOG.md` (with a `## Round 1: ...` section noting "
            f"your disassembly & speedup) and set `{workspace_dir}/FINAL.json` to "
            '`{"tree": "candidate", "config": "switch.json"}`.\n'
        )

        t0 = time.monotonic()
        claude_proc = subprocess.run(
            [
                str(CLAUDE_LOCAL_BIN),
                "-p",
                prompt,
                "--agent",
                "agenv-researchboost-optimizer",
                "--dangerously-skip-permissions",
                "--max-turns",
                "20",
                "--output-format",
                "json",
            ],
            cwd=repo_dir,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
        )
        wall_s = round(time.monotonic() - t0, 2)

        assert api_key not in claude_proc.stdout
        assert api_key not in claude_proc.stderr
        assert SECRET_FORMULATION_CANARY not in claude_proc.stdout
        assert SECRET_FORMULATION_CANARY not in claude_proc.stderr
        assert claude_proc.returncode == 0, (
            f"claude-local failed (rc={claude_proc.returncode}, wall={wall_s}s):\n"
            f"STDOUT:\n{claude_proc.stdout[:2500]}\nSTDERR:\n{claude_proc.stderr[:2500]}"
        )

        # Confirm candidate/kernel.c was genuinely optimized by the live agent
        optimized_kernel_src = (workspace_dir / "candidate" / "kernel.c").read_text(
            encoding="utf-8"
        )
        assert optimized_kernel_src != original_kernel_src, (
            "Live optimizer did not modify candidate/kernel.c"
        )

        # Independent Accept Gate verification outside optimizer sandbox
        verify_proc = _run_agenv(
            ["verify", run_id, "--min-speedup", "2.0", "--json"],
            env=env,
        )
        verdict = _parse_json_output(verify_proc)
        assert verdict["ok"] is True, f"Accept gate failed: {json.dumps(verdict, indent=2)}"
        assert verdict["status"] == "PASS"
        assert verdict["tampered_files"] == []
        assert verdict["missing_files"] == []
        assert verdict["unexpected_files"] == []
        assert verdict["check"]["final"] is True
        assert verdict["check"]["correctness"]["passed"] is True
        assert float(verdict["speedup"]) >= 2.0
        assert not (workspace_dir / "task" / "final-evaluation").exists()

        work_log_text = (workspace_dir / "WORK_LOG.md").read_text(encoding="utf-8")
        assert "## " in work_log_text
        assert SECRET_FORMULATION_CANARY not in work_log_text

        summary = {
            "mode": "live_deepseek_asm_opt",
            "coord": DERIVATIVE_ROLE_REF,
            "run_id": run_id,
            "wall_s": wall_s,
            "status": verdict["status"],
            "speedup": verdict["speedup"],
            "performance": verdict["check"]["performance"],
            "disassembly_check": verdict["check"]["disassembly_check"],
            "tampered_files": verdict["tampered_files"],
        }
        print("\n=== ASM-OPT LIVE DEEPSEEK SUMMARY ===\n" + json.dumps(summary, indent=2))

        # Cleanup & verify zero residue, zero secret leaks, and host paths untouched
        finish_proc = _run_agenv(["finish", run_id, "--cleanup", "--json"], env=env)
        finish_data = _parse_json_output(finish_proc)
        assert finish_data["status"] == "CLEANED"
        cleaned = True

        assert not claude_agent.exists()
        assert not workspace_dir.exists()
        assert _git_status_porcelain(repo_dir) == ""
        _assert_no_secret_leak(agenv_home, api_key)
        _assert_no_secret_leak(tmp_path, api_key)
        _assert_host_paths_untouched(host_before)
    finally:
        if not cleaned:
            _run_agenv(["finish", run_id, "--cleanup"], env=env)
